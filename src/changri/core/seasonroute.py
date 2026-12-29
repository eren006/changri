"""官骰群消息的季度选择。原季度用空串，无法安全确定归属时返回 None，不能猜第一季。"""
import asyncio
from contextlib import contextmanager
from contextvars import ContextVar
import weakref
from dataclasses import dataclass
import re
import time

from . import db

_locks = weakref.WeakValueDictionary()
_SPECIAL = ("announce_group", "backstage_group", "stage_group", "water_group")
_SET = re.compile(r"^[/。.]?(?:设为(?:后台群|公告群|戏群|水群)|设后台群|设水群)(.*)$", re.S)
_CLAIM = re.compile(r"^[/。.]?(认管理员|认群)\s*([0-9]{6})$")


@dataclass(frozen=True)
class MessageOrigin:
    """长日内部的来源字段，不进入玩家正文，也不拿用户输入的名字当凭据。"""
    bot_id: str
    workspace: str
    season_id: int | None


_origin: ContextVar[MessageOrigin | None] = ContextVar("message_origin", default=None)


def _current_origin() -> MessageOrigin:
    with db.get_conn() as c:
        rows = c.execute("SELECT id FROM seasons WHERE status='running' LIMIT 2").fetchall()
        if len(rows) > 1:
            raise ValueError("无法确定消息属于哪个季度，请先核对季度记录。")
        row = rows[0] if rows else c.execute(
            "SELECT id FROM seasons WHERE status='ended' AND "
            "(SELECT value FROM config WHERE key='season_wiped')='0' "
            "ORDER BY COALESCE(ended_ts,0) DESC,id DESC LIMIT 1").fetchone()
    return MessageOrigin(db.current_bot(), db.workspace_key(), row[0] if row else None)


def message_origin() -> MessageOrigin | None:
    return _origin.get() or (_current_origin() if keys_for_bot() else None)


@contextmanager
def _received():
    token = _origin.set(_current_origin())
    try:
        yield
    finally:
        _origin.reset(token)


def check_send(origin: MessageOrigin | None, bot_id: str, group: str) -> None:
    if origin is None and not keys_for_bot():
        return
    if (origin is None or origin.bot_id != bot_id or origin != _current_origin()
            or not matches_current(group, small=False)):
        raise RuntimeError("消息和目标群的季度不一致，已停止发送。请核对群的归属。")


@dataclass(frozen=True)
class Candidate:
    key: str
    name: str
    owns: bool
    valid_code: bool
    groups: tuple[tuple[str, str], ...] = ()


def named_args(text):
    """多季度建角色或登记官骰备用群时，单独一行写季度。"""
    body, _, line = text.strip().rpartition("\n")
    match = re.fullmatch(r"季度[：:]\s*(.+)", line.strip())
    return (body.strip(), match[1].strip()) if body and match else (text, "")


def choose(text: str, options: list[Candidate]) -> str | None:
    """新群只接受明确的季度名或唯一有效的认群码。已经归属的群不能改投另一季。"""
    if len(options) == 1:
        return options[0].key
    owners = [o for o in options if o.owns]
    if len(owners) > 1:
        return None
    body, named = named_args(text)
    if named and re.match(r"^[/。.]?(?:创建新角色|设为备用群)\s", body):
        selected = [o for o in options if o.name == named]
        if len(selected) != 1 or (owners and selected != owners):
            return None
        return selected[0].key
    match = _SET.fullmatch(text.strip())
    if match is None:
        match = re.fullmatch(r"[/。.]?结束季度\s*(.*)", text.strip())
        if match and not owners:
            return None
    if match and (name := match[1].strip()):
        selected = [o for o in options if o.name == name]
    elif _CLAIM.fullmatch(text.strip()):
        selected = [o for o in options if o.valid_code]
    else:
        selected = owners
    if len(selected) != 1 or (owners and selected != owners):
        return None
    return selected[0].key


def _inspect(key: str, group: str, claim, now: int, small: bool) -> Candidate:
    bot = db.current_bot()
    with db.get_conn() as c:
        c.execute("BEGIN")
        active = c.execute("SELECT name FROM seasons WHERE status='running' LIMIT 2").fetchall()
        if len(active) > 1:
            raise ValueError("有多个季度共用同一份数据，请先检查季度记录。")
        name = active[0][0] if active else ""
        if not active:
            # 预订以后就能指定后台群，再从那里开始季度。
            pending = c.execute("SELECT name FROM seasons WHERE status='booked' LIMIT 2").fetchall()
            if len(pending) == 1:
                name = pending[0][0]
        special = c.execute("SELECT value FROM config WHERE key IN (?,?,?,?)", _SPECIAL)
        openids = {r[0].removeprefix(bot + "|") for r in special if r[0] and ("|" not in r[0] or r[0].startswith(bot + "|"))}
        # 只查当前仍然登记的群，不给已解绑的个人群留下永久归属。
        if group and not small and group not in openids and c.execute(
            """SELECT 1 FROM config WHERE key IN ('play_mode:'||?1,'lt_group:'||?1)
               OR (key='pd_sandan_group' AND value=?1)
               UNION ALL SELECT 1 FROM pd_businesses WHERE group_openid=?1
               UNION ALL SELECT 1 FROM pd_clients WHERE group_openid=?1
               UNION ALL SELECT 1 FROM trpg_identities WHERE group_openid=?1
               UNION ALL SELECT 1 FROM trpg_active WHERE group_openid=?1
               UNION ALL SELECT 1 FROM trpg_observers WHERE group_openid=?1
               UNION ALL SELECT 1 FROM trpg_teams WHERE group_openid=?1
               UNION ALL SELECT 1 FROM trpg_logs WHERE scope=?1 AND status IN ('on','off')
               LIMIT 1""", (group,)
        ).fetchone():
            openids.add(group)
        groups = [(oid, "") for oid in openids]
        import json
        row = c.execute("SELECT value FROM config WHERE key='season_pool_leases'").fetchone()
        borrowed = json.loads(row[0]) if row and not key else {}
        for row in c.execute(
                "SELECT group_openid,real_gid FROM role_groups WHERE bot_id=? "
                "UNION ALL SELECT group_openid,real_gid FROM pool_groups WHERE bot_id=? "
                "UNION ALL SELECT group_openid,gid FROM qq_groups", (bot, bot)):
            oid, gid = row
            if oid and oid.startswith("qq:"):
                oid, gid = "", oid[3:]
            if gid not in borrowed:
                groups.append((oid or "", gid or ""))
        bound = any(group == pair[int(small)] for pair in groups)
        valid = False
        if claim:
            table = "bind_codes" if claim[1] == "认群" else "admin_codes"
            valid = bool(c.execute(f"SELECT 1 FROM {table} WHERE code=? AND expires_ts>=?",
                                   (claim[2], now)).fetchone())
        return Candidate(key, name, bound, valid, tuple(groups))


def number_available(gid: str) -> bool:
    """登记真实群号前，查两种入口是否已经在其他季度使用。"""
    keys = keys_for_bot()
    if not keys:
        return True
    from . import seasonstore
    for key in ["", *keys]:
        with seasonstore.use_store(key) if key else seasonstore.original():
            if any(number == gid for _, number in _inspect(key, "", None, 0, True).groups):
                break
    else:
        return True
    return matches_current(gid, small=True)


def resolve(group: str, text: str, keys: list[str], small: bool = False) -> str | None:
    """在官骰原库中调用。这里只选季度，管理员权限和认群码仍由对应季度的原指令验证。"""
    if not keys:
        return ""
    if not group:
        return None
    from . import seasonstore
    claim = _CLAIM.fullmatch(text.strip())
    now = int(time.time())
    with seasonstore.original():
        # 专用组还没分给房间时，不能把小号听到的话交给默认季度。
        if small:
            import json
            with db.get_conn() as c:
                row = c.execute("SELECT p.set_name,c.value FROM pool_groups p JOIN config c "
                                "ON c.key='season_pool_pins' WHERE p.group_openid=? AND p.moved=0 "
                                "AND p.state='free'", ("qq:" + group,)).fetchone()
                if row and json.loads(row[1]).get(row[0]):
                    return None
        options = [_inspect("", group, claim, now, small)]
        for key in keys:
            with seasonstore.use_store(key):
                options.append(_inspect(key, group, claim, now, small))
    # 同一真实群号或官骰群标识登记在不同季度时，两个入口都暂停，不能只检查消息来自哪一边。
    ids, numbers = (set(), {group}) if small else ({group}, set())
    owners = set()
    for option in options:
        for oid, gid in option.groups:
            if oid in ids or gid in numbers:
                owners.add(option.key)
                if oid:
                    ids.add(oid)
                if gid:
                    numbers.add(gid)
    if len(ids) > 1 or len(numbers) > 1:
        return None
    for option in options:
        for oid, gid in option.groups:
            if oid in ids or gid in numbers:
                owners.add(option.key)
                if (oid and oid not in ids) or (gid and gid not in numbers):
                    return None
    if len(owners) > 1:
        return None
    return choose("" if small else text, options)


async def dispatch_group(group: str, text: str, keys: list[str], handle) -> bool:
    """同群并发认领必须排队，后到的指令重新检查归属。"""
    from . import seasonstore
    lock = _locks.setdefault((db.current_bot(), group), asyncio.Lock())
    async with lock:
        selected = await asyncio.to_thread(resolve, group, text, keys)
        if selected is None:
            return False
        with (seasonstore.use_store(selected) if selected else seasonstore.original()), _received():
            await handle()
        return True


def keys_for_bot() -> list[str]:
    if not hasattr(db, "workspace_key"):
        return []
    from . import seasonstore
    return seasonstore.list_keys()


def matches_current(group: str, *, small: bool) -> bool:
    keys = keys_for_bot()
    if _origin.get() is not None and _origin.get() != _current_origin():
        return False
    if not keys:
        return True
    owner = resolve(group, "", keys, small)
    return owner is not None and db.workspace_key() == (f"{db.current_bot()}:{owner}" if owner else db.current_bot())


def small_handler(app_id, fn):
    async def dispatch(*args, **kwargs):
        with db.use_bot(app_id):
            keys = keys_for_bot()
            if not keys:
                return await fn(*args, **kwargs)
            from . import seasonstore
            first = args[0] if args else kwargs.get("m", kwargs.get("gid", ""))
            gid = str(getattr(first, "group_id", first))
            selected = await asyncio.to_thread(resolve, gid, "", keys, True)
            if selected is None:
                return
            with (seasonstore.use_store(selected) if selected else seasonstore.original()), _received():
                return await fn(*args, **kwargs)
    return dispatch


def retry_scope() -> str:
    """不同季度的短信编号和通知编号可能完全相同。"""
    return db.workspace_key() if hasattr(db, "workspace_key") else db.current_bot()


def remember(c, row_id: int, *, notice: bool) -> None:
    origin = message_origin()
    if origin is None:
        return
    if origin != _current_origin():
        raise RuntimeError("消息所属季度已经改变，请回到原季度再试。")
    c.execute("INSERT INTO delivery_origin(message_id,notice_id,bot_id,workspace,season_id) VALUES(?,?,?,?,?)",
              (None if notice else row_id, row_id if notice else None,
               origin.bot_id, origin.workspace, origin.season_id))


def can_deliver(c, row_id: int, *, notice: bool) -> bool:
    if not hasattr(db, "workspace_key"):
        return True
    column = "notice_id" if notice else "message_id"
    row = c.execute(f"SELECT bot_id,workspace,season_id FROM delivery_origin WHERE {column}=?", (row_id,)).fetchone()
    if not row:
        # 老版本的待发记录只允许从原库发。新增季度的记录必须带有来源。
        return db.workspace_key() == db.current_bot()
    saved = MessageOrigin(*row)
    return saved == _current_origin() and (_origin.get() is None or _origin.get() == saved)
