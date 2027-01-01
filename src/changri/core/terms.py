"""房间类型的叫法：管理员可以把「约会」「电话」这些词换成自己的（比如「密会」），指令和显示一起变。

规矩：
- 数据库里永远存默认词（rooms.kind='约会'），只在进出时换。改叫法不用搬数据，次数、上限、奖励都不受影响。
- 进：to_base 把「密会 …」「结束密会」认成默认指令（app.py 装在 NoneBot 认指令之前；QQ 小号监听自己调）。默认词一直能用。
- 出：写死的文案用 tr("…约会…")，f-string 里用 {tr('约会')}。只对程序自己的文字用，**不能对拼进了玩家内容的整句用**，
  不然玩家写的「约会」、角色名、地点名也会被换掉。
- 约会、电话还可以加小类（「秘密约会」「深夜电话」，core/datekinds.py）：认指令时一样换成「约会 …」「电话 …」，是哪个小类看消息原文；显示一场房间的类型用 room_kind(房间)。
- 收尾时重置回默认词（core/season.wipe）；往季复盘用存档时的叫法（core/seasonarchive）。
"""
import re
import sqlite3
import threading
import time

from .db import workspace_key, get_conn, set_config

# 默认词 → 带这个词的指令（换了叫法以后，把指令里的默认词换掉就是新指令）
COMMANDS = {
    "约会": ("约会", "结束约会", "强结约会", "拒绝约会", "取消约会"),
    "电话": ("电话", "结束电话"),
    "官约": ("发起官约", "结束官约", "取消官约", "计划官约", "执行官约"),
    "官电": ("发起官电",),
    "微信": ("微信", "结束微信"),
    "心愿": ("挂心愿", "看心愿", "摘心愿", "撤心愿", "结束心愿"),
    "踩点": ("踩点", "结束踩点"),
}
WORDS = tuple(COMMANDS)
MAX_LEN = 6
_VERBS = {"结束", "强结", "拒绝", "取消", "发起", "计划", "执行"}      # 指令开头的动词
_END = r"(?=\s|$|\d|[RrDd]\d|清空)"          # 指令后面跟着这些才算指令
KEY = "term_"
CONFIG_KEYS = tuple(KEY + w for w in WORDS)
_OK = re.compile(rf"[0-9A-Za-z一-龥]{{1,{MAX_LEN}}}")
# 前面几个不是房间类型，碰到了整个跳过；「私约」是约会的老名字，文案里还有
_PAT = re.compile("前置电话|电话亭|电话号码|微信名|微信群|(" + "|".join(WORDS) + "|私约)")
_cache: dict[str, tuple[float, dict]] = {}
_lock = threading.Lock()


def forget() -> None:
    with _lock:
        _cache.clear()


def _rows() -> list:
    with get_conn() as c:
        return c.execute(f"SELECT key, value FROM config WHERE key IN ({','.join('?' * len(CONFIG_KEYS))})", CONFIG_KEYS).fetchall()


def custom() -> dict[str, str]:
    """{默认词: 现在的叫法}，只有改过的。"""
    bot, now = workspace_key(), time.monotonic()
    hit = _cache.get(bot)
    if hit and now - hit[0] < 1:
        return hit[1]
    try:
        rows = _rows()
    except sqlite3.OperationalError:           # 库还没建好（第一次启动、单独渲染页面）：当没改过，不缓存
        return {}
    got = {r["key"][len(KEY):]: r["value"].strip() for r in rows}
    out = {w: got[w] for w in WORDS if got.get(w) and got[w] != w}
    with _lock:
        _cache[bot] = (now, out)
    return out


def tr(text, words: dict | None = None) -> str:
    """把程序自己写的文字里的默认词换成现在的叫法。没改过叫法就原样返回。"""
    words = custom() if words is None else words
    if not words or not text:
        return text
    mine = "|".join(re.escape(n) for n in sorted({*words.values(), *_subs()}, key=len, reverse=True))     # 小类的名字也不动； 已经是新叫法的不再换一遍（「深夜约会」不能变成「深夜深夜约会」）
    pat = re.compile(f"{mine}|{_PAT.pattern}")
    return pat.sub(lambda m: words.get("约会" if m[1] == "私约" else m[1], m[0]) if m[1] else m[0], str(text))


def _subs() -> list[str]:
    """约会、电话小类的名字（含删掉、改掉的老名字）。"""
    from . import datekinds
    return [n for k in datekinds.KEYS for n in datekinds.names(kind=k)]


def begins(text: str, cmd: str) -> bool:
    """这句话是不是「cmd …」这条指令：后面要是空白、结尾、时间或编号。"""
    return bool(re.match(r"\s*[/.。]?" + re.escape(cmd) + _END, str(text or "")))


def room_kind(room) -> str:
    """这一场叫什么：有小类的写小类的名字（发起时记下的），其余是类型现在的叫法。只给参与者和管理员看；给别人看的用 tr(kind)，免得泄密。"""
    return (room["sub"] if "sub" in room.keys() else "") or tr(room["kind"])


def _new_commands(words: dict) -> dict[str, str]:
    return {c.replace(w, n): c for w, n in words.items() for c in COMMANDS[w]}


def _sub_commands(subs: dict[str, list[str]] | None = None) -> dict[str, str]:
    """小类的指令 → 默认指令。subs = {大类: [名字]}；不给 = 现在所有的，老名字也算，跟在用的重名时听在用的。"""
    if subs is None:
        from . import datekinds
        return {k: v for old in (True, False) for k, v in _sub_commands({w: datekinds.names(old, w) for w in datekinds.KEYS}).items()}
    return {c.replace(w, n): c for w, ns in subs.items() for n in ns for c in COMMANDS[w]}


def to_base(text: str) -> str:
    """「密会 1400 …」→「约会 1400 …」。后面要是空白、结尾、时间或编号（「密会1400-1500 …」「摘花笺3」「结束密会R12」）才认，免得「密会真好玩」被当成指令。不是就原样返回。"""
    words, subs = custom(), _sub_commands()
    if not text or not (words or subs):
        return text
    cmds = {**subs, **_new_commands(words)}
    for new, cmd in sorted(cmds.items(), key=lambda x: -len(x[0])):
        m = re.match(r"\s*[/.。]?" + re.escape(new) + _END, text)
        if m:
            return text[:m.end() - len(new)] + cmd + text[m.end():]
    return text


def base_of(name: str) -> str:
    """单独一个词（「格式 密会」后面的那个）换回默认词。"""
    words = custom()
    return next((w for w, n in words.items() if n == name), None) or {**_sub_commands(), **_new_commands(words)}.get(name, name)


def chat_name() -> str:
    """「微信」这种房间在小手机里叫「多人群聊」；改过叫法就用改的。"""
    return custom().get("微信") or "多人群聊"


def kind_name(kind: str) -> str:
    """小手机里显示的房间类型。"""
    return chat_name() if kind == "微信" else tr(kind)


def _taken_commands() -> set[str]:
    """已经有的指令：主程序的，加上现在加载着的（用户扩展、长期群）。"""
    from . import extensions
    out = set(extensions.reserved_commands())
    try:
        from nonebot.rule import TrieRule
        out |= {k.lstrip("/.。") for k in TrieRule.prefix.keys()}
    except Exception:  # noqa: BLE001  没有 NoneBot（只跑后台、测试）就只看主程序的
        pass
    return out


def used_names(words: dict[str, str] | None = None, subs: dict[str, list[str]] | None = None, sms: list[str] | None = None) -> list[str]:
    """所有已经被占的名字：七个词现在的叫法，约会、电话的小类，短信的种类。再有别的能起名的东西，加在这里，几边就不会重名。
    words / subs / sms：正要改成的（不给 = 现在的）。"""
    from . import datekinds, smskinds
    words = custom() if words is None else words
    subs = {k: datekinds.names(False, k) for k in datekinds.KEYS} if subs is None else subs
    return [words.get(w, w) for w in WORDS] + [n for ns in subs.values() for n in ns] + (smskinds.names(old=False) if sms is None else sms)


def _bad_name(what: str, n: str, used: list[str], roles: set[str]) -> str:
    """一个叫法本身能不能用。what：给管理员看的「谁的叫法」；used：所有类型和小类最后的叫法。"""
    if not _OK.fullmatch(n):
        return f"{what}只能用汉字、字母、数字，最多 {MAX_LEN} 个字。"
    if len(n) < 2 or n in _VERBS:
        return f"{what}不能是「{n}」：太容易跟平常说话、别的指令混在一起，换个两个字以上的词。"
    if n.isdigit() or re.fullmatch(r"[RrDd]\d+", n):
        return f"{what}不能是「{n}」：会被当成数字、房间号或天数。"
    if re.search(r"(\d|[RrDd])$", n) and n not in custom().values():       # 指令和时间可以连着写：叫「约会1」的话，「约会1400-1500」会被认成「约会1」加「400-1500」
        return f"{what}不能用数字或者字母 R、D 结尾（「{n}」）：会跟后面的时间、房间号连在一起认错。可以写成「一」「二」，或者把数字放前面。"
    if used.count(n) > 1 or n in WORDS or n == "私约":
        return f"「{n}」已经是别的叫法了，换一个。"
    if any(x in n for x in ("短信", "送礼", "礼物")):
        return "叫法里不能有「短信」「送礼」「礼物」，会被当成发短信、送礼。"
    return f"「{n}」是一个角色的名字，换一个。" if n in roles else ""


def validate(new: dict[str, str], subs: dict[str, list[str]] | None = None, had: set[str] = frozenset()) -> str:
    """new = {默认词: 想改成的}（空 = 默认）；subs = {大类: 小类的名字}（不给 = 现在的）。能用返回空串，不能用返回原因。
    had：本来就有的小类。之后才出现的同名角色、自定义回复不拦它们，不然管理员连关个开关都存不了。"""
    from . import autoreply, datekinds
    words = {w: n.strip() for w, n in new.items() if n.strip() and n.strip() != w}
    if subs is None:
        subs = {k: datekinds.names(False, k) for k in datekinds.KEYS}
        had = {n for ns in subs.values() for n in ns}
    used = used_names(words, subs)
    with get_conn() as c:
        roles = {r["name"] for r in c.execute("SELECT name FROM roles")}
    for w, n in words.items():
        why = _bad_name(f"「{w}」的叫法", n, used, roles)
        if why:
            return why
    for w, ns in subs.items():
        for n in ns:
            why = _bad_name(f"{w}小类的名字", n, used, set() if n in had else roles)
            if why:
                return why
    taken = _taken_commands()
    rules = [r for r in autoreply.list_rules() if r["enabled"]]
    mine, fresh = _new_commands(words), _sub_commands({w: [n for n in ns if n not in had] for w, ns in subs.items()})
    for cmd in [*mine, *fresh]:
        if cmd in taken:
            return f"「{cmd}」已经是别的指令了，换一个叫法。"
        if any(autoreply.matches({**r, "mode": "exact"}, cmd) for r in rules):
            return f"自定义回复里已经有「{cmd}」了，换一个叫法，或者先改那条回复。"
    if len({*mine, *_sub_commands(subs)}) != sum(len(COMMANDS[w]) for w in words) + sum(len(ns) * len(COMMANDS[w]) for w, ns in subs.items()):
        return "有两个叫法的指令撞了，换一个。"
    return ""


def validate_sms(names: list[str], had: set[str] = frozenset()) -> str:
    """短信种类的名字（core/smskinds.py）能不能用：不能跟叫法、约会和电话的小类、别的指令、角色名、自定义回复重。能用返回空串。had：本来就有的，不再拿后来的角色名、指令拦它。"""
    from . import autoreply, datekinds
    used = used_names(sms=list(names))
    with get_conn() as c:
        roles = {r["name"] for r in c.execute("SELECT name FROM roles")}
    taken, rules = _taken_commands(), [r for r in autoreply.list_rules() if r["enabled"]]
    cmds = {*_new_commands(custom()), *_sub_commands({k: datekinds.names(False, k) for k in datekinds.KEYS})}
    for n in names:
        why = _bad_name("短信种类的名字", n, used, set() if n in had else roles)
        if why:
            return why.replace("叫法里不能有", "名字里不能有")
        bad = next((w for w in (*WORDS, "私约") if w in n), "")
        if bad:
            return f"名字里不能有「{bad}」（「{n}」）：会跟{bad}混在一起，换一个。"
        if n in had:
            continue
        if n in taken or n in cmds:
            return f"「{n}」已经是别的指令了，换一个名字。"
        if any(autoreply.matches({**r, "mode": "exact"}, n) for r in rules):
            return f"自定义回复里已经有「{n}」了，换一个名字，或者先改那条回复。"
    return ""


def save(new: dict[str, str]) -> str:
    """检查并保存。返回空串表示成功。"""
    why = validate({**custom(), **new})
    if why:
        return why
    store(new)
    return ""


def store(new: dict[str, str]) -> None:
    """只保存，不检查（检查过了才叫）。"""
    for w, n in new.items():
        n = n.strip()
        set_config(KEY + w, "" if n == w else n)
    forget()
    from . import datekinds
    datekinds.drop_old(set(custom().values()))


def reset() -> None:
    """全部回到默认词（收尾时）。"""
    for k in CONFIG_KEYS:
        set_config(k, "")
    forget()


def install() -> None:
    """在 NoneBot 认指令之前把新叫法换回默认指令。只换认指令用的那份拷贝，消息原文不动（复盘、log、自定义回复看到的还是玩家原话）。"""
    from nonebot.rule import TrieRule
    if getattr(TrieRule, "_changri_terms", False):
        return
    orig = TrieRule.get_value.__func__

    def get_value(cls, bot, event, state):
        view = event
        try:
            if event.get_type() == "message":
                msg = event.get_message()
                old = str(msg[0].data.get("text", "")) if msg and msg[0].is_text() else ""
                from .seasonroute import command_first_here
                new = command_first_here(to_base(old))         # 「海边创建新角色 小林」：季度名写在前面也认
                if new != old:
                    m2 = msg.copy()
                    m2[0] = type(msg[0]).text(new)
                    view = _View(m2)
        except Exception as e:  # noqa: BLE001  叫法出错不能让指令全停
            from nonebot import logger
            logger.warning(f"[叫法] 换指令出错：{e}")
        return orig(cls, bot, view, state)

    TrieRule.get_value = classmethod(get_value)
    TrieRule._changri_terms = True


class _View:
    """给 TrieRule 看的事件：只有类型和换过词的消息。"""

    def __init__(self, message):
        self._m = message

    def get_type(self) -> str:
        return "message"

    def get_message(self):
        return self._m
