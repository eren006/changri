"""心动信：先投进信池，到设定时间统一派送给收信人（发到个人群）。规则对齐长日系统：
- 署名最长 20 字，默认「匿名」；每天投稿有上限（默认 3 封），上限 <= 0 表示当天关闭；
- 派送前可「撤回心动信 序号」，撤回会退回那封信算的那一天的次数；
- 当天的信派送过以后再投的，算第二天（占第二天的次数、第二天派送）——作者定的：没赶上当天派送的都算后一天；
- 收信人拉黑了寄信人：照短信的规矩，明着拉黑直接拒；静默拉黑看着跟投成功一样，信记成 held，派送时吞掉（不送、寄信人那边显示已送出）；
- 不写署名就是「匿名」：一行写的「发送心动信 收信人 内容」和一行一栏的格式都一样（2026-11 起；以前一行写的会署真名，和选人卡片说的「不写就是匿名」对不上）。
- 没有可用群的收信人，信留在池里下次再派；
- 可选「曝光」：派送时按概率把信公开到公告群。
- 可以附 1 张图（lovemail_image_enabled 开着时，默认关）：只附图不写字也行。派送时整包文字先发，图按顺序跟在后面；
  包里不止一封时每张图前面说一声是第几封的。曝光只公开文字，图不公开（写给一个人的照片不该被随机贴到公告群）。
「每天」按游戏天数算（没有进行中的季度时按自然日）。
"""
import random
import threading
import re
import time

from . import blocks, season, windows
from .textutil import CHUNK, chunk_text, form_fields
from .db import get_config, get_conn, get_int, set_config
from .messaging import Send, push_to_role_ex

SIGNATURE_MAX = 20


def today() -> str:
    """「每天」的计数键：有进行中的季度按游戏天数，否则按自然日（见 core/season.py）。"""
    return season.day_key()


def enabled() -> bool:
    return get_config("lovemail_enabled", "1") != "0"


def day_limits() -> dict[int, int]:
    """按天特殊上限：配置 lovemail_day_limits 写成「D0:3 D1:5」，没写到的天用默认上限。"""
    out = {}
    for m in re.finditer(r"[Dd](\d+)\s*[:：]\s*(\d+)", get_config("lovemail_day_limits", "")):
        out[int(m.group(1))] = int(m.group(2))
    return out


def _key_day(key: str) -> int | None:
    m = re.fullmatch(r"S\d+D(-?\d+)\.\d+", key or "")
    return int(m[1]) if m else None


def next_key(key: str) -> str:
    """计数键的下一天：S3D2.0 → S3D3.0；自然日 2026-11-19 → 2026-11-20。"""
    m = re.fullmatch(r"(S\d+D)(-?\d+)(\.\d+)", key or "")
    if m:
        return f"{m[1]}{int(m[2]) + 1}{m[3]}"
    try:
        return time.strftime("%Y-%m-%d", time.localtime(time.mktime(time.strptime(key, "%Y-%m-%d")) + 36 * 3600))
    except ValueError:
        return key


def move_tomorrow(old_key: str, same_day: bool = False) -> None:
    """换天之后调用（season._put_day）：派送以后投的信记的是 next_key(old_key)，而每次换天键尾的重置次数也会加一，
    两边对不上，新的一天就不算这几封、能多投（作者 2026-12-22）。这里改记到真正的键上。
    same_day：管理员重设成同一天（只是清零次数），这些信还是算明天的。"""
    if _key_day(old_key) is None:                 # 没有进行中的季度，按自然日算：天数怎么改都不影响
        return
    new = next_key(today()) if same_day else today()
    with get_conn() as c:
        c.execute("UPDATE lovemails SET day=? WHERE day=?", (new, next_key(old_key)))


def day_label(key: str) -> str:
    """给玩家看的那一天：S3D2.0 → D2；自然日原样。"""
    d = _key_day(key)
    return f"D{d}" if d is not None else key


def day_text(key: str) -> str:
    """给玩家看的那一天：季度里的「S1D2.0」→「D2」，没有季度时的自然日「2026-11-28」→「11-28」。键是内部计数用的，别直接显示。"""
    d = _key_day(key or "")
    if d is not None:
        return f"D{d}"
    return key[5:] if len(key or "") == 10 and key[4] == "-" else (key or "")


def post_key() -> str:
    """现在投的信算哪一天：当天的定时派送（或派送时间之后点的「立即派送」）跑过了，就算第二天。"""
    k = today()
    return next_key(k) if get_config("lovemail_last_run_key", "") == k else k


def limit_for(key: str) -> int:
    """那一天每人最多投几封：先看这一天有没有特殊上限，没有就用默认。"""
    d = _key_day(key)
    if d is None and key == today():            # 没有进行中的季度、但设了天数（老用法）：照旧按 game_day
        d = season.current_day()
    if d is not None and d in day_limits():
        return day_limits()[d]
    return get_int("lovemail_default_limit", 3)


def today_limit() -> int:
    """今天每人最多投几封。"""
    return limit_for(today())


def parse_post(text: str) -> tuple[str, str, str]:
    """解析投稿。支持一行一栏「发送对象：/内容：/署名：」（不写署名 =「匿名」；以前的【发送对象】写法照样认），也支持「收信人 内容」（没有署名，也是「匿名」）。返回 (收信人, 内容, 署名)。"""
    f = form_fields(text, ("发送对象", "收件人", "内容", "署名"), late=("署名",))
    if f is not None:
        return f.get("发送对象") or f.get("收件人", ""), f.get("内容", ""), f.get("署名") or "匿名"
    parts = text.strip().split(None, 1)
    return (parts[0], parts[1].strip(), "匿名") if len(parts) == 2 else ("", "", "")


def day_count(role_id: int, day: str | None = None) -> int:
    with get_conn() as conn:
        n = conn.execute("SELECT COUNT(*) FROM lovemails WHERE from_role_id=? AND day=?", (role_id, day or today())).fetchone()[0]
    if day is None or day == today():
        from . import godmode
        n = max(0, n - godmode.offset(role_id, "lovemail"))
    return n


IMAGE_ONLY = "（一张图片）"       # 只附图没写字的信，文字那里显示这个


def shown_content(content: str) -> str:
    return content or IMAGE_ONLY


def add_mail(from_id: int, to_id: int, signature: str, content: str, images: list[bytes] | None = None) -> tuple[bool, str, int]:
    """投稿。images：附的图（最多 1 张，只附图不写字也行）。返回 (是否成功, 提示, 今日剩余次数)。"""
    from . import msgimages
    images = list(images or [])[:1]
    if not enabled():
        return False, "📪 心动信目前没有开放。", 0
    from . import godmode
    closed = windows.check("lovemail") or godmode.check(from_id, "lovemail")
    if closed:
        return False, closed, 0
    if len(signature) > SIGNATURE_MAX:
        return False, f"⚠️ 署名最多 {SIGNATURE_MAX} 个字，现在是 {len(signature)} 个字，改短一点再投。", 0
    limit_len = get_int("lovemail_max_len", 500)
    for data in images:
        why = msgimages.mail_check(data)
        if why:
            return False, "⚠️ " + why, 0
    if (not content and not images) or len(content) > limit_len:
        return False, f"⚠️ 心动信内容不能为空，也不能超过 {limit_len} 字。", 0
    if to_id == from_id:
        return False, "⚠️ 不能给自己写心动信。", 0
    key = post_key()
    late = key != today()
    limit = limit_for(key)
    if limit <= 0:
        return False, ("📪 今天的心动信已经派送过了，明天的投稿没有开放。" if late else "📪 心动信现在不收投稿。"), 0
    used = day_count(from_id, key)
    if used >= limit:
        return False, (f"📪 今天的心动信已经派送过了，现在投的算明天，明天的 {limit} 封你已经投满了。" if late
                       else f"📪 今天已经投了 {used} 封（上限 {limit} 封），明天再来吧。"), 0
    blk = blocks.get_block(to_id, from_id)
    if blk and not blk["silent"]:
        from . import roles
        got = roles.get_role(to_id)
        return False, f"❌ 「{got['name'] if got else '对方'}」已拒绝你的联络。", 0
    with get_conn() as conn:
        mail_id = conn.execute(
            "INSERT INTO lovemails(from_role_id, to_role_id, signature, content, day, created_ts, status) VALUES(?,?,?,?,?,?,?)",
            (from_id, to_id, signature, content, key, int(time.time()), "held" if blk else "pool"),
        ).lastrowid
    for data in images:
        msgimages.mail_save(mail_id, data)
    return True, ("🌙 今天的心动信已经派送过了，这封算明天的，明天派送。" if late else ""), limit - used - 1


def my_pool(role_id: int) -> list:
    with get_conn() as conn:
        return conn.execute(
            "SELECT m.*, r.name AS to_name FROM lovemails m JOIN roles r ON r.id=m.to_role_id "
            "WHERE m.from_role_id=? AND m.status IN ('pool','held') ORDER BY m.id", (role_id,)
        ).fetchall()


def revoke(role_id: int, index: int) -> tuple[bool, str]:
    """撤回自己信池里的第 index 封（从 1 开始）。删除后当天次数自然恢复。"""
    mine = my_pool(role_id)
    if index < 1 or index > len(mine):
        return False, "⚠️ 序号不对，要写信的序号，例如：撤回心动信 1"
    m = mine[index - 1]
    ok, why = revoke_id(role_id, m["id"])
    if not ok:
        return False, why
    return True, f"✅ 撤回了寄给「{m['to_name']}」的信，{day_label(m['day'])} 的 1 次机会还给你了。"


def pool_all() -> list:
    with get_conn() as conn:
        return conn.execute(
            "SELECT m.*, f.name AS from_name, t.name AS to_name FROM lovemails m "
            "JOIN roles f ON f.id=m.from_role_id JOIN roles t ON t.id=m.to_role_id "
            "WHERE m.status='pool' ORDER BY m.to_role_id, m.id"
        ).fetchall()


def render_for_receiver(name: str, mails: list, pics: dict | None = None) -> str:
    """pics：信 id → 图片 id 列表；有图的信标一句「附图在下面」。"""
    pics = pics or {}
    text = f"💌 亲爱的 {name}，你有一份包含 {len(mails)} 封信件的心动信件包：\n"
    for i, m in enumerate(mails, 1):
        clip = "\n📎 附了一张图（在下面）" if pics.get(m["id"]) else ""
        text += f"\n第 {i} 封信件\n「 {shown_content(m['content'])} 」{clip}\n署名：{m['signature']}\n┈┈┈┈┈┈┈┈┈┈"
    return text


async def _send_pictures(mails: list, pics: dict, bot_id: str, group: str, send: Send, send_image) -> None:
    """信件包的文字发完以后，按顺序把附图发到同一个群。包里不止一封时，每张图前面说一声是第几封的。
    图发不出去不影响信算送达（文字已经到了），只记日志。"""
    import logging
    from . import msgimages
    for i, m in enumerate(mails, 1):
        if not pics.get(m["id"]):
            continue
        try:
            if len(mails) > 1:
                await send(bot_id, group, f"📎 第 {i} 封信件的附图（署名：{m['signature']}）")
            for data in msgimages.mail_blobs(m["id"]):
                await send_image(bot_id, group, data)
        except Exception as e:  # noqa: BLE001
            logging.getLogger(__name__).warning("[心动信图片] 发到收信人群失败：%s", e)


_dispatch_lock = threading.Lock()
_dispatching = set()


def _batches(name, mails, pics):
    """短信合包，跨消息时按整封拆开。单封也放不下才按段续送。"""
    batch = []
    for mail in mails:
        if batch and len(render_for_receiver(name, batch + [mail], pics)) > CHUNK:
            yield batch
            batch = []
        batch.append(mail)
    if batch:
        yield batch


async def _deliver_batch(rid, name, mails, pics, send, send_image):
    from . import milestone
    parts = chunk_text(render_for_receiver(name, mails, pics))
    key = f"mail_progress:{mails[0]['id']}"
    start = int(get_config(key, "0")) if len(parts) > 1 else 0
    if not 0 <= start < len(parts):
        return False
    for index in range(start, len(parts)):
        ok, group, bot_id, _ = await push_to_role_ex(rid, parts[index], send)
        if not ok:
            return False
        if index + 1 < len(parts):
            set_config(key, str(index + 1))
    with get_conn() as conn:
        conn.executemany("UPDATE lovemails SET status='sent', sent_ts=? WHERE id=? AND status='pool'",
                         [(int(time.time()), m["id"]) for m in mails])
        conn.execute("DELETE FROM config WHERE key=?", (key,))
    milestone.bump("心动信", len(mails))
    if any(pics.get(m["id"]) for m in mails):
        await _send_pictures(mails, pics, bot_id, group, send, send_image)
    return True


async def deliver_all(send: Send, announce: tuple[str, str] | None = None, send_image=None) -> dict:
    """派送信池里所有的信：按收信人归拢，每人一包。返回统计。
    send_image(bot_id, group_openid, bytes)：发附图用，不给就用 qqsend 的（测试里传假的）。"""
    from . import msgimages
    if send_image is None:
        async def send_image(bot_id, group, data):
            from .qqsend import make_send_image
            return await make_send_image()(bot_id, group, data)
    from .seasonwork import key
    scope = key()
    with _dispatch_lock:
        if scope in _dispatching:
            return dict(success=0, fail=0, empty=False, busy=True)
        _dispatching.add(scope)
    try:
        return await _deliver_all(send, announce, send_image, msgimages)
    finally:
        with _dispatch_lock:
            _dispatching.discard(scope)


async def _deliver_all(send: Send, announce, send_image, msgimages) -> dict:
    with get_conn() as conn:                    # 静默拉黑的信：寄信人那边显示已送出，收信人收不到
        conn.execute("UPDATE lovemails SET status='swallowed', sent_ts=? WHERE status='held'", (int(time.time()),))
    pool = pool_all()
    if not pool:
        return {"success": 0, "fail": 0, "empty": True}
    from .announce import broadcast_targets, get_stage
    drop_to = broadcast_targets("lovemail")
    enabled = get_config("lovemail_expose", "0") == "1"
    expose = enabled and bool(drop_to)
    targets = {g: "戏群" if g == get_stage() else "公告群" for g in drop_to}
    reached, missed = [], []
    chance = get_int("lovemail_expose_chance", 10)
    from .messaging import hide_receiver as _hide
    hide_receiver = _hide("lovemail")
    from .messaging import hide_sender as _hide_from
    hide_sender = _hide_from("lovemail")
    by_receiver: dict[int, list] = {}
    for m in pool:
        by_receiver.setdefault(m["to_role_id"], []).append(m)
    success = fail = max_recv = 0
    public: list[str] = []
    pics = msgimages.mail_ids_by_mail([m["id"] for m in pool])
    for rid, mails in by_receiver.items():
        name = mails[0]["to_name"]
        delivered_count = 0
        for batch in _batches(name, mails, pics):
            if not await _deliver_batch(rid, name, batch, pics, send, send_image):
                break
            delivered_count += len(batch)
        success += delivered_count
        fail += len(mails) - delivered_count
        max_recv = max(max_recv, delivered_count)
        mails = mails[:delivered_count]
        for m in mails:
            if expose and random.randint(1, 100) <= chance:
                who = "某人" if hide_receiver else name
                public.append(f"📩 寄给「{who}」的心动信\n来自「{'某人' if hide_sender else m['signature']}」\n「 {shown_content(m['content'])} 」")
    from . import publicfeed
    if public:
        text = f"✨ 哎呀，有 {len(public)} 份心意在飞往信箱的途中被风吹散了……\n\n" + "\n\n".join(public)
        delivered = await publicfeed.broadcast("lovemail", text, drop_to, send)
        reached = [targets[g] for g in delivered]
        missed = [targets[g] for g in targets if g not in delivered]
    if announce:
        try:
            if success:
                text = f"💌 今日心动信已派送完毕，共派送 {success} 封信件，最高收信 {max_recv} 封～"
                await send(*announce, text)
                publicfeed.record("lovemail", text)
        except Exception:  # noqa: BLE001 公告发不出去不影响派送结果
            pass
    result = {"success": success, "fail": fail, "empty": False, "public": len(public) if reached else 0}
    if not enabled:
        note = "心动信掉落没打开。需要公开时，请在后台「心动信」设置里打开「心动信曝光」。"
    elif not targets:
        note = "戏群和公告群都没设，无法公开心动信。请先为这个季度设置戏群或公告群。"
    elif not public:
        note = f"这次没有信掉落。每封信有 {chance}% 的机会掉落到{'和'.join(targets.values())}。"
    else:
        note = f"有 {len(public)} 封掉落到了{'和'.join(reached)}。" if reached else ""
        if missed:
            note += "和".join(missed) + "没有收到公开播报，请检查官骰能否在群里主动发言。"
    result["drop_note"] = note
    return result


def drop_note(res: dict) -> str:
    """只使用本次派送结果，不重新读取可能已经切换的群或设置。"""
    return "\n" + res["drop_note"] if res.get("drop_note") else ""


# ---------- 小手机用 ----------

def history(role_id: int) -> tuple[list[dict], list[dict]]:
    """(收到的, 寄出且已派送的)，新的在前。收到的只有署名，不带寄信人。"""
    with get_conn() as conn:
        recv = [dict(r) for r in conn.execute("SELECT * FROM lovemails WHERE to_role_id=? AND status='sent' ORDER BY id DESC", (role_id,))]
        sent = [dict(r) for r in conn.execute("SELECT m.*, t.name AS to_name FROM lovemails m JOIN roles t ON t.id=m.to_role_id WHERE m.from_role_id=? AND m.status IN ('sent','swallowed') ORDER BY m.id DESC", (role_id,))]
    return recv, sent


def revoke_id(role_id: int, mail_id: int) -> tuple[bool, str]:
    from .seasonwork import key
    with _dispatch_lock, get_conn() as conn:
        if key() in _dispatching:
            return False, "正在派送心动信，请稍后再查看信池。"
        m = conn.execute("SELECT m.*, t.name AS to_name FROM lovemails m JOIN roles t ON t.id=m.to_role_id WHERE m.id=? AND m.from_role_id=? AND m.status IN ('pool','held')", (mail_id, role_id)).fetchone()
        if not m:
            return False, "这封信已经派送了，或者不在信池里。"
        if conn.execute("SELECT 1 FROM config WHERE key=?", (f"mail_progress:{mail_id}",)).fetchone():
            return False, "这封信已经送出一部分，不能撤回。请联系管理员补送余下内容。"
        conn.execute("DELETE FROM lovemail_images WHERE mail_id=?", (mail_id,))
        conn.execute("DELETE FROM lovemails WHERE id=?", (mail_id,))
    return True, f"已撤回寄给「{m['to_name']}」的信，{day_label(m['day'])} 的次数也恢复了。"


def state(role_id: int) -> dict:
    """页面顶上那行和能不能写信。"""
    from . import godmode
    why = ""
    if not enabled():
        why = "心动信目前没有开放。"
    else:
        why = windows.check("lovemail") or godmode.check(role_id, "lovemail")
        if not why and limit_for(post_key()) <= 0:
            why = "心动信现在不收投稿。"
    key = post_key()
    limit, used = limit_for(key), day_count(role_id, key)
    if not why and used >= limit:
        why = (f"今天的已经派送过了，现在投的算明天；明天的 {limit} 封已经投满了。" if key != today()
               else f"今天已经投了 {used} 封（上限 {limit} 封），明天再来吧。")
    return {"game_day": day_text(key), "used": used, "limit": limit, "can": not why, "why": why,
            "delivery_time": (get_config("lovemail_delivery_time", "22:00").replace('"', "").strip() or "22:00")}
