"""官骰群消息的季度选择。原季度用空串，无法安全确定归属时返回 None，不能猜第一季。"""
import asyncio
import json
from contextlib import contextmanager
from contextvars import ContextVar
import weakref
from dataclasses import dataclass, replace
import re
import time

from . import db, timing

_locks = weakref.WeakValueDictionary()
_SPECIAL = ("announce_group", "backstage_group", "stage_group", "water_group")
_SET = re.compile(r"^[/。.]?(?:设为(?:后台群|公告群|戏群|水群)|设后台群|设水群)(.*)$", re.S)
_CLAIM = re.compile(r"^[/。.]?(认管理员|认群)\s*([0-9]{6})$")
_CREATE = re.compile(r"^[/。.]?创建新角色(.*)$", re.S)
_BACKUP = re.compile(r"^[/。.]?设为(?:备用群池|备用群|群池)(?:\s.*)?$", re.S)

# 管理季度的指令：群已经归了某一季才能用，要写的季度名由 core/seasonstaff.py 核对
_MANAGE = ("开始季度", "结束季度", "收尾", "修改档期", "设置天数", "开启自动天数", "关闭自动天数", "复盘网页",
           "取消公告群", "取消后台群", "取消戏群", "取消水群", "创建NPC", "设为NPC", "取消NPC", "删除NPC",
           "创建npc", "设为npc", "取消npc", "删除npc")
_MANAGED = re.compile(rf"^[/。.]?({'|'.join(_MANAGE)})(?:\s.*)?$", re.S)
_LATE = re.compile(r"[/。.]?(?!(?:创建新角色|设为|设后台群|设水群|%s))(\S.*?)\s*(创建新角色|设为(?:公告群|后台群|戏群|水群|备用群池|备用群|群池)|设后台群|设水群|%s)(?:\s+(.+))?"
                   % (("|".join(_MANAGE),) * 2), re.S)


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
    names: tuple[str, ...] = ()          # 设群时能写的季度名（进行中、结束没收尾的，都没有才是预订的）
    later: tuple[str, ...] = ()          # 同一份数据里排在后面的预订，要等前一季收尾

    @property
    def usable(self) -> tuple[str, ...]:
        return self.names or ((self.name,) if self.name else ())


def split_season(raw: str, names) -> tuple[str, str]:
    """从指令后面的内容里拆出季度名，返回（剩下的, 季度名）。教的写法只有「写在同一行最后」（作者 2026-12-31 定），
    写在最前面、夹在中间、另起一行「季度：海边」是以前的写法，也认。"""
    raw = re.sub(r"(?:^|\s+)季度[：:]\s*", " ", raw).strip()
    names = sorted({n for n in names if n}, key=len, reverse=True)
    if raw in names:
        return "", raw
    for pattern in (r"(.+?)\s+{}()", r"(){}\s+(.+)", r"(.+?)\s+{}\s+(.+)"):
        for name in names:
            if m := re.fullmatch(pattern.format(re.escape(name)), raw, re.S):
                return " ".join(x for x in m.groups() if x), name
    return raw, ""


def named_args(text: str, names=()) -> tuple[str, str]:
    """「设为备用群 群号 组名 季度名」：拆出季度名。另起一行「季度：」写的名字对不对都算写了，好回话说没有这一季。"""
    body, _, line = text.strip().rpartition("\n")
    match = re.fullmatch(r"季度[：:]\s*(.+)", line.strip())
    return (body.strip(), match[1].strip()) if body and match else split_season(text, names)


def strip_at(text: str) -> str:
    """去掉写在最后的「@机器人」。QQ 有时把它当普通文字送过来，会跟季度名粘在一起。"""
    return re.sub(r"[ \t]*@[^\n@]*$", "", text.rstrip())


def _group_name(setting) -> str:
    """「设为公告群」后面的季度名，单独一行写「季度：海边」也认。"""
    return re.sub(r"^季度[：:]\s*", "", setting[1].strip())


def new_role_args(raw: str, names) -> tuple[str, str]:
    """拆「创建新角色」后面的内容，返回（角色名和群号, 季度名）。没写季度名时后一项是空串。
    「季度：海边」放在同一行或下一行都认；季度名直接写在角色名前面、后面也认。"""
    raw = raw.strip()
    m = re.fullmatch(r"(?:(.*?)\s+)?季度[：:]\s*(.+)", raw, re.S)
    if m:
        return (m[1] or "").strip(), m[2].strip()
    for name in sorted({n for n in names if n}, key=len, reverse=True):
        for pattern in (rf"{re.escape(name)}\s+(.+)", rf"(.+?)\s+{re.escape(name)}"):
            m = re.fullmatch(pattern, raw, re.S)
            if m and not re.fullmatch(r"\d{5,12}", m[1]):       # 剩下的只是群号：那个词是角色名，不是季度名
                return m[1].strip(), name
    return raw, ""


def command_first(text: str, names) -> str:
    """季度名写在最前面也认：「海边创建新角色 小林」换成「创建新角色 小林」加单独一行季度，「海边设置天数 D3」换成「设置天数 D3 海边」。
    别的话原样返回。"""
    m = _LATE.fullmatch(text.strip())
    if not m or (m[2] == "创建新角色" and not m[3]):
        return text
    name = next((n for n in names if n and n == m[1].strip()), "")
    if not name:
        return text
    if m[2] == "创建新角色":
        return f"创建新角色 {new_role_args(m[3], [name])[0]}\n季度：{name}"
    rest = split_season(m[3] or "", [name])[0]
    return " ".join(x for x in (m[2], rest, name) if x)


def command_first_here(text: str) -> str:
    """认指令时用（core/terms.py）。别的季度的名字也认，好让指令回话说这个群不归它管。"""
    return _command_first_all(text, keys_for_bot())


def _command_first_all(text: str, keys: list[str]) -> str:
    return command_first(text, [n for names in all_names(keys) for n in names]) if _LATE.fullmatch(text.strip()) else text


def all_names(keys) -> list[list[str]]:
    """每份季度数据里出现过的季度名（往季也算），用来认出指令里写的是不是季度名。"""
    out = []
    for key in ["", *keys]:
        with _store(key), db.get_conn() as c:
            out.append([r[0] for r in c.execute("SELECT name FROM seasons")])
    return out


def unfinished(keys) -> list[str]:
    """还没收尾的季度名：预订、筹备、进行、补戏期、结束没收尾都算。不止一个时，指令一定要写季度名。"""
    return [n for r in _names(["", *keys]) for n in r.names + r.later]


def choose(text: str, options: list[Candidate], live: tuple[str, ...] = ()) -> str | None:
    """能唯一确定季度才返回。已经归属的群不能改投另一季。
    建角色、设群没有默认季度（作者 2026-12-31 定）：还有别的季度没收尾，就一定要写季度名，不管群现在算哪一季的。
    live 是进行中的季度，只有「创建新角色」用得到：没开始、已结束的季度不能建角色。"""
    if len(options) == 1:
        return options[0].key
    owners = [o for o in options if o.owns]
    if len(owners) > 1:
        return None
    text = text.strip()
    if _is_setup(text):
        create, setting = _CREATE.fullmatch(text), _SET.fullmatch(text)
        if create:
            named = new_role_args(create[1], [n for o in options for n in o.usable + o.later])[1]
        else:
            named = _group_name(setting) if setting else named_args(text, [n for o in options for n in o.usable + o.later])[1]
        if named:
            selected = [o for o in options if named in o.usable]
        else:
            selected = [o for o in options for _ in o.usable + o.later]       # 每个没收尾的季度算一个，不止一个就不猜
        if len(selected) != 1 or (create and selected[0].key not in live):
            return None
    elif _CLAIM.fullmatch(text):
        selected = [o for o in options if o.valid_code]
    else:
        selected = owners
    if len(selected) != 1 or (owners and selected != owners):
        return None
    return selected[0].key


def _read_candidate(c, key, group, claim, now, small):
    bot = db.current_bot()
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
    borrowed = {}
    if not key:
        row = c.execute("SELECT value FROM config WHERE key='season_pool_leases'").fetchone()
        if row:
            borrowed = json.loads(row[0])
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
    with seasonstore.original():
        options = _candidates(keys, gid, None, 0, True, check_pins=False)
    if not any(option.owns for option in options):
        return True
    return matches_current(gid, small=True)


def resolve(group: str, text: str, keys: list[str], small: bool = False) -> str | None:
    """在官骰原库中调用。这里只选季度，管理员权限和认群码仍由对应季度的原指令验证。"""
    if not keys:
        return ""
    if not group:
        return None
    from . import seasonstore
    with timing.measure("route"), seasonstore.original():
        options = _candidates(keys, group, _CLAIM.fullmatch(text.strip()), int(time.time()), small)
        return _select(group, text, options, small) if options else None


def _candidates(keys, group, claim, now, small, *, check_pins=True):
    from . import seasonstore

    options = []
    for key, path in seasonstore.routing_paths(keys):
        with db.read_existing(path) as c:
            c.execute("BEGIN")
            # 原库的专用组和租用情况要在同一份快照中核对。登记群号只查占用情况。
            if not key and small and check_pins:
                row = c.execute("SELECT p.set_name,c.value FROM pool_groups p JOIN config c "
                                "ON c.key='season_pool_pins' WHERE p.group_openid=? AND p.moved=0 "
                                "AND p.state='free'", ("qq:" + group,)).fetchone()
                if row and json.loads(row[1]).get(row[0]):
                    return []
            options.append(_read_candidate(c, key, group, claim, now, small))
    return options


def _select(group, text, options, small):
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
    if small or not _may_move(text):
        return choose("" if small else text, options)
    rows = _names([o.key for o in options])
    options = [replace(o, names=r.names, later=r.later) for o, r in zip(options, rows)]
    live = tuple(r.key for r in rows if r.running)
    owner = next((o for o in options if o.owns), None)
    if owner and _only_noted(owner, group):
        # 机器人只是在这个群里听到过人说话，没有拿它当个人群、公告群：不算归了那个季度，也不拿它猜
        options = [replace(o, owns=False) for o in options]
    return choose(text, options, live)


def _is_setup(text: str) -> bool:
    return any(p.fullmatch(text.strip()) for p in (_CREATE, _SET, _BACKUP))


def _may_move(text: str) -> bool:
    """这些指令自己写明了季度（认群、认管理员的码也算）：机器人只是待过的群，不拦着改给那个季度。"""
    return _is_setup(text) or _CLAIM.fullmatch(text.strip()) is not None


_NOTED = "bot_id=? AND group_openid=? AND in_pool=0 AND state='free' AND moved=0 AND real_gid='' AND room_id IS NULL"


def _only_noted(option: Candidate, group: str) -> bool:
    """这个群跟这个季度的关系，只有机器人听到有人说话时顺手记的那一条（pool.note_group）。"""
    if sum(oid == group for oid, _ in option.groups) != 1:
        return False
    with _store(option.key), db.get_conn() as c:
        return c.execute(f"SELECT 1 FROM pool_groups WHERE {_NOTED}", (db.current_bot(), group)).fetchone() is not None


def _store(key: str):
    from . import seasonstore
    return seasonstore.use_store(key) if key else seasonstore.original()


def _let_go(group: str, stores: list[str]) -> list[str]:
    """群要改给别的季度用：去掉这几个季度顺手记的那一条，不然一个群会算在两个季度里。返回真去掉了的季度。"""
    out = []
    for key in stores:
        with _store(key), db.get_conn() as c:
            if c.execute(f"DELETE FROM pool_groups WHERE {_NOTED}", (db.current_bot(), group)).rowcount:
                out.append(key)
    return out


def _give_back(group: str, selected: str, before: str, keys: list[str]) -> None:
    """指令没办成（selected 仍然没用上这个群）：群还给原来的季度，免得那边的指令突然没人理。"""
    _let_go(group, [selected])
    if resolve(group, "", keys) is None:
        from . import pool
        with _store(before):
            pool.note_group(db.current_bot(), group)


@dataclass(frozen=True)
class Unfinished:
    """一份季度数据里还没收尾的季度。筹备期、补戏期都算进行中。"""
    key: str
    running: str
    ended: str
    booked: tuple[str, ...]

    @property
    def names(self) -> tuple[str, ...]:
        return tuple(n for n in (self.running, self.ended) if n) or self.booked

    @property
    def later(self) -> tuple[str, ...]:
        return self.booked if self.running or self.ended else ()


def _names(keys) -> list[Unfinished]:
    out = []
    for key in keys:
        with _store(key), db.get_conn() as c:
            rows = c.execute("SELECT name,status FROM seasons WHERE status IN ('running','booked') ORDER BY start_date").fetchall()
            running = next((r[0] for r in rows if r[1] == "running"), "")
            ended = None if running else c.execute(
                "SELECT name FROM seasons WHERE status='ended' AND (SELECT value FROM config WHERE key='season_wiped')='0' "
                "ORDER BY COALESCE(ended_ts,0) DESC, id DESC LIMIT 1").fetchone()
            out.append(Unfinished(key, running, ended[0] if ended else "", tuple(r[0] for r in rows if r[1] == "booked")))
    return out


def _owner_of(key: str, group: str) -> tuple[str, str]:
    """群归哪个季度、当什么用：（季度名, 公告群 / 个人群……）。"""
    from .announce import special_label
    with _store(key):
        with db.get_conn() as c:
            row = c.execute("SELECT name FROM seasons ORDER BY status='running' DESC, status='ended' DESC, "
                            "COALESCE(ended_ts,0) DESC, id DESC LIMIT 1").fetchone()
            mine = c.execute("SELECT 1 FROM role_groups WHERE bot_id=? AND group_openid=?", (db.current_bot(), group)).fetchone()
        return row[0] if row else "另一个季度", special_label(db.current_bot(), group) or ("个人群" if mine else "")


def refused(group: str, text: str, keys: list[str]) -> str:
    """群指令没能确定季度时回给群里的话：出了什么事、怎么办、能照抄的写法。不用回的返回空串。"""
    text = _command_first_all(strip_at(text), keys).strip()
    if claim := _CLAIM.fullmatch(text):
        if claim[1] == "认群":
            return "没有认成：这个码不对或者过期了，也可能这个群已经用在另一个季度里。请重新拿一个码，到一个没用过的群里再发一次。"
        return "没有认成：这个码不对或者过期了，也可能这个群用在另一个季度里。请在后台「QQ 管理员」页重新生成一个码，到你自己的个人群里再发一次。"
    create, setting, backup = _CREATE.fullmatch(text), _SET.fullmatch(text), _BACKUP.fullmatch(text)
    managed = _MANAGED.fullmatch(text)
    if not (create or setting or backup or managed):
        return ""
    seasons = _names(["", *keys])
    live = [r.running for r in seasons if r.running]
    usable = [n for r in seasons for n in r.names]
    every = [n for r in seasons for n in r.names + r.later]
    owner = resolve(group, "", keys)
    if owner is not None and any(resolve(group, "设为公告群 " + n, keys) not in (None, owner) for n in usable):
        owner = None                                       # 只是听到过人说话，还能改给别的季度，不算已经用了
    mine = next((r for r in seasons if r.key == owner), None) if owner is not None else None
    here = (mine.names or ("",))[0] if mine else ""
    if managed:
        say = f"没有执行「{managed[1]}」：这个群还没有归到哪个季度。请到那个季度的后台群里再发一次。"
        return say + (f"\n还没有后台群的话，管理员先找一个群发：\n设为后台群 {usable[0]}"
                      + (f"\n\n如果是别的季度，把「{usable[0]}」换成：" + "、".join(usable[1:]) if usable[1:] else "") if usable else "")
    known = live if create else usable
    head = "角色还没建成" if create else "没有设成"
    if create:
        rest, named = new_role_args(create[1], every)
        command = "创建新角色 " + (rest or "你的角色名")
    elif backup:
        command, named = named_args(text, every)
    else:
        command, named = re.match(r"[/。.]?(设为?(?:后台群|公告群|戏群|水群))", text)[1], _group_name(setting)
    if create and mine and mine.ended and named in ("", mine.ended):
        return f"{head}：这个群还属于已经结束的季度「{mine.ended}」。请另建一个群，把机器人拉进去，再到新群里发；或者请管理员先给那个季度收尾。"
    if mine and (named in known or (not named and not (set(mine.names) & set(known)))) and named not in mine.names:
        title, label = _owner_of(owner, group)
        say = f"没有办成：这个群现在是「{title}」的{label or '群'}，一个群只能用在一个季度。\n"
        if label in ("公告群", "后台群", "戏群", "水群") and setting and known:
            return say + f"要改给「{named or known[0]}」用，请「{title}」的管理员在这里按顺序发两条：\n取消{label} {title}\n{command} {named or known[0]}"
        return say + "请另建一个群，把机器人拉进去，再到新群里发。"
    if create and named in every and named not in live:
        if any(named == r.ended for r in seasons):
            return f"{head}：「{named}」已经结束，不能再建新角色了。"
        return f"{head}：「{named}」还没开始。等管理员开始季度以后，再发一次就行。"
    if not known:
        if create and every:
            waiting = [n for r in seasons for n in r.booked]
            return (f"{head}：「{'」「'.join(waiting)}」还没开始。" if waiting else f"{head}：「{'」「'.join(every)}」已经结束。") + "等管理员开始季度以后，再发一次就行。"
        return head + "：现在没有" + ("进行中的季度。等管理员开始季度以后，再发一次就行。" if create else "能用的季度。请先在后台预订一个季度，再发一次。")
    if named in every and named not in known:              # 同一份数据里排在后面的预订：现在设会设到前一季头上
        first = next(r.names[0] for r in seasons if named in r.later)
        return f"{head}：「{named}」要等「{first}」收尾以后才能设群。收尾以后，再发一次就行。"
    if named in known or (not named and len(every) == 1):          # 季度写对了还是定不下来：群登记在了两个季度里，或者有重名的季度
        return (f"{head}：这个群在两个季度里都登记过，机器人分不清该算哪一个。\n"
                "请另建一个群，把机器人拉进去，再到新群里发；或者请管理员在后台「季度与出场」点「玩家绑定」，核对这个群属于哪个季度。")
    if mine:                                               # 群已经用在一个季度里：只能写它，不用列别的
        known = [n for n in known if n in mine.names]
    why = f"没有叫「{named}」的季度" if named else f"现在有 {len(every)} 个季度，要写明是哪一个"
    if not named and create and mine:
        why = f"现在有 {len(every)} 个季度，要写明季度名。这个群是「{here}」的"
    say = f"{head}：{why}。请照着发一条消息：\n{command} {known[0]}"
    if len(known) > 1:
        say += "\n\n如果是别的季度，把「" + known[0] + "」换成：" + "、".join(known[1:])
    elif create and not mine and (waiting := [n for r in seasons for n in r.booked]):
        say += f"\n\n「{'」「'.join(waiting)}」还没开始，等管理员开始以后才能建角色。"
    return say


async def dispatch_group(group: str, text: str, keys: list[str], handle) -> bool:
    """同群并发认领必须排队，后到的指令重新检查归属。"""
    from . import seasonstore
    lock = _locks.setdefault((db.current_bot(), group), asyncio.Lock())
    async with lock:
        text = await asyncio.to_thread(_command_first_all, strip_at(text), keys)
        selected = await asyncio.to_thread(resolve, group, text, keys)
        if selected is None:
            return False
        gone = await asyncio.to_thread(_let_go, group, [k for k in ["", *keys] if k != selected]) if keys and _may_move(text) else []
        try:
            with (seasonstore.use_store(selected) if selected else seasonstore.original()), _received():
                await handle()
        finally:
            if gone:
                await asyncio.to_thread(_give_back, group, selected, gone[0], keys)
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
