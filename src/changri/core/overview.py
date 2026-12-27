"""时间线和「我的待回」的内容。QQ 指令和小手机网页共用这一份，两边看到的永远一样。"""
import re

from . import pending, rooms, storycal
from .db import get_conn
from .textutil import hm_text
from changri.core.terms import room_kind, tr


def slot_text(r) -> str:
    if r["kind"] in rooms.NO_TIMELINE:
        return "（不占时间线）"
    story = storycal.label_for_slot(r["day"], r["start_hm"])          # 故事历开着：D3（康熙十四年3月5日）
    return f"D{r['day']}" + (f"（{story}）" if story else "") + f" {hm_text(r['start_hm'], r['end_hm'])}" + (f" @{r['place']}" if r["place"] else "")


def group_line(room) -> str:
    gi = rooms.group_info(room)
    if room["kind"] == "微信" and not gi:     # 没领 QQ 群的微信就是小手机多人群聊（跟「聊天室」开关无关），别落到「群池没空群」那句
        from .terms import chat_name
        return f"这个{chat_name()}在小手机里进行：小手机 → 发现 → 邀约 → 点进这个群聊。"
    if not gi and not room["pool_id"] and room["status"] == "open" and rooms.web_mode():
        return f"这次{tr('约会')}在小手机的聊天室里进行：小手机 → 发现 → 邀约 → 进入聊天室。"
    if gi:
        return f"请申请入群：{gi[2]}"
    return "备用群池暂时没有空群，请稍后再试。"


def join_msg(gids: list[str]) -> str:
    """只有群号的一条消息。QQ 会把普通文字里的群号标蓝，点一下就能申请加群；Markdown、图片里的不会，
    所以必须用普通文字单独发，群号独占一行，前后不挨别的字。没有群号返回空串。"""
    from . import joinapprove
    gids = list(dict.fromkeys(g for g in gids if g))
    if not gids:
        return ""
    auto = "（申请后一般会自动通过）" if joinapprove.enabled() else ""
    return "\n".join([f"点下面的蓝色群号 → 加群 → 申请{auto}：", *gids])


def join_line(room) -> str:
    """分到群以后单独发的那一条：有群号就是 join_msg，没有就照旧说明在哪聊 / 还没填群号。"""
    return join_msg([rooms.real_gid(room)]) or group_line(room)


def todo_gids(role) -> list[str]:
    """「我的待回」里提醒「还没进群」的那些房间的群号（跟 todo_entries 同一个口径：微信不进待回）。"""
    with get_conn() as c:
        rs = c.execute("SELECT r.* FROM rooms r JOIN room_members m ON m.room_id=r.id WHERE m.role_id=? AND r.status='open' "
                       "AND m.entered_ts IS NULL AND r.pool_id IS NOT NULL AND r.kind!='微信' ORDER BY r.id", (role["id"],)).fetchall()
    return [g for g in (rooms.real_gid(r) for r in rs if not rooms.is_deferred(r)) if g]


def _story_span(day) -> str:
    line = storycal.stage_line(day)
    return line.split(" = ", 1)[-1] if line else ""


def timeline_days(role_id: int) -> list[dict]:
    """[{day, items:[{time, kind, place, others, room, status}]}]，按天分组。"""
    out: list[dict] = []
    for r in rooms.timeline(role_id):
        if not out or out[-1]["day"] != r["day"]:
            out.append({"day": r["day"], "items": [], "story": _story_span(r["day"])})
        others = "、".join(m["name"] for m in rooms.members(r["id"]) if m["role_id"] != role_id)
        out[-1]["items"].append({"time": f"{hm_text(r['start_hm'], r['end_hm'])}", "kind": room_kind(r), "place": r["place"] or "", "others": others,
                                 "room": r["id"], "status": {"open": "进行中", "ended": "已结束"}.get(r["status"], r["status"]),
                                 "story": storycal.label_for_slot(r["day"], r["start_hm"])})
    return out


def fmt_wait(seconds: float) -> str:
    m = max(0, int(seconds)) // 60
    return f"{m // 60}小时{m % 60}分钟" if m >= 60 else f"{max(1, m)}分钟"


def todo_items(role, lingering: list | None = None, now: float | None = None) -> list[str]:
    return [t for _k, t in todo_entries(role, lingering, now)]


def todo_entries(role, lingering: list | None = None, now: float | None = None) -> list[tuple[str, str]]:
    """[(key, 群里发的那一行字)]，顺序见 todo_rows。"""
    return [(k, t) for k, t, _card in todo_rows(role, lingering, now)]


def todo_rows(role, lingering: list | None = None, now: float | None = None) -> list[tuple[str, str, dict]]:
    """「我的待回」（照老系统的顺序）：先是轮到你回的场次（超过「最长弧长」的标 🔴 置顶，写清上一句是谁说的、等了多久），
    再是其他进行中的房间、要你处理的改时间/加入申请、已结束还没退的 QQ 小号群（lingering，由调用方异步查好传进来），
    最后是各扩展注册的（关系线、心动信）。
    每条是 (key, 群里发的那一行字, 小手机卡片)。卡片把同样的内容分开放：tag 标签、tone 标签颜色（live 要你动 / over 超时 / off 不急）、
    title 什么事、room、day、hm、place、note 一句说明、gid 群号；扩展没有给卡片的，就只有 note（原来那行字去掉开头的表情）。"""
    import time as _time

    from . import arclen, pool as pool_core
    now = now or _time.time()
    lim_h, rest = arclen.max_hours(), arclen.skipped_rest()

    def waited(start: float) -> tuple[float, str]:
        """等了多久：(秒数, 给人看的字)。扣掉了睡觉时间就说一声，免得跟钟对不上。"""
        s = arclen.counted(start, now, rest)
        return s, fmt_wait(s) + ("，睡觉时间没算" if now - start - s >= 60 else "")
    turn: list[tuple[bool, float, str, str, dict]] = []
    items: list[tuple[str, str, dict]] = []
    with get_conn() as c:
        open_rooms = c.execute("SELECT r.*, m.entered_ts, m.agree FROM rooms r JOIN room_members m ON m.room_id=r.id "
                               "WHERE m.role_id=? AND r.status='open' ORDER BY r.id", (role["id"],)).fetchall()
        names = {x["id"]: x["name"] for x in c.execute("SELECT id, name FROM roles")}
        for r in open_rooms:
            if r["kind"] == "微信":                                  # 微信不记弧长，不进「待回」
                continue
            last = c.execute("SELECT role_id, ts FROM room_lines WHERE room_id=? AND role_id IS NOT NULL AND is_rp=1 ORDER BY ts DESC, id DESC LIMIT 1",
                             (r["id"],)).fetchone()             # 只看戏文，闲聊不算回复（跟弧长一个口径）
            since = arclen.waiting(c, r["id"])[0].get(role["id"])     # 两人房从对方说第一句起算，多人房从别人最近一句起算
            head = f"R{r['id']} {room_kind(r)}（{slot_text(r)}）"
            others = "、".join(m["name"] for m in rooms.members(r["id"]) if m["role_id"] != role["id"])
            card = {"title": room_kind(r), "room": r["id"], "place": r["place"] or "", "face": others.split("、")[0], **_card_time(r)}
            join = {} if r["entered_ts"] or not r["pool_id"] else {"gid": (pool_core.get(r["pool_id"]) or {"real_gid": ""})["real_gid"] or "", "join": True}
            if rooms.is_deferred(r):                                                      # 提前排的官约：还没到那天
                items.append((f"d:{r['id']}", f"{head}：管理员提前排的，D{r['day']} {rooms.defer_open_hm(r)} 左右发群号和邀请",
                              card | {"tag": "还没到", "tone": "off", "note": f"管理员提前排的，D{r['day']} {rooms.defer_open_hm(r)} 左右发群号和邀请"}))
            elif not r["pool_id"] and not rooms.web_mode() and r["kind"] != "微信":     # 微信本来就不分 QQ 群
                items.append((f"g:{r['id']}", f"{head}：备用群池没有空群，还在等群", card | {"tag": "等空群", "tone": "off", "note": "现在没有空的群，排到了会通知你"}))
            elif last and last["role_id"] != role["id"]:
                wait, took = waited(since or last["ts"])
                over = bool(lim_h and wait > lim_h * 3600)
                tail = "" if r["entered_ts"] else f"\n　⚠️ 你好像还没进这个群，{group_line(r)}"
                turn.append((over, wait, f"t:{r['id']}:{last['ts']}",
                             f"{'🔴 已超时' if over else '⏳'} {head}：轮到你回（{names.get(last['role_id'], '对方')} 说完到现在 {took}）{tail}",
                             card | join | {"tag": "已超时" if over else "轮到你", "tone": "over" if over else "live", "face": names.get(last["role_id"], ""),
                                            "note": f"{names.get(last['role_id'], '对方')} 说完到现在 {took}"}))
            elif not r["entered_ts"] and r["pool_id"]:
                items.append((f"e:{r['id']}", f"{head}：你还没进群发言，{group_line(r)}",
                              card | join | {"tag": "还没进群", "tone": "live", "note": f"和 {others}" if others else ""}))
            elif last:
                items.append((f"w:{r['id']}:{last['ts']}", f"{head}：你说完了，等 {others or '对方'} 回（已经等了 {waited(last['ts'])[1]}）",
                              card | {"tag": "等对方", "tone": "off", "note": f"等 {others or '对方'} 回，已经等了 {waited(last['ts'])[1]}"}))
            else:
                items.append((f"n:{r['id']}", f"{head}：进行中，还没有人说话，聊完记得「结束{room_kind(r)}」",
                              card | {"tag": "进行中", "tone": "off", "note": "还没有人说话"}))
            if r["pending_change"] and not r["agree"]:
                items.append((f"c:{r['id']}:{r['pending_change']}", f"R{r['id']} 有人想改时间线，同意就发「同意时间线 R{r['id']}」，不同意就发「不同意改时间 R{r['id']}」（在那个房间群里可以不带房间号）",
                              card | {"tag": "改时间", "tone": "live", "note": f"有人想改时间。在群里发「同意时间线 R{r['id']}」或「不同意改时间 R{r['id']}」"}))
    for q in rooms.pending_requests(role["id"]):
        items.append((f"j:{q['id']}", f"{q['applicant']} 想加入 R{q['room_id']}，发「同意加入 {q['id']}」或「拒绝加入 {q['id']}」",
                      {"title": f"{q['applicant']} 想加入", "face": q["applicant"], "room": q["room_id"], "tag": "等你点头", "tone": "live", "note": "在「邀约」里同意或拒绝", "goto": "appoint"}))
    turn.sort(key=lambda x: (not x[0], -x[1]))
    linger = [x if isinstance(x, tuple) else (f"l:{x}", x) for x in (lingering or [])]
    rest = [(x[0], x[1], x[2] if len(x) > 2 else {"note": _LEAD.sub("", x[1])}) for x in linger + pending.collect_entries(role)]
    return [t[2:] for t in turn] + items + rest


_LEAD = re.compile(r"^[^\w「（]+")          # 群里那行字开头的表情


def _card_time(r) -> dict:
    if r["kind"] in rooms.NO_TIMELINE or r["day"] is None:
        return {"day": "", "hm": ""}
    return {"day": f"D{r['day']}", "hm": hm_text(r["start_hm"], r["end_hm"]), "story": storycal.label_for_slot(r["day"], r["start_hm"])}


LINGER_DAYS = 7


async def lingering(role, now: float | None = None) -> list[tuple[str, str]]:
    """已经结束、但你好像还没退的群：只看 QQ 小号管的群（小号能查群成员；官方机器人查不了）。
    看最近 7 天结束的房间，同一个群只看最后一场；这个群现在开着的房间里有你（又约到同一个群）就不算。"""
    import time as _time

    from . import pool, qqmanager, roles as roles_core
    now = now or _time.time()
    qqs = set(roles_core.qqs_of_role(role["id"]))
    if not qqs:
        return []
    with get_conn() as c:
        ended = c.execute("SELECT r.* FROM rooms r JOIN room_members m ON m.room_id=r.id WHERE m.role_id=? AND r.status='ended' "
                          "AND r.pool_id IS NOT NULL AND r.ended_ts>=? ORDER BY r.ended_ts DESC", (role["id"], int(now - LINGER_DAYS * 86400))).fetchall()
    seen, out = set(), []
    for r in ended:
        if r["pool_id"] in seen:
            continue
        seen.add(r["pool_id"])
        g = pool.get(r["pool_id"])
        if not g or not pool.is_qq_only(g) or not g["real_gid"]:
            continue
        cur = rooms.get(g["room_id"]) if g["room_id"] else None
        if cur and cur["status"] == "open" and rooms.is_member(cur["id"], role["id"]):
            continue
        try:
            members = await qqmanager.group_members(g["bot_id"], g["real_gid"])
        except Exception:  # noqa: BLE001 查不到就不报，别让「我的待回」整个出错
            members = None
        if members and qqs & members:
            out.append((f"l:{r['id']}", f"🚶 R{r['id']} {room_kind(r)}（{slot_text(r)}）已经结束，你好像还没退群：群号 {g['real_gid']}",
                        {"title": room_kind(r), "room": r["id"], "place": r["place"] or "", **_card_time(r), "tag": "记得退群", "tone": "off", "note": "已经结束了，你好像还在群里", "gid": g["real_gid"]}))
    return out


def day_totals() -> dict[str, int]:
    """全服今天（游戏天数，没有季度按自然日）的总数：约会/电话/踩点（取消的不算）、短信/礼物（撤回的不算）、挂出的心愿、写信综寄出的信（含回信）。给「我的数量」最后一行用。"""
    from . import season
    dk = season.day_key()
    out: dict[str, int] = {}
    with get_conn() as c:
        for kind, n in c.execute("SELECT kind, COUNT(*) FROM rooms WHERE dkey=? AND status!='cancelled' GROUP BY kind", (dk,)):
            out[kind] = n
        for kind, n in c.execute("SELECT kind, COUNT(*) FROM messages WHERE day=? AND error!='已撤回' GROUP BY kind", (dk,)):
            out[{"sms": "短信", "gift": "礼物"}.get(kind, kind)] = n
        out["心愿"] = c.execute("SELECT COUNT(*) FROM wishes WHERE dkey=?", (dk,)).fetchone()[0]
        out["写信综"] = c.execute("SELECT COUNT(*) FROM letters WHERE day=? AND status!='failed'", (dk,)).fetchone()[0]   # 写信综，回信也算
    return out


def my_counts(role_id: int) -> tuple[list[tuple[str, int, int]], list[tuple[str, int]]]:
    """「我的数量」：自己今天各类用了几次（名字、已用、上限，上限 0 = 不限）和全员今天的总数。
    QQ 指令「我的数量」和小手机好友列表顶上共用这一份。"""
    from . import extensions, messaging, smskinds, wishes
    from .db import get_int
    mine: list[tuple[str, int, int]] = []
    mine.append(("短信", messaging.day_count(role_id, "sms"), messaging.daily_limit("sms")))
    mine += [(x["name"], messaging.day_count(role_id, "sms", x["id"]), x["n"]) for x in smskinds.items()
             if x["use"] and role_id in x["lim"].get("roles", [role_id])]
    mine.append(("送礼", messaging.day_count(role_id, "gift"), messaging.daily_limit("gift")))
    for k in ("约会", "电话", "微信") + (("踩点",) if rooms.stakeout_enabled() else ()):
        mine.append((tr(k), rooms.day_count(role_id, k), rooms.daily_limit(k)))
    wish_on = extensions.is_enabled("wishes")
    if wish_on:
        mine.append((f"挂{tr('心愿')}", wishes.day_count(role_id, "post"), get_int("limit_挂心愿", 0)))
        mine.append((f"摘{tr('心愿')}", wishes.day_count(role_id, "take"), get_int("limit_摘心愿", 0)))
    letters_on = extensions.is_enabled("letters")
    if letters_on:                                   # 写信综：回信也占当天的封数
        from . import letters
        mine.append(("寄信", letters.day_count(role_id), letters.settings()["limit"]))
    t = day_totals()
    kinds = (["约会", "电话"] + (["踩点"] if rooms.stakeout_enabled() else []) + ["短信", "礼物"] + (["心愿"] if wish_on else [])
             + (["写信综"] if letters_on else []))
    return mine, [(tr(k), t.get(k, 0)) for k in kinds]


def interactions(role_id: int) -> dict:
    """小手机「时间线 · 互动」：本季跟每个人的短信、礼物、写信综信件往来和寄出的心动信（照老系统 _phone_interactions）。
    只算我手机里看得见的：收到的带别的署名（匿名）、化名对话里的不算到真名上；撤回、没送到的不算。心动信收到的只记总数（来信匿名）。"""
    with get_conn() as c:
        names = {r["id"]: r["name"] for r in c.execute("SELECT id, name FROM roles WHERE id!=?", (role_id,))}
        rows: dict[int, dict] = {}

        def row(other: int) -> dict:
            return rows.setdefault(other, {"id": other, "name": names.get(other, "?"), "sms_sent": 0, "sms_recv": 0,
                                           "gift_sent": 0, "gift_recv": 0, "lm_sent": 0, "lt_sent": 0, "lt_recv": 0})
        for other, kind, n in c.execute(
                "SELECT COALESCE(NULLIF(orig_to, 0), to_role_id), kind, COUNT(*) FROM messages WHERE from_role_id=? AND status='sent' "
                "AND alias_id IS NULL AND COALESCE(orig_alias, 0)=0 GROUP BY 1, 2", (role_id,)):
            if other in names:
                row(other)[f"{kind}_sent"] += n
        for other, kind, n in c.execute(
                "SELECT m.from_role_id, m.kind, COUNT(*) FROM messages m JOIN roles r ON r.id=m.from_role_id WHERE m.to_role_id=? AND m.status='sent' "
                "AND m.alias_id IS NULL AND COALESCE(m.orig_alias, 0)=0 AND (m.sign='' OR m.sign=r.name) GROUP BY 1, 2", (role_id,)):
            if other in names:
                row(other)[f"{kind}_recv"] += n
        for other, n in c.execute("SELECT to_role_id, COUNT(*) FROM lovemails WHERE from_role_id=? GROUP BY 1", (role_id,)):
            if other in names:
                row(other)["lm_sent"] += n
        lm_recv = c.execute("SELECT COUNT(*) FROM lovemails WHERE to_role_id=? AND status='sent'", (role_id,)).fetchone()[0]
        # 写信综的信（回信也算）：只记看得见是谁的——回匿名信时收件人写的是署名，不算到真名上；收到的署了别的名也不算
        for other, n in c.execute("SELECT l.to_id, COUNT(*) FROM letters l JOIN roles r ON r.id=l.to_id WHERE l.from_id=? AND l.status!='failed' "
                                  "AND (l.to_label='' OR l.to_label=r.name) GROUP BY 1", (role_id,)):
            if other in names:
                row(other)["lt_sent"] += n
        for other, n in c.execute("SELECT l.from_id, COUNT(*) FROM letters l JOIN roles r ON r.id=l.from_id WHERE l.to_id=? AND l.status='sent' "
                                  "AND (l.signature='' OR l.signature=r.name) GROUP BY 1", (role_id,)):
            if other in names:
                row(other)["lt_recv"] += n
    people = sorted(rows.values(), key=lambda r: -(r["sms_sent"] + r["sms_recv"] + r["gift_sent"] + r["gift_recv"] + r["lm_sent"] + r["lt_sent"] + r["lt_recv"]))
    return {"people": people, "lm_recv": lm_recv,
            "sms": sum(r["sms_sent"] + r["sms_recv"] for r in people), "gift": sum(r["gift_sent"] + r["gift_recv"] for r in people)}
