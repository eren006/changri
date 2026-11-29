"""亲友给对白、戏录点爱心、送玫瑰、写评论、留话。对话的另一方、别的玩家、管理员代看都看不到，也不发到 QQ 群。
爱心、玫瑰、评论：手机的主人看得到；同一位玩家的亲友之间默认也互相看得到，主人可以关（phoneshare.shared）。留话只有主人看得到。
亲友第一次输亲友码时写一个称呼，得到自己的专属码 = 亲友码 + 3 位（只加 1 位的话，别的亲友试几次就能冒充）；
以后在哪台手机输专属码都认得出是同一位。重置亲友码，专属码跟着换，点过的、写过的都还在。"""
import re
import secrets
import time

from .db import get_conn

NAME_MAX = 8
ROSE_PER_ITEM, ROSE_PER_DAY = 9, 30            # 一位亲友：同一句最多送几朵、一天最多送几朵
NOTE_MAX, TALK_MAX, NOTE_PER_ITEM, NOTE_PER_DAY = 60, 300, 5, 50   # 评论：最多几个字；一位亲友同一句最多几条、一天最多几条
ROWS_PER_DAY = 2000                             # 一部手机一天最多新收多少条（防刷）
FANS_MAX, SUFFIX_LEN = 50, 3
THREAD = "亲友"
FAN_RE = re.compile(r"^[0-9a-f]{32}$")


def clean_name(s: str) -> str:
    return re.sub(r"\s+", " ", re.sub("[\x00-\x1f\x7f\u200b-\u200f\u2028-\u202e\u2060-\u2069\ufeff]", "", s or "")).strip()[:NAME_MAX]


def join(role_id: int, name: str, now: float | None = None) -> tuple[dict | None, str]:
    """新来一位亲友。返回（这位亲友, 错误）。称呼在这部手机里不能重。违禁词由调用的页面先查。"""
    from .phonecodes import ALPHABET
    name, now = clean_name(name), int(now or time.time())
    if not name:
        return None, "写个称呼再进来。"
    with get_conn() as c:
        c.execute("BEGIN IMMEDIATE")
        have = c.execute("SELECT name, suffix FROM phone_fans WHERE role_id=?", (role_id,)).fetchall()
        if any(x["name"].casefold() == name.casefold() for x in have):
            return None, f"已经有一位「{name}」了：是你的话，输你自己的专属码进来；不是的话换个称呼。"
        if len(have) >= FANS_MAX:
            return None, f"这部手机最多 {FANS_MAX} 位亲友，已经满了。"
        used = {x["suffix"] for x in have}
        while (suf := "".join(secrets.choice(ALPHABET) for _ in range(SUFFIX_LEN))) in used:
            pass
        f = {"fan": secrets.token_hex(16), "name": name, "suffix": suf, "role_id": role_id}
        c.execute("INSERT INTO phone_fans(fan,role_id,name,suffix,ts,last_ts) VALUES (?,?,?,?,?,?)", (f["fan"], role_id, name, suf, now, now))
    return f, ""


def get(role_id: int, fan: str) -> dict | None:
    if not FAN_RE.match(fan or ""):
        return None
    with get_conn() as c:
        r = c.execute("SELECT * FROM phone_fans WHERE fan=? AND role_id=?", (fan, role_id)).fetchone()
    return dict(r) if r else None


def by_suffix(role_id: int, suffix: str) -> dict | None:
    with get_conn() as c:
        r = c.execute("SELECT * FROM phone_fans WHERE role_id=? AND suffix=?", (role_id, suffix)).fetchone()
    return dict(r) if r else None


def seen(fan: str, now: float | None = None) -> None:
    now = int(now or time.time())
    with get_conn() as c:
        c.execute("UPDATE phone_fans SET last_ts=? WHERE fan=? AND last_ts<?", (now, fan, now - 600))


def fans(role_id: int) -> list[dict]:
    with get_conn() as c:
        return [dict(r) for r in c.execute("SELECT * FROM phone_fans WHERE role_id=? ORDER BY ts", (role_id,))]


def remove(role_id: int, suffix: str) -> bool:
    """移除：TA 马上看不了，点过的、写过的一起删掉。"""
    f = by_suffix(role_id, suffix)
    if not f:
        return False
    with get_conn() as c:
        for t in ("phone_fans", "phone_cheers", "phone_cheer_notes", "phone_cheer_day"):
            c.execute(f"DELETE FROM {t} WHERE role_id=? AND fan=?", (role_id, f["fan"]))
    return True


def target_ok(role_id: int, kind: str, ref: int) -> bool:
    """这一句是不是亲友在这部手机里真能看到的：短信对话（不含化名）、自己参加过的房间的戏文。"""
    from . import phoneview
    with get_conn() as c:
        if kind == "line":
            return c.execute("SELECT 1 FROM room_lines l JOIN room_members m ON m.room_id=l.room_id WHERE l.id=? AND m.role_id=? LIMIT 1", (ref, role_id)).fetchone() is not None
        if kind != "msg":
            return False
        m = c.execute("SELECT * FROM messages WHERE id=?", (ref,)).fetchone()
    if not m or role_id not in (m["from_role_id"], m["to_role_id"]):
        return False
    k = phoneview.key_of(m, role_id, *phoneview._names())
    if not k:
        return False
    shown = phoneview.thread_messages(role_id, k[1]) if k[0] == "r" else phoneview.sign_messages(role_id, k[1])
    return any(x["id"] == ref for x in shown)


def cheer(role_id: int, fan: str, name: str, kind: str, ref: int, what: str, now: float | None = None) -> tuple[bool, str, dict]:
    """heart 点 / 取消爱心；rose 送一朵。返回（成没成, 提示, 这位亲友在这一句上的 {heart, rose}）。"""
    now = int(now or time.time())
    day = time.strftime("%Y-%m-%d", time.localtime(now))
    if not FAN_RE.match(fan or "") or what not in ("heart", "rose") or not target_ok(role_id, kind, ref):
        return False, "这一句不在这里了，刷新看看。", {}
    with get_conn() as c:
        c.execute("BEGIN IMMEDIATE")
        r = c.execute("SELECT heart, rose FROM phone_cheers WHERE role_id=? AND kind=? AND ref_id=? AND fan=?", (role_id, kind, ref, fan)).fetchone()
        heart, rose = (r["heart"], r["rose"]) if r else (0, 0)
        me = {"heart": heart, "rose": rose}
        if not r and c.execute("SELECT COUNT(*) FROM phone_cheers WHERE role_id=? AND ts>=?", (role_id, now - 86400)).fetchone()[0] >= ROWS_PER_DAY:
            return False, "今天收到的太多啦，明天再来。", me
        if what == "heart":
            heart = 0 if heart else 1
        else:
            if rose >= ROSE_PER_ITEM:
                return False, f"这一句已经送了 {ROSE_PER_ITEM} 朵啦。", me
            d = c.execute("SELECT rose FROM phone_cheer_day WHERE role_id=? AND fan=? AND day=?", (role_id, fan, day)).fetchone()
            if d and d["rose"] >= ROSE_PER_DAY:
                return False, f"今天的 {ROSE_PER_DAY} 朵玫瑰送完啦，明天再来。", me
            c.execute("INSERT INTO phone_cheer_day VALUES (?,?,?,1) ON CONFLICT(role_id,fan,day) DO UPDATE SET rose=rose+1", (role_id, fan, day))
            rose += 1
        if heart or rose:
            c.execute("INSERT INTO phone_cheers(role_id,kind,ref_id,fan,name,heart,rose,ts) VALUES (?,?,?,?,?,?,?,?) "
                      "ON CONFLICT(role_id,kind,ref_id,fan) DO UPDATE SET heart=excluded.heart, rose=excluded.rose, name=excluded.name, ts=excluded.ts",
                      (role_id, kind, ref, fan, name, heart, rose, now))
        else:
            c.execute("DELETE FROM phone_cheers WHERE role_id=? AND kind=? AND ref_id=? AND fan=?", (role_id, kind, ref, fan))
    return True, "", {"heart": heart, "rose": rose}


def rename(role_id: int, fan: str, name: str) -> str:
    """改称呼。返回空串或不能改的原因。"""
    name = clean_name(name)
    if not name:
        return "称呼不能空着。"
    with get_conn() as c:
        if any(r["name"].casefold() == name.casefold() for r in c.execute("SELECT name FROM phone_fans WHERE role_id=? AND fan<>?", (role_id, fan))):
            return f"已经有一位「{name}」了，换一个。"
        for t in ("phone_fans", "phone_cheers", "phone_cheer_notes"):
            c.execute(f"UPDATE {t} SET name=? WHERE role_id=? AND fan=?", (name, role_id, fan))
    return ""


def comment(role_id: int, fan: str, name: str, kind: str, ref: int, text: str, now: float | None = None) -> tuple[bool, str, dict]:
    """写一条评论。返回（成没成, 提示, 这一条 {id, text}）。违禁词、暂停通讯由调用的页面先查。"""
    now = int(now or time.time())
    text = re.sub(r"\s+", " ", re.sub("[\x00-\x08\x0b-\x1f\x7f\u200b-\u200f\u2028-\u202e\u2060-\u2069\ufeff]", "", text or "")).strip()
    if not text:
        return False, "写点什么再发。", {}
    top, what = (TALK_MAX, "一次") if kind == "talk" else (NOTE_MAX, "评论")
    if len(text) > top:
        return False, f"{what}最多 {top} 个字。", {}
    if not FAN_RE.match(fan or "") or not (ref == 0 if kind == "talk" else target_ok(role_id, kind, ref)):
        return False, "这一句不在这里了，刷新看看。", {}
    with get_conn() as c:
        c.execute("BEGIN IMMEDIATE")
        n = lambda sql, *a: c.execute("SELECT COUNT(*) FROM phone_cheer_notes WHERE role_id=? " + sql, (role_id, *a)).fetchone()[0]  # noqa: E731
        if kind != "talk" and n("AND kind=? AND ref_id=? AND fan=?", kind, ref, fan) >= NOTE_PER_ITEM:
            return False, f"这一句你已经写了 {NOTE_PER_ITEM} 条啦。", {}
        if n("AND fan=? AND ts>=?", fan, now - 86400) >= NOTE_PER_DAY or n("AND ts>=?", now - 86400) >= ROWS_PER_DAY:
            return False, "今天写得太多啦，明天再来。", {}
        nid = c.execute("INSERT INTO phone_cheer_notes(role_id,kind,ref_id,fan,name,text,ts) VALUES (?,?,?,?,?,?,?)", (role_id, kind, ref, fan, name, text, now)).lastrowid
    return True, "", {"id": nid, "text": text}


def delete_note(role_id: int, nid: int, fan: str | None = None) -> bool:
    """本人（fan=None）能删自己手机里的任何一条；亲友只能删自己写的。"""
    with get_conn() as c:
        if fan is None:
            return c.execute("DELETE FROM phone_cheer_notes WHERE id=? AND role_id=?", (nid, role_id)).rowcount > 0
        return bool(FAN_RE.match(fan)) and c.execute("DELETE FROM phone_cheer_notes WHERE id=? AND role_id=? AND fan=?", (nid, role_id, fan)).rowcount > 0


def _add_notes(out: dict, rows) -> dict:
    for r in rows:
        t = out.setdefault(r["ref_id"], {"heart": 0, "rose": 0, "who": []})
        t.setdefault("notes", []).append({"id": r["id"], "name": r["name"] or "一位亲友", "text": r["text"], "time": time.strftime("%m-%d %H:%M", time.localtime(r["ts"]))})
    return out


def mine(role_id: int, fan: str, kind: str) -> dict[int, dict]:
    """亲友自己点过的：{句子 id: {heart, rose}}。"""
    if not FAN_RE.match(fan or ""):
        return {}
    with get_conn() as c:
        out = {r["ref_id"]: {"heart": r["heart"], "rose": r["rose"]} for r in
               c.execute("SELECT ref_id, heart, rose FROM phone_cheers WHERE role_id=? AND fan=? AND kind=?", (role_id, fan, kind))}
        return _add_notes(out, c.execute("SELECT * FROM phone_cheer_notes WHERE role_id=? AND fan=? AND kind=? ORDER BY id", (role_id, fan, kind)))


def for_fan(role_id: int, fan: str, kind: str, shared: bool) -> dict[int, dict]:
    """给亲友看：{句子 id: {heart, rose 自己的, hearts, roses, who 大家的, notes}}。没开互相看就只有自己的。"""
    me = mine(role_id, fan, kind)
    if not shared:
        return {k: {**v, "hearts": v["heart"], "roses": v["rose"], "who": [], "notes": [{**n, "mine": True} for n in v.get("notes", [])]} for k, v in me.items()}
    own = {n["id"] for v in me.values() for n in v.get("notes", [])}
    out = {}
    for k, t in totals(role_id, kind).items():
        m = me.get(k, {})
        out[k] = {"heart": m.get("heart", 0), "rose": m.get("rose", 0), "hearts": t["heart"], "roses": t["rose"], "who": t["who"],
                  "notes": [{**n, "mine": n["id"] in own} for n in t.get("notes", [])]}
    return out


def counts(role_id: int, kind: str, ref: int) -> dict:
    with get_conn() as c:
        r = c.execute("SELECT COALESCE(SUM(heart),0) h, COALESCE(SUM(rose),0) r FROM phone_cheers WHERE role_id=? AND kind=? AND ref_id=?", (role_id, kind, ref)).fetchone()
    return {"hearts": r["h"], "roses": r["r"]}


def totals(role_id: int, kind: str) -> dict[int, dict]:
    """给本人看：{句子 id: {heart, rose, who}}。"""
    out: dict[int, dict] = {}
    with get_conn() as c:
        for r in c.execute("SELECT ref_id, name, heart, rose FROM phone_cheers WHERE role_id=? AND kind=? ORDER BY id", (role_id, kind)):
            t = out.setdefault(r["ref_id"], {"heart": 0, "rose": 0, "who": []})
            t["heart"] += r["heart"]; t["rose"] += r["rose"]
            n = r["name"] or "一位亲友"
            if n not in t["who"] and len(t["who"]) < 20:
                t["who"].append(n)
        return _add_notes(out, c.execute("SELECT * FROM phone_cheer_notes WHERE role_id=? AND kind=? ORDER BY id", (role_id, kind)))


_ALIVE = ("((kind='msg' AND EXISTS(SELECT 1 FROM messages m WHERE m.id=p.ref_id)) OR "
          "(kind='line' AND EXISTS(SELECT 1 FROM room_lines l WHERE l.id=p.ref_id)))")


def summary(role_id: int) -> dict:
    """给本人看的合计，句子已经撤回、删掉的不算。"""
    with get_conn() as c:
        r = c.execute(f"SELECT COALESCE(SUM(heart),0) h, COALESCE(SUM(rose),0) r FROM phone_cheers p WHERE role_id=? AND {_ALIVE}", (role_id,)).fetchone()
        n = c.execute(f"SELECT COUNT(*) FROM phone_cheer_notes p WHERE role_id=? AND {_ALIVE}", (role_id,)).fetchone()[0]
        tk = c.execute("SELECT COUNT(*) FROM phone_cheer_notes WHERE role_id=? AND kind='talk'", (role_id,)).fetchone()[0]
        f = c.execute("SELECT COUNT(*) FROM (SELECT fan FROM phone_cheers WHERE role_id=? UNION SELECT fan FROM phone_cheer_notes WHERE role_id=?)", (role_id, role_id)).fetchone()[0]
    return {"heart": r["h"], "rose": r["r"], "notes": n, "talks": tk, "fans": f if r["h"] or r["r"] or n or tk else 0}


def feed(role_id: int, n: int = 200, fan: str = "") -> list[dict]:
    """「亲友」会话：谁给哪一句点了什么、写了什么、留了什么话，旧的在前。写了 fan 就只要这一位自己的（给亲友自己看）。句子撤回了、删掉了的不列。"""
    from . import phoneview, roomlog
    out, names = [], phoneview._names()
    with get_conn() as c:
        rows = c.execute("SELECT kind, ref_id, name, heart, rose, '' AS note, 0 AS nid, ts FROM phone_cheers WHERE role_id=?1 AND (?2='' OR fan=?2) UNION ALL "
                         "SELECT kind, ref_id, name, 0, 0, text, id, ts FROM phone_cheer_notes WHERE role_id=?1 AND (?2='' OR fan=?2) ORDER BY ts DESC, nid DESC LIMIT ?3", (role_id, fan, n)).fetchall()
        for p in rows:
            who, x = p["name"] or "一位亲友", {"ts": p["ts"], "id": p["ref_id"], "nid": p["nid"]}
            if p["kind"] == "talk":
                out.append({**x, "kind": "talk", "target": 0, "where": "", "who": who, "heart": 0, "rose": 0, "note": p["note"], "quote": "", "text": f"{who}：{p['note']}"})
                continue
            if p["kind"] == "msg":
                m = c.execute("SELECT * FROM messages WHERE id=? AND error!='已撤回'", (p["ref_id"],)).fetchone()
                k = phoneview.key_of(m, role_id, *names) if m else None
                if not k:
                    continue
                said, t = names[0].get(m["from_role_id"], "?") if m["from_role_id"] == role_id or k[0] == "r" else k[1], phoneview.text_of(m, role_id) or m["title"] or "［图片］"
                if m["from_role_id"] != role_id:                    # 按落款认人：别把匿名信背后的人写出来
                    said = names[0].get(k[1], "?") if k[0] == "r" else k[1]
                x.update(kind=k[0], target=k[1], where="")
            else:
                li = c.execute("SELECT * FROM room_lines WHERE id=?", (p["ref_id"],)).fetchone()
                if not li:
                    continue
                said, t = li["name"], roomlog.body_of(li["name"], li["text"])
                x.update(kind="line", target=li["room_id"], where=f"R{li['room_id']} 戏录")
            did = []
            if p["heart"]:
                did.append("点了爱心")
            if p["rose"]:
                did.append(f"送了 {p['rose']} 朵玫瑰")
            t = re.sub(r"\s+", " ", t).strip()
            x.update(who=who, heart=p["heart"], rose=p["rose"], note=p["note"], quote=f"{said}：{t[:40]}{'…' if len(t) > 40 else ''}",
                     text=f"{who} 评论了：{p['note']}" if p["note"] else f"{who} {'，'.join(did)}")
            out.append(x)
    return out[::-1]


def unread(role_id: int, since: int) -> tuple[int, int]:
    """（几条新的, 最新一条的时间）"""
    rows = [x["ts"] for x in feed(role_id) if x["ts"] > since]
    return len(rows), max(rows, default=0)
