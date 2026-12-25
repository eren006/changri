"""复盘排成 Markdown 文字（能选中、能复制）。只排版，不依赖 nonebot；发送在 core/qqsend.py 的 reply_parts / push_parts。

    ## 甲、乙
    约会 R12　D1 22:00-23:00　@咖啡厅

    **甲**
    正文……

    **乙**
    正文……

    ***
    甲 320 字　乙 411 字

一条放不下就发多条（PART 字一条，官方文档没写上限），**一个人的一段不拆开**（作者 2026-11-29）：放不下就整段挪到下一条，单独一段超过 PART 也整段发。
只有 QQ 拒收、又不能再按段拆了，才把那一段切开（split），后半截名字后面写「（接上条）」。
每一条算一页，没发完的用「复盘 R12 第3页」从第 3 条接着发。段 = (名字, 正文)，名字空的是标题 / 字数 / 提示。
同一个人连着写的几段，在同一条里只写一次名字。"""
import re

from . import roomlog, rooms
from .dicecard import md_escape
from changri.core.terms import room_kind, tr

PART = 4000
PART_SMALL = 1800          # 比这还短的被拒，就不是长度的问题了，不再拆


def _body(text: str) -> str:
    """戏文正文：玩家的字去掉格式效果；行首的空格去掉（4 个空格会变代码块）；整行 = 会把上一行变成标题，换全角。"""
    out = []
    for ln in md_escape((text or "").strip()).split("\n"):
        ln = ln.strip(" \t\r")
        out.append("＝" * len(ln) if ln and not ln.strip("=") else ln)
    return re.sub(r"(?:  \n){2,}", "\n\n", "  \n".join(out))


def body_md(text: str) -> str:
    """别处用的：玩家写的一段 → Markdown 正文（关系线、公知）。"""
    return _body(text)


def _cut(text: str, size: int) -> int:
    """在 size 字以内找个断开的地方：先换行，再句末，实在没有就硬切。前半截太短的断点不要。"""
    for marks in ("\n", "。！？…”」"):
        i = max(text.rfind(m, size // 2, size) for m in marks)
        if i >= 0:
            return i + 1
    return size


Seg = tuple[str, str]


def render(segs: list[Seg]) -> str:
    out, last = [], ""
    for name, body in segs:
        out.append(body if not name or name == last else f"**{md_escape(name.removesuffix(CONT))}**{CONT if name.endswith(CONT) else ''}  \n{body}")
        last = name.removesuffix(CONT)
    return "\n\n".join(out)


CONT = "（接上条）"


def pack(segs: list[Seg], size: int = PART) -> list[list[Seg]]:
    """按段装进几条，每条尽量不超过 size。段不拆，一段就超过的自己占一条。"""
    out: list[list[Seg]] = []
    for s in segs:
        if out and len(render(out[-1] + [s])) <= size:
            out[-1].append(s)
        else:
            out.append([s])
    return out


def split(part: list[Seg]) -> list[list[Seg]]:
    """这一条 QQ 不收：先按段对半分；只剩一段了才切开那一段。不能再拆返回空列表。"""
    if len(render(part)) <= PART_SMALL:
        return []
    if len(part) > 1:
        return pack(part, len(render(part)) // 2)
    name, body = part[0]
    out, base = [], name.removesuffix(CONT)
    while body:
        n = len(body) if len(body) <= PART_SMALL - 100 else _cut(body, PART_SMALL - 100)
        out.append([((base + CONT if out else name) if name else "", body[:n].rstrip())])
        body = body[n:].lstrip()
    return out


def halve(part: list[Seg]) -> list[list[Seg]]:
    """这一条里有 QQ 不让发的字：对半分开，一步步找出是哪一段。只剩一段、又短得不用再切了，返回空列表。"""
    if len(part) > 1:
        k = len(part) // 2
        return [part[:k], part[k:]]
    return split(part)


def gap(seg: Seg, where: str) -> Seg:
    """代替被 QQ 拦下的那一段的一行字。where：去哪里看全文，空的就不写。"""
    name = seg[0].removesuffix(CONT)
    return "", md_escape(f"（{name + '的' if name else ''}这一段 QQ 没让发{'，' + where if where else ''}）")


def parts(room_id: int) -> list[list[Seg]]:
    """整场戏文装好的几条。没有戏文返回空列表。"""
    room = rooms.get(room_id)
    rp = [x for x in roomlog.lines(room_id) if x["is_rp"]]
    if not room or not rp:
        return []
    from .overview import slot_text
    who = "、".join(m["name"] for m in rooms.members(room_id))
    meta = f"{room_kind(room)} R{room_id}" + ("" if room["kind"] in rooms.NO_TIMELINE else f"　{slot_text(room)}")
    segs = [("", f"## {md_escape(who)}\n{md_escape(meta)}")]
    segs += [(x["name"], b) for x in rp if (b := _body(roomlog.body_of(x["name"], x["text"])))]
    st = "　".join(f"{md_escape(s['name'])} {s['chars'] or 0} 字" for s in roomlog.stats(room_id) if s["rp"])
    return pack(segs + [("", f"***\n{st}")])


_IMG = re.compile(r"\s*(?:图片|长图)\s*")
_PAGE = re.compile(r"\s*第\s*([0-9]{1,3})\s*页\s*")


def parse_arg(text: str) -> tuple[str, bool, int]:
    """「R12 图片」「R12图片」「R12 第2页」→ (房间号那部分, 要不要图片, 第几页)。"""
    text = text or ""
    img = bool(_IMG.search(text))
    text = _IMG.sub(" ", text)
    m = _PAGE.search(text)
    return _PAGE.sub(" ", text).strip(), img, int(m[1]) if m else 1
