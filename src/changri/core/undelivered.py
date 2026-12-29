"""没送到的消息先留着，等能送了再补（作者 2026-12-26 定）。

玩家的个人群没打开「机器人主动在群聊内发言」时，约会邀请、短信这些都发不进去。以前约会邀请直接丢了，短信试 3 次（约 3 分钟）就放弃，也没人知道。
现在：
· 短信、礼物：本来就存在 messages 表，留在 pending，最多等 24 小时（messaging.RETRY_WINDOW）；
· 约会邀请、加入申请、改时间这些通知：存进 waiting_notices，也是 24 小时，过时的（房间结束了、申请处理过了）不补。
什么时候补：
· TA 在自己的个人群说了话：机器人可以「回复」那句话，不需要开主动发言（plugins/pushcheck.py）；
· 群主打开了开关：QQ 会告诉机器人，马上补；
· 定时再试：前 3 次一分钟一次，之后半小时一次（due）。
"""
from __future__ import annotations

import json
import time

from .db import get_conn
from . import seasonroute

WINDOW = 24 * 3600
FAST_TRIES = 3
SLOW_GAP = 1800
_tried: dict[tuple, tuple[int, float]] = {}      # (机器人, 种类, 编号) → (试过几次, 上次什么时候)。只在内存里：重启后多试几次没关系


def due(kind: str, key: int, now: float | None = None) -> bool:
    """定时补送轮到它了没有：前几次每轮都试，之后隔 SLOW_GAP 试一次。"""
    n, last = _tried.get((seasonroute.retry_scope(), kind, key), (0, 0.0))
    return n < FAST_TRIES or (time.time() if now is None else now) - last >= SLOW_GAP


def note_try(kind: str, key: int, now: float | None = None) -> None:
    k = (seasonroute.retry_scope(), kind, key)
    _tried[k] = (_tried.get(k, (0, 0.0))[0] + 1, time.time() if now is None else now)


def forget(kind: str, key: int) -> None:
    _tried.pop((seasonroute.retry_scope(), kind, key), None)


# ---------- 通知 ----------

def save(role_id: int, text: str, ref: str = "", at: bool = True, buttons=None, md: str = "") -> None:
    """ref：这条通知说的是什么，补送前用它看过没过时：room:房间号 / join:申请编号 / change:房间号:申请内容 / rel、d0（core/kickoff.py）/ pair:…（core/pairpick.py）/ collect:收集编号:第几轮（core/collectnotice.py）；别的一律照补。"""
    btns = {"per_row": getattr(buttons, "per_row", 3), "btns": [[b.label, b.cmd, b.enter, b.style] for b in buttons or []]}
    with get_conn() as c:
        cur = c.execute("INSERT INTO waiting_notices(role_id, ref, text, md, buttons, at_role, created_ts) VALUES(?,?,?,?,?,?,?)",
                  (role_id, ref, text, md, json.dumps(btns, ensure_ascii=False), int(at), int(time.time())))
        seasonroute.remember(c, cur.lastrowid, notice=True)


def _still_true(c, ref: str, role_id: int) -> bool:
    kind, _, rest = ref.partition(":")
    if kind == "room":
        return c.execute("SELECT 1 FROM rooms WHERE id=? AND status='open'", (int(rest),)).fetchone() is not None
    if kind == "join":
        return c.execute("SELECT 1 FROM join_requests q JOIN rooms r ON r.id=q.room_id WHERE q.id=? AND q.status='pending' AND r.status='open'",
                         (int(rest),)).fetchone() is not None
    if kind == "change":
        rid, _, what = rest.partition(":")
        return c.execute("SELECT 1 FROM rooms WHERE id=? AND status='open' AND pending_change=?", (int(rid), what)).fetchone() is not None
    if kind == "rel":                                 # 确认关系线的提醒（core/kickoff.py）
        from . import kickoff
        return kickoff.rel_end() is not None and bool(kickoff.unconfirmed(role_id))
    if kind == "pair":                                # 双选（core/pairpick.py）
        from . import pairpick
        return pairpick.notice_ok(ref, role_id)
    if kind == "d0":
        from . import season
        return season.current_day() == 0
    if kind == "collect":
        from . import collectnotice
        cid, _, k = rest.partition(":")
        return collectnotice.still_open(int(cid), int(k), role_id)
    return True


def notices(role_id: int | None = None) -> list:
    """还等着补送的通知，旧的在前；过期的、过时的顺手删掉。"""
    with get_conn() as c:
        rows = c.execute("SELECT * FROM waiting_notices" + (" WHERE role_id=?" if role_id else "") + " ORDER BY id",
                         (role_id,) if role_id else ()).fetchall()
        out = []
        for r in rows:
            if r["created_ts"] >= time.time() - WINDOW and _still_true(c, r["ref"], r["role_id"]):
                out.append(r)
            else:
                c.execute("DELETE FROM waiting_notices WHERE id=?", (r["id"],))
    return out


def letters(role_id: int) -> list[int]:
    """发给 TA、还没送到的短信和礼物。"""
    with get_conn() as c:
        return [r["id"] for r in c.execute("SELECT id FROM messages WHERE to_role_id=? AND status='pending' AND attempts>0 AND created_ts>=? ORDER BY id",
                                           (role_id, int(time.time()) - WINDOW))]


_sending: set[tuple] = set()                      # 正在补的：定时任务和玩家说话可能同时来，同一条不发两遍


async def _send_notice(r, send) -> bool:
    from . import messaging
    from .buttons import Btn, Rows
    k = (seasonroute.retry_scope(), r["id"])
    if k in _sending:
        return False
    _sending.add(k)
    try:
        with get_conn() as c:
            if not seasonroute.can_deliver(c, r["id"], notice=True):
                return False
            if not c.execute("SELECT 1 FROM waiting_notices WHERE id=?", (r["id"],)).fetchone():
                return False
        saved = json.loads(r["buttons"])
        btns = Rows(Btn(*b) for b in saved["btns"])
        btns.per_row = saved["per_row"]
        ok, _ = await messaging.push_to_role(r["role_id"], r["text"], send, bool(r["at_role"]), btns or None, r["md"])
        note_try("notice", r["id"])
        if ok:
            forget("notice", r["id"])
            with get_conn() as c:
                c.execute("DELETE FROM waiting_notices WHERE id=?", (r["id"],))
        return ok
    finally:
        _sending.discard(k)


async def flush(role_id: int, send, limit: int = 0) -> int:
    """把等着的都补给 TA：先通知，再短信和礼物。一条发不出去就停（后面的多半也不行）。limit：最多几条，0 = 不限。返回补了几条。"""
    from . import messaging, sendmsg
    n = 0
    for r in notices(role_id):
        if limit and n >= limit:
            return n
        if not await _send_notice(r, send):
            return n
        n += 1
    for mid in letters(role_id):
        if limit and n >= limit:
            return n
        if not await messaging.deliver_late(mid, send, sendmsg.after_delivered):
            return n
        n += 1
    return n


async def retry(send, now: float | None = None) -> int:
    """定时任务：轮到的通知再试一次。短信和礼物走 messaging.retry_pending。"""
    n = 0
    for r in [r for r in notices() if due("notice", r["id"], now)][:20]:
        n += await _send_notice(r, send)
    return n
