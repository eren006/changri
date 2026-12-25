"""论坛：发帖、回帖（可引用楼层）、帖子和楼层的赞/踩。署名随便写，真实角色只在后台看得到。"""
import re
import time

from .db import get_conn

SNIP = 30
MAX_LEN = 1000                                            # 帖子、回复最多几个字
CUT_NOTE = f"\n回复太长，只发出了前 {MAX_LEN} 个字，后面的没有发出去。"


def pid(n: int) -> str:
    return f"{n:03d}"


SIGN_RE = re.compile(r"^署名\s*[：:]\s*(\S+)\s*(.*)$", re.S)


def split_sign(text: str, role_name: str) -> tuple[str, str]:
    """群里发帖 / 回复帖子：开头写「署名：路人甲」才算署名，其余全当正文；不写就用角色名。
    以前第一个词就当署名，「发帖 今天 天气好」会署名成「今天」（作者 2026-12-03 改）。"""
    m = SIGN_RE.match((text or "").strip())
    return (m[1], m[2].strip()) if m else (role_name, (text or "").strip())


def sign_problem(sign: str, role_id: int) -> str:
    """署名不能用别的角色的名字（本名、简称、改掉的旧名都算），免得冒充别人；用自己的名字可以（作者 2026-12-03 定）。"""
    from . import roles
    r = roles.get_role_by_name((sign or "").strip())
    if r and r["id"] != role_id:
        return f"「{sign}」是别的角色的名字，不能拿来署名。换一个名字，或者不写署名（不写就用你自己的角色名）。"
    return ""


def _notice(fn: str, *a) -> None:
    """记一条论坛提醒（forumnotice，作者 2026-12-13 要）；记不下来也不能拦住发帖。"""
    try:
        from . import forumnotice
        getattr(forumnotice, fn)(*a)
    except Exception as e:  # noqa: BLE001
        import logging
        logging.getLogger(__name__).warning("[论坛提醒] 记不下来：%s", e)


def new_post(role_id: int, sign: str, content: str, pics=()) -> int:
    """pics：forumimages.prepare 处理好的图，跟帖子一起存。"""
    from . import forumimages
    with get_conn() as c:
        n = c.execute("INSERT INTO posts(role_id, sign, content, created_ts) VALUES(?,?,?,?)", (role_id, sign, content, int(time.time()))).lastrowid
        forumimages.insert(c, n, role_id, pics)
    _notice("on_post", n, role_id, sign, content)              # 正文里 @ 了谁
    return n


def get_post(post_id: int):
    with get_conn() as c:
        return c.execute("SELECT * FROM posts WHERE id=?", (post_id,)).fetchone()


def quote_text(sign: str, content: str) -> str:
    """引用存的是当时抄下来的一小段；删楼层时靠它找回哪些楼引用过（见 delete_floor）。"""
    return f"{sign}：{content[:SNIP]}{'…' if len(content) > SNIP else ''}"


def new_reply(post_id: int, role_id: int, sign: str, content: str, quote_floor: int = 0) -> tuple[bool, str, int]:
    from . import godmode
    closed = godmode.check(role_id, "forum")                 # 上帝模式：全体或个人关了论坛
    if closed:
        return False, closed, 0
    with get_conn() as c:
        if not c.execute("SELECT 1 FROM posts WHERE id=?", (post_id,)).fetchone():
            return False, "没有这个帖子。", 0
        quote = ""
        if quote_floor:
            q = (c.execute("SELECT sign, content FROM posts WHERE id=?", (post_id,)) if quote_floor == 1           # 1 楼是主帖，也能引用
                 else c.execute("SELECT sign, content FROM replies WHERE post_id=? AND floor=?", (post_id, quote_floor))).fetchone()
            if not q:
                return False, f"这个帖子没有第 {quote_floor} 楼。", 0
            quote = quote_text(q["sign"], q["content"])
        floor = (c.execute("SELECT MAX(floor) FROM replies WHERE post_id=?", (post_id,)).fetchone()[0] or 1) + 1   # 1 楼是主帖，回复从 2 楼起
        c.execute("INSERT INTO replies(post_id, floor, role_id, sign, quote, content, created_ts) VALUES(?,?,?,?,?,?,?)",
                  (post_id, floor, role_id, sign, quote, content, int(time.time())))
    _notice("on_reply", post_id, floor, role_id, sign, content, quote_floor)   # 告诉帖子主人、被引用的人、被 @ 的人
    return True, "", floor


def vote(ref: str, role_id: int, val: int) -> tuple[bool, str]:
    """同一个人对同一个目标只能有一票；再投同一边提示已投，投另一边改票。"""
    from . import godmode, windows
    closed = windows.check("forum") or godmode.check(role_id, "forum")      # 发帖、回帖都看开放时段，点赞点踩也要看
    if closed:
        return False, closed
    with get_conn() as c:
        row = c.execute("SELECT val FROM votes WHERE ref=? AND role_id=?", (ref, role_id)).fetchone()
        if row and row["val"] == val:
            return False, "你已经投过这一边了。"
        c.execute("INSERT INTO votes(ref, role_id, val) VALUES(?,?,?) ON CONFLICT(ref, role_id) DO UPDATE SET val=excluded.val", (ref, role_id, val))
    if val > 0:
        _notice("on_like", ref, role_id)                        # 被赞的人攒一会儿收一条；点踩不提醒
    return True, ""


def reply_id(post_id: int, floor: int) -> int | None:
    with get_conn() as c:
        r = c.execute("SELECT id FROM replies WHERE post_id=? AND floor=?", (post_id, floor)).fetchone()
    return r["id"] if r else None


def tally(ref: str) -> tuple[int, int]:
    with get_conn() as c:
        r = c.execute("SELECT COALESCE(SUM(val=1),0) up, COALESCE(SUM(val=-1),0) down FROM votes WHERE ref=?", (ref,)).fetchone()
    return r["up"], r["down"]


def list_posts(limit: int = 30) -> list:
    with get_conn() as c:
        return c.execute("SELECT p.*, (SELECT COUNT(*) FROM replies WHERE post_id=p.id) AS n, "
                         "COALESCE((SELECT MAX(created_ts) FROM replies WHERE post_id=p.id), p.created_ts) AS last_ts "
                         "FROM posts p ORDER BY p.id DESC LIMIT ?", (limit,)).fetchall()


def last_sign(role_id: int) -> str:
    """这个角色上一次发帖 / 回帖用的署名（小手机自动填上，免得忘填用了真名，作者 2026-12-03 要）。删掉的楼不算。"""
    with get_conn() as c:
        r = c.execute("SELECT sign FROM (SELECT sign, created_ts FROM posts WHERE role_id=? UNION ALL "
                      "SELECT sign, created_ts FROM replies WHERE role_id=? AND sign!='—') ORDER BY created_ts DESC LIMIT 1",
                      (role_id, role_id)).fetchone()
    return r["sign"] if r else ""


def list_page(page: int = 1, per: int = 10) -> tuple[list, int]:
    """群里「看帖」列表：一页 per 条（以前一次 30 条、30 个按钮，一屏装不下，作者 2026-12-03 改）。
    每条带回复数和最后回复时间 last_ts（没人回就是发帖时间）。返回 (这一页, 一共几页)。"""
    with get_conn() as c:
        total = c.execute("SELECT COUNT(*) FROM posts").fetchone()[0]
        pages = max(1, -(-total // per))
        page = min(max(1, page), pages)
        rows = c.execute("SELECT p.*, (SELECT COUNT(*) FROM replies WHERE post_id=p.id) AS n, "
                         "COALESCE((SELECT MAX(created_ts) FROM replies WHERE post_id=p.id), p.created_ts) AS last_ts "
                         "FROM posts p ORDER BY p.id DESC LIMIT ? OFFSET ?", (per, (page - 1) * per)).fetchall()
    return rows, pages


def when(ts: int, now: float | None = None) -> str:
    """给玩家看的时间：刚刚 / 5 分钟前 / 14:05 / 昨天 14:05 / 12-01 14:05。"""
    if not ts:
        return ""
    now = time.time() if now is None else now
    d = now - ts
    if d < 60:
        return "刚刚"
    if d < 3600:
        return f"{int(d // 60)} 分钟前"
    t, n = time.localtime(ts), time.localtime(now)
    hm = time.strftime("%H:%M", t)
    if t[:3] == n[:3]:
        return hm
    if time.localtime(now - 86400)[:3] == t[:3]:
        return f"昨天 {hm}"
    return time.strftime("%m-%d %H:%M", t)


def thread(post_id: int) -> tuple | None:
    p = get_post(post_id)
    if not p:
        return None
    with get_conn() as c:
        rs = c.execute("SELECT * FROM replies WHERE post_id=? ORDER BY floor", (post_id,)).fetchall()
    return p, rs


def parse_post_ref(text: str) -> int | None:
    """贴号：001、1、#1、[1] 都认（写法跟全部编号一样，textutil.parse_id）。"""
    from .textutil import parse_id
    n = parse_id(text)
    return n if n and n < 10 ** 6 else None


def delete_post(post_id: int) -> bool:
    with get_conn() as c:
        rids = [r["id"] for r in c.execute("SELECT id FROM replies WHERE post_id=?", (post_id,))]
        n = c.execute("DELETE FROM posts WHERE id=?", (post_id,)).rowcount
        c.execute("DELETE FROM votes WHERE ref=?", (f"p{post_id}",))
        c.execute("DELETE FROM forum_images WHERE post_id=?", (post_id,))
        for rid in rids:
            c.execute("DELETE FROM votes WHERE ref=?", (f"r{rid}",))
    return n > 0


def delete_floor(post_id: int, floor: int) -> bool:
    """楼层号保留（别的楼的引用和编号不乱），内容换成占位。"""
    if floor < 2:
        return False
    with get_conn() as c:
        r = c.execute("SELECT id, sign, content FROM replies WHERE post_id=? AND floor=?", (post_id, floor)).fetchone()
        if not r:
            return False
        c.execute("UPDATE replies SET content='该楼层已被删除', quote='', sign='—' WHERE id=?", (r["id"],))
        c.execute("UPDATE replies SET quote=? WHERE post_id=? AND floor>? AND quote=?",       # 引用过这一楼的地方也不再露原话（作者 2026-12-03）
                  (f"{floor} 楼（该楼层已被删除）", post_id, floor, quote_text(r["sign"], r["content"])))
        c.execute("DELETE FROM votes WHERE ref=?", (f"r{r['id']}",))
    return True
