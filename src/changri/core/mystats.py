"""本场统计（玩家自己发「本场统计」）：本季累计回复段数、字数、平均每段字数、平均回复耗时、最快回复，
以及短信、礼物、约会里互动最多的 3 位对象（收到的和发出的各一份）。"""
from . import arclen
from .db import get_conn
from changri.core.terms import room_kind, tr


def _top(c, sql: str, args: tuple) -> list[tuple[str, int]]:
    return [(r["name"], r["n"]) for r in c.execute(sql, args)]


def data(role_id: int) -> dict:
    """群里那段字（build）和小手机「本场统计」页共用的数字。没有这个角色返回空。"""
    with get_conn() as c:
        me = c.execute("SELECT name FROM roles WHERE id=?", (role_id,)).fetchone()
        if not me:
            return {}
        n_rp, chars = c.execute(                     # 微信不算字数（作者 2026-11-27）
            "SELECT COUNT(*), COALESCE(SUM(l.chars),0) FROM room_lines l JOIN rooms r ON r.id=l.room_id "
            "WHERE l.role_id=? AND l.is_rp=1 AND r.kind!='微信'", (role_id,)).fetchone()
        sec = []
        for kind, label, out_t, in_t in (("sms", "短信", "📤 你最喜欢发短信给：", "📨 最喜欢给你发短信："), ("gift", "礼物", "🎁 你最喜欢送礼给：", "🎀 最喜欢送你礼物：")):
            to = _top(c, "SELECT r.name, COUNT(*) AS n FROM messages m JOIN roles r ON r.id=m.to_role_id WHERE m.kind=? AND m.from_role_id=? AND m.status!='failed' GROUP BY m.to_role_id ORDER BY n DESC, r.id LIMIT 3", (kind, role_id))
            # 收到的按落款算：匿名、自定义署名、化名的写署名，不写真名（不然一看排行就知道是谁）
            fr = _top(c, "SELECT COALESCE(NULLIF(m.sign,''), r.name) AS name, COUNT(*) AS n FROM messages m JOIN roles r ON r.id=m.from_role_id "
                         "WHERE m.kind=? AND m.to_role_id=? AND m.status='sent' GROUP BY 1 ORDER BY n DESC, 1 LIMIT 3", (kind, role_id))
            if to or fr:
                sec.append((label, [(t, v) for t, v in ((in_t, fr), (out_t, to)) if v]))
        mine = _top(c, "SELECT r.name, COUNT(*) AS n FROM rooms x JOIN room_members m ON m.room_id=x.id JOIN roles r ON r.id=m.role_id "
                       "WHERE x.creator_id=? AND m.role_id!=? AND x.kind IN ('约会','电话') AND x.status!='cancelled' GROUP BY m.role_id ORDER BY n DESC, r.id LIMIT 3", (role_id, role_id))
        theirs = _top(c, "SELECT r.name, COUNT(*) AS n FROM rooms x JOIN room_members m ON m.room_id=x.id JOIN roles r ON r.id=x.creator_id "
                         "WHERE m.role_id=? AND x.creator_id!=? AND x.kind IN ('约会','电话') AND x.status!='cancelled' GROUP BY x.creator_id ORDER BY n DESC, r.id LIMIT 3", (role_id, role_id))
        # 心愿：发起人 = wishes.poster_id，摘走的人 = wishes.taker_id（只算已经被摘走的）
        took_mine = _top(c, "SELECT r.name, COUNT(*) AS n FROM wishes w JOIN roles r ON r.id=w.taker_id WHERE w.poster_id=? AND w.status='taken' GROUP BY w.taker_id ORDER BY n DESC, r.id LIMIT 3", (role_id,))
        i_took = _top(c, "SELECT r.name, COUNT(*) AS n FROM wishes w JOIN roles r ON r.id=w.poster_id WHERE w.taker_id=? AND w.status='taken' GROUP BY w.poster_id ORDER BY n DESC, r.id LIMIT 3", (role_id,))
        if mine or theirs:
            sec.append((tr("约会"), [(t, v) for t, v in ((f"📅 最喜欢约你（{tr('约会')}/{tr('电话')}）：", theirs), (f"💌 你最喜欢约（{tr('约会')}/{tr('电话')}）：", mine)) if v]))
    if took_mine or i_took:
        sec.append((tr("心愿"), [(t, v) for t, v in ((f"🌠 最喜欢摘你{tr('心愿')}：", took_mine), (f"✨ 你最喜欢摘谁的{tr('心愿')}：", i_took)) if v]))
    arc = next((p for p in arclen.stats()["people"] if p["id"] == role_id), None)
    return {"name": me["name"], "n_rp": n_rp, "chars": chars, "avg_chars": round(chars / n_rp) if n_rp else 0,
            "avg_min": round(arc["avg"] * 60) if arc else None, "fast_min": max(1, round(arc["fastest"] * 60)) if arc else None, "tops": sec}


def build(role_id: int) -> str:
    d = data(role_id)
    if not d:
        return ""
    if not (d["n_rp"] or d["avg_min"] is not None or d["tops"]):
        return f"📊 【{d['name']}】暂无统计数据，快去参与邀约吧！"
    head = [f"📊 【{d['name']}】统计报告", "【本季累计】", f"🔹 累计回复：{d['n_rp']} 段", f"🔹 累计字数：{d['chars']} 字"]
    if d["n_rp"]:
        head.append(f"🔹 平均每段：{d['avg_chars']} 字")
    if d["avg_min"] is not None:
        head += [f"🔹 平均耗时：{d['avg_min']} 分钟", f"🔹 极限速度：{d['fast_min']} 分钟（最快）"]
    sec = ["\n".join([f"【{label}】"] + [t + "\n" + "\n".join(f"　{i}. {n}（{k}）" for i, (n, k) in enumerate(v, 1)) for t, v in rows]) for label, rows in d["tops"]]
    return "\n".join(head + sec + ["— 以上 —"])


def page(role_id: int) -> dict:
    """小手机「本场统计」页：跟谁来往最多、谁最常找你、你最常找谁，加上写戏的几个数。
    只数看得见是谁的短信、礼物（口径同 overview.interactions）和约会 / 电话；匿名来的只记总数，不猜是谁。"""
    from .overview import interactions
    people = {p["id"]: {"id": p["id"], "name": p["name"], "sms": p["sms_sent"] + p["sms_recv"], "gift": p["gift_sent"] + p["gift_recv"], "date": 0,
                        "out": p["sms_sent"] + p["gift_sent"], "in": p["sms_recv"] + p["gift_recv"]} for p in interactions(role_id)["people"]}
    with get_conn() as c:
        for oid, name, creator, n in c.execute(
                "SELECT r.id, r.name, x.creator_id, COUNT(*) FROM rooms x JOIN room_members a ON a.room_id=x.id AND a.role_id=? "
                "JOIN room_members b ON b.room_id=x.id AND b.role_id!=? JOIN roles r ON r.id=b.role_id "
                "WHERE x.kind IN ('约会','电话') AND x.status!='cancelled' GROUP BY 1, 3", (role_id, role_id)):
            p = people.setdefault(oid, {"id": oid, "name": name, "sms": 0, "gift": 0, "date": 0, "out": 0, "in": 0})
            p["date"] += n
            if creator == role_id:
                p["out"] += n
            elif creator == oid:
                p["in"] += n
        hidden = c.execute("SELECT COUNT(*) FROM messages m JOIN roles r ON r.id=m.from_role_id WHERE m.to_role_id=? AND m.status='sent' "
                           "AND ((m.alias_id IS NULL AND m.sign!='' AND m.sign!=r.name) OR EXISTS(SELECT 1 FROM phone_aliases a "
                           "WHERE a.id=m.alias_id AND a.owner_id=m.from_role_id))", (role_id,)).fetchone()[0]
        n_rp, chars, longest = c.execute("SELECT COUNT(*), COALESCE(SUM(l.chars),0), COALESCE(MAX(l.chars),0) FROM room_lines l JOIN rooms r ON r.id=l.room_id "
                                         "WHERE l.role_id=? AND l.is_rp=1 AND r.kind!='微信'", (role_id,)).fetchone()
        top = c.execute("SELECT r.*, SUM(l.chars) AS n_chars FROM room_lines l JOIN rooms r ON r.id=l.room_id WHERE l.role_id=? AND l.is_rp=1 AND r.kind!='微信' "
                        "GROUP BY r.id ORDER BY n_chars DESC, r.id LIMIT 1", (role_id,)).fetchone()
        mates = [r["name"] for r in c.execute("SELECT r.name FROM room_members m JOIN roles r ON r.id=m.role_id WHERE m.room_id=? AND m.role_id!=? ORDER BY r.id",
                                              (top["id"], role_id))] if top else []
    ps = [p | {"all": p["sms"] + p["gift"] + p["date"]} for p in people.values()]
    ps = sorted((p for p in ps if p["all"]), key=lambda p: (-p["all"], p["id"]))
    arc = next((p for p in arclen.stats()["people"] if p["id"] == role_id), None)
    best = lambda k: max((p for p in ps if p[k]), key=lambda p: (p[k], p["all"]), default=None)  # noqa: E731
    return {"people": ps, "closest": ps[0] if ps else None, "keen": best("in"), "fond": best("out"), "hidden": hidden,
            "n_rp": n_rp, "chars": chars, "longest": longest, "avg_chars": round(chars / n_rp) if n_rp else 0,
            "avg": arclen.fmt(arc["avg"]) if arc else "", "fastest": arclen.fmt(arc["fastest"]) if arc else "",
            "scene": {"room": top["id"], "kind": room_kind(top), "chars": top["n_chars"], "mates": mates} if top else None}
