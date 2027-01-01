"""短信与礼物：入库、冷却、投递（发到个人群）、重试。

发送函数 send(bot_id, group_openid, text) 由调用方传入（不同的群可能属于不同的机器人），这里不依赖 QQ。
"""
import time
import threading
from typing import Awaitable, Callable

from . import season, seasonroute
from .db import get_conn, get_int
from . import extra_accounts
from .roles import list_groups, shared_label

Send = Callable[[str, str, str], Awaitable[object]]   # send(bot_id, group_openid, text)，可以返回发出去的那条消息的 id（撤回要用）

RETRY_WINDOW = 24 * 3600        # 送不到的留 24 小时，等对方的群能收了再补（core/undelivered.py）
# 对方明确拒收（非静默拉黑）：发件人当场被告知没发出去，所以不算今天的次数、不进冷却。静默拉黑照算，不然发件人能看出来。
REFUSED = "被拉黑（已告知发件人）"
# QQ 说内容违规，没让发：再试也一样，不重试；当场告诉发件人换个说法，不算次数、不进冷却。
NOT_ALLOWED = "QQ 没让发（已告知发件人）"
NOT_ALLOWED_TEXT = "没发出去：里面有 QQ 不让发的字。换个说法再发一次就行，这次不算次数。"
# 小手机开着：群里没发出去，但对方打开小手机照样看得到，算发了。
NOT_IN_QQ = "QQ 没让发，小手机里能看到"
NOT_IN_QQ_TEXT = "里面有 QQ 不让发的字，没能发到「{to}」的群里。TA 打开小手机能看到这条。"


def cooldown_left(role_id: int, kind: str) -> int:
    key = "sms_cooldown_sec" if kind == "sms" else "gift_cooldown_sec"
    cd = get_int(key, 60)
    if cd <= 0:
        return 0
    with get_conn() as conn:
        row = conn.execute(
            f"SELECT MAX(created_ts) AS t FROM messages WHERE from_role_id=? AND kind=? AND error NOT IN ('{REFUSED}', '{NOT_ALLOWED}')", (role_id, kind)
        ).fetchone()
    last = row["t"] or 0
    return max(0, last + cd - int(time.time()))


TOO_FAST = "发得太快了"      # 短信、送礼、回匿名还在冷却时回复的开头；群里靠它决定要不要挂「放回输入框」


def too_fast(left: int) -> str:
    return f"{TOO_FAST}，{left} 秒后再试。"


def too_long(what: str, text: str, lim: int, split: bool = False) -> str:
    """写长了的提示，没超返回空串。what：发的是什么（短信 / 留言 / 礼物名……），只说这一样，别提无关的。split：能分几条发的才建议分。"""
    if len(text) <= lim:
        return ""
    return f"{what}太长了，现在 {len(text)} 字，最多 {lim} 字。" + ("删短一点，或者分成几条发。" if split else "删短一点再发。")


RECALL_WINDOW = 120   # 官方接口只允许撤回 2 分钟内的消息


def _reset_key(kind: str, sub_id: int) -> str:
    """「重置今日次数」里这一种的键：默认的短信是 sms，加的种类是 sms:编号。"""
    return f"{kind}:{sub_id}" if sub_id else kind


def day_count(role_id: int, kind: str, sub_id: int = 0) -> int:
    """今天（游戏天数，没有季度按自然日）已经发了几条；撤回的不算。sub_id：短信的种类（core/smskinds.py），各算各的，0 = 默认的短信。"""
    with get_conn() as conn:
        n = conn.execute(f"SELECT COUNT(*) FROM messages WHERE from_role_id=? AND kind=? AND sub_id=? AND day=? AND error NOT IN ('已撤回', '{REFUSED}', '{NOT_ALLOWED}')",
                         (role_id, kind, sub_id, season.day_key())).fetchone()[0]
    from . import godmode
    return max(0, n - godmode.offset(role_id, _reset_key(kind, sub_id)))


def daily_limit(kind: str, sub_id: int = 0) -> int:
    if sub_id:
        from . import smskinds
        return (smskinds.get(sub_id) or {}).get("n", 1)
    return get_int("sms_daily_limit" if kind == "sms" else "gift_daily_limit", 0)


def queue_message(kind: str, from_id: int, to_id: int, title: str, content: str, sign: str = "", alias_id: int | None = None, photo: bool = False,
                  sub_id: int = 0) -> int:
    """sub_id：短信的种类，名字一起记下来（以后改名、删掉，这条照样显示原来的）。
    alias_id：匿名对话的短信，入库时一起写上（分两步写的话，中间那一下会被当成真名短信显示出来）。photo：照片礼物（见 sendmsg.photo_gift）。"""
    sub = ""
    if sub_id:
        from . import smskinds
        sub = (smskinds.get(sub_id) or {}).get("name", "")
    with get_conn() as conn:
        cur = conn.execute(
            "INSERT INTO messages(kind, from_role_id, to_role_id, title, content, created_ts, day, sign, alias_id, photo, sub_id, sub) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
            (kind, from_id, to_id, title, content, int(time.time()), season.day_key(), sign, alias_id, int(photo), sub_id, sub),
        )
        seasonroute.remember(conn, cur.lastrowid, notice=False)
        return cur.lastrowid


# 收件人那边根本没收到的：礼物丢失、被拉黑。小手机（会话、未读、网页提醒）不给收件人显示这些，发件人照常看到。
def not_received_sql(p: str = "") -> str:
    """p：表别名前缀，比如 "m."。"""
    return f"NOT ({p}status='failed' AND ({p}error LIKE '被拉黑%' OR {p}error LIKE '礼物丢失%' OR {p}error='{NOT_ALLOWED}'))"


NOT_RECEIVED_SQL = not_received_sql()


def set_original(msg_id: int, orig_to: int, orig_content: str | None) -> None:
    """混乱短信出了岔子：记下发件人原本想发给谁（0 = 没换人）、原本写的什么（None = 没改字）。"""
    with get_conn() as conn:
        conn.execute("UPDATE messages SET orig_to=?, orig_content=? WHERE id=?", (orig_to, orig_content, msg_id))


# 误投了也写原本发给的人；匿名对话里回给化名的，写化名（写真名就把化名背后是谁说出去了）
_SENT_FROM = ("CASE WHEN a.id IS NOT NULL AND a.owner_id!=m.from_role_id THEN a.alias ELSE t.name END AS to_name FROM messages m "
             "JOIN roles t ON t.id=COALESCE(NULLIF(m.orig_to, 0), m.to_role_id) LEFT JOIN phone_aliases a ON a.id=COALESCE(m.alias_id, NULLIF(m.orig_alias, 0)) ")


_SENT_SQL = "SELECT m.*, " + _SENT_FROM
_RECALL_SQL = ("SELECT m.*, EXISTS(SELECT 1 FROM config WHERE key='sms_drop:'||m.id "
               "AND value=CAST(m.delivered_ts AS TEXT)) AS public_drop, " + _SENT_FROM)


def recallable(role_id: int, msg_id: int = 0) -> list:
    return [r for r in _recent_messages(role_id, msg_id) if not r["public_drop"]]


def _recent_messages(role_id: int, msg_id: int = 0) -> list:
    """我发的、已送到对方群里、还在 2 分钟内、没撤回过的短信/礼物，新的在前。msg_id 给了就只找那一条（不是我的或过了时限就是空列表）。
    静默拉黑、路上丢了的也算（同 too_late）：发件人看到的是「已送达」，要是说没有可以撤回的，TA 就知道被拉黑了。"""
    with get_conn() as conn:
        return conn.execute(
            _RECALL_SQL +
            "WHERE m.from_role_id=? AND ((m.status='sent' AND m.delivered_msg_id!='') OR (m.status='failed' AND m.error NOT IN (?, ?) AND NOT " + not_received_sql("m.") + ")) "
            "AND m.error!='已撤回' AND COALESCE(NULLIF(m.delivered_ts, 0), m.created_ts)>=? "
            + ("AND m.id=? " if msg_id else "") + "ORDER BY m.id DESC",
            (role_id, REFUSED, NOT_ALLOWED, int(time.time()) - RECALL_WINDOW, *((msg_id,) if msg_id else ()))).fetchall()


def too_late(role_id: int, msg_id: int = 0, to_name: str = ""):
    """我最近发的、已经过了 2 分钟撤不了的那条短信/礼物（没有就 None）。msg_id / to_name 给了就只看那一条 / 发给那个人（或化名）的。
    静默拉黑、路上丢了的也算：发件人以为送到了，不能让 TA 从撤回的提示里看出来。"""
    with get_conn() as conn:
        rows = conn.execute(
            _SENT_SQL + "WHERE m.from_role_id=? AND (m.status='sent' OR (m.status='failed' AND m.error NOT IN (?, ?) AND NOT " + not_received_sql("m.") + ")) "
            "AND m.error!='已撤回' AND COALESCE(NULLIF(m.delivered_ts, 0), m.created_ts)<? "
            + ("AND m.id=? " if msg_id else "") + "ORDER BY m.id DESC",
            (role_id, REFUSED, NOT_ALLOWED, int(time.time()) - RECALL_WINDOW, *((msg_id,) if msg_id else ()))).fetchall()
    if not to_name:
        return rows[0] if rows else None
    from . import roles
    who = roles.get_role_by_name(to_name)
    return next((r for r in rows if r["to_name"] == to_name or (who and r["to_name"] == who["name"])), None)


DROPPED_NO_RECALL = "这条短信已经公开掉到群里了，大家都看到了，所以撤不回来了。"


def mark_dropped(msg_id: int, public: bool = True) -> bool:
    """只在本季记录撤回时限内的编号，保留旧版可读的库版本。"""
    with get_conn() as conn:
        if public:
            conn.execute("DELETE FROM config WHERE key GLOB 'sms_drop:*' AND CAST(value AS INTEGER) < ?",
                         (int(time.time()) - RECALL_WINDOW,))
            return bool(conn.execute(
                "INSERT OR REPLACE INTO config(key,value) SELECT 'sms_drop:'||id,delivered_ts FROM messages "
                "WHERE id=? AND status='sent' AND error!='已撤回'", (msg_id,)).rowcount)
        else:
            conn.execute("DELETE FROM config WHERE key=?", (f"sms_drop:{msg_id}",))
            return True


def dropped_block(role_id: int, arg: str = "", msg_id: int = 0) -> str:
    """同一份候选和化名规则，防止误撤更早的短信。"""
    rows = _recent_messages(role_id, msg_id)
    arg = (arg or "").strip()
    if msg_id:
        hit = next((r for r in rows if r["id"] == msg_id), None)
    elif not arg:
        hit = rows[0] if rows else None
    elif arg.isdigit():
        return ""
    else:
        from . import roles
        who = roles.get_role_by_name(arg)                       # 写的可能是简称
        hit = next((r for r in rows if r["to_name"] == arg or (who and r["to_name"] == who["name"])), None)
    return DROPPED_NO_RECALL if hit and hit["public_drop"] else ""


def last_recallable(role_id: int):
    """我最近发的、还能撤回的一条（没有就 None）。"""
    rows = _recent_messages(role_id)
    return rows[0] if rows and not rows[0]["public_drop"] else None


def pick_recallable(role_id: int, arg: str) -> tuple[object, list]:
    """「撤回」后面写的东西 → (要撤的那条, 候选列表)。
    不写：最近一条（跟以前一样）；写数字：按列出来的序号（新的是 1）；写名字：发给这个人（或化名）的最近一条。没找到返回 (None, 候选)。"""
    rows = recallable(role_id)
    arg = (arg or "").strip()
    if not arg:
        return (rows[0] if rows else None), rows
    if arg.isdigit():
        i = int(arg)
        return (rows[i - 1] if 1 <= i <= len(rows) else None), rows
    hit = next((r for r in rows if r["to_name"] == arg), None)
    if hit is None:
        from . import roles
        who = roles.get_role_by_name(arg)                       # 写的是简称
        hit = next((r for r in rows if who and r["to_name"] == who["name"]), None)
    return hit, rows


def mark_recalled(msg_id: int) -> None:
    with get_conn() as conn:
        conn.execute("UPDATE messages SET status='failed', error='已撤回' WHERE id=?", (msg_id,))


def render(kind: str, from_name: str, title: str, content: str, sub: str = "") -> str:
    from .qqface import to_text
    content = to_text(content)               # 发的时候已经换过；这里再兜一次（以前存进去的、别的入口进来的），不让玩家看到一串表情代码
    if kind == "sms" and sub:
        return f"📩 {from_name} 发来{sub}\n{content}"
    if kind == "sms":
        return f"📩 {from_name} 给你发来一条短信\n{content}"
    text = f"🎁 {from_name} 送了你「{title}」"
    return text + (f"\n留言：{content}" if content else "")


def _reply_word(m) -> str:
    """回这条用哪一种：来的是哪种就回哪种；那种今天不能用了，就换一种能用的。"""
    from . import smskinds
    names = [x["name"] for x in smskinds.open_kinds(m["to_role_id"] if "to_role_id" in m.keys() else None)]
    was = (smskinds.get(m["sub_id"]) or {}).get("name", "短信") if m["kind"] == "sms" and "sub_id" in m.keys() and m["sub_id"] else "短信"
    return was if was in names or not names else names[0]


def reply_buttons(m) -> list:
    """短信、礼物送到时下面的「回复」按钮：把「短信 对方名 」「送礼 对方名 」填进输入框，内容让收件人自己写。
    匿名的（alias_id 不为空）按钮里只写匿名：收件人回「短信 黑猫」；收件人回过来的，化名主人用「黑猫短信 对方」接着匿名回。
    没登记成化名的匿名、自定义署名（误投的、升级前的）不挂：按钮里写的是真名，挂了就把匿名的人暴露了。"""
    from .buttons import Btn
    word = _reply_word(m)
    if "alias_id" in m.keys() and m["alias_id"]:
        import re

        from . import aliases
        a = aliases.get(m["alias_id"])
        if not a or a["blocked_by"] or re.search(r"[\s【】]|短信|送礼", a["alias"]):     # 这些写进指令会认错
            return []
        if aliases.side(a, m["to_role_id"]) == "owner":
            return [Btn(f"用「{a['alias']}」回", f"{a['alias']}{word} {a['target_name']} ", enter=False)]
        return [Btn(f"回{word}", f"{word} {a['alias']} ", enter=False)]
    name = m["from_name"]
    if (m["sign"] and m["sign"] != name) or not name:
        return []
    if m["kind"] == "sms":
        return [Btn(f"回{word}", f"{word} {name} ", enter=False)]
    return [Btn("回礼", f"送礼 {name} ", enter=False), Btn("回短信", f"短信 {name} ", enter=False, style="secondary")]


async def push_to_role_ex(role_id: int, text: str, send: Send, at: bool = True, buttons=None, md: str = "") -> tuple[bool, str, str, str]:
    """把一段文字发到某角色：发到个人群。返回 (是否送达, 群 openid 或错误, 机器人 ID, 消息 id)。
    buttons：消息下面挂的按钮（core/buttons.Btn），只有支持按钮的 send（qqsend.make_send）才会带上，发不了自动退回纯文字。
    md：排好版的 Markdown（buttons.card），能发时代替 text。"""
    from .textutil import ReviewText, keep_review
    errors = []
    with get_conn() as conn:
        r = conn.execute("SELECT name FROM roles WHERE id=?", (role_id,)).fetchone()
    name = (r["name"] if r else "").replace("}", "")
    for g in list_groups(role_id):
        if not g["group_openid"]:   # 后台登记了群号但还没认群
            continue
        # 发给本人的通知（短信、礼物、邀请……）开头 @ 本人；认过群成员才能 @，文本已经带了 @ 的不重复加
        who = extra_accounts.at_openid(role_id, g["bot_id"], g["member_openid"]) if at else ""     # 默认 @ 主号，后台可改成 @ 额外账号
        body, card = text, md
        label = shared_label(g)        # 几个 NPC 共用这个群：开头写清是给哪一个的
        if label:
            from .buttons import markdown
            sep = "　" if isinstance(text, ReviewText) else "\n"       # 复盘按行号认角色名，不能多出一行
            body = keep_review(text, label + sep + text)
            card = f"{markdown(label)}\n\n{md}" if md else md
        if at and who and name and not text.startswith("{{AT:"):
            body = keep_review(text, "{{AT:%s:%s}}%s" % (who, name, body))
        try:
            if md and getattr(send, "buttons_ok", False):
                mid = await send(g["bot_id"], g["group_openid"], body, buttons=buttons, md=card)
            elif buttons and getattr(send, "buttons_ok", False):
                mid = await send(g["bot_id"], g["group_openid"], body, buttons=buttons)
            else:
                mid = await send(g["bot_id"], g["group_openid"], body)
        except Exception as e:  # noqa: BLE001 官方接口失败原因很杂，原样记下
            errors.append(f"{g['kind']}:{str(e)[:80]}")
            continue
        return True, g["group_openid"], g["bot_id"], (mid if isinstance(mid, str) else "")
    return False, "; ".join(errors) or "收件人没有可用的群", "", ""


async def push_to_role(role_id: int, text: str, send: Send, at: bool = True, buttons=None, md: str = "") -> tuple[bool, str]:
    ok, info, _bot, _mid = await push_to_role_ex(role_id, text, send, at, buttons, md)
    return ok, info


def mark_blocked(msg_id: int, silent: bool) -> None:
    """被拉黑的消息不投递。status 只能是 pending/sent/failed，所以记成 failed 并写明原因。"""
    with get_conn() as conn:
        conn.execute("UPDATE messages SET status='failed', error=? WHERE id=?",
                     ("被拉黑（静默，发件人以为已送达）" if silent else REFUSED, msg_id))


def refused_by_qq(msg_id: int, to_name: str) -> tuple[bool, str] | None:
    """这条被 QQ 拦下了（内容违规）：返回 (算不算发了, 要告诉发件人的话)；不是就返回 None。"""
    with get_conn() as conn:
        r = conn.execute("SELECT error FROM messages WHERE id=?", (msg_id,)).fetchone()
    return {NOT_ALLOWED: (False, NOT_ALLOWED_TEXT), NOT_IN_QQ: (True, NOT_IN_QQ_TEXT.format(to=to_name))}.get(r["error"] if r else "")


def mark_lost(msg_id: int) -> None:
    """礼物在路上丢了（混乱短信的「礼物丢失」）：不投递，记成 failed 并写明原因。"""
    with get_conn() as conn:
        conn.execute("UPDATE messages SET status='failed', error='礼物丢失（发件人以为已送达）' WHERE id=?", (msg_id,))


async def _maybe_broadcast(m, send: Send, shown_to: int = 0) -> None:
    """礼物送到后，按设置的概率公开到戏群 / 公告群（图个热闹，发到哪看「礼物」设置）。公开失败不影响送达。"""
    import random

    from .announce import broadcast_targets
    from .db import get_config

    if get_config("gift_public_send", "0") != "1" or random.random() * 100 >= get_int("gift_public_chance", 50):
        return
    from . import season
    if season.phase() == "prep":                    # 筹备期不播报（作者 2026-12-18：日程正式开始前不通报短信礼物）
        return
    targets = broadcast_targets("gift")
    if not targets:
        return
    with get_conn() as conn:
        to = conn.execute("SELECT name FROM roles WHERE id=?", (shown_to or m["to_role_id"],)).fetchone()
    who = "有人" if hide_sender("gift") else (m["sign"] or m["from_name"])
    target = "某人" if hide_receiver("gift") or not to else to["name"]
    from . import publicfeed
    line = f"🎁 {who} 送出了一份礼物「{m['title']}」给 {target}"
    await publicfeed.broadcast("gift", line, targets, send)


_sending = set()
_sending_lock = threading.Lock()


async def deliver(msg_id: int, send: Send, shown_to: int = 0) -> bool:
    return await _claim_send(msg_id, send, shown_to, retry=False)


async def _claim_send(msg_id, send, shown_to, *, retry):
    from . import db, timing
    key = (getattr(db, "workspace_key", db.current_bot)(), msg_id)
    with _sending_lock:
        if key in _sending:
            timing.record("duplicate")
            return None if retry else False
        _sending.add(key)
    try:
        if retry:
            with get_conn() as conn:
                row = conn.execute("SELECT status FROM messages WHERE id=?", (msg_id,)).fetchone()
            if not row or row["status"] != "pending":
                return None
        return await _deliver(msg_id, send, shown_to)
    finally:
        with _sending_lock:
            _sending.discard(key)


async def _deliver(msg_id: int, send: Send, shown_to: int = 0) -> bool:
    """投递一条消息：发到个人群。返回是否送达。
    shown_to：礼物送错了人时，公开播报里照旧写原本想送的那个人（写真正收到的人等于把送错这件事说出去了）。"""
    with get_conn() as conn:
        if not seasonroute.can_deliver(conn, msg_id, notice=False):
            return False
        m = conn.execute(
            "SELECT m.*, f.name AS from_name FROM messages m JOIN roles f ON f.id=m.from_role_id WHERE m.id=?",
            (msg_id,),
        ).fetchone()
    if not m or m["status"] == "sent":
        return bool(m and m["status"] == "sent")
    from . import msgimages
    imgs = msgimages.blobs(msg_id)
    text = render(m["kind"], m["sign"] or m["from_name"], m["title"], m["content"] or ("（图片）" if imgs else ""), m["sub"])
    ok, info, bot_id, mid = await push_to_role_ex(m["to_role_id"], text, send, buttons=reply_buttons(m))
    if ok:
        img_ids = []
        for data in imgs:                                  # 图片紧跟文字发到同一个群；发不出去不影响短信算送达
            try:
                from changri.core.qqsend import make_send_image
                img_send = getattr(send, "send_image", None) or make_send_image()
                img_ids.append(await img_send(bot_id, info, data) or "")
            except Exception as e:  # noqa: BLE001
                import logging
                logging.getLogger(__name__).warning("[短信图片] 发到对方群失败：%s", e)
        with get_conn() as conn:
            conn.execute(
                "UPDATE messages SET status='sent', attempts=attempts+1, delivered_group=?, delivered_ts=?, error='', "
                "delivered_bot=?, delivered_msg_id=?, delivered_img_ids=? WHERE id=?",
                (info, int(time.time()), bot_id, mid, ",".join(i for i in img_ids if i), msg_id),
            )
        if m["kind"] == "gift":
            await _maybe_broadcast(m, send, shown_to)
        return True
    attempts = m["attempts"] + 1
    status, err = "pending", info
    from .errlog import is_content_error
    if is_content_error(info):
        from .extensions import phone_open
        status, err = "failed", NOT_IN_QQ if phone_open() else NOT_ALLOWED
    with get_conn() as conn:
        conn.execute("UPDATE messages SET status=?, attempts=?, error=? WHERE id=?", (status, attempts, err, msg_id))
    return False


LATE_WORD = {"sms": "短信", "gift": "礼物"}
_late: set[tuple] = set()          # 正在补送的：定时任务和「TA 说话了」可能同时来，同一条不发两遍


async def _tell_sender(msg_id: int, text: str, send: Send) -> None:
    """补送有了结果，告诉发件人一声。{what} 换成「发给「X」的短信」：X 是发件人原本写的人或化名，不能写真正收到的人。"""
    with get_conn() as conn:
        m = conn.execute(_SENT_SQL + "WHERE m.id=?", (msg_id,)).fetchone()
    if m:
        what = f"{'发' if m['kind'] == 'sms' else '送'}给「{m['to_name']}」的{m['sub'] or LATE_WORD.get(m['kind'], '消息')}"
        await push_to_role(m["from_role_id"], text.format(what=what), send)


async def deliver_late(msg_id: int, send: Send, on_delivered=None) -> bool:
    """补送一条，送到了（或者 QQ 不让发）告诉发件人。on_delivered(msg_id, send)：送到后要补做的事（截信器 / 回音壁、混乱短信的后续），是 sendmsg.after_delivered。
    send 可能只能回复收件人的群（qqsend.make_reply_send），发给别人的一律用 send.others。"""
    import logging

    from . import undelivered
    k = (seasonroute.retry_scope(), msg_id)
    if k in _late:
        return False
    _late.add(k)
    others = getattr(send, "others", None) or send
    try:
        ok = await _claim_send(msg_id, send, 0, retry=True)
        if ok is None:
            return False
        undelivered.note_try("msg", msg_id)
        with get_conn() as conn:
            r = conn.execute("SELECT error FROM messages WHERE id=?", (msg_id,)).fetchone()
        why = r["error"] if r else ""
        if ok or why in (NOT_ALLOWED, NOT_IN_QQ):
            undelivered.forget("msg", msg_id)
        try:
            if ok and on_delivered:
                await on_delivered(msg_id, others)
        except Exception as e:  # noqa: BLE001
            logging.getLogger(__name__).warning("[短信] 补送后的后续处理失败：%s", e)
        if ok:
            await _tell_sender(msg_id, "📬 你{what}送到了。", others)
        elif why == NOT_ALLOWED:
            await _tell_sender(msg_id, "你{what}没发出去：里面有 QQ 不让发的字。换个说法再发一次就行，这次不算次数。", others)
        elif why == NOT_IN_QQ:
            await _tell_sender(msg_id, "你{what}里有 QQ 不让发的字，没能发到 TA 的群里。TA 打开小手机能看到这条。", others)
        return ok
    finally:
        _late.discard(k)


async def retry_pending(send: Send, on_delivered=None, now: float | None = None) -> int:
    """定时补送。前几次每轮都试，之后半小时一次；满 24 小时还没送到就放弃，告诉发件人。"""
    from . import undelivered
    t = int(time.time() if now is None else now)
    with get_conn() as conn:
        rows = conn.execute("SELECT id, created_ts FROM messages WHERE status='pending' AND attempts>0 ORDER BY id").fetchall()
    for r in [r for r in rows if r["created_ts"] < t - RETRY_WINDOW]:
        with get_conn() as conn:
            conn.execute("UPDATE messages SET status='failed' WHERE id=?", (r["id"],))
        undelivered.forget("msg", r["id"])
        if r["created_ts"] >= t - 2 * RETRY_WINDOW:          # 机器人关了好几天才开：很久以前的不翻出来说
            await _tell_sender(r["id"], "😢 你{what}等了一天还是没送到，TA 的群一直收不到机器人的消息。请私下告诉 TA 一声。", send)
    ok = 0
    for r in [r for r in rows if r["created_ts"] >= t - RETRY_WINDOW and undelivered.due("msg", r["id"], now)][:20]:
        ok += await deliver_late(r["id"], send, on_delivered)
    return ok


def waiting_text(name: str) -> str:
    """短信、礼物当场没送到时，告诉发件人的话。"""
    return f"「{name}」的群现在收不到机器人的消息，先替你留着，能收了马上补送，送到了会告诉你。着急的话先私下跟 TA 说一声。"


def admin_delete(msg_id: int) -> bool:
    """管理员删一条短信/礼物（照老系统管理手机「删除」）：收发双方的小手机里都不再显示；已经发到 QQ 群里的那一条撤不回来。"""
    with get_conn() as conn:
        conn.execute("DELETE FROM message_images WHERE msg_id=?", (msg_id,))
        return conn.execute("DELETE FROM messages WHERE id=?", (msg_id,)).rowcount > 0


def hide_sender(kind: str) -> bool:
    """公开播报时送礼人 / 寄信人 / 心动信落款匿名：gift_hide_sender、letter_hide_sender、lovemail_hide_sender（作者 2026-12-13 加的，默认实名）。"""
    from .db import get_config
    return get_config(f"{kind}_hide_sender", "0") == "1"


def hide_receiver(kind: str) -> bool:
    """公开播报时隐藏收件人：礼物（gift_hide_receiver）和心动信曝光（lovemail_hide_receiver）各一个开关。
    以前两个共用 drop_hide_receiver；没单独设过的，照老开关的值，升级上来行为不变。"""
    from .db import get_config
    return get_config(f"{kind}_hide_receiver", get_config("drop_hide_receiver", "0")) == "1"
