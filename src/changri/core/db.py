"""唯一的数据源：一个 SQLite 文件。bot 和设置平台都通过这里读写。"""
import os
import sqlite3
from pathlib import Path

import contextlib
import contextvars
import shutil
import threading

from ..paths import DATA_DIR
from .timing import monitor_jobs

DB_PATH = Path(os.getenv("CHANGRI_DB_PATH") or DATA_DIR / "changri.db")   # 全局库
BOTS_DIR = DB_PATH.parent / "bots"                       # 每个机器人一个工作区：bots/<AppID>/changri.db
LEGACY_SINGLE = bool(os.getenv("CHANGRI_DB_PATH"))        # 测试用：指定了单个库文件就不分工作区，全部落在这一个库里

_current: contextvars.ContextVar[str] = contextvars.ContextVar("changri_bot", default="")
_default_bot: str | None = None                          # 没指定机器人时用的那个（第一个启用的）；None = 还没查过
_inited: set[str] = set()                                # 已建好表的工作区
_lock = threading.Lock()

# 属于整个程序、不跟机器人走的设置项（按前缀）。其余设置都在各机器人自己的库里。
# 扩展开关 ext:<id> 以前也在这里（所有机器人共用一份，在一个机器人里关掉，别的机器人也跟着关）；
# 现在每个机器人各存各的，老的全局值在工作区第一次打开时抄过去（见 _copy_ext_switches）。ext_ 开头的（待重启、崩溃保护、加载报错）还是全局的。
GLOBAL_CONFIG_PREFIXES = ("remote_", "update_", "ext_", "heartbeat:", "https_", "phonesrv_")
EXT_COPIED_KEY = "perbot_ext_copied"

from ..storage.migrate import baseline_sql as _baseline_sql
from ..storage.migrate import migrate

SCHEMA = _baseline_sql()          # 只读：表结构以 storage/migrations/ 为准


class _Conn(sqlite3.Connection):
    """出了 with 就关掉的连接。

    sqlite3 自带的 with 只提交 / 回滚，不关连接。Python 3.11 起每个连接自己的语句缓存（lru_cache）又反过来引用着连接，
    连接和缓存互相拉着，用完也不会马上释放，要等 Python 偶尔清一次「互相引用的垃圾」才关。
    2026-12-20 实测：后台连着打开 1500 次，开着的数据库文件从 65 个涨到 340 个，每个还占着一块缓存内存；
    Linux 默认一个程序最多开 1024 个文件，跑久了会打不开数据库，Windows 上则一直占着内存。
    所以 with get_conn() as c: 用完就关。全部代码都是 with 用法（不在 with 里用的自己 close）。"""

    def __exit__(self, exc_type, exc, tb):
        try:
            if self.total_changes:
                _snap_drop()           # 看页面途中改过库：读过的设置作废，重新读
            return super().__exit__(exc_type, exc, tb)
        finally:
            self.close()


def read_existing(path: Path) -> sqlite3.Connection:
    """查群专用短连接。只读已有库，不创建文件、不更改日志模式。"""
    # 每条查询在本连接中只用一次，不保留已编译的语句。
    return sqlite3.connect(path.absolute().as_uri() + "?mode=ro", uri=True, timeout=10,
                           cached_statements=0, factory=_Conn)


def _connect(path: Path, *, existing: bool = False) -> sqlite3.Connection:
    if not existing:
        path.parent.mkdir(parents=True, exist_ok=True)
    source = path.resolve().as_uri() + "?mode=rw" if existing else path
    conn = sqlite3.connect(source, uri=existing, timeout=10, factory=_Conn)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


# ---------- 多机器人：谁是「当前机器人」 ----------

def workspace_path(app_id: str) -> Path:
    return BOTS_DIR / app_id / "changri.db"


def current_bot() -> str:
    """现在这段代码在替哪个机器人干活。没设置就用第一个启用的机器人；一个机器人都没有就是空串（用全局库）。"""
    global _default_bot
    cur = _current.get()
    if cur:
        return cur
    if LEGACY_SINGLE:
        return ""
    if _default_bot is None:
        with _connect(DB_PATH) as conn:
            if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='bot_accounts'").fetchone():
                row = conn.execute("SELECT app_id FROM bot_accounts ORDER BY enabled DESC, created_ts, app_id LIMIT 1").fetchone()
                _default_bot = row["app_id"] if row else ""
            else:
                return ""
    return _default_bot


def forget_bots() -> None:
    """机器人清单变了（添加/删除）：下次重新选默认机器人。"""
    global _default_bot
    _default_bot = None


@contextlib.contextmanager
def use_bot(app_id: str):
    """with use_bot("1906…"): 这段代码里的 get_conn/get_config 都落在这个机器人的工作区。"""
    token = _current.set(str(app_id or ""))
    try:
        yield
    finally:
        _current.reset(token)


def enter_bot(app_id: str):
    """不用 with 的写法（Flask 请求开始/结束分开两处）：返回 token，结束时交给 leave_bot。"""
    return _current.set(str(app_id or ""))


def leave_bot(token) -> None:
    _current.reset(token)


def bot_scope(app_id_of):
    """装饰器：app_id_of(*args) 返回 AppID（给 NoneBot handler 用）。"""
    def deco(fn):
        import functools

        @functools.wraps(fn)
        async def wrap(*a, **kw):
            with use_bot(app_id_of(*a, **kw)):
                return await fn(*a, **kw)
        return wrap
    return deco


def list_bot_ids(only_enabled: bool = True) -> list[str]:
    if LEGACY_SINGLE:
        return [""]
    with _connect(DB_PATH) as conn:
        if not conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='bot_accounts'").fetchone():
            return []
        q = "SELECT app_id FROM bot_accounts" + (" WHERE enabled=1" if only_enabled else "") + " ORDER BY created_ts, app_id"
        return [r["app_id"] for r in conn.execute(q)]


def for_each_bot():
    """依次进入每个启用的机器人的工作区：for app_id in for_each_bot(): ...（定时任务用）。没有机器人时什么也不做。"""
    for app_id in list_bot_ids():
        with use_bot(app_id):
            yield app_id


@monitor_jobs
def per_bot(fn):
    """定时任务专用：对每个启用的机器人各跑一遍（各自的工作区）；一个出错不影响其他的。
    任务属于某个扩展的，只在开着这个扩展的机器人上跑（扩展开关按机器人各存各的）。"""
    import functools

    @functools.wraps(fn)
    async def wrap(*a, **kw):
        from .seasonwork import tick
        await tick(fn, a, kw)
    return wrap


ERASE_MARK = ".erase"          # 工作区里有这个文件 = 后台点过「彻底删除」但当时没删干净，下次启动时删


def _rmtree_retry(folder: Path, tries: int = 5) -> bool:
    """删整个文件夹。Windows 上库文件只要还有连接开着就删不掉（Mac / Linux 可以）：
    `with get_conn() as conn` 只提交、不关连接，要等连接对象被回收，所以每次先 gc 一下，再隔一会儿重试。"""
    import gc
    import time
    for i in range(tries):
        gc.collect()
        try:
            shutil.rmtree(folder)
            return True
        except FileNotFoundError:
            return True
        except OSError:
            if i < tries - 1:
                time.sleep(0.3)
    return not folder.exists()


def erase_workspace(app_id: str) -> str:
    """彻底删除这个机器人的整个工作区文件夹（不可恢复）。只用在后台「彻底删除」。
    返回 "gone"（删掉了）、"later"（文件还被占着，做了记号，下次启动时删）、""（AppID 不对或本来就没有数据）。"""
    import re
    if not re.fullmatch(r"\d{4,24}", app_id or ""):
        return ""
    folder = workspace_path(app_id).parent
    _inited.discard(app_id)
    if not folder.exists():
        return ""
    if _rmtree_retry(folder):
        return "gone"
    try:
        (folder / ERASE_MARK).write_text(app_id, encoding="utf-8")
    except OSError:
        pass
    return "later"


def purge_erased() -> list[str]:
    """启动时（还没打开任何机器人的库）删掉上次没删干净的工作区。删之前同一个 AppID 又接回来了的，只去掉记号、不删。"""
    from .botconf import list_accounts
    if not BOTS_DIR.exists():
        return []
    current = {a["app_id"] for a in list_accounts()}
    done = []
    for mark in BOTS_DIR.glob(f"*/{ERASE_MARK}"):
        folder = mark.parent
        if folder.name in current:
            mark.unlink(missing_ok=True)
        elif _rmtree_retry(folder, tries=2):
            done.append(folder.name)
    return done


def get_global_conn() -> sqlite3.Connection:
    """全局库：后台账号、机器人清单、更新、远程访问。"""
    return _connect(DB_PATH)


# 只有明确进入新增季度时才改变读写位置。原季度始终走原来的路径。
_season_store: contextvars.ContextVar[tuple[str, Path] | None] = contextvars.ContextVar(
    "changri_season_store", default=None
)


def workspace_key() -> str:
    """短期缓存也必须分季度，不能改变对外发送时用的官骰编号。"""
    store = _season_store.get()
    if store is None:
        return current_bot()
    owner, path = store
    if owner != current_bot():
        raise RuntimeError("季度和官骰不匹配，请重新选择季度。")
    return f"{owner}:{path.parent.name}"


def get_conn() -> sqlite3.Connection:
    """当前机器人的库；没有机器人（刚装好还没接入）时用全局库。"""
    app_id = current_bot()
    store = _season_store.get()
    if store is not None:
        owner, path = store
        if owner != app_id:
            raise RuntimeError("季度和官骰不匹配，请重新选择季度。")
        # 只打开已有文件，丢失时不能创建空库或回退到原季度。
        return _connect(path, existing=True)
    if not app_id or LEGACY_SINGLE:
        return _connect(DB_PATH)
    path = workspace_path(app_id)
    if app_id not in _inited:
        _init_workspace(app_id, path)
    return _connect(path)


def _init_workspace(app_id: str, path: Path) -> None:
    with _lock:
        if app_id in _inited:
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        migrate(path, legacy=_migrate)
        _copy_ext_switches(path)
        _inited.add(app_id)


def _copy_ext_switches(path: Path) -> None:
    """扩展开关从全局搬到每个机器人自己的库：这个工作区还没抄过，就把全局库里的 ext:<id> 抄一份过来（已有的不覆盖），只抄一次。
    小手机特殊：这个机器人自己开着小手机（phone_enabled=1）的，算开着——以前关掉别的机器人的小手机会把全局的 ext:phone 一起关掉。"""
    if path == DB_PATH or not DB_PATH.exists():
        return
    conn = _connect(path)
    try:
        if conn.execute("SELECT 1 FROM config WHERE key=?", (EXT_COPIED_KEY,)).fetchone():
            return
        try:
            with _connect(DB_PATH) as g:
                rows = g.execute("SELECT key, value FROM config WHERE key LIKE 'ext:%'").fetchall()
        except sqlite3.OperationalError:          # 全局库还没建表（测试里常见）：没有老开关要抄
            rows = []
        with conn:
            for r in rows:
                conn.execute("INSERT OR IGNORE INTO config(key, value) VALUES(?, ?)", (r["key"], r["value"]))
            phone_on = conn.execute("SELECT value FROM config WHERE key='phone_enabled'").fetchone()
            if phone_on and phone_on["value"] == "1":
                conn.execute("INSERT INTO config(key, value) VALUES('ext:phone', '1') "
                             "ON CONFLICT(key) DO UPDATE SET value='1'")
            conn.execute("INSERT OR REPLACE INTO config(key, value) VALUES(?, '1')", (EXT_COPIED_KEY,))
    finally:
        conn.close()


def migrate_to_workspaces() -> str:
    """升级到多机器人：旧的单库整个复制成第一个机器人的工作区（旧库先留一份 .premulti 备份，不删）。
    已有工作区就什么也不做；失败也不会影响旧库继续用。返回做了什么（空串 = 没动）。"""
    if LEGACY_SINGLE or not DB_PATH.exists():
        return ""
    ids = list_bot_ids(only_enabled=False)
    if not ids:
        return ""
    first = ids[0]
    dst = workspace_path(first)
    if dst.exists():
        return ""
    bak = DB_PATH.with_name(DB_PATH.name + ".premulti")
    dst.parent.mkdir(parents=True, exist_ok=True)
    try:
        for target in (bak, dst):
            if target.exists():
                continue
            src = sqlite3.connect(DB_PATH, timeout=10)
            out = sqlite3.connect(target)
            try:
                src.backup(out)          # 在线一致拷贝（库开着、有 WAL 也安全）
            finally:
                out.close()
                src.close()
    except Exception:
        dst.unlink(missing_ok=True)      # 半成品不留，下次启动重来
        raise
    return f"已把现有数据复制为机器人 {first} 的工作区（旧库备份：{bak.name}）"


def _cols(conn: sqlite3.Connection, table: str) -> list[str]:
    return [r[1] for r in conn.execute(f"PRAGMA table_info({table})")]


def _migrate(path: Path | None = None) -> None:
    """旧库升级：role_groups / admins 加 bot_id（已有数据归到 .env 里配置的第一个机器人）。
    重建表时必须关外键，否则 DROP TABLE 会把别的表里引用它的行级联删掉。"""
    path = path or DB_PATH
    if not path.exists():
        return
    from .botconf import configured_bot_ids
    default_bot = (configured_bot_ids() or [""])[0]
    conn = sqlite3.connect(path, timeout=10, isolation_level=None)
    try:
        conn.execute("PRAGMA foreign_keys=OFF")
        conn.execute("BEGIN")
        rg = _cols(conn, "role_groups")
        if rg and "bot_id" not in rg:
            conn.execute("""CREATE TABLE role_groups_new (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                role_id INTEGER NOT NULL REFERENCES roles(id) ON DELETE CASCADE,
                bot_id TEXT NOT NULL DEFAULT '', group_openid TEXT, real_gid TEXT NOT NULL DEFAULT '',
                member_openid TEXT NOT NULL DEFAULT '', kind TEXT NOT NULL CHECK (kind IN ('main','backup')),
                created_ts INTEGER NOT NULL, UNIQUE (bot_id, group_openid))""")
            conn.execute("""INSERT INTO role_groups_new(id, role_id, bot_id, group_openid, real_gid, member_openid, kind, created_ts)
                SELECT id, role_id, CASE WHEN group_openid IS NULL THEN '' ELSE ? END, group_openid, real_gid, member_openid, kind, created_ts
                FROM role_groups""", (default_bot,))
            conn.execute("DROP TABLE role_groups")
            conn.execute("ALTER TABLE role_groups_new RENAME TO role_groups")
        ms = _cols(conn, "messages")
        for col in ("day", "sign", "delivered_bot", "delivered_msg_id"):
            if ms and col not in ms:
                conn.execute(f"ALTER TABLE messages ADD COLUMN {col} TEXT NOT NULL DEFAULT ''")
        ad = _cols(conn, "admins")
        if ad and "bot_id" not in ad:
            conn.execute("""CREATE TABLE admins_new (bot_id TEXT NOT NULL DEFAULT '', member_openid TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '', created_ts INTEGER NOT NULL, PRIMARY KEY (bot_id, member_openid))""")
            conn.execute("INSERT INTO admins_new(bot_id, member_openid, note, created_ts) SELECT ?, member_openid, note, created_ts FROM admins",
                         (default_bot,))
            conn.execute("DROP TABLE admins")
            conn.execute("ALTER TABLE admins_new RENAME TO admins")
        ar = _cols(conn, "autoreplies")
        tl = _cols(conn, "trpg_logs")
        qg = _cols(conn, "qq_groups")
        if qg and "link_id" not in qg:
            conn.execute("ALTER TABLE qq_groups ADD COLUMN link_id INTEGER NOT NULL DEFAULT 0")
        if tl and "shared" not in tl:
            conn.execute("ALTER TABLE trpg_logs ADD COLUMN shared INTEGER NOT NULL DEFAULT 0")
        if ar and "send_mode" not in ar:
            conn.execute("ALTER TABLE autoreplies ADD COLUMN send_mode TEXT NOT NULL DEFAULT 'random'")
        rlines = _cols(conn, "room_lines")
        if rlines and "msg_id" not in rlines:
            conn.execute("ALTER TABLE room_lines ADD COLUMN msg_id TEXT NOT NULL DEFAULT ''")
        rl = _cols(conn, "roles")
        if rl and "is_npc" not in rl:
            conn.execute("ALTER TABLE roles ADD COLUMN is_npc INTEGER NOT NULL DEFAULT 0")
        wu = _cols(conn, "web_users")
        if wu and "role" not in wu:      # 旧库：第一个账号升为主账号
            conn.execute("ALTER TABLE web_users ADD COLUMN role TEXT NOT NULL DEFAULT 'admin'")
            conn.execute("ALTER TABLE web_users ADD COLUMN disabled INTEGER NOT NULL DEFAULT 0")
            conn.execute("ALTER TABLE web_users ADD COLUMN note TEXT NOT NULL DEFAULT ''")
            conn.execute("UPDATE web_users SET role='owner' WHERE id=(SELECT MIN(id) FROM web_users)")
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    finally:
        conn.close()


def init_db() -> None:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    migrate(DB_PATH, legacy=_migrate)
    from .botconf import import_env_bots
    import_env_bots()
    forget_bots()
    migrate_to_workspaces()
    purge_erased()                                      # 上次「彻底删除」没删干净的（Windows 上库文件被占着），趁还没打开库时删
    for app_id in list_bot_ids(only_enabled=False):     # 每个机器人的工作区建表/升级
        if app_id:
            _init_workspace(app_id, workspace_path(app_id))
            from . import seasonstore
            with use_bot(app_id):
                for key in seasonstore.list_keys():
                    migrate(seasonstore._path(key))
    from . import quarter_access
    quarter_access.bootstrap()


# 沿用原官骰的联络和诊断选择，不因新季缺少设置就默认为同意。
DIAGNOSTICS = frozenset({"error_report_url", "usage_report", "runlog_share", "contact_qq"})


def _cfg_conn(key: str) -> sqlite3.Connection:
    if key in DIAGNOSTICS or key in ("room_notify_max", "room_notify_sent"):
        from .seasonwork import scope
        with scope():
            return get_conn()
    return get_global_conn() if key.startswith(GLOBAL_CONFIG_PREFIXES) else get_conn()


class _Snap:
    """一次「看页面」里读过的设置。只给后台的 GET 请求用：一页要读几百个设置，每个都重新打开一次数据库，页面就要多等半秒。"""
    def __init__(self):
        self.live = True
        self.data: dict = {}


_snap: contextvars.ContextVar[_Snap | None] = contextvars.ContextVar("changri_cfg_snap", default=None)


def snap_begin():
    return _snap.set(_Snap())


def snap_end(token) -> None:
    snap = _snap.get()
    if snap is not None:
        snap.live = False          # 请求里开的后台任务会带走一份上下文：请求一结束就作废，它们照旧直接读库
        snap.data.clear()
    _snap.reset(token)


def _snap_drop() -> None:
    snap = _snap.get()
    if snap is not None:
        snap.data.clear()


def _snap_rows(snap: _Snap, key: str) -> dict:
    if key in DIAGNOSTICS or key in ("room_notify_max", "room_notify_sent"):
        where = ("shared", current_bot(), None)
    elif key.startswith(GLOBAL_CONFIG_PREFIXES):
        where = ("global", "", None)
    else:
        where = ("bot", current_bot(), _season_store.get())
    rows = snap.data.get(where)
    if rows is None:
        with _cfg_conn(key) as conn:
            rows = {r["key"]: r["value"] for r in conn.execute("SELECT key, value FROM config")}
        snap.data[where] = rows
    return rows


def get_config(key: str, default: str = "") -> str:
    snap = _snap.get()
    if snap is not None and snap.live:
        return _snap_rows(snap, key).get(key, default)
    with _cfg_conn(key) as conn:
        row = conn.execute("SELECT value FROM config WHERE key=?", (key,)).fetchone()
    return row["value"] if row else default


def set_config(key: str, value: str) -> None:
    with _cfg_conn(key) as conn:
        conn.execute(
            "INSERT INTO config(key, value) VALUES(?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value, "
            "updated_at=datetime('now','localtime')",
            (key, value),
        )


def get_int(key: str, default: int) -> int:
    try:
        return int(get_config(key, str(default)))
    except ValueError:
        return default
