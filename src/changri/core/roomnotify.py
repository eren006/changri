"""一键通知（只在后台用）：给「很久没人说话」或「开了很久」的进行中房间提醒一声。

QQ 号管着的房间群要靠监听的 QQ 号发话。一个 QQ 号短时间往很多群发差不多的话，容易被 QQ 当成刷屏（作者 2026-12-28）：
· 半小时内不超过 limit() 个群：在房间群里发，一个一个发，中间隔 QQ_GAP 秒（随机）。
· 超过了：这一批 QQ 号一条都不发，改由官方机器人到每个参与者的个人群提醒，一人一条，写清要去看哪几个房间。
· QQ 号没连上、房间群里发不出去的，也改到个人群提醒。
「到时间强制结群」的收尾提醒（plugins/play/finish.py）也走这套，跟一键通知共用半小时的数。
官方机器人认过的房间群照旧由它在群里发，不占这个数。发得慢，所以在后台慢慢跑（claim / run / progress / last）。"""
import asyncio
from contextvars import ContextVar
from contextlib import nullcontext
import json
import logging
import random
import time

from . import extra_accounts, pool, rooms
from .seasonwork import key as workspace_key, bot_connection
from .db import get_config, get_conn, get_int, set_config
from .terms import room_kind

log = logging.getLogger(__name__)

QQ_GAP = (8, 15)              # QQ 号两个群之间隔几秒：随机，不要整整齐齐
BOT_GAP = 1.5                 # 官方机器人两条之间隔几秒

_reserved = ContextVar("reserved_room_notification", default=None)
_next_send = {}


async def wait_turn(bot):
    # 只有一个小号发送循环，在让出执行权前占好下一个时间。
    loop = asyncio.get_running_loop()
    while (delay := _next_send.get(bot, 0) - loop.time()) > 0:
        await asyncio.sleep(delay)
    _next_send[bot] = loop.time() + random.uniform(*QQ_GAP)


WINDOW = 1800                 # 「一次」按半小时算：连点几下不能绕过上限
_running: dict[str, list] = {}            # 机器人 → [发到第几个, 一共几个]


def limit() -> int:
    """QQ 号半小时内最多往几个房间群发；0 = 一律改到个人群。"""
    return max(0, get_int("room_notify_max", 5))


def _recent(key="room_notify_sent") -> list[float]:
    try:
        return [t for t in json.loads(get_config(key, "") or "[]") if 0 <= time.time() - t < WINDOW]
    except (ValueError, TypeError):
        return []


def peers():
    """同一个小号可能连着几台官骰。尚未收到登录身份时也合并相同连接。"""
    from . import db, qqpool, seasonwork
    bid = db.current_bot()
    bots = db.list_bot_ids(False)
    if not bid or len(bots) < 2:
        return {bid}
    from . import qqmanager
    identities = {}
    for bot in bots:
        with seasonwork.scope(), db.use_bot(bot):
            ids = set()
            for row in qqpool.links():
                if row["url"]:
                    ids.add(("url", row["url"]))
                account = getattr(qqmanager._links.get((bot, row["id"])), "self_id", "")
                if account:
                    ids.add(("qq", str(account)))
            identities[bot] = ids
    return {bid} | {b for b in bots if identities[b] & identities.get(bid, set())}


def claim_tick(used: set) -> bool:
    """同一轮遍历所有季度，共用小号的官骰只占一次。"""
    bots = peers()
    if used.intersection(bots):
        return False
    used.update(bots)
    return True


def local_limit():
    """本季可以更保守，不能放宽实际小号上限。"""
    return max(0, get_int("season_notify_max", limit()))


def _fits(n, bots):
    from . import db, seasonwork
    if seasonwork.extra_keys() and n + len(_recent("season_notify_sent")) > local_limit():
        return False
    count, maximum = 0, limit()
    for bot in bots:
        with seasonwork.scope(), db.use_bot(bot):
            count += len(_recent())
            maximum = min(maximum, limit())
    return count + n <= maximum


def reserve(n: int) -> bool:
    """共享小号先锁整机再锁官骰。沿用各官骰原记录，合计后只在发送方记一次。"""
    from . import db
    if not n:
        return True
    bots = peers()
    with (db.get_global_conn() if len(bots) > 1 else nullcontext()) as guard:
        if guard is not None:
            guard.execute("BEGIN IMMEDIATE")
        with bot_connection() as c:
            c.execute("BEGIN IMMEDIATE")
            if not _fits(n, bots):
                return False
            from . import seasonwork, seasonstore
            if seasonwork.extra_keys():
                key = seasonwork.current_key()
                if key:
                    c.execute("ATTACH DATABASE ? AS local_season", (str(seasonstore._path(key)),))
                schema = "local_season" if key else "main"
                c.execute(f"INSERT OR REPLACE INTO {schema}.config(key,value) VALUES('season_notify_sent',?)",
                          (json.dumps(_recent("season_notify_sent") + [time.time()] * n),))
            c.execute("INSERT OR REPLACE INTO config(key,value) VALUES('room_notify_sent',?)",
                      (json.dumps(_recent() + [time.time()] * n),))
    return True


def by_qq(items: list[dict]) -> list[dict]:
    """要靠 QQ 号发话的那些房间。"""
    out = []
    for it in items:
        g = pool.get(it["room"]["pool_id"])
        if g and pool.is_qq_only(g):
            out.append(it)
    return out


def too_many(items: list[dict]) -> bool:
    """加上半小时内发过的，QQ 号要发的群超过上限了：这一批改到个人群。"""
    n = len(by_qq(items))
    return bool(n) and not _fits(n, peers())


def candidates(hours: float, mode: str) -> list[dict]:
    """mode=idle：最近一条发言（没有发言就按开房时间）距今超过 hours 小时；mode=open：开房超过 hours 小时。"""
    now = time.time()
    out = []
    with get_conn() as c:
        for r in c.execute("SELECT * FROM rooms WHERE status='open' AND pool_id IS NOT NULL ORDER BY id").fetchall():
            last = c.execute("SELECT MAX(ts) FROM room_lines WHERE room_id=?", (r["id"],)).fetchone()[0]
            ref = r["created_ts"] if mode == "open" else (last or r["created_ts"])
            if now - ref >= hours * 3600:
                out.append({"room": r, "hours": round((now - ref) / 3600, 1), "members": rooms.members(r["id"])})
    return out


def _personal_text(rows: list[tuple], text: str) -> str:
    """发到一个人个人群的话。rows = [(房间, 群号, 一起的人)]。"""
    head = "📮 管理员提醒：有个房间等你去看一看。" if len(rows) == 1 else f"📮 管理员提醒：有 {len(rows)} 个房间等你去看一看。"
    lines = [f"R{r['id']} {room_kind(r)}" + (f"，和 {who}" if who else "") + (f"，群号 {gid}" if gid else "") for r, gid, who in rows]
    return "\n".join([head, *lines, "", text])


async def _personal(items: list[dict], text: str, send) -> tuple[int, int, list[str]]:
    """到参与者的个人群提醒：几个房间合成一条。返回 (提醒到几个房间, 几个人, 没发到的说明)。"""
    from . import messaging, npc, roles
    mine: dict[int, list] = {}
    names: dict[int, str] = {}
    for it in items:
        g = pool.get(it["room"]["pool_id"])
        for m in it["members"]:
            others = "、".join(x["name"] for x in it["members"] if x["role_id"] != m["role_id"])
            names[m["role_id"]] = m["name"]
            mine.setdefault(m["role_id"], []).append((it["room"], (g["real_gid"] if g else "") or "", others))
    reached, people, missed = set(), 0, []
    for i, (role_id, rows) in enumerate(mine.items()):
        if i:
            await asyncio.sleep(BOT_GAP)
        ok, why = await messaging.push_to_role(role_id, _personal_text(rows, text), send)
        if ok:
            people += 1
            reached |= {r["id"] for r, _, _ in rows}
        else:
            if npc.is_npc(role_id) and not any(g["group_openid"] for g in roles.list_groups(role_id)):
                continue                                         # NPC 本来就没有个人群，不用报
            log.warning("[一键通知] %s 的个人群没发到：%s", names[role_id], why)          # 原话只进日志
            missed.append(names[role_id])
    return len(reached), people, missed


async def notify(items: list[dict], text: str, bot_id: str, send, say_qq, step=None) -> str:
    """send(bot_id, group_openid, text) 官方机器人发话；say_qq(bot_id, gid, text, at_qqs) QQ 号发话，返回空串 = 成功。
    step()：每处理完一个房间叫一次。返回给管理员看的结果。"""
    qq_ids = {it["room"]["id"] for it in by_qq(items)}
    many = not reserve(len(qq_ids))
    in_group, personal, qq_sent, bot_sent, gone = 0, [], False, False, 0
    for it in items:
        r = it["room"]
        g = pool.get(r["pool_id"])
        try:
            if many and r["id"] in qq_ids:
                personal.append(it)
                continue
            if r["id"] in qq_ids:
                if qq_sent:
                    await asyncio.sleep(random.uniform(*QQ_GAP))
            elif bot_sent:
                await asyncio.sleep(BOT_GAP)
            now = rooms.get(r["id"])
            if not g or not now or now["status"] != "open" or now["pool_id"] != r["pool_id"]:     # 排队的时候房间结束了：群可能已经给别人用了
                gone += 1
                continue
            if r["id"] in qq_ids:
                qq_sent = True
                qqs = [q for m in it["members"] for q in extra_accounts.at_qqs(m["role_id"])]
                gid = str(g["group_openid"])[len(pool.QQ_PREFIX):]
                token = _reserved.set((workspace_key(), gid))
                try:
                    err = await say_qq(g["bot_id"] or bot_id, gid, text, qqs)
                finally:
                    _reserved.reset(token)
                if err:
                    raise RuntimeError(err)
            else:
                bot_sent = True
                await send(g["bot_id"] or bot_id, g["group_openid"], text)
            in_group += 1
        except Exception as e:  # noqa: BLE001
            log.warning("[一键通知] R%s 房间群没发出去，改到个人群：%s", r["id"], e)
            personal.append(it)
        finally:
            if step:
                step()
    out = [f"在 {in_group} 个房间群里说过了"] if in_group else []
    if personal:
        personal = [it for it in personal if (x := rooms.get(it["room"]["id"])) and x["status"] == "open"]
        n, people, missed = await _personal(personal, text, send)
        why = "要通知的房间群太多，怕 QQ 号被当成刷屏" if many else "房间群里没发出去"
        if people:
            out.append(f"有 {n} 个房间改成在玩家的个人群提醒（{why}），提醒了 {people} 人")
        if missed:
            out.append(f"这几位没提醒到：{'、'.join(missed)}。多半是 TA 的个人群还没认好，或者没打开「机器人主动在群聊内发言」，请你去说一声")
    if gone:
        out.append(f"{gone} 个房间已经结束，没有再发")
    return "；".join(out) + "。" if out else "没有要通知的房间了。"


def progress() -> tuple[int, int] | None:
    """正在发的那一批：(处理了几个房间, 一共几个)；没有在发返回 None。"""
    p = _running.get(workspace_key())
    return (p[0], p[1]) if p else None


def last() -> dict | None:
    """上一次的结果 {ts, text}，后台「一键通知」下面显示。"""
    try:
        return json.loads(get_config("room_notify_last", "") or "null")
    except ValueError:
        return None


def claim(items: list[dict]) -> bool:
    """占住「正在发」；上一批还没发完返回 False（免得连点两下发两遍）。"""
    return _running.setdefault(workspace_key(), mine := [0, len(items)]) is mine


async def run(items: list[dict], text: str, bot_id: str, send, say_qq) -> str:
    """claim() 成功以后跑：发完把结果记下来。"""
    p = _running.get(workspace_key()) or [0, len(items)]

    def step():
        p[0] += 1
    msg = "中途出了岔子，没有全部发完。请看看哪些房间还没动静，过一会儿再点一次。"
    try:
        msg = await notify(items, text, bot_id, send, say_qq, step)
        return msg
    finally:
        _running.pop(workspace_key(), None)
        set_config("room_notify_last", json.dumps({"ts": int(time.time()), "text": msg}, ensure_ascii=False))
