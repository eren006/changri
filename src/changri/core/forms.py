"""短信 / 送礼的写法识别（不依赖 QQ/NoneBot，方便测试）。认三种：
  短信 收信人 内容                  送礼 对象 礼物 留言（可不写）
  张三短信 收信人 内容（前面是署名） 张三送礼 对象 礼物 留言（可不写）
  竖着写：第一行「短信」或「送礼」，下面一行一栏 对象：/内容：/署名： 或 对象：/礼物：/留言：/署名：
  （以前教的第一行是【短信】【送礼】，常有人以为别的地方也要加方框，改成不带的；带方框的照样认）
"""
import functools
import re

KIND_WORD = {"短信": "sms", "送礼": "gift", "送礼物": "gift"}
_KEYS = {"对象": "to", "收信人": "to", "收件人": "to", "礼物": "gift", "内容": "content", "留言": "content", "署名": "sign", "昵称": "sign"}
_KEY_LINE = re.compile(r"^(" + "|".join(_KEYS) + r")\s*[:：]\s*(.*)$")
PREFIX = "/.。"


def parse_form(text: str) -> dict:
    out: dict[str, str] = {}
    cur = None
    for line in text.splitlines():
        m = _KEY_LINE.match(line.strip())
        if m:
            cur = _KEYS[m.group(1)]
            out[cur] = m.group(2).strip()
        elif cur:
            out[cur] = (out[cur] + "\n" + line.strip()).strip()
    return out


@functools.lru_cache(maxsize=64)
def _patterns(kinds: tuple[str, ...]) -> tuple[re.Pattern, re.Pattern]:
    """(竖着写的开头, 一行写法)。kinds：管理员加的短信种类的名字（「小纸条」），写法跟短信一样；长的排前面。"""
    kw = "|".join(re.escape(w) for w in sorted({*KIND_WORD, *kinds}, key=len, reverse=True))
    return (re.compile(rf"\A(?:【({kw})】\s*|({kw})\s+(?=(?:" + "|".join(_KEYS) + r")\s*[:：]))"),
            re.compile(rf"\A(?P<sign>[^\s【】]{{0,12}}?)(?P<kw>{kw})(?:\s+(?P<rest>[\s\S]*))?\Z"))


def match_social(text: str, kinds: tuple[str, ...] = ()) -> dict | None:
    """返回 {kind, word, sign, to, gift, content, bad}；word 是玩家写的那个词（短信 / 小纸条 / 送礼）。不是这类消息返回 None。bad=True 表示是这类指令但写得不完整（要给用法提示）。
    带署名前缀却写不全的，多半是聊天里碰巧带了「短信」两个字，返回 None 不打扰。"""
    t = text.strip()
    if t and t[0] in PREFIX:
        t = t[1:].lstrip()
    head, inline = _patterns(tuple(kinds))
    m = head.match(t)
    if m:
        word = m.group(1) or m.group(2)
        kind = KIND_WORD.get(word, "sms")
        f = parse_form(t[m.end():])
        ok = bool(f.get("to")) and bool(f.get("content") if kind == "sms" else f.get("gift"))
        return {"kind": kind, "word": word, "sign": f.get("sign", ""), "to": f.get("to", ""), "gift": f.get("gift", ""), "content": f.get("content", ""), "bad": not ok,
                "form": True}                     # 竖着写的：明确是在发指令，不会是聊天里碰巧带了「短信」
    m = inline.match(t)
    if not m:
        return None
    word, sign = m.group("kw"), m.group("sign")
    kind = KIND_WORD.get(word, "sms")
    rest = (m.group("rest") or "").strip()
    if kind == "sms":
        parts = rest.split(None, 1)
        to, gift, content = (parts[0], "", parts[1]) if len(parts) == 2 else (parts[0] if parts else "", "", "")
        ok = len(parts) == 2
    else:
        parts = rest.split(None, 2)
        to, gift, content = (parts + ["", "", ""])[:3]
        ok = len(parts) >= 2
    if not ok and sign:
        return None
    return {"kind": kind, "word": word, "sign": sign, "to": to, "gift": gift, "content": content, "bad": not ok}


TEMPLATES = {
    "短信": "短信 收信人 内容\n例：短信 张三 你好！\n\n也可以竖着写：\n短信\n对象：张三\n内容：你好！\n署名：神秘人（选填，管理员开放了自定义署名才有效；不能用别人的名字、昵称，也不能用对方那里已经有人用的匿名）\n\n收到匿名短信，直接回那个匿名：短信 神秘人 内容。「我的匿名」看全部。\n\n发错了：2 分钟内发「撤回」。",
    "送礼": "送礼 对象 礼物 留言（留言可以不写）\n例：送礼 张三 一束玫瑰 生日快乐\n\n一次送给好几个人：名字之间用顿号隔开，每人一份。送几个人就算几次礼物（送 3 个人扣 3 次），今天剩的次数不够就一份都不送。\n例：送礼 张三、李四 巧克力 节日快乐\n\n也可以竖着写：\n送礼\n对象：张三\n礼物：一束玫瑰\n留言：生日快乐（选填）\n署名：匿名（选填）\n\n想送照片：送礼 对象 礼物名，再附一张图，图就是礼物（礼物名可以不写；礼品店的编号不能附图）。\n\n发错了：2 分钟内发「撤回」。",
    "撤回": "发错短信/礼物时，2 分钟内发：\n撤回\n\n会撤回你最近发的那一条（对方群里的也一起删），今天的次数返还，可以马上重发。\n超过 2 分钟就撤不回来了，请联系管理员帮你撤回。",
}


def kind_template(name: str) -> str:
    """管理员加的短信种类（「小纸条」）的写法。"""
    return (f"{name} 收信人 内容\n例：{name} 张三 你好！\n\n也可以竖着写：\n{name}\n对象：张三\n内容：你好！\n\n"
            f"{name}有自己的每天条数，跟短信分开算。\n发错了：2 分钟内发「撤回」。")
