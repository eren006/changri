"""小手机里玩家互相贴的小表情：短信（礼物也算）、点歌、公开播报，每条下面一排「❤️ 2 🌹 1」。
一个人对同一条只贴一个；换一个就替换，再点自己贴的那个就收回。不往 QQ 群发任何东西。
短信上的只有收发两个人看得到，显示「你 / TA」不写名字（匿名短信也不会露出是谁）；点歌和公开播报所有玩家都看得到，写名字。
后台「短信」里的开关 phone_react，每个机器人各管各的（存在机器人自己的库里）。"""
import time

from .db import get_config, get_conn

EMOJIS = ["❤️", "👍", "🥰", "😭", "😮", "🌹"]       # 作者定的六个（不要 😂）
KINDS = ("msg", "song", "pub")
WHO_SHOW = 4                                         # 点歌、公开播报下面最多列几个名字，多了写「等 N 人」


def enabled() -> bool:
    return get_config("phone_react", "1") == "1"


def _visible(c, role_id: int, kind: str, ref: int) -> bool:
    if kind == "msg":
        m = c.execute("SELECT from_role_id, to_role_id FROM messages WHERE id=?", (ref,)).fetchone()
        return bool(m) and role_id in (m["from_role_id"], m["to_role_id"])
    if kind == "song":
        return c.execute("SELECT 1 FROM song_requests WHERE id=?", (ref,)).fetchone() is not None
    if kind == "pub":
        return c.execute("SELECT 1 FROM public_feed WHERE id=?", (ref,)).fetchone() is not None
    return False


def toggle(role_id: int, kind: str, ref: int, emoji: str, now: float | None = None) -> tuple[bool, str]:
    """贴 / 换 / 收回。返回 (成没成, 给玩家看的话)。"""
    if not enabled():
        return False, "贴表情暂时关着"
    if kind not in KINDS or emoji not in EMOJIS:
        return False, "这个表情贴不了，换一个试试"
    with get_conn() as c:
        if not _visible(c, role_id, kind, ref):
            return False, "这一条已经不在了"
        cur = c.execute("SELECT emoji FROM phone_reacts WHERE kind=? AND ref_id=? AND role_id=?", (kind, ref, role_id)).fetchone()
        if cur and cur["emoji"] == emoji:
            c.execute("DELETE FROM phone_reacts WHERE kind=? AND ref_id=? AND role_id=?", (kind, ref, role_id))
            return True, "收回了"
        c.execute("INSERT INTO phone_reacts(kind, ref_id, role_id, emoji, created_ts) VALUES(?,?,?,?,?) "
                  "ON CONFLICT(kind, ref_id, role_id) DO UPDATE SET emoji=excluded.emoji, created_ts=excluded.created_ts",
                  (kind, ref, role_id, emoji, int(now or time.time())))
    return True, "贴上了"


def summary(role_id: int, keys) -> dict:
    """keys = [(kind, ref), ...] → {"kind:ref": {"chips": [{"e", "n", "mine"}], "mine": 我贴的或 "", "who": "甲 ❤️、乙 🌹"}}。
    没人贴的不在里面。短信的 who 留空（只有两个人，不写名字）。"""
    by_kind: dict[str, list[int]] = {}
    for k, r in keys:
        if k in KINDS and r:
            by_kind.setdefault(k, []).append(int(r))
    out: dict = {}
    with get_conn() as c:
        for kind, refs in by_kind.items():
            refs = list(dict.fromkeys(refs))
            for i in range(0, len(refs), 500):
                part = refs[i:i + 500]
                rows = c.execute(f"SELECT p.ref_id, p.role_id, p.emoji, r.name FROM phone_reacts p LEFT JOIN roles r ON r.id=p.role_id "
                                 f"WHERE p.kind=? AND p.ref_id IN ({','.join('?' * len(part))}) ORDER BY p.created_ts, p.role_id", (kind, *part)).fetchall()
                for row in rows:
                    o = out.setdefault(f"{kind}:{row['ref_id']}", {"chips": [], "mine": "", "names": []})
                    chip = next((x for x in o["chips"] if x["e"] == row["emoji"]), None)
                    if not chip:
                        chip = {"e": row["emoji"], "n": 0, "mine": False}
                        o["chips"].append(chip)
                    chip["n"] += 1
                    if row["role_id"] == role_id:
                        chip["mine"] = True
                        o["mine"] = row["emoji"]
                    if kind != "msg":
                        o["names"].append(f"{'你' if row['role_id'] == role_id else (row['name'] or '有人')} {row['emoji']}")
    for o in out.values():
        names = o.pop("names")
        o["who"] = "、".join(names[:WHO_SHOW]) + (f" 等 {len(names)} 人" if len(names) > WHO_SHOW else "")
    return out


def clear(kind: str | None = None) -> None:
    with get_conn() as c:
        if kind:
            c.execute("DELETE FROM phone_reacts WHERE kind=?", (kind,))
        else:
            c.execute("DELETE FROM phone_reacts")
