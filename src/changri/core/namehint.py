"""名字打错时猜一下（作者 2026-12-10 要）：「找不到角色：李常安」后面接「是不是想找「李长安」？」，
挂按钮，点一下就把整条指令里打错的名字换成对的、重新发出去。约会、电话、短信、送礼、拉线、写信、心动信等填名字的地方都用。

怎么猜：跟所有角色的本名、简称比，逐字比相似度（difflib），够像的才算；最像的那几个（最多 3 个）列出来。
只有 NPC 才有的简称、改过的旧名字不参与（旧名字 get_role_by_name 本来就认得）。
"""
from __future__ import annotations

import difflib

from .db import get_conn

MIN_RATIO = 0.5        # 相似度够这么多才猜：「李常安」和「李长安」是 0.67，两个字错一个是 0.5
NEAR = 0.15            # 跟最像的那个差不多（差不到这么多）的也一起列
MAX_GUESSES = 3


def _candidates() -> list[tuple[str, str]]:
    """(用来比的字, 角色本名)：本名，加上玩家设的简称。"""
    with get_conn() as c:
        rows = [(r["name"], r["name"]) for r in c.execute("SELECT name FROM roles")]
        try:
            rows += [(r["short"], r["name"]) for r in c.execute(
                "SELECT p.short, r.name FROM role_profiles p JOIN roles r ON r.id=p.role_id WHERE p.short != ''")]
        except Exception:  # noqa: BLE001  老库没有简称表
            pass
    return rows


def _ratio(a: str, b: str) -> float:
    return difflib.SequenceMatcher(None, a.lower(), b.lower()).ratio()


def guess(name: str) -> list[str]:
    """打错的名字最可能是谁（角色本名），最像的在前；猜不出来返回空列表。"""
    name = (name or "").strip()
    if not name:
        return []
    best: dict[str, float] = {}
    for text, real in _candidates():
        if not text or text == name:
            continue
        r = _ratio(name, text)
        if r >= MIN_RATIO and r > best.get(real, 0):
            best[real] = r
    if not best:
        return []
    top = max(best.values())
    ranked = sorted((n for n, r in best.items() if r >= top - NEAR), key=lambda n: (-best[n], n))
    return ranked[:MAX_GUESSES]


def fix_command(raw: str, wrong: str, right: str) -> str:
    """把指令里打错的名字换成对的（只换第一处：名字都写在内容前面，内容里碰巧有同样的字不动）。"""
    return raw.replace(wrong, right, 1) if wrong and wrong in raw else ""


def suggest(raw: str, missing: list[str] | str) -> tuple[str, list[tuple[str, str]], str]:
    """给「找不到角色」的回复准备猜测。missing：没找到的名字（列表，或「、」连起来的一串）。
    返回 (接在回复后面的一句话, [(按钮上的字, 改好的整条指令)], 发不了按钮时接的一句)。猜不出来全是空的。
    · 只错了一个名字：最像的几个各一个按钮；
    · 错了好几个：每个都换成最像的那个，合成一个按钮；有一个猜不出来就不给按钮，只把猜得出的说一下。"""
    if isinstance(missing, str):
        missing = [x for x in missing.split("、") if x]
    raw = (raw or "").strip()
    picks = {m: guess(m) for m in missing}
    if not any(picks.values()):
        return "", [], ""
    if len(missing) == 1:
        wrong, names = missing[0], picks[missing[0]]
        fixed = [(n, fix_command(raw, wrong, n)) for n in names]
        fixed = [(n, cmd) for n, cmd in fixed if cmd]
        who = "还是".join(f"「{n}」" for n in names)
        line = f"是不是想找{who}？"
        if not fixed:
            return line, [], line
        return line + "点下面的名字就用对的名字重发。", fixed, line + "是的话照这样发：" + fixed[0][1]
    pairs = [(m, picks[m][0]) for m in missing if picks[m]]
    line = "是不是想找" + "、".join(f"「{n}」" for _, n in pairs) + "？"
    if len(pairs) < len(missing):
        return line, [], line
    cmd = raw
    for wrong, right in pairs:
        cmd = fix_command(cmd, wrong, right) or cmd
    if cmd == raw:
        return line, [], line
    label = "、".join(n for _, n in pairs)
    return line + "点下面的按钮就用对的名字重发。", [(label, cmd)], line + "是的话照这样发：" + cmd


async def finish_unknown(matcher, event, missing: list[str] | str, head: str) -> None:
    """回「找不到角色」并结束：猜得出来就接一句「是不是想找…」，挂重发按钮。head 是原来那句（比如「❌ 找不到角色：李常安。」）。"""
    from .buttons import Btn
    from .qqsend import reply_buttons
    try:
        raw = event.get_plaintext()
    except Exception:  # noqa: BLE001
        raw = ""
    try:
        if any(seg.type == "image" for seg in event.get_message()):
            raw = ""                      # 带图的消息（照片礼物、带图短信）：重发会丢图，不给按钮，只说是谁
    except Exception:  # noqa: BLE001
        pass
    line, fixed, plain = suggest(raw, missing) if raw else _names_only(missing)
    if not line:
        await matcher.finish(head)
    if fixed:
        await reply_buttons(matcher, f"{head}\n{line}", [Btn(label[:12], cmd) for label, cmd in fixed], per_row=3,
                            tail="👇 点名字重发", plain=f"{head}\n{plain}")
        await matcher.finish()
    await matcher.finish(f"{head}\n{line}")


def _names_only(missing) -> tuple[str, list, str]:
    """拿不到原来那条指令时：只说猜的是谁，不给按钮。"""
    line, _, _ = suggest("", missing)
    return line, [], line
