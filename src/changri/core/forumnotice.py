"""论坛提醒：有人在帖子里 @ 了你、回了你的帖、引用了你的楼、赞了你，发到你的个人群（作者 2026-12-13 要）。

- 先记进 forum_notices（发件箱），由 plugins/forum.py 的定时任务发出去；群里发帖和小手机发帖走同一套（core/forum.py 里调）。
- @ 要写角色的本名、简称或改掉的旧名（roles.get_role_by_name），「@波菲里奥你好」这种不空格的也认。NPC 不提醒。
- 自己 @ 自己、回自己的帖、赞自己不提醒；同一条回复里一个人只收一条（@ > 引用 > 回帖）。
- 赞不记名，只说几个赞；一个人第一次收到赞以后等 LIKE_WAIT 秒，这段时间里的赞合成一条发，不刷屏。点踩不提醒。
- 署名照常匿名：提醒里只写发帖人的署名，不写真名。
- 后台「论坛」设置里两个开关：forum_notify（@、回帖、引用）、forum_notify_like（点赞）。
"""
import re
import time

from .db import get_config, get_conn

LIKE_WAIT = 5 * 60          # 赞攒多久合成一条
STALE = 6 * 3600            # 放了这么久还没发出去（比如机器人一直没连上），就不发了
SNIP = 60
MENTION_MAX = 16            # @ 后面最多看几个字找名字

_AT_RE = re.compile(r"[@＠]([^\s@＠，。！？、；：,.!?;:（）()「」『』【】\[\]“”\"'《》<>…~～]+)")


def on(kind: str) -> bool:
    key = "forum_notify_like" if kind == "like" else "forum_notify"
    return get_config(key, "1") != "0"


def mentions(text: str) -> list[int]:
    """正文里 @ 到的角色 id（按出现顺序，不重复，不含 NPC）。@ 后面的字从长到短试，「@波菲里奥你好」也能认出波菲里奥。"""
    from . import roles
    out: list[int] = []
    for m in _AT_RE.finditer(text or ""):
        word = m[1][:MENTION_MAX]
        for n in range(len(word), 0, -1):
            r = roles.get_role_by_name(word[:n])
            if r:
                if not r["is_npc"] and r["id"] not in out:
                    out.append(r["id"])
                break
    return out


def _snip(text: str) -> str:
    t = " ".join((text or "").split())
    return t[:SNIP] + ("…" if len(t) > SNIP else "")


def _add(c, role_id: int, kind: str, post_id: int, floor: int = 1, from_floor: int = 1, sign: str = "", snippet: str = "",
         ref: str = "", voter_id: int = 0) -> None:
    c.execute("INSERT INTO forum_notices(role_id, kind, post_id, floor, from_floor, sign, snippet, ref, voter_id, created_ts) "
              "VALUES(?,?,?,?,?,?,?,?,?,?)", (role_id, kind, post_id, floor, from_floor, sign, snippet, ref, voter_id, int(time.time())))


def on_post(post_id: int, author_id: int, sign: str, content: str) -> None:
    """新帖：只看 @。"""
    if not on("at"):
        return
    with get_conn() as c:
        for rid in mentions(content):
            if rid != author_id:
                _add(c, rid, "at", post_id, 1, 1, sign, _snip(content))


def on_reply(post_id: int, floor: int, author_id: int, sign: str, content: str, quote_floor: int = 0) -> None:
    """新回复：@ 到的人、被引用那一楼的人、帖子主人，一人一条。"""
    if not on("reply"):
        return
    want: dict[int, tuple[str, int]] = {}
    for rid in mentions(content):
        want.setdefault(rid, ("at", 1))
    with get_conn() as c:
        if quote_floor:
            q = (c.execute("SELECT role_id FROM posts WHERE id=?", (post_id,)) if quote_floor == 1
                 else c.execute("SELECT role_id FROM replies WHERE post_id=? AND floor=?", (post_id, quote_floor))).fetchone()
            if q:
                want.setdefault(q["role_id"], ("quote", quote_floor))
        p = c.execute("SELECT role_id FROM posts WHERE id=?", (post_id,)).fetchone()
        if p:
            want.setdefault(p["role_id"], ("reply", 1))
        for rid, (kind, target) in want.items():
            if rid != author_id:
                _add(c, rid, kind, post_id, target, floor, sign, _snip(content))


def on_like(ref: str, voter_id: int) -> None:
    """点赞（ref = p贴号 / r回复id）。同一个人赞同一处只记一次，改成踩再改回赞也不重复提醒。"""
    if not on("like"):
        return
    with get_conn() as c:
        if ref.startswith("p"):
            row = c.execute("SELECT id AS post_id, 1 AS floor, role_id FROM posts WHERE id=?", (int(ref[1:]),)).fetchone()
        else:
            row = c.execute("SELECT post_id, floor, role_id FROM replies WHERE id=?", (int(ref[1:]),)).fetchone()
        if not row or row["role_id"] == voter_id:
            return
        if c.execute("SELECT 1 FROM forum_notices WHERE kind='like' AND ref=? AND voter_id=?", (ref, voter_id)).fetchone():
            return
        _add(c, row["role_id"], "like", row["post_id"], row["floor"], ref=ref, voter_id=voter_id)


# ---------- 发出去 ----------

def _alive(c, post_id: int, floor: int) -> bool:
    """帖子、楼层还在（删了的楼内容换成占位、署名是「—」）。"""
    if not c.execute("SELECT 1 FROM posts WHERE id=?", (post_id,)).fetchone():
        return False
    if floor <= 1:
        return True
    r = c.execute("SELECT sign FROM replies WHERE post_id=? AND floor=?", (post_id, floor)).fetchone()
    return bool(r) and r["sign"] != "—"


def _where(post_id: int, floor: int) -> str:
    from .forum import pid
    return f"帖子 #{pid(post_id)}" + (f" 的 {floor} 楼" if floor > 1 else "")


def text_for(n) -> tuple[str, list]:
    """一条 @ / 回帖 / 引用提醒的文字和按钮。"""
    from .buttons import Btn
    from .forum import pid
    n3 = pid(n["post_id"])
    head = {"at": "📣 有人在论坛提到了你",
            "reply": f"💬 你的帖子 #{n3} 有新回复",
            "quote": f"💬 有人在帖子 #{n3} 里引用了你的" + (f" {n['floor']} 楼" if n["floor"] > 1 else "主帖")}[n["kind"]]
    at = (f"{n['from_floor']} 楼" if n["from_floor"] > 1 else "主帖") if n["kind"] != "at" else _where(n["post_id"], n["from_floor"])
    text = f"{head}\n{at}，署名「{n['sign']}」：\n「{n['snippet']}」\n发「看帖 {n3}」可以看全文。"
    reply = f"回帖 {n3} 引用{n['from_floor']} " if n["from_floor"] > 1 else f"回帖 {n3} "
    return text, [Btn("看帖", f"看帖 {n3}"), Btn("回复", reply, enter=False, style="secondary")]


def like_text(rows) -> tuple[str, list]:
    """一个人攒下来的赞合成一条：一共几个，各是哪个帖子、哪一楼。"""
    from .buttons import Btn
    from .forum import pid
    per: dict[tuple[int, int], set] = {}
    for r in rows:
        per.setdefault((r["post_id"], r["floor"]), set()).add(r["voter_id"])
    total = sum(len(v) for v in per.values())
    if len(per) == 1:
        (p, f), = per
        text = (f"👍 你在帖子 #{pid(p)} 的 {f} 楼收到了 {total} 个赞。" if f > 1 else f"👍 你的帖子 #{pid(p)} 收到了 {total} 个赞。")
    else:
        text = f"👍 你在论坛收到了 {total} 个赞：\n" + "\n".join(f"· {_where(p, f)}：{len(v)} 个" for (p, f), v in per.items())
    text += "\n赞是不记名的，看不到是谁点的。"
    posts = list(dict.fromkeys(p for p, _ in per))[:3]
    return text, [Btn(f"看帖 #{pid(p)}", f"看帖 {pid(p)}") for p in posts]


def _mark(ids: list[int], status: str, error: str = "") -> None:
    if not ids:
        return
    with get_conn() as c:
        c.execute(f"UPDATE forum_notices SET status=?, sent_ts=?, error=? WHERE id IN ({','.join('?' * len(ids))})",
                  (status, int(time.time()), error, *ids))


async def push_pending(send, limit: int = 30) -> int:
    """定时任务调：把攒着的提醒发到个人群。返回发出去几条。"""
    from . import messaging
    now = int(time.time())
    with get_conn() as c:
        rows = c.execute("SELECT * FROM forum_notices WHERE status='pending' ORDER BY id").fetchall()
        alive = {r["id"]: _alive(c, r["post_id"], r["floor"]) and (r["kind"] == "like" or _alive(c, r["post_id"], r["from_floor"]))
                 for r in rows}
    drop = [r["id"] for r in rows if not alive[r["id"]] or now - r["created_ts"] > STALE]
    _mark(drop, "dropped")
    rows = [r for r in rows if r["id"] not in drop]

    jobs: list[tuple[int, list[int], str, list]] = []          # (角色, 这一条包含的提醒, 文字, 按钮)
    for r in rows:
        if r["kind"] != "like":
            jobs.append((r["role_id"], [r["id"]], *text_for(r)))
    likes: dict[int, list] = {}
    for r in rows:
        if r["kind"] == "like":
            likes.setdefault(r["role_id"], []).append(r)
    for rid, rs in likes.items():
        if now - min(r["created_ts"] for r in rs) >= LIKE_WAIT:
            jobs.append((rid, [r["id"] for r in rs], *like_text(rs)))

    n = 0
    for rid, ids, text, btns in jobs[:limit]:
        try:
            ok, why = await messaging.push_to_role(rid, text, send, True, btns)
        except Exception as e:  # noqa: BLE001
            ok, why = False, str(e)[:80]
        _mark(ids, "sent" if ok else "failed", "" if ok else why)
        n += ok
    return n
