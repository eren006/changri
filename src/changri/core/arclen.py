"""弧长：房间里「对方写完一段，你隔了多久才回」。只算戏文（首行是角色名的发言），闲聊不算；只在正式档期里计。
两人房轮流计时，多人房各自计时（见 walk）。微信不计（作者 2026-11-27：微信不复盘、不记弧长）。
复盘页顶上按人给平均和最长，设了「最长弧长」后，超过的人和正在等的房间标红。NPC 不计入。
睡觉时间不算（arc_skip_rest，默认开）：时段就是超时提醒的免打扰那一项（overdue_quiet，默认 0000-0800），两边共用一个设置。
凡是「等了多久」都走 counted()，后台、群里、小手机、待回、超时提醒看到的才是同一个数。"""
import re
import time

from .db import get_conn, get_config
from changri.core.terms import room_kind, tr


def max_hours() -> float:
    try:
        return max(0.0, float(get_config("arc_max_hours", "12") or 0))
    except ValueError:
        return 0.0


def fmt(h: float) -> str:
    if h < 1:
        return f"{max(1, round(h * 60))} 分钟"
    return f"{h:.1f} 小时" if h < 48 else f"{h / 24:.1f} 天"


def rest_window() -> tuple[int, int] | None:
    """设置里的睡觉时间，返回 (开始分钟, 结束分钟)，没设或写错返回 None。写法跟房间时间一样：0000-0800 / 00:00-08:00。"""
    m = re.fullmatch(r"\s*(\d{1,2}):?(\d{2})\s*[-~—至到]\s*(\d{1,2}):?(\d{2})\s*", get_config("overdue_quiet", "0000-0800") or "")
    if not m:
        return None
    a, b = int(m[1]) * 60 + int(m[2]), int(m[3]) * 60 + int(m[4])
    if a > 24 * 60 or b > 24 * 60 or a == b:
        return None
    return a, b


def skipped_rest() -> tuple[int, int] | None:
    """算弧长时要扣掉的时段；开关关着、没设时段返回 None。写成一整天（0000-2400）也不扣，不然谁都是 0。"""
    if get_config("arc_skip_rest", "1") != "1":
        return None
    w = rest_window()
    return None if w == (0, 24 * 60) else w


def rest_text() -> str:
    """给人看的睡觉时间，比如「00:00–08:00」；不扣的时候是空的。"""
    w = skipped_rest()
    return "–".join(f"{x // 60:02d}:{x % 60:02d}" for x in w) if w else ""


def counted(start: float, end: float, rest: tuple[int, int] | None) -> float:
    """从 start 到 end 算进弧长的秒数：扣掉落在睡觉时间里的部分。rest 用 skipped_rest() 取（一次算很多段时只取一次）。"""
    total = max(0.0, end - start)
    if not rest or not total:
        return total
    a, b = rest
    if a > b:                       # 跨午夜的（2300-0700）
        b += 24 * 60
    t = time.localtime(start)
    off, i = 0.0, -1                # 从前一天看起：昨晚开始的睡觉时间可能还没完
    while True:
        lo = time.mktime((t.tm_year, t.tm_mon, t.tm_mday + i, 0, a, 0, 0, 0, -1))
        if lo >= end:
            return max(0.0, total - off)
        hi = time.mktime((t.tm_year, t.tm_mon, t.tm_mday + i, 0, b, 0, 0, 0, -1))
        off += max(0.0, min(hi, end) - max(lo, start))
        i += 1


def main_window() -> tuple[float, float] | None:
    """弧长只在正式档期里计：返回 (档期开始, 档期结束) 的时间戳；补戏期、超期回的戏只留场次，不算弧长。
    没有季度（或季度没写档期）返回 None = 不限。"""
    from . import season
    s = season.running() or (season.latest_ended() if get_config("season_wiped", "1") == "0" else None)
    if not s or not s["start_date"] or not s["end_date"]:
        return None
    try:
        a = time.mktime(time.strptime(s["start_date"], "%Y-%m-%d"))
        b = time.mktime(time.strptime(s["end_date"], "%Y-%m-%d")) + 86400
    except ValueError:
        return None
    return a, b


def walk(lines, members: list, npcs: set, window=None, rest=None) -> tuple[list[tuple[int, float]], dict[int, int]]:
    """按戏文一条条走，算出每次回复的弧长。lines：这一场的戏文（只要认得出角色的），按时间排好。
    members：房间的参与者。两个人的房间轮流计时：对方说了第一句就开始等你，对方接着再说几句也不重新计；
    三个人以上各自计时：谁说了话，其余每个人都从这一句起重新计。
    回复落在正式档期外（window 之外）的不算；rest 是要扣掉的睡觉时间（skipped_rest）。返回 ([(角色, 小时)], {还在被等的角色: 从什么时候开始等})。"""
    gaps, since = [], {}
    turn = len(members) == 2
    seen: list[int] = list(members)
    for ln in lines:
        me, ts = ln["role_id"], ln["ts"]
        if me in since:
            start = since.pop(me)
            if me not in npcs and (window is None or window[0] <= ts < window[1]):
                gaps.append((me, counted(start, ts, rest) / 3600))
        if me not in seen:
            seen.append(me)
        for other in seen:
            if other != me and (not turn or other not in since):
                since[other] = ts
    return gaps, since


def _room_lines(c, room_id: int):
    """这一场拿来算弧长的发言：只算戏文（首行是角色名的），闲聊不算。"""
    return c.execute("SELECT role_id, ts FROM room_lines WHERE room_id=? AND role_id IS NOT NULL AND is_rp=1 ORDER BY ts, id", (room_id,)).fetchall()


def _members(c, room_id: int) -> list[int]:
    return [m["role_id"] for m in c.execute("SELECT role_id FROM room_members WHERE room_id=? ORDER BY role_id", (room_id,))]


def waiting(c, room_id: int, npcs: set | None = None) -> tuple[dict[int, int], int | None]:
    """进行中的房间现在在等谁：返回 ({角色: 从什么时候开始等}, 最后一句戏文是谁说的)。还没人写戏文时两个都是空。"""
    lines = _room_lines(c, room_id)
    _g, since = walk(lines, _members(c, room_id), npcs or set())
    return since, (lines[-1]["role_id"] if lines else None)


def stats(now: float | None = None) -> dict:
    now = now or time.time()
    lim = max_hours()
    win, rest = main_window(), skipped_rest()
    people: dict[int, dict] = {}
    waits = []
    with get_conn() as c:
        npcs = {r["id"] for r in c.execute("SELECT id FROM roles WHERE is_npc=1")}
        names = {r["id"]: r["name"] for r in c.execute("SELECT id, name FROM roles")}
        for room in c.execute("SELECT id, kind, sub, status, created_ts FROM rooms WHERE kind!='微信' ORDER BY id").fetchall():     # 微信不记弧长
            mem = _members(c, room["id"])
            gaps, _since = walk(_room_lines(c, room["id"]), mem, npcs, win, rest)
            for rid, h in gaps:
                people.setdefault(rid, {"name": names.get(rid, "?"), "gaps": []})["gaps"].append(h)
            if room["status"] == "open":
                since, last = waiting(c, room["id"], npcs)
                who = [m for m in mem if m not in npcs and m in names and (m in since if last is not None else True)]
                if who:
                    start = min(since[m] for m in who) if last is not None else room["created_ts"]
                    h = counted(start, now, rest) / 3600
                    waits.append({"room_id": room["id"], "kind": room["sub"] or room["kind"], "who": "、".join(names[m] for m in who), "hours": h,
                                  "over": bool(lim and h > lim), "started": last is not None})
    out = []
    for rid, p in people.items():
        g = p["gaps"]
        avg, longest = sum(g) / len(g), max(g)
        out.append({"id": rid, "name": p["name"], "replies": len(g), "avg": avg, "longest": longest, "fastest": min(g),
                    "over": bool(lim and (avg > lim or longest > lim)), "avg_over": bool(lim and avg > lim)})
    out.sort(key=lambda x: (-x["avg"], x["name"]))
    waits.sort(key=lambda w: -w["hours"])
    return {"limit": lim, "rest": rest_text(), "people": out, "waits": waits,
            "over_people": sum(1 for p in out if p["over"]), "over_waits": sum(1 for w in waits if w["over"])}


def report_data(role_id: int, now: float | None = None) -> dict:
    """「我的弧长」的数字：本人所有场次的平均回复耗时 + 每个进行中房间里双方回复次数、本场平均、现在轮到谁、等了多久。
    群里那段字（report）和小手机「弧长」页共用。没有这个角色返回空。"""
    now = now or time.time()
    win, rest = main_window(), skipped_rest()
    with get_conn() as c:
        me = c.execute("SELECT name FROM roles WHERE id=?", (role_id,)).fetchone()
        if not me:
            return {}
        npcs = {r["id"] for r in c.execute("SELECT id FROM roles WHERE is_npc=1")}
        names = {r["id"]: r["name"] for r in c.execute("SELECT id, name FROM roles")}
        rooms = c.execute("SELECT r.id, r.kind, r.sub, r.status, r.created_ts FROM rooms r JOIN room_members m ON m.room_id=r.id "
                          "WHERE m.role_id=? AND r.status!='cancelled' AND r.kind!='微信' ORDER BY r.id", (role_id,)).fetchall()
        all_gaps, played, live = [], 0, []
        lim_h = max_hours()
        for room in rooms:
            lines = _room_lines(c, room["id"])
            mem = _members(c, room["id"])
            g = [h for rid, h in walk(lines, mem, npcs, win, rest)[0] if rid == role_id]
            all_gaps += g
            if any(ln["role_id"] == role_id for ln in lines):
                played += 1
            if room["status"] != "open":
                continue
            others = [m for m in mem if m != role_id]
            cnt = {m: sum(1 for ln in lines if ln["role_id"] == m) for m in mem}
            since, last = waiting(c, room["id"], npcs)
            mine_turn = last is None or role_id in since
            start = since.get(role_id) if last is not None and role_id in since else (min(since.values()) if since else (lines[-1]["ts"] if lines else room["created_ts"]))
            wait = counted(start, now, rest)
            live.append({"room": room["id"], "kind": room_kind(room), "n": len(mem), "mine_turn": mine_turn, "started": last is not None,
                         "counts": [(names.get(m, "?"), cnt[m], m == role_id) for m in [role_id] + others], "other": names.get(others[0], "?") if len(others) == 1 else "",
                         "avg": fmt(sum(g) / len(g)) if g else "", "replies": len(g), "wait": fmt(wait / 3600),
                         "pct": min(100, round(wait / 36 / lim_h)) if lim_h else 0, "late": bool(lim_h and wait > lim_h * 3600)})
    avg, lim = (sum(all_gaps) / len(all_gaps) if all_gaps else 0), max_hours()
    return {"name": me["name"], "rest": rest_text(), "avg": fmt(avg) if all_gaps else "", "slowest": fmt(max(all_gaps)) if all_gaps else "", "replies": len(all_gaps),
            "played": played, "limit": fmt(lim) if lim else "", "pct": min(100, round(avg / lim * 100)) if lim and all_gaps else 0, "over": bool(lim and all_gaps and avg > lim), "live": live}


def report(role_id: int, now: float | None = None) -> str:
    """「我的弧长」「查看弧长」在群里发的字。"""
    d = report_data(role_id, now)
    if not d:
        return ""
    live = []
    for r in d["live"]:
        mine = f"本人本场平均 {r['avg']}（{r['replies']} 次）" if r["avg"] else "本人本场还没有计时的回复"
        if r["other"]:
            turn = "你" if r["mine_turn"] else r["other"]
            waitline = f"你还没回：{r['wait']}" if r["mine_turn"] else f"{r['other']}未回：{r['wait']}"
            live.append(f"R{r['room']} {r['kind']}：{d['name']}×{r['other']} {r['counts'][0][1]}v{r['counts'][1][1]}（待{turn}），{mine}，{waitline}")
        else:
            state = f"你还没回：{r['wait']}" if r["mine_turn"] else f"你说完了，等其他人回：{r['wait']}"
            live.append(f"R{r['room']} {r['kind']}：{r['n']} 人场，本场你说了 {r['counts'][0][1]} 次，{mine}，{state}")
    head = f"⏱️ 【{d['name']} 的弧长】\n"
    if d["avg"]:
        head += f"总平均：{d['avg']}（回复 {d['replies']} 次，{d['played']} 场，含已结束和进行中的）\n最慢一次：{d['slowest']}"
    else:
        head += "还没有计时的回复（只算戏文：别人写完一段、你接着回的那一段才算；补戏期和档期结束后的不算）。"
    if d["over"]:
        head += f"\n⚠️ 平均已经超过最长弧长 {d['limit']}"
    if d["rest"]:
        head += f"\n🌙 {d['rest']} 是睡觉时间，不算进去"
    body = ("\n\n进行中的房间：\n" + "\n".join(live)) if live else "\n\n现在没有进行中的房间。"
    return head + body
