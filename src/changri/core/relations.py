"""关系线：一对角色一条，双方轮流追加「细节」；发起人有额度，单条/总字数/段数有上限；可确认完成、可撤回自己发的细节。
规则和上限对齐长日系统的默认值（都能在设置平台改）。
"""
import time

from .db import get_config, get_conn, get_int


def enabled() -> bool:
    return get_config("rel_enabled", "1") != "0"


def closed_note() -> str:
    """关系线开关关着，或者过了关系线截止时间（core/deadlines.py）：全部锁定、只能看，返回给玩家的说明；能写返回空。
    拉线、闲谈、记时间点、改、删、撤回、确认都不行（作者定，2026-11-22）。管理员在后台删线不受影响。"""
    from . import deadlines
    if not enabled():                               # 后台「关系线开关」关着：跟截止一样只能看
        return "关系线现在关着，暂时不能拉线、写、改或撤回，已有的照样能看。"
    if not deadlines.locked("rel"):                 # 没到点，或者管理员按了「重新开放关系线」
        return ""
    return f"关系线已于 {deadlines.label('rel')} 截止，现在只能看，不能再写、改或撤回。"


def _pair(a: int, b: int) -> tuple[int, int]:
    return (a, b) if a < b else (b, a)


def get_rel(a: int, b: int):
    lo, hi = _pair(a, b)
    with get_conn() as conn:
        return conn.execute("SELECT * FROM relations WHERE role_lo=? AND role_hi=?", (lo, hi)).fetchone()


def details(rel_id: int) -> list:
    with get_conn() as conn:
        return conn.execute(
            "SELECT d.*, r.name AS from_name FROM rel_details d JOIN roles r ON r.id=d.from_role_id "
            "WHERE d.rel_id=? ORDER BY d.id", (rel_id,)
        ).fetchall()


def npc_free() -> bool:
    """和 NPC 的关系线不占名额（作者 2026-12-27 定，默认开）：不管谁发起，两边都不算。"""
    return get_config("rel_npc_free", "1") != "0"


def _is_free(row, npc_pair: bool) -> bool:
    """这条线占不占名额：管理员加的不占；开着上面那个开关时，有一边是 NPC 的也不占。"""
    return bool(row["extra"]) or (npc_pair and npc_free())


def _quota_problem(conn, from_id: int, to_id: int, to_name: str) -> str:
    """from 想跟 to 拉一条新线，名额够不够。够返回空，不够返回给玩家看的话。群里和小手机都用这一份。"""
    npcs = {r["id"] for r in conn.execute("SELECT id FROM roles WHERE is_npc=1")}
    free = npc_free()
    if free and (from_id in npcs or to_id in npcs):
        return ""

    def counted(role_id: int) -> list:
        return [r for r in conn.execute("SELECT * FROM relations WHERE role_lo=? OR role_hi=?", (role_id, role_id))
                if not r["extra"] and not (free and (r["role_lo"] in npcs or r["role_hi"] in npcs))]
    mine = counted(from_id)
    max_rel, max_total = get_int("max_relationships_per_user", 20), get_int("max_relationships_total", 0)
    if sum(1 for r in mine if r["initiator_id"] == from_id) >= max_rel:
        return f"你发起的关系线已经有 {max_rel} 条，到上限了。"
    if max_total > 0:
        if len(mine) >= max_total:
            return f"你的关系线已经有 {max_total} 条（发起的和收到的加起来），到上限了。"
        if len(counted(to_id)) >= max_total:
            return f"「{to_name}」的关系线已经满了（{max_total} 条），暂时不能再和 TA 拉线。"
    return ""


def quota_used(items: list[dict]) -> tuple[int, int, int]:
    """list_for 的结果里：(占名额的发起几条, 占名额的一共几条, 不占名额的几条)。"""
    counted = [x for x in items if not x["free"]]
    return sum(1 for x in counted if x["mine"]), len(counted), len(items) - len(counted)


def admin_add(a: int, b: int, opening: str = "") -> tuple[bool, str]:
    """管理员直接给两个人加一条线：不看名额，也不占名额。关系线关着、截止了也能加（玩家要等重新开放才能写）。"""
    from .roles import get_role
    ra, rb = get_role(a), get_role(b)
    if not ra or not rb:
        return False, "先选好两个人。"
    if a == b:
        return False, "两边选的是同一个人，换一个再加。"
    opening = opening.strip()
    mx = get_int("max_detail_chars", 500)
    if len(opening) > mx:
        return False, f"开头有 {len(opening)} 字，最多 {mx} 字，删短一点再加。"
    lo, hi = _pair(a, b)
    with get_conn() as conn:
        done = conn.execute("INSERT OR IGNORE INTO relations(role_lo, role_hi, initiator_id, created_ts, extra, opening) VALUES(?,?,?,?,1,?)",
                            (lo, hi, a, int(time.time()), opening)).rowcount
    if not done:
        return False, f"{ra['name']} 和 {rb['name']} 已经有一条关系线了，不用再加。"
    return True, f"加好了：{ra['name']} 和 {rb['name']}，不占名额"


async def tell_added(a: int, b: int, send) -> list[str]:
    """admin_add 之后告诉两个人。返回没收到的人的名字。"""
    from .buttons import Btn, card
    from .messaging import push_to_role
    from .roles import get_role
    rel, locked, missed = get_rel(a, b), closed_note(), []
    for me, other in ((a, b), (b, a)):
        name = get_role(other)["name"]
        title = f"管理员给你和 {name} 加了一条关系线"
        body = "这条不占你的名额。" + ("关系线现在只能看，等管理员开放了再写。" if locked else "接下来怎么发展，由你们两个人写。")
        how = f"看看 TA 发「好友列表 {name}」。" if locked else f"开始写发「拉线 {name} 内容」；看看 TA 发「好友列表 {name}」。"
        btns = [] if locked else [Btn("开始写", f"拉线 {name} ", enter=False)]
        btns.append(Btn("看看 TA", f"好友列表 {name}", style="secondary"))
        opening = [rel["opening"]] if rel["opening"] else []
        ok, _ = await push_to_role(me, "\n".join([f"📝 {title}", *opening, "", body, how]), send, buttons=btns, md=card(title, opening, [body]))
        if not ok:
            missed.append(get_role(me)["name"])
    return missed


def add_detail(from_id: int, to_id: int, to_name: str, text: str) -> tuple[bool, str]:
    """拉线：没有关系线就建立一条，然后追加一段细节。"""
    if not enabled():
        return False, "❌ 关系线现在没有开放。"
    if why := closed_note():
        return False, "🔒 " + why
    if from_id == to_id:
        return False, "⚠️ 不能跟自己拉关系线。"
    from .textutil import parse_id
    if parse_id(text) is not None:          # 只有数字的一段会跟「撤回关系 名字 2」（按编号撤回）分不清，不收
        return False, "⚠️ 这一段只有数字，多写几个字再发。"
    max_chars = get_int("max_detail_chars", 500)
    if len(text) > max_chars:
        return False, f"⚠️ 这段有 {len(text)} 字，一次最多 {max_chars} 字，删短一点再发。"
    lo, hi = _pair(from_id, to_id)
    now = int(time.time())
    with get_conn() as conn:
        rel = conn.execute("SELECT * FROM relations WHERE role_lo=? AND role_hi=?", (lo, hi)).fetchone()
        new = rel is None
        if new:
            if why := _quota_problem(conn, from_id, to_id, to_name):
                return False, "⚠️ " + why
            rel_id = conn.execute(
                "INSERT INTO relations(role_lo, role_hi, initiator_id, created_ts) VALUES(?,?,?,?)", (lo, hi, from_id, now)
            ).lastrowid
            used_chars, used_count = 0, 0
        else:
            rel_id = rel["id"]
            row = conn.execute("SELECT COUNT(*), COALESCE(SUM(LENGTH(text)),0) FROM rel_details WHERE rel_id=?", (rel_id,)).fetchone()
            used_count, used_chars = row[0], row[1]
        max_count = get_int("max_detail_count", 20)
        if used_count >= max_count:
            return False, f"⚠️ 你们的关系线已经写满 {max_count} 段了，不能再加。"
        max_total_chars = get_int("max_rel_total_chars", 3000)
        if used_chars + len(text) > max_total_chars:
            return False, f"⚠️ 加上这段就超过总字数了（最多 {max_total_chars} 字，已经写了 {used_chars} 字），删短一点。"
        conn.execute("INSERT INTO rel_details(rel_id, from_role_id, text, created_ts) VALUES(?,?,?,?)", (rel_id, from_id, text, now))
    from . import milestone
    milestone.bump("拉线")
    hint = f"（本条 {len(text)} 字 · 累计 {used_chars + len(text)}/{max_total_chars} 字 · {used_count + 1}/{max_count} 段）"
    return True, ("✨ 关系线已建立。\n" if new else "") + hint


def mark_told(from_id: int, to_id: int, text: str, bot_id: str, group_openid: str, msg_id: str) -> None:
    """刚写的这一段发到对方群里了：记下是哪条消息，撤回这一段时一起撤（sendmsg.recall_rel）。"""
    rel = get_rel(from_id, to_id)
    if not rel:
        return
    with get_conn() as conn:
        conn.execute("UPDATE rel_details SET told_bot=?, told_group=?, told_msg_id=? WHERE id="
                     "(SELECT MAX(id) FROM rel_details WHERE rel_id=? AND from_role_id=? AND text=?)",
                     (bot_id, group_openid, msg_id, rel["id"], from_id, text))


def confirm(a: int, b: int) -> bool:
    rel = get_rel(a, b)
    if not rel:
        return False
    with get_conn() as conn:
        conn.execute("UPDATE relations SET confirmed=1 WHERE id=?", (rel["id"],))
    return True


def withdraw(from_id: int, to_id: int, text: str):
    """撤回自己发的、内容完全一致的一段细节。返回被撤回的那一段（整行），找不到返回 None（关系线不存在返回 ''）。"""
    rel = get_rel(from_id, to_id)
    if not rel:
        return ""
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM rel_details WHERE rel_id=? AND from_role_id=? AND text=? ORDER BY id LIMIT 1",
                           (rel["id"], from_id, text)).fetchone()
        if not row:
            return None
        conn.execute("DELETE FROM rel_details WHERE id=?", (row["id"],))
    return row


def my_details(rel_id: int, from_id: int) -> list:
    """这条关系线上 from_id 自己写的段，按先后排。「查看关系线 名字」里的编号、「撤回关系 名字 2」都按这个数。"""
    with get_conn() as conn:
        return conn.execute("SELECT * FROM rel_details WHERE rel_id=? AND from_role_id=? ORDER BY id", (rel_id, from_id)).fetchall()


def withdraw_nth(from_id: int, to_id: int, n: int) -> tuple[object, int]:
    """撤回自己写的第 n 段（从 1 数，只数自己写的）。返回 (被撤回的那一段（整行）, 自己一共写了几段)；
    关系线不存在返回 ('', 0)；编号超出范围返回 (None, 段数)。"""
    rel = get_rel(from_id, to_id)
    if not rel:
        return "", 0
    mine = my_details(rel["id"], from_id)
    if not 1 <= n <= len(mine):
        return None, len(mine)
    row = mine[n - 1]
    with get_conn() as conn:
        conn.execute("DELETE FROM rel_details WHERE id=?", (row["id"],))
    return row, len(mine)


def list_for(role_id: int) -> list[dict]:
    """某角色的所有关系线，带对方名字、段数、字数、是否轮到自己回。"""
    with get_conn() as conn:
        rels = conn.execute(
            "SELECT r.*, o.id AS other_id, o.name AS other_name, (o.is_npc OR me.is_npc) AS npc_pair FROM relations r JOIN roles me ON me.id=? "
            "JOIN roles o ON o.id = CASE WHEN r.role_lo=? THEN r.role_hi ELSE r.role_lo END "
            "WHERE r.role_lo=? OR r.role_hi=? ORDER BY r.id", (role_id,) * 4).fetchall()
        out = []
        for r in rels:
            n, chars = conn.execute("SELECT COUNT(*), COALESCE(SUM(LENGTH(text)),0) FROM rel_details WHERE rel_id=?", (r["id"],)).fetchone()
            last = conn.execute("SELECT from_role_id FROM rel_details WHERE rel_id=? ORDER BY id DESC LIMIT 1", (r["id"],)).fetchone()
            out.append({
                "rel_id": r["id"], "other_id": r["other_id"], "other_name": r["other_name"], "confirmed": bool(r["confirmed"]),
                "mine": r["initiator_id"] == role_id, "count": n, "chars": chars,
                "extra": bool(r["extra"]), "opening": r["opening"], "free": _is_free(r, bool(r["npc_pair"])),
                "pending": (not r["confirmed"]) and n > 0 and last and last["from_role_id"] != role_id,
            })
        return out


def delete_rel(rel_id: int) -> None:
    with get_conn() as conn:
        conn.execute("DELETE FROM relations WHERE id=?", (rel_id,))


def admin_delete_part(kind: str, part_id: int) -> bool:
    """管理员删线里的一段（细节 / 闲谈 / 时间点）：不看是谁写的，截止后也能删；不通知玩家。"""
    with get_conn() as conn:
        if kind == "detail":
            cur = conn.execute("DELETE FROM rel_details WHERE id=?", (part_id,))
        elif kind in ("chat", "time"):
            cur = conn.execute("DELETE FROM rel_items WHERE id=? AND kind=?", (part_id, kind))
        else:
            return False
        return cur.rowcount > 0


def stats() -> list:
    """管理员视角：每个角色的关系线数量（多的在前）。"""
    with get_conn() as conn:
        return conn.execute(
            "SELECT r.name, COUNT(*) AS n FROM roles r JOIN relations x ON x.role_lo=r.id OR x.role_hi=r.id GROUP BY r.id ORDER BY n DESC, r.name"
        ).fetchall()


def alert_hours() -> float:
    """超过多少小时没回复就提醒；0 = 不提醒。"""
    try:
        return max(0.0, float(get_config("rel_alert_hours", "24") or 0))
    except ValueError:
        return 0.0


def waiting_lines(now: float | None = None) -> list[dict]:
    """所有进行中（没确认）、至少有一段细节的关系线：最后一段是谁发的、在等谁回、已经等了多久，
    以及这条线上「对方回复」平均隔多久。等得最久的在前。"""
    now = now or time.time()
    out = []
    with get_conn() as conn:
        for r in conn.execute("SELECT x.*, a.name AS a_name, b.name AS b_name FROM relations x "
                              "JOIN roles a ON a.id=x.role_lo JOIN roles b ON b.id=x.role_hi WHERE x.confirmed=0"):
            ds = conn.execute("SELECT from_role_id, created_ts FROM rel_details WHERE rel_id=? ORDER BY id", (r["id"],)).fetchall()
            if not ds:
                continue
            last = ds[-1]
            names = {r["role_lo"]: r["a_name"], r["role_hi"]: r["b_name"]}
            waiting_id = r["role_hi"] if last["from_role_id"] == r["role_lo"] else r["role_lo"]
            gaps = [ds[i]["created_ts"] - ds[i - 1]["created_ts"] for i in range(1, len(ds)) if ds[i]["from_role_id"] != ds[i - 1]["from_role_id"]]
            out.append({"rel_id": r["id"], "a_name": r["a_name"], "b_name": r["b_name"], "last_from": names[last["from_role_id"]],
                        "waiting_on": names[waiting_id], "last_ts": last["created_ts"], "hours": max(0.0, (now - last["created_ts"]) / 3600),
                        "avg_reply_hours": (sum(gaps) / len(gaps) / 3600) if gaps else None, "count": len(ds)})
    out.sort(key=lambda x: -x["hours"])
    return out


def overdue(now: float | None = None) -> list[dict]:
    """超过提醒时限还没人回的关系线。"""
    limit = alert_hours()
    return [x for x in waiting_lines(now) if limit > 0 and x["hours"] >= limit]


# ---------- 小手机用：规则、详情编辑、闲谈、时间点 ----------

CHAT_MAX = 200
TIME_LABEL_MAX = 20
TIME_TEXT_MAX = 300


def rule() -> dict:
    return {"max_rel": get_int("max_relationships_per_user", 20), "max_total_rel": get_int("max_relationships_total", 0),
            "max_count": get_int("max_detail_count", 20), "max_total": get_int("max_rel_total_chars", 3000), "max_chars": get_int("max_detail_chars", 500)}


def _own_rel(conn, rel_id: int, role_id: int):
    return conn.execute("SELECT * FROM relations WHERE id=? AND (role_lo=? OR role_hi=?)", (rel_id, role_id, role_id)).fetchone()


def other_of(rel, role_id: int) -> int:
    return rel["role_hi"] if rel["role_lo"] == role_id else rel["role_lo"]


def start(from_id: int, to_id: int, to_name: str):
    """没有关系线就建一条（先闲聊也算发起，占不占名额看 _quota_problem）。返回 (关系线行 or None, 提示)。"""
    if not enabled():
        return None, "关系线现在没有开放。"
    if from_id == to_id:
        return None, "不能跟自己建立关系线。"
    if why := closed_note():
        return None, why
    rel = get_rel(from_id, to_id)
    if rel:
        return rel, ""
    lo, hi = _pair(from_id, to_id)
    with get_conn() as conn:
        if why := _quota_problem(conn, from_id, to_id, to_name):
            return None, why
        conn.execute("INSERT INTO relations(role_lo, role_hi, initiator_id, created_ts) VALUES(?,?,?,?)", (lo, hi, from_id, int(time.time())))
    return get_rel(from_id, to_id), ""


def edit_detail(detail_id: int, role_id: int, text: str) -> tuple[bool, str]:
    if why := closed_note():
        return False, why
    text = text.strip()
    mx = get_int("max_detail_chars", 500)
    if not text or len(text) > mx:
        return False, f"内容要写，且不超过 {mx} 字。"
    with get_conn() as conn:
        d = conn.execute("SELECT * FROM rel_details WHERE id=? AND from_role_id=?", (detail_id, role_id)).fetchone()
        if not d:
            return False, "找不到这一段，或者不是你写的。"
        conn.execute("UPDATE rel_details SET text=? WHERE id=?", (text, detail_id))
    return True, "已修改"


def delete_detail(detail_id: int, role_id: int) -> tuple[bool, str, object, int]:
    """返回 (成功, 提示, 被删的那一段（整行）, 对方 id)。"""
    if why := closed_note():
        return False, why, None, 0
    with get_conn() as conn:
        d = conn.execute("SELECT d.*, r.role_lo, r.role_hi FROM rel_details d JOIN relations r ON r.id=d.rel_id WHERE d.id=? AND d.from_role_id=?", (detail_id, role_id)).fetchone()
        if not d:
            return False, "找不到这一段，或者不是你写的。", None, 0
        conn.execute("DELETE FROM rel_details WHERE id=?", (detail_id,))
    return True, "已删除", d, d["role_hi"] if d["role_lo"] == role_id else d["role_lo"]


def items(rel_id: int, kind: str) -> list[dict]:
    with get_conn() as conn:
        return [dict(r) for r in conn.execute("SELECT * FROM rel_items WHERE rel_id=? AND kind=? ORDER BY id", (rel_id, kind))]


def add_item(from_id: int, to_id: int, to_name: str, kind: str, text: str, label: str = "") -> tuple[bool, str]:
    text, label = text.strip(), label.strip()
    mx = CHAT_MAX if kind == "chat" else TIME_TEXT_MAX
    if not text or len(text) > mx:
        return False, f"内容要写，且不超过 {mx} 字。"
    if kind == "time" and (not label or len(label) > TIME_LABEL_MAX):
        return False, f"时间要写，且不超过 {TIME_LABEL_MAX} 字。"
    rel, err = start(from_id, to_id, to_name)
    if not rel:
        return False, err
    with get_conn() as conn:
        conn.execute("INSERT INTO rel_items(rel_id, from_role_id, kind, label, text, created_ts) VALUES(?,?,?,?,?,?)", (rel["id"], from_id, kind, label if kind == "time" else "", text, int(time.time())))
    return True, "已发送" if kind == "chat" else "已记下"


def edit_item(item_id: int, role_id: int, text: str, label: str = "") -> tuple[bool, str, int]:
    """返回 (成功, 提示, 对方 id)。"""
    if why := closed_note():
        return False, why, 0
    with get_conn() as conn:
        it = conn.execute("SELECT i.*, r.role_lo, r.role_hi FROM rel_items i JOIN relations r ON r.id=i.rel_id WHERE i.id=? AND i.from_role_id=?", (item_id, role_id)).fetchone()
        if not it:
            return False, "找不到这一条，或者不是你写的。", 0
        text, label = text.strip(), label.strip()
        mx = CHAT_MAX if it["kind"] == "chat" else TIME_TEXT_MAX
        if not text or len(text) > mx or (it["kind"] == "time" and (not label or len(label) > TIME_LABEL_MAX)):
            return False, "内容或时间的长度不对。", 0
        conn.execute("UPDATE rel_items SET text=?, label=?, edited_ts=? WHERE id=?", (text, label if it["kind"] == "time" else "", int(time.time()), item_id))
    return True, "已修改", it["role_hi"] if it["role_lo"] == role_id else it["role_lo"]


def delete_item(item_id: int, role_id: int) -> tuple[bool, str, int]:
    if why := closed_note():
        return False, why, 0
    with get_conn() as conn:
        it = conn.execute("SELECT i.*, r.role_lo, r.role_hi FROM rel_items i JOIN relations r ON r.id=i.rel_id WHERE i.id=? AND i.from_role_id=?", (item_id, role_id)).fetchone()
        if not it:
            return False, "找不到这一条，或者不是你写的。", 0
        conn.execute("DELETE FROM rel_items WHERE id=?", (item_id,))
    return True, "已删除", it["role_hi"] if it["role_lo"] == role_id else it["role_lo"]


def counts(rel_id: int) -> dict:
    with get_conn() as conn:
        n, chars = conn.execute("SELECT COUNT(*), COALESCE(SUM(LENGTH(text)),0) FROM rel_details WHERE rel_id=?", (rel_id,)).fetchone()
        chat = conn.execute("SELECT COUNT(*) FROM rel_items WHERE rel_id=? AND kind='chat'", (rel_id,)).fetchone()[0]
        tm = conn.execute("SELECT COUNT(*) FROM rel_items WHERE rel_id=? AND kind='time'", (rel_id,)).fetchone()[0]
        last = conn.execute("SELECT text, from_role_id FROM rel_items WHERE rel_id=? AND kind='chat' ORDER BY id DESC LIMIT 1", (rel_id,)).fetchone()
    return {"n_detail": n, "n_chars": chars, "n_chat": chat, "n_time": tm, "last_chat": last["text"][:30] if last else "", "last_chat_from": last["from_role_id"] if last else 0}


def tally(rel_id: int, role_id: int) -> str:
    """盘点：这条关系线一共写了几段、多少字，role_id 自己写了几段、多少字（两行）。还没写过内容返回空串。
    只算正式的细节，跟「最多几段、最多多少字」的上限是同一个数；小手机里的闲谈、时间点不算。"""
    ds = details(rel_id)
    if not ds:
        return ""
    mine = [d["text"] for d in ds if d["from_role_id"] == role_id]
    return f"一共 {len(ds)} 段、{sum(len(d['text']) for d in ds)} 字\n你写了 {len(mine)} 段、{sum(map(len, mine))} 字"


def _stopped_at(text: str, size: int = 24) -> str:
    """自己上一段的结尾，给人回想写到哪了。"""
    text = " ".join(text.split())
    return text if len(text) <= size else "……" + text[-size:]


def notice(from_id: int, to_id: int, from_name: str, text: str) -> tuple[str, str, list]:
    """收到对方新写的一段（群里、小手机写的都用这个，作者 2026-12-26 看图选的「接下一段」）。
    返回 (发不了按钮时的文字, 排好版的正文, 按钮)，按钮跟着进度变：
    · 头一段：回复 TA、先看看 TA；之后：回复 TA、看全部。写满了就不给「回复 TA」。
    · 两个人都写过、还没标完成，才有「确认」（= 确认关系线，只填进输入框）。"""
    from .buttons import Btn, Rows, card
    rel = get_rel(from_id, to_id)
    ds = details(rel["id"]) if rel else []
    n = max(1, len(ds))
    mine = [d["text"] for d in ds if d["from_role_id"] == to_id]
    r = rule()
    full = n >= r["max_count"] or sum(len(d["text"]) for d in ds) >= r["max_total"]
    btns = Rows([] if full else [Btn("回复 TA", f"拉线 {from_name} ", enter=False)])
    btns.per_row = 3
    if n == 1:
        title, body = f"{from_name} 给你们的故事开了个头", "这是第 1 段，接下来怎么发展由你写。"
        btns.append(Btn("先看看 TA", f"好友列表 {from_name}", style="secondary"))
        ways = [f"看看 TA 发「好友列表 {from_name}」"]
    else:
        title = f"{from_name} 写了第 {n} 段"
        body = f"你上一段停在：「{_stopped_at(mine[-1])}」" if mine else "你还没接过，可以先看看前面写了什么。"
        btns.append(Btn("看全部", f"查看关系线 {from_name}", style="secondary"))
        ways = [f"看全部发「查看关系线 {from_name}」"]
    if full:
        body = "你们的关系线已经写满了，不能再加新的。"
    else:
        ways.insert(0, f"回复发「拉线 {from_name} 内容」")
    note = ""
    if mine and not rel["confirmed"]:
        btns.append(Btn("确认", f"确认关系线 {from_name}", enter=False, style="secondary"))
        note = "确认：两边都算写完" + ("。" if full else "，之后还能接着写。")
        ways.append(f"都写好了发「确认关系线 {from_name}」")
    plain = f"📝 {title}：\n{text}\n\n{body}\n{'；'.join(ways)}。"
    return plain, card(title, [text], [body], note), btns


def unread(role_id: int) -> dict[int, dict]:
    """{关系线 id: {"chat": 对方新闲谈数, "detail": 对方新细节数}}，只列有未读的。"""
    out: dict[int, dict] = {}
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT r.id AS rid, "
            "(SELECT COUNT(*) FROM rel_items i WHERE i.rel_id=r.id AND i.kind='chat' AND i.from_role_id!=? AND i.id>COALESCE(s.chat_seen,0)) AS c, "
            "(SELECT COUNT(*) FROM rel_details d WHERE d.rel_id=r.id AND d.from_role_id!=? AND d.id>COALESCE(s.detail_seen,0)) AS d "
            "FROM relations r LEFT JOIN rel_seen s ON s.rel_id=r.id AND s.role_id=? WHERE r.role_lo=? OR r.role_hi=?",
            (role_id, role_id, role_id, role_id, role_id)).fetchall()
    for r in rows:
        if r["c"] or r["d"]:
            out[r["rid"]] = {"chat": r["c"], "detail": r["d"]}
    return out


def unread_total(role_id: int) -> int:
    return sum(v["chat"] + v["detail"] for v in unread(role_id).values())


def mark_seen(rel_id: int, role_id: int, kind: str) -> None:
    """kind: chat / detail，把这条线里该类内容标成已读到最新。"""
    if kind not in ("chat", "detail"):
        return
    with get_conn() as conn:
        if kind == "chat":
            top = conn.execute("SELECT COALESCE(MAX(id),0) FROM rel_items WHERE rel_id=? AND kind='chat'", (rel_id,)).fetchone()[0]
        else:
            top = conn.execute("SELECT COALESCE(MAX(id),0) FROM rel_details WHERE rel_id=?", (rel_id,)).fetchone()[0]
        conn.execute("INSERT OR IGNORE INTO rel_seen(rel_id, role_id) VALUES(?,?)", (rel_id, role_id))
        conn.execute(f"UPDATE rel_seen SET {kind}_seen=? WHERE rel_id=? AND role_id=?", (top, rel_id, role_id))
