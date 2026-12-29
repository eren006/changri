"""安装前检查每个官骰，包括停用账号。首次灰度安装时与工具一起私下交付。"""
from contextlib import contextmanager, closing
import os
import re
import sqlite3
from functools import wraps

from changri.core.updater import UpdateError


class SeasonBusy(UpdateError):
    """自动更新等下一次检查，手动更新向管理员说明原因。"""


@contextmanager
def gate(data):
    """与开季互斥，涵盖同一机器上的命令行更新。锁随进程退出释放。"""
    try:
        f = (data / ".season-update.lock").open("a+b")
    except OSError as e:
        raise UpdateError("无法核对季度状态，请检查数据目录是否可用。") from e
    with f:
        try:
            if os.name == "nt":
                import msvcrt
                f.seek(0)
                msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as e:
            raise UpdateError("另一项开季或更新操作还没完成，请稍后再试。") from e
        yield


def protect_start(fn):
    @wraps(fn)
    def wrapped(*args, **kwargs):
        from changri.core import db
        data = db.DB_PATH.parent
        try:
            with gate(data):
                if (data / "update_pending.json").exists():
                    return False, "正在确认更新结果，请稍后再开季。"
                return fn(*args, **kwargs)
        except UpdateError as exc:
            return False, str(exc)
    return wrapped


def _open(path):
    return closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=2))


def check(data):
    if any(row["busy"] for row in review(data)):
        raise SeasonBusy("还有季度正在进行或等待收尾。请等所有季度自然收尾后再更新。")


def review(data):
    rows = []
    try:
        main = data / "changri.db"
        with _open(main) as c:
            c.row_factory = sqlite3.Row
            notes = {str(r["app_id"]): (r["note"] if "note" in r.keys() else "") for r in c.execute("SELECT * FROM bot_accounts")}
            ids = sorted(notes)
        files = [] if ids else [main]  # 已迁移的旧总库可能仍留着最初的季度快照。
        for owner in ids:
            if not owner.isdigit():
                raise ValueError
            root = data / "bots" / owner
            files.append(root / "changri.db")
            extra = root / "seasons"
            if extra.exists():
                files.extend(d / "changri.db" for d in extra.iterdir() if re.fullmatch("[a-f0-9]{32}", d.name))
        for path in files:
            owner = path.relative_to(data).parts[1] if path != main else ""
            label = notes.get(owner) or ("官骰" + str(ids.index(owner)+1) if owner else "当前官骰")
            with _open(path) as c:
                running, wiped = c.execute("""
                    SELECT EXISTS(SELECT 1 FROM seasons WHERE status='running'),
                           (SELECT value FROM config WHERE key='season_wiped')
                """).fetchone()
                if wiped not in (None, "0", "1"):
                    raise ValueError
                status = "进行中" if running else "等待收尾" if wiped == "0" else "未开季"
                name, sid = "", None
                if (running or wiped == "0") and "name" in {r[1] for r in c.execute("PRAGMA table_info(seasons)")}:
                    row = c.execute("SELECT name,rowid FROM seasons WHERE status=? ORDER BY rowid DESC LIMIT 1",
                                    ("running" if running else "ended",)).fetchone()
                    if row:
                        name, sid = row
                rows.append(dict(label=label, name=name, status=status, busy=bool(running or wiped=="0"),
                                 source=path.relative_to(data).as_posix(), season=sid))
        return sorted(rows, key=lambda r:r["source"])
    except (sqlite3.Error, OSError, ValueError) as e:
        raise UpdateError("未能核对所有季度，更新已暂停。请检查各官骰的资料是否齐全。") from e
