"""房间类型的叫法：管理员可以把「约会」「电话」这些词换成自己的（比如「密会」），指令和显示一起变。

规矩：
- 数据库里永远存默认词（rooms.kind='约会'），只在进出时换。改叫法不用搬数据，次数、上限、奖励都不受影响。
- 进：to_base 把「密会 …」「结束密会」认成默认指令（app.py 装在 NoneBot 认指令之前；QQ 小号监听自己调）。默认词一直能用。
- 出：写死的文案用 tr("…约会…")，f-string 里用 {tr('约会')}。只对程序自己的文字用，**不能对拼进了玩家内容的整句用**，
  不然玩家写的「约会」、角色名、地点名也会被换掉。
- 收尾时重置回默认词（core/season.wipe）；往季复盘用存档时的叫法（core/seasonarchive）。
"""
import re
import sqlite3
import threading
import time

from .db import current_bot, get_conn, set_config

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
    bot, now = current_bot(), time.monotonic()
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
    mine = "|".join(re.escape(n) for n in sorted(words.values(), key=len, reverse=True))     # 已经是新叫法的不再换一遍（「深夜约会」不能变成「深夜深夜约会」）
    pat = re.compile(f"{mine}|{_PAT.pattern}")
    return pat.sub(lambda m: words.get("约会" if m[1] == "私约" else m[1], m[0]) if m[1] else m[0], str(text))


def _new_commands(words: dict) -> dict[str, str]:
    return {c.replace(w, n): c for w, n in words.items() for c in COMMANDS[w]}


def to_base(text: str) -> str:
    """「密会 1400 …」→「约会 1400 …」。后面要是空白、结尾、时间或编号（「密会1400-1500 …」「摘花笺3」「结束密会R12」）才认，免得「密会真好玩」被当成指令。不是就原样返回。"""
    words = custom()
    if not words or not text:
        return text
    for new, cmd in sorted(_new_commands(words).items(), key=lambda x: -len(x[0])):
        m = re.match(r"\s*[/.。]?" + re.escape(new) + r"(?=\s|$|\d|[RrDd]\d|清空)", text)
        if m:
            return text[:m.end() - len(new)] + cmd + text[m.end():]
    return text


def base_of(name: str) -> str:
    """单独一个词（「格式 密会」后面的那个）换回默认词。"""
    words = custom()
    return next((w for w, n in words.items() if n == name), None) or _new_commands(words).get(name, name)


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


def validate(new: dict[str, str]) -> str:
    """new = {默认词: 想改成的}（空 = 默认）。能用返回空串，不能用返回原因。"""
    from . import autoreply
    words = {w: n.strip() for w, n in new.items() if n.strip() and n.strip() != w}
    final = [words.get(w, w) for w in WORDS]
    with get_conn() as c:
        names = {r["name"] for r in c.execute("SELECT name FROM roles")}
    for w, n in words.items():
        if not _OK.fullmatch(n):
            return f"「{w}」的叫法只能用汉字、字母、数字，最多 {MAX_LEN} 个字。"
        if len(n) < 2 or n in _VERBS:
            return f"「{w}」的叫法不能是「{n}」：太容易跟平常说话、别的指令混在一起，换个两个字以上的词。"
        if n.isdigit() or re.fullmatch(r"[RrDd]\d+", n):
            return f"「{w}」的叫法不能是「{n}」：会被当成数字、房间号或天数。"
        if final.count(n) > 1 or n in WORDS or n == "私约":
            return f"「{n}」已经是别的类型的叫法，换一个。"
        if any(x in n for x in ("短信", "送礼", "礼物")):
            return "叫法里不能有「短信」「送礼」「礼物」，会被当成发短信、送礼。"
        if n in names:
            return f"「{n}」是一个角色的名字，换一个。"
    taken = _taken_commands()
    for new_cmd, cmd in _new_commands(words).items():
        if new_cmd in taken:
            return f"「{new_cmd}」已经是别的指令了，换一个叫法。"
        if any(r["enabled"] and autoreply.matches({**r, "mode": "exact"}, new_cmd) for r in autoreply.list_rules()):
            return f"自定义回复里已经有「{new_cmd}」了，换一个叫法，或者先改那条回复。"
    cmds = list(_new_commands(words))
    if len(cmds) != sum(len(COMMANDS[w]) for w in words):
        return "有两个叫法的指令撞了，换一个。"
    return ""


def save(new: dict[str, str]) -> str:
    """检查并保存。返回空串表示成功。"""
    why = validate({**custom(), **new})
    if why:
        return why
    for w, n in new.items():
        n = n.strip()
        set_config(KEY + w, "" if n == w else n)
    forget()
    return ""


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
                new = to_base(old)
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
