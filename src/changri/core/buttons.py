"""QQ 消息按钮（官方机器人的 Markdown + 按钮键盘）。只管排版，不依赖 nonebot，方便单独测试；真正发送在 core/qqsend.py 的 reply_buttons。

· 按钮点一下 = 替玩家在群里发一条指令（action.type 2）。enter=True 直接发出；enter=False 只填进输入框，玩家补完再发
  （开房间、摘心愿这类点错了有后果的，用填入，让玩家自己按发送）。
· 按钮必须挂在 Markdown 消息上，要机器人有群 Markdown 权限。发不出去就退回纯文字，玩家照文字里的提示手打指令，功能不受影响。
· 后台「基础」里的 qq_buttons 设成 0 可以整个关掉。
"""
from __future__ import annotations

import re
from dataclasses import dataclass, replace

from .db import get_config
from .dicecard import md_escape

MAX_ROWS = 5            # QQ 限制：一条消息最多 5 行按钮
MAX_PER_ROW = 5         # 每行最多 5 个
CARD_PER_ROW = 4        # 选人 / 选地点卡片每行最多几个，字长会自动变少（row_sizes）（qqsend.send_card、core/datepick 按这个算放得下几个）
LABEL_MAX = 12          # 按钮上的字太长会被 QQ 截断，这里先截好

# 按钮颜色：官方文档只写了 0 灰色线框、1 蓝色线框（2026-11 查）。红色（危险）的编号只在第三方文档里见过、说法不一，
# 没在真机上确认前先用灰色，确认后改 DANGER_STYLE 这一个数就行。写错编号 QQ 可能整条拒收（会退回纯文字一小时）。
DANGER_STYLE = 0
STYLES = {"primary": 1, "secondary": 0, "danger": DANGER_STYLE}


@dataclass(frozen=True)
class Btn:
    label: str
    cmd: str              # 点了以后发出的指令（不带前缀，发送时按「指令必须带前缀」的设置补）
    enter: bool = True    # True 直接发出；False 填进输入框
    style: str = "primary"   # primary 主要（蓝）/ secondary 次要（灰）/ danger 危险（红，见 DANGER_STYLE）


class Rows(list):
    """一串按钮，另外记着一行放几个（主动推送默认一行 3 个；一人一行、每行固定两个的用这个）。"""
    per_row = 3


def enabled() -> bool:
    return get_config("qq_buttons", "1") == "1"


def _cmd_text(cmd: str) -> str:
    return ("/" + cmd) if get_config("require_prefix", "0") == "1" and not cmd[:1] in "/.。" else cmd


_EMOJI = re.compile("[\U0001F000-\U0001FAFF\u2190-\u21FF\u2300-\u27BF\u2B00-\u2BFF\uFE0F\u200D]+")


def _label(s: str) -> str:
    """按钮上不放 emoji（作者定的）：写了也在这里去掉。"""
    s = _EMOJI.sub("", str(s)).strip()
    return s if len(s) <= LABEL_MAX else s[:LABEL_MAX - 1] + "…"


# 手机上一行放几个时，每个按钮放得下多宽的字（汉字算 2，字母数字算 1）。2026-11-29 真机截图：一行 4 个只放得下 2 个汉字，
# 3 个字就被 QQ 截成「小…」。其余几个是按同一张图估的。
FIT = {5: 3, 4: 4, 3: 7, 2: 12, 1: 28}


def width(s: str) -> int:
    return sum(2 if ord(ch) > 0x2E7F else 1 for ch in s)


def row_sizes(labels: list[str], per_row: int) -> list[int]:
    """每一行放几个（一行最多 per_row 个，最多 MAX_ROWS 行，顺序不变）。每行各自按行里最长的字算：
    短的一行多放几个，长的那行少放几个，一个长词不拖累整张卡片（作者 2026-11-30）。
    排法：先让被截掉的字最少；一样的话让被截的靠后、行数少、各行匀。"""
    ws = [width(x) for x in labels[:per_row * MAX_ROWS]]
    n = len(ws)
    best: dict[int, tuple] = {0: (0, 0, 0, 0, ())}      # 排完前 i 个：(截掉多少, 靠前的截得多不多, 行数, 匀不匀, 各行个数取负)
    done = best[0] if not n else None
    for r in range(MAX_ROWS):
        nxt: dict[int, tuple] = {}
        for i, (cut, early, _r, even, seq) in best.items():
            for k in range(1, min(per_row, n - i) + 1):
                over = sum(max(0, w - FIT[k]) for w in ws[i:i + k])
                cand = (cut + over, early + over * (MAX_ROWS - r), r + 1, even + k * k, seq + (-k,))
                if i + k not in nxt or cand < nxt[i + k]:
                    nxt[i + k] = cand
        if n in nxt and (done is None or nxt[n] < done):
            done = nxt[n]
        best = nxt
    return [-k for k in done[4]] if done else []


SHORT = {"自己写": "手写", "别的地方": "别处", "换个人": "换人"}      # 挤着放时，固定的几个按钮用两个字的说法


def clip(s: str, per_row: int) -> str:
    """这一行挤（3 个以上）、放不下时，自己截到放得下：QQ 截的是「小…」，只剩一个字；自己截是「小原」。"""
    cap = max(FIT.get(per_row, 10 ** 6), 4)
    if per_row < 3 or width(s) <= (8 if per_row == 3 else cap) or not re.search(r"[一-龥ぁ-ヿ]", s) or re.search(r"\d", s):
        return s                                    # 带编号的（「帖子 001」）不截，截了就不知道是哪个；一行 3 个时四个字可能放得下，也不截
    if s in SHORT:
        return SHORT[s]
    out = ""
    for ch in s:
        if width(out + ch) > cap:
            break
        out += ch
    return out.strip() or s


def clip_all(labels: list[str], sizes: list[int]) -> list[str]:
    """一张卡片一起截（sizes = 每个按钮所在的那行放几个）。截完撞了的（长谷川、长谷部都成了「长谷」）改成头尾两个字（长川、长部）；还是撞，就不截，交给 QQ。"""
    out = [clip(x, k) for x, k in zip(labels, sizes)]
    for pick in (lambda x: x[0] + x[-1], lambda x: x):
        dup = {x for i, x in enumerate(out) if any(x == y and labels[i] != labels[j] for j, y in enumerate(out) if i != j)}
        out = [pick(labels[i]) if x in dup and x != labels[i] else x for i, x in enumerate(out)]
    return out


def layout(btns: list[Btn], per_row: int = 3) -> tuple[list[list[Btn]], int]:
    """排成几行。返回 (行, 放不下的个数)。"""
    per_row = max(1, min(MAX_PER_ROW, per_row))
    cap = per_row * MAX_ROWS
    shown = btns[:cap]
    return [shown[i:i + per_row] for i in range(0, len(shown), per_row)], max(0, len(btns) - cap)


def fitted(btns: list[Btn], per_row: int = 3) -> tuple[list[list[Btn]], int]:
    """按字长排好的几行（不会被 QQ 截断）。发按钮一律用这个，别直接用 layout。返回 (行, 放不下的个数)。"""
    per_row = max(1, min(MAX_PER_ROW, per_row))
    shown = btns[:per_row * MAX_ROWS]
    labels = [_label(b.label) for b in shown]
    sizes = row_sizes(labels, per_row)
    texts = clip_all(labels, [k for k in sizes for _ in range(k)])
    rows, at = [], 0
    for k in sizes:
        rows.append([replace(b, label=x) for b, x in zip(shown[at:at + k], texts[at:at + k])])
        at += k
    return rows, len(btns) - len(shown)


def keyboard(rows: list[list[Btn]]) -> dict:
    """QQ 的自定义按钮键盘（给 MessageKeyboard.model_validate 用）。所有人都能点，点了谁发指令就算谁的，权限由指令自己判断。"""
    out, n = [], 0
    for row in rows:
        bs = []
        for b in row:
            n += 1
            data = _cmd_text(b.cmd)
            bs.append({
                "id": str(n),
                "render_data": {"label": _label(b.label), "visited_label": _label(b.label), "style": STYLES.get(b.style, 1)},
                "action": {"type": 2, "permission": {"type": 2}, "data": data, "enter": b.enter,
                           "unsupport_tips": f"QQ 版本太旧，按钮用不了，请手动发送" + (f"：{data}" if len(data) <= 100 else "刚才那条")},
            })
        out.append({"buttons": bs})
    return {"content": {"rows": out}}


def markdown(text: str) -> str:
    """把一段现成的纯文字回复转成 Markdown：第一行加粗当标题，其余原样（去掉格式效果），换行保留。"""
    lines = str(text).split("\n")
    head, rest = lines[0], lines[1:]
    out = [f"**{md_escape(head)}**" if head.strip() else ""]
    out += [md_escape(x) for x in rest]
    return "  \n".join(out)


def card(title: str, quote: list[str], body: list[str] = (), note: str = "") -> str:
    """通知小卡片的 Markdown：标题加粗，要紧的几行放引用块，下面接正文，最后一句小字用斜体。传进来的都是原文，这里统一 md_escape。"""
    def block(lines, lead="") -> str:
        return "  \n".join(lead + md_escape(x) for part in lines for x in str(part).split("\n") if x.strip())
    parts = [f"**{md_escape(title)}**", block(quote, "> "), block(body), f"*{md_escape(note)}*" if note else ""]
    return "\n\n".join(p for p in parts if p)


def build(text: str, btns: list[Btn], per_row: int = 3, md: str = "") -> tuple[str, dict]:
    """返回 (Markdown 正文, 键盘)。按钮太多放不下的，在正文末尾说一句还有几个、怎么手打。
    md：调用方自己排好的 Markdown（玩家写的字要先 md_escape），不给就把 text 转一下。"""
    rows, more = fitted(btns, per_row)
    md = md or markdown(text)
    if more:
        md += f"  \n*还有 {more} 个没放下，照上面的写法手动发送*"
    return md, keyboard(rows)
