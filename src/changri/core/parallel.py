"""多季度入口：只在管理员明确要求并行时创建独立存储。"""
from contextlib import contextmanager
from importlib.util import find_spec
import json
import re
import shutil
import threading
import uuid

from . import db, season

_lock = threading.RLock()


def ready():
    from . import setbackup
    from ..platform import backup
    return (hasattr(backup, "_inventory") and hasattr(setbackup, "original_scope")
            and not db.LEGACY_SINGLE and hasattr(db, "workspace_key") and bool(db.current_bot())
            and all(find_spec("changri.core." + m) for m in
                    ("seasonstore", "seasonwork", "seasonroute", "seasonpool", "seasonphone", "seasonstaff", "seasonplayer")))


def entries():
    if not ready():
        return []
    from . import seasonstore, seasonwork
    keys = seasonstore.list_keys()
    if not keys:
        return []
    cur = seasonwork.current_key()
    out = []
    for k in ["", *keys]:
        with seasonwork.scope(k):
            live = season.running()
            pending = season.booked()
            item = live or (season.latest_ended() if season.phase() == "ended" else None)
            item = item or (pending[0] if pending else season.latest_ended())
            title = item["name"] if item else "原季度" if not k else "尚未预订"
            state = season.day_label() if live else ("已预订" if pending and season.phase() != "ended" else
                                                     "待收尾" if season.phase() == "ended" else "已收尾")
            with db.get_conn() as c:
                count = c.execute("SELECT COUNT(*) FROM rooms WHERE status='open'").fetchone()[0]
                cleaning = c.execute("SELECT COUNT(*) FROM pool_groups WHERE state='cleaning'").fetchone()[0]
            out.append(dict(key=k, name=title, state=state, selected=cur == k, rooms=count, cleaning=cleaning,
                            root=f"/b/{db.current_bot()}" + (f"/q/{k}" if k else "")))
    return out


def allowed(k, uid, owner):
    if owner:
        return True
    from . import seasonwork
    from . import quarter_access
    explicit = quarter_access.grants(uid)
    if explicit is not None:
        with seasonwork.scope(k):
            return seasonwork.tag() in explicit
    if not k and not seasonwork.extra_keys():
        return True
    with seasonwork.scope(k):
        return str(uid) in db.get_config("season_staff", "").split(",")


def book(name, start, end, supp="", inherit=False, staff=()):
    """从未公开的临时目录生成完整季度，成功后才让其他任务发现它。"""
    if not ready():
        return "", "多季度功能还没准备好，请先完成更新。"
    from . import seasonstore, seasonwork
    name = name.strip()
    if not name or not all(re.fullmatch(r"\d{4}-\d{2}-\d{2}", d) for d in (start,end,supp or end)):
        return "", "名字或日期没填全，请补全后再预订。"
    import datetime
    try:
        for day in (start, end, supp or end):
            datetime.date.fromisoformat(day)
    except ValueError:
        return "", "日期不存在，请重新选择。"
    with _lock:
        for k in ["", *seasonstore.list_keys()]:
            with seasonwork.scope(k), db.get_conn() as c:
                if c.execute("SELECT 1 FROM seasons WHERE name=?", (name,)).fetchone():
                    return "", "这个季度名字已经用过，请换一个名字。"
        if inherit:
            from . import setbackup
            settings = setbackup.collect(["settings","words","sms","items","places","gifts","gacha","rewards","dice","decks"])
            rules = {k:db.get_config(k) for k in ("join_approve", "season_notify_max", "qqlink_room_name", "qqlink_free_name")}
        shared = {k:db.get_config(k) for k in ("phone_base_url","phone_https","phone_enabled","ext:phone")}
        if db.get_config("qqdown_phone_auto", "0") == "1":
            shared["phone_enabled"] = "0"                # 小手机是掉线时临时打开的，不能让新季度一直开着；新季度自己会再切
        key = uuid.uuid4().hex
        dest = seasonstore._path(key).parent
        stage = dest.with_name(".creating-" + key)
        stage.mkdir(parents=True)
        path = stage / "changri.db"
        try:
            db.migrate(path)
            token = db._season_store.set((db.current_bot(), path))
            try:
                ok, note = season.book(name, start, end, supp)
                if not ok:
                    return "", note
                for field, value in shared.items():
                    if value:
                        db.set_config(field, value)
                db.set_config("season_staff", ",".join(str(i) for i in staff if str(i).isdigit()))
                if inherit:
                    for field, value in rules.items():
                        if value:
                            db.set_config(field, value)
                    for field, value in settings.items():
                        if setbackup._PUT[field](value, False):
                            return "", "有些设置无法沿用。请检查原季度设置，或选择使用默认设置。"
            finally:
                db._season_store.reset(token)
            stage.rename(dest)
            if staff:
                from . import quarter_access
                with seasonwork.scope(key):
                    quarter_access.assign(seasonwork.tag(), staff, existing_only=True)
            return key, f"已单独预订「{name}」。开始季度后可以创建角色。"
        finally:
            if stage.exists():
                shutil.rmtree(stage, ignore_errors=True)
