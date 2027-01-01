"""手机首页的数据：今天要处理什么、房间、玩家、掉线排查。都是从现成的规则里取，这里只挑、只排。

放什么、放多深，按管理员的一天来定（作者 2026-11-30）：一天要看很多次的打开就在，每天要做的两步以内做完，一季几次的靠搜。"""
import json
import threading
import time

from changri.core.seasonwork import key as workspace_key
from .db import current_bot, get_config, get_conn, get_int, set_config

ROOM_STUCK_H = 6           # 没设「最长弧长」时，等回超过几小时算卡住


# ---------- 「明天再说」 ----------

def _snoozed(now: float) -> dict[str, float]:
    try:
        d = json.loads(get_config("m_snooze", "") or "{}")
    except ValueError:
        d = {}
    return {k: v for k, v in d.items() if isinstance(v, (int, float)) and v > now} if isinstance(d, dict) else {}


def tomorrow(now: float) -> float:
    """明天早上 8 点。"""
    t = time.localtime(now)
    return time.mktime((t.tm_year, t.tm_mon, t.tm_mday + 1, 8, 0, 0, 0, 0, -1))


def snooze(key: str, on: bool = True, now: float | None = None) -> None:
    now = time.time() if now is None else now
    d = _snoozed(now)
    if on:
        d[key[:80]] = tomorrow(now)
    else:
        d.pop(key, None)
    set_config("m_snooze", json.dumps(d, ensure_ascii=False))


# ---------- 同一个提醒不发两遍（两个管理员、两台手机同时点） ----------

REMIND_GAP = 600
_claims: dict[tuple[str, str], float] = {}
_claim_lock = threading.Lock()


def claim(key: str, now: float | None = None) -> bool:
    """先占住再发：10 分钟里同一个提醒只有第一个占得到。"""
    now = time.time() if now is None else now
    with _claim_lock:
        for k in [k for k, t in _claims.items() if now - t >= REMIND_GAP]:
            del _claims[k]
        k = (workspace_key(), key)
        if k in _claims:
            return False
        _claims[k] = now
        return True


def unclaim(key: str) -> None:
    """没发出去：放开，让人能再试。"""
    with _claim_lock:
        _claims.pop((workspace_key(), key), None)


# ---------- 房间 ----------

def _limit_h(room) -> int:
    return get_int("room_expire_hours", 24) + (room["extend_h"] or 0)


def stuck_hours() -> float:
    from . import arclen
    return arclen.max_hours() or ROOM_STUCK_H


def rooms_open(now: float | None = None) -> list[dict]:
    """进行中的房间，等得最久的在前。wait = 在等谁（NPC 不算）。"""
    from . import arclen, pool, rooms
    from .overview import slot_text
    now = time.time() if now is None else now
    rest = arclen.skipped_rest()
    out, lim, expire = [], stuck_hours(), rooms.expire_enabled()
    with get_conn() as c:
        rs = c.execute("SELECT * FROM rooms WHERE status='open' AND " + rooms.NOT_DEFERRED + " ORDER BY id").fetchall()
        npcs = {r["id"] for r in c.execute("SELECT id FROM roles WHERE is_npc=1")}
        for r in rs:
            mem = rooms.members(r["id"])
            since, last = ({}, None) if r["kind"] == "微信" else arclen.waiting(c, r["id"], npcs)
            names = {m["role_id"]: m["name"] for m in mem}
            wait = [] if r["kind"] == "微信" else [m for m in names if m not in npcs and (m in since if last is not None else True)]
            start = min((since[m] for m in wait), default=r["created_ts"]) if last is not None else r["created_ts"]
            hours = arclen.counted(start, now, rest) / 3600 if wait else 0.0
            g = pool.get(r["pool_id"]) if r["pool_id"] else None
            end = r["created_ts"] + _limit_h(r) * 3600
            out.append({"id": r["id"], "kind": "官电" if rooms.is_official(r) and r["kind"] == "电话" else r["sub"] or r["kind"], "place": r["place"] or "", "slot": slot_text(r),
                        "who": [m["name"] for m in mem], "wait": [names[m] for m in wait], "wait_ids": wait, "started": last is not None,
                        "hours": round(hours, 2), "stuck": hours >= lim, "group": (g["real_gid"] if g else "") or "",
                        "left_h": round((end - now) / 3600, 1) if expire else None,
                        "used": min(100, max(0, round((now - r["created_ts"]) * 100 / (_limit_h(r) * 3600)))) if expire else None})
    out.sort(key=lambda x: (-x["stuck"], -x["hours"]))
    return out


def extend(room_id: int, hours: int) -> bool:
    """这一场的结戏限时往后延（负数 = 撤销刚才的）。延了以后到点前会再提醒一次。"""
    with get_conn() as c:
        return c.execute("UPDATE rooms SET extend_h=MAX(0, extend_h+?), expire_warned=0 WHERE id=? AND status='open'", (hours, room_id)).rowcount > 0


def groups() -> dict:
    from . import pool
    gs = [g for g in pool.usable_groups() if not g["conflict"]]
    row = lambda g: {"id": g["id"], "gid": g["real_gid"] or "没填群号", "name": g["label"] or g["set_name"] or ""}  # noqa: E731
    return {"cleaning": [row(g) for g in gs if g["state"] == "cleaning" and not g["moved"]], "free": [row(g) for g in gs if g["state"] == "free" and pool.link_ready(g)], "total": len(gs)}


# ---------- 待办 ----------

def todos(rooms_: list[dict], now: float | None = None) -> list[dict]:
    """要处理的，重要的在前。每条一个主要操作 act（前端认），key 稳定（明天再说、撤销都靠它）。"""
    from . import appstatus, deadlines, diskwatch, extensions, relations, sheets
    from .terms import tr
    now = time.time() if now is None else now
    out: list[dict] = []

    def add(key, title, sub, act, label, level="warn", **arg):
        out.append({"key": key, "title": title, "sub": sub, "act": act, "label": label, "level": level, "arg": arg})
    me = current_bot()
    for i in appstatus.status()["issues"]:
        k, _, bot = i["key"].partition(":")
        if k in ("auth", "whitelist") or (bot == me and k in ("bot", "qq")):
            add(i["key"], i["text"], "点开看是哪一步断了、怎么修", "fix", "看怎么修", "bad")
        elif k == "mem":
            add("mem", "服务器内存不够了", "机器人和小手机可能会出错、打不开，点开看怎么腾出来", "fix", "看怎么办")
        elif k in ("disk", "diskfull"):
            st = "full" if k == "diskfull" else "low"
            add(k, diskwatch.title(st), diskwatch.what(st), "fix", "看怎么办", i["level"])
    if get_config("msg_paused", "0") == "1":
        add("paused", "短信、礼物和论坛暂停着", tr("群里和小手机都发不出去，约会、电话照常"), "resume", "恢复", "bad")
    g = groups()
    if g["cleaning"] and len(g["free"]) <= 2:
        add("pool", f"空闲的房间群只剩 {len(g['free'])} 个" if g["free"] else "没有空闲的房间群了", f"{len(g['cleaning'])} 个群在等人退，确认退光了就能放回去", "pool", "看看这几个群",
            "warn" if g["free"] else "bad")
    elif g["total"] and not g["free"]:
        add("pool", "没有空闲的房间群了", "新的房间开不了。有房间结束，或者再加几个空群就好", "open", "去加群", "bad", page="backup_pool_page")
    for r in rooms_:
        if r["stuck"] and r["wait"]:
            n = "、".join(r["wait"])
            add(f"room:{r['id']}:{'-'.join(map(str, r['wait_ids']))}", f"{n} {round(r['hours'])} 小时没回" if r["started"] else f"R{r['id']} 开了 {round(r['hours'])} 小时还没人写",
                f"{r['kind']} R{r['id']} · {' × '.join(r['who'])}", "remind", "提醒 TA" if len(r["wait"]) == 1 else "提醒他们", room=r["id"])
    if extensions.is_enabled("relations"):
        for which in deadlines.NAG_KINDS:
            at = deadlines.label(which)
            miss = deadlines.missing(which) if at and not deadlines.locked(which) and sheets.enabled(which) else []
            if miss:
                w = deadlines.now_wait(which, now)
                add(f"sheet:{which}", f"{len(miss)} 个人还没交{sheets.KINDS[which]}", f"截止 {at} · " + "、".join(x["name"] for x in miss[:4]) + ("……" if len(miss) > 4 else ""),
                    "nag", f"{w} 分钟后能再催" if w else "催一下", which=which, wait=w, n=len(miss))
        for x in relations.overdue(now)[:3]:
            other = x["b_name"] if x["waiting_on"] == x["a_name"] else x["a_name"]
            add(f"rel:{x['rel_id']}:{x['count']}", f"{x['waiting_on']} 的关系线 {round(x['hours'])} 小时没回", f"和 {other}", "rel", "提醒 TA", rel=x["rel_id"])
    from . import season
    if season.phase() == "ended" and season.role_count():
        add("wrap", f"「{season.latest_ended()['name']}」结束了，还没收尾", "看一眼有没有漏的，存好以后再清空，才能开下一季", "go", "去收尾", go="wrap")
    hide = _snoozed(now)
    out = [t for t in out if t["key"] not in hide]
    out.sort(key=lambda t: t["level"] != "bad")
    return out


# ---------- 今天 ----------

def _hm(text: str) -> float | None:
    try:
        h, m = text.replace('"', "").strip().split(":")
        return int(h) + int(m) / 60 if 0 <= int(h) < 24 and 0 <= int(m) < 60 else None
    except ValueError:
        return None


def _days_to(date: str, now: float) -> int:
    """从今天到 date 还有几天（今天 = 0，过了是负数）。"""
    import datetime
    return (datetime.date.fromisoformat(date) - datetime.date.fromtimestamp(now)).days


def today(now: float | None = None) -> dict:
    from . import extensions, lovemail, overview, season
    now = time.time() if now is None else now
    t = time.localtime(now)
    s = season.running()
    marks = []
    if s and season.current_day() is not None:
        mail = extensions.is_enabled("lovemail") and get_config("lovemail_enabled", "1") != "0"
        at = _hm(get_config("lovemail_delivery_time", "22:00") or "22:00")
        if mail and at is not None:
            marks.append({"at": at, "label": "派送"})
        if season.advances_tonight(t):
            marks.append({"at": 23 + 59 / 60, "label": f"进 D{season.current_day() + 1}"})
    pool = lovemail.pool_all() if extensions.is_enabled("lovemail") else []
    nxt = (season.pick_booking() or next(iter(season.booked()), None)) if season.phase() == "none" else s if season.phase() == "prep" else None
    return {"now": t.tm_hour + t.tm_min / 60, "season": s["name"] if s else "", "phase": season.phase(), "day": season.day_label() if s else "", "n": season.current_day(),
            "next": {"name": nxt["name"], "start": nxt["start_date"], "days": _days_to(nxt["start_date"], now)} if nxt else None,
            "marks": marks, "totals": overview.day_totals(), "letters": len(pool), "letters_to": len({m["to_role_id"] for m in pool}),
            "mail_open": extensions.is_enabled("lovemail") and get_config("lovemail_enabled", "1") != "0"}


# ---------- 玩家 ----------

def people() -> list[dict]:
    """玩家在前、NPC 在后；要处理的在前。"""
    from . import charprofile, overview, roles
    from .formats import qq_needed
    need_qq, out = qq_needed(), []
    with get_conn() as c:
        rows = c.execute("SELECT * FROM roles ORDER BY id").fetchall()
        bound = {r["role_id"] for r in c.execute("SELECT DISTINCT role_id FROM role_groups WHERE COALESCE(group_openid,'')!=''")}
    for r in rows:
        try:
            n = len(overview.todo_items(r))
        except Exception:  # noqa: BLE001
            n = 0
        flag = "还没有个人群" if r["id"] not in bound else "没绑 QQ" if need_qq and not r["is_npc"] and not roles.qqs_of_role(r["id"]) else ""
        out.append({"id": r["id"], "name": r["name"], "short": charprofile.get(r["id"])["short"], "npc": bool(r["is_npc"]), "todo": n, "flag": flag})
    out.sort(key=lambda x: (x["npc"], not x["flag"], -x["todo"]))
    return out


def person(role_id: int) -> dict | None:
    from . import attrs, charprofile, extensions, overview, roles, rpg
    r = roles.get_role(role_id)
    if not r:
        return None
    p = charprofile.get(role_id)
    mine, _t = overview.my_counts(role_id)
    rpg_on = extensions.is_enabled("rpg")
    return {"id": role_id, "name": r["name"], "npc": bool(r["is_npc"]), "line": f"{p['gender']} · {p['age']} 岁" + (f" · {p['look']}" if p["look"] else ""),
            "qqs": len(roles.qqs_of_role(role_id)), "group": any(g["group_openid"] for g in roles.list_groups(role_id)),
            "counts": [{"k": k, "n": n, "max": m} for k, n, m in mine], "todo": overview.todo_items(r)[:8],
            "attrs": [{"k": k, "v": v} for k, v in attrs.list_attrs(role_id)], "rpg": rpg_on,
            "bag": [{"code": x["item_code"], "name": x["name"], "n": x["count"]} for x in rpg.inventory(role_id)] if rpg_on else []}


def goods() -> list[dict]:
    """能发的物品和货币。"""
    from . import rpg
    return [{"code": x["code"], "name": x["name"], "money": x["kind"] == "currency"} for x in sorted(rpg.items(), key=lambda x: x["kind"] != "currency")]


# ---------- 掉线排查 ----------

def diagnose(ip=None) -> dict:
    """一步步查到断在哪：state ok / bad / wait（前一步没好，还查不到）。fix 是这样修。"""
    from . import appstatus, diskwatch, errlog, extensions, outage, qqmanager
    me = current_bot()
    bot = next((b for b in appstatus._bots() if b["id"] == me), None)
    auth, wl = errlog.auth_issue(), errlog.whitelist_issue()
    steps, fix = [{"state": "ok", "title": "服务器开着", "text": "能打开这一页就说明连得上"}, {"state": "ok", "title": "长日bot 在运行", "text": ""}], []
    tight, heads = errlog.memory_tight(), []
    if tight:
        steps.append({"state": "bad", "title": "服务器内存不够", "text": errlog.mem_status_text()})
        fix += [{"text": x + "。"} for x in errlog.MEM_STEPS]
        heads.append("服务器内存不够")
    disk = diskwatch.state()
    if disk:
        heads.append(errlog.DISK_SOURCES[disk])
        steps.append({"state": "bad", "title": heads[-1], "text": diskwatch.status_text() + diskwatch.what(disk)})
        fix += [{"text": x + "。"} for x in diskwatch.steps()]
    on = bool(bot and bot["online"])
    if not bot:
        steps.append({"state": "bad", "title": "这个机器人没有启用", "text": ""})
        fix.append({"text": "到「机器人接入」打开它。", "page": "bots_page", "label": "去机器人接入"})
    elif auth:
        steps.append({"state": "bad", "title": "QQ 拒绝登录", "text": "AppID 或 AppSecret 不对"})
        fix.append({"text": "多半是在 QQ 开放平台重置过 AppSecret。把新的填到「机器人接入」页。", "page": "bots_page", "label": "去改 AppSecret"})
    elif on:
        steps.append({"state": "ok", "title": "连着 QQ", "text": ""})
    else:
        steps.append({"state": "bad", "title": "没连上 QQ", "text": "一分半没有心跳了"})
        fix.append({"text": "先等两分钟看会不会自己连上。还不行，看报错日志最后几条，或者在服务器上重启长日bot。", "page": "dashboard", "anchor": "errors", "label": "看报错日志"})
    addr = (ip or (lambda: ""))() if wl else ""
    steps.append({"state": "wait" if not on else "bad" if wl else "ok", "title": "能发消息" if not wl else "QQ 不让发消息", "text": "服务器的 IP 不在白名单里" if wl else "" if on else "等上一步好"})
    if wl:
        fix.append({"text": "到 QQ 开放平台的「开发设置」，把" + (f" {addr} " if addr else "这台服务器的公网 IP ") + "加进 IP 白名单。加好以后机器人一发出消息就恢复。", "copy": addr,
                    "url": "https://q.qq.com/", "label": "复制 IP，打开开放平台" if addr else "打开开放平台"})
    for _app, link in qqmanager._keys(me):
        why = qqmanager.down_reason(me, link)
        steps.append({"state": "bad" if why else "ok", "title": "QQ 小号" + ("掉线了" if why else "连着"), "text": why})
        if why:
            fix.append({"text": ("掉线备案开着：戏在小手机里接着写。" if outage.enabled() else "") + "去 QQ 客户端那边看看要不要重新扫码。", "page": "qqlink_page", "label": "去看小号"})
    if get_config("phone_enabled", "0") == "1" and extensions.is_enabled("phone"):
        from . import phoneserver
        ok = phoneserver.running()
        steps.append({"state": "ok" if ok else "bad", "title": "小手机" + ("开着" if ok else "没启动"), "text": ""})
        if not ok:
            fix.append({"text": "到「小手机」页看原因，多半是端口被占了。", "page": "phone_page", "label": "去小手机页"})
    broken = [s for s in steps if s["state"] != "ok"]
    return {"ok": not broken, "title": "，".join(heads) if len(broken) == len(heads) else "", "steps": steps, "fix": fix,
            "note": "没腾出地方之前，新写的戏可能记不下来。" if disk == "full" else ""}
