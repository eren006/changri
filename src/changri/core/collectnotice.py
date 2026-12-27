"""收集的两样通知（作者 2026-12-26 定），定时任务在 plugins/collect.py。

· 开始收时，在每个玩家的个人群说一声（tell_players）。一轮只说一次：关了再开不重说；设了开始时间的，到点才说；重复几天的老收集每天开始时说。
  没发到的存进 waiting_notices，TA 一说话就补（core/undelivered.py）；同时告诉后台群是哪几个人，管理员好自己去喊。
· 有人交了，告诉后台群（tell_staff）。只说头一次交的，改了重交不说；两条之间至少隔 STAFF_GAP，攒着的合成一条，交齐了马上说。
  只写谁交了，内容去后台看。没设后台群就不发，不退回公告群（会让玩家看到谁交了）。
记到哪了存在设置 collect_notice 里；没有这条记录（刚更新）时，把已经在收的、已经交的当成说过了，不补发旧的。
"""
from __future__ import annotations

import json
import time

from . import collect
from .buttons import Btn, card
from .db import get_config, get_conn, set_config

KEY = "collect_notice"
STAFF_GAP = 300            # 后台群两条之间至少隔几秒
STAFF_TRIES = 3            # 后台群发不出去最多试几回，再不行这批就算了
NAMES_MAX = 15             # 一条里最多列几个名字


def _load(now: float) -> dict:
    """{since: 从什么时候起算, rounds: {"收集编号:第几轮": [还没告诉的角色]}, item: 说到第几份, at: 上次发后台群, tries: 失败几回}"""
    try:
        st = json.loads(get_config(KEY, "") or "{}")
    except ValueError:
        st = {}
    if not isinstance(st, dict) or "since" not in st:
        with get_conn() as c:
            last = c.execute("SELECT COALESCE(MAX(id), 0) FROM collect_items").fetchone()[0]
        st = {"since": int(now) - 60, "rounds": {}, "item": last, "at": 0, "tries": 0}
        _save(st)
    return st


def _save(st: dict) -> None:
    set_config(KEY, json.dumps(st))


def _names(names: list[str]) -> str:
    return "、".join(names[:NAMES_MAX]) + (f" 等 {len(names)} 人" if len(names) > NAMES_MAX else "")


def _title(col, k: int) -> str:
    return f"「{col['title']}」" + (f"（第 {k + 1} 天）" if col["repeat_days"] > 1 else "")


# ---------- 开始收时，告诉玩家 ----------

def still_open(cid: int, k: int, role_id: int) -> bool:
    """补发前看一眼：这一轮还在收、TA 还没交。"""
    col = collect.get(cid)
    return bool(col) and collect.active_round(col) == k and all(i["role_id"] != role_id for i in collect.items(cid, k))


def open_card(col, k: int) -> tuple[str, str, list]:
    """→ (发不了按钮时的文字, 排好版的正文, 按钮)。同时有好几个在收时，指令里带上编号。"""
    from . import extensions
    end = collect.window(col, k)[1]
    cmd = f"收集 {col['id']} " if len(collect.open_now()) > 1 else "收集 "
    head = f"📥 开始收集{_title(col, k)}了"
    quote = [x for x in (col["prompt"], "" if end >= collect.NO_END else time.strftime("%m-%d %H:%M", time.localtime(end)) + " 截止",
                         collect.SHARED_NOTE if col["shared"] else "") if x]
    where = "，也可以在小手机「发现 → 收集」里交" if extensions.is_enabled("phone") else ""
    body = f"发「{cmd}内容」就能交{where}。截止前再交一次会换成新的。" if end < collect.NO_END else f"发「{cmd}内容」就能交{where}。再交一次会换成新的。"
    return "\n".join([head, *quote, body]), card(head, quote, [body]), [Btn("去交", cmd, enter=False)]


async def tell_players(send, now: float | None = None) -> int:
    """定时任务：刚开始的收集，告诉每个玩家。返回发到了几个人。"""
    from . import messaging, undelivered
    from .errlog import is_content_error
    now = now or time.time()
    st, n = _load(now), 0
    for col in collect.open_now():
        k = collect.active_round(col, now)
        if k is None:
            continue
        key = f"{col['id']}:{k}"
        if key not in st["rounds"]:
            fresh = collect.window(col, k)[0] >= st["since"] and get_config("collect_open_notice", "1") == "1"
            with get_conn() as c:
                st["rounds"][key] = [r["id"] for r in c.execute("SELECT id FROM roles WHERE is_npc=0 ORDER BY id")] if fresh else []
                alive = {str(r["id"]) for r in c.execute("SELECT id FROM collections")}
            st["rounds"] = {x: v for x, v in st["rounds"].items() if x.split(":")[0] in alive}      # 删掉的收集不留着
            _save(st)
        left = st["rounds"][key]
        if not left:
            continue
        plain, md, btns = open_card(col, k)
        got, missed, banned = 0, [], False
        while left:
            rid = left.pop(0)
            _save(st)                          # 先记再发：中途重启不会发两遍
            with get_conn() as c:
                role = c.execute("SELECT name FROM roles WHERE id=?", (rid,)).fetchone()
            if not role or not still_open(col["id"], k, rid):
                continue
            ok, info = await messaging.push_to_role(rid, plain, send, True, btns, md)
            if ok:
                got += 1
                continue
            missed.append(role["name"])
            if is_content_error(info):
                banned = True
            else:
                undelivered.save(rid, plain, f"collect:{key}", True, btns, md)
        n += got
        if missed:
            why = ("QQ 没让发，可能是标题或说明里有不让发的字。请你自己去说一声，下次换个说法。" if banned
                   else "多半是 TA 的个人群没打开「机器人主动在群聊内发言」。TA 一在群里说话就会补发，着急的话请你去说一声。")
            await _staff(send, f"📥 收集{_title(col, k)}开始了，已经在个人群告诉了 {got} 个玩家。\n没发到：{_names(missed)}\n{why}")
    return n


# ---------- 有人交了，告诉后台群 ----------

async def _staff(send, text: str) -> bool:
    from . import announce
    staff = announce.get_backstage()
    if not staff:
        return False
    try:
        await send(staff[0], staff[1], text)
        return True
    except Exception:  # noqa: BLE001 QQ 不让发、机器人不在线……发不发得出去由调用方决定要不要再试
        return False


def staff_text(rows: list) -> str:
    """rows：这一批头一次交的（同一条里可以有好几个收集）。"""
    out, by = [], {}
    for r in rows:
        by.setdefault((r["collection_id"], r["round"]), []).append(r["name"])
    for (cid, k), names in by.items():
        gone = collect.missing(cid, k)
        out.append(f"📥 {_names(names)} 交了{_title(collect.get(cid), k)}\n已收到 {len(collect.items(cid, k))} 份，"
                   + (f"还没交：{_names(gone)}" if gone else "玩家都交齐了。"))
    return "\n\n".join(out) + "\n\n内容在后台「收集」里看。"


async def tell_staff(send, now: float | None = None) -> bool:
    """定时任务：把上次之后头一次交的合成一条发到后台群。返回这次发了没有。"""
    from . import announce
    now = now or time.time()
    st = _load(now)
    with get_conn() as c:          # 重交是改原来那一行，编号不变，所以编号比记下的大 = 头一次交
        rows = c.execute("SELECT i.id, i.collection_id, i.round, r.name FROM collect_items i JOIN roles r ON r.id=i.role_id WHERE i.id>? ORDER BY i.id",
                         (st["item"],)).fetchall()
    if not rows:
        return False
    if get_config("collect_staff_notice", "1") != "1" or not announce.get_backstage():
        st["item"] = rows[-1]["id"]                # 关着、没设后台群：当作说过了，以后打开不翻旧账
        _save(st)
        return False
    full = not st["tries"] and any(not collect.missing(*x) for x in {(r["collection_id"], r["round"]) for r in rows})
    if now - st["at"] < STAFF_GAP and not full:
        return False
    ok = await _staff(send, staff_text(rows))
    st["at"], st["tries"] = int(now), 0 if ok else st["tries"] + 1
    if ok or st["tries"] >= STAFF_TRIES:
        st["item"], st["tries"] = rows[-1]["id"], 0
    _save(st)
    return ok
