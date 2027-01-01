"""发短信/送礼的规则，QQ 指令和小手机网页共用同一份：时段、长度、礼品店、每日上限、冷却、拉黑、投递。
返回 (成功入队, 要告诉发件人的话)。「成功入队」= 记下了（包括静默拉黑、对方暂时收不到先记下重试）。"""
from . import blocks, gifts, godmode, messaging, msgimages, smskinds, windows
from .db import get_config, get_int

KIND_NAME = {"sms": "短信", "gift": "礼物"}
GIFT_NAME_MAX = 30
PHOTO_GIFT = "一张照片"          # 照片礼物没写礼物名时叫这个


def photo_gift(gift: str) -> tuple[str, str]:
    """带了图的礼物 = 照片礼物：图就是礼物，不走礼品店。返回 (礼物名, 错误)。
    写了礼品店的编号（或者名字和礼品店里的一样）就拒：礼品店的礼物是图鉴里收集来的，不能附图，免得两种礼物混在一起。"""
    gift = (gift or "").strip()
    if not msgimages.gift_enabled():
        return "", "现在礼物不能附图片。"
    if gifts.enabled():
        shop = gifts.parse_code(gift) is not None or any(x["name"] == gift for x in gifts.items())
        if shop:
            return "", "🖼 礼品店的礼物不能附图片。想送照片的话，礼物名写别的（或者不写），图片本身就是礼物。"
    return gift or PHOTO_GIFT, ""


def precheck(me, target, kind: str, gift: str, content: str, has_image: bool = False, photo: bool = False, skip_cooldown: bool = False,
             sub_id: int = 0) -> str:
    """能发返回空串，否则返回原因（不会入队）。skip_cooldown：一次送给好几个人时，第二份起不看冷却（次数照扣）。sub_id：短信的种类（core/smskinds.py）。"""
    closed = windows.check("sms") or godmode.check(me["id"], kind) or (smskinds.closed(sub_id, me["id"]) if kind == "sms" else "")
    if closed:
        return closed
    if target["id"] == me["id"]:
        return "不能发给自己。"
    limit_len = get_int("msg_max_len", 200)
    if kind == "gift":
        long = messaging.too_long("礼物名", gift, GIFT_NAME_MAX) or messaging.too_long("留言", content, limit_len)
    else:
        long = messaging.too_long(smskinds.name(sub_id), content, limit_len, split=True)
    if long:
        return long
    if kind == "sms" and not content.strip() and not has_image:
        return "短信内容不能为空。"
    if kind == "gift" and not gift.strip():
        return "要写送什么礼物。"
    if kind == "gift" and not photo and gifts.only_preset() and gift not in gifts.catalog():
        return "礼物要从礼品店里选，发「礼品店」看有什么。"
    lim = messaging.daily_limit(kind, sub_id)
    used = messaging.day_count(me["id"], kind, sub_id)
    if lim > 0 and used >= lim and kind == "sms":
        return smskinds.used_up(me["id"], sub_id, used, lim)
    if lim > 0 and used >= lim:
        return f"今天的{KIND_NAME[kind]}次数用完了（{used}/{lim}），天数更新后再发。"
    left = 0 if skip_cooldown else messaging.cooldown_left(me["id"], kind)
    if left:
        return messaging.too_fast(left)
    return ""


async def send(me, target, kind: str, gift: str, content: str, sign: str, send_fn, images: list[bytes] | None = None, gift_by_name_ok: bool = False,
               skip_cooldown: bool = False, sub_id: int = 0, from_phone: bool = False) -> tuple[bool, str]:
    from . import phonegate, qqface
    content = qqface.to_text(content)                        # 要赶在查字数、违禁词、混乱短信撕字之前
    # 暂停通讯 → 没有进行中的季度 → 违禁词（连礼物名、自定义落款一起查）。QQ 和小手机同一道闸（作者 2026-11-28 要统一）；只有「小手机暂停」不管群里（作者 2026-12-25 定）
    gate = phonegate.gate_send(me["name"], KIND_NAME[kind], gift, content, sign, phone=from_phone)
    if gate:
        return False, gate
    images = list(images or [])[:1]                          # 每条最多 1 张
    photo = kind == "gift" and bool(images)
    if photo:                                                # 照片礼物：不走礼品店
        gift, why = photo_gift(gift)
    elif kind == "gift":
        gift, why = gifts.resolve(gift, gift_by_name_ok, role_id=me["id"])       # 礼品店的礼物只能送图鉴里有的
    else:
        why = ""
    if why:
        return False, why
    for data in images:
        why = msgimages.check(data)
        if why:
            return False, why
    bad = precheck(me, target, kind, gift, content, has_image=bool(images), photo=photo, skip_cooldown=skip_cooldown, sub_id=sub_id)
    if bad:
        return False, bad
    sign = sign.strip() if sign and sign.strip() != me["name"] else ""
    aid = None
    if sign:                                                 # 自定义署名：登记成化名，收件人才能按名字回；名字不能冒充人、不能和别人重
        from . import aliases
        ok, why, aid = aliases.claim(me["id"], target["id"], sign)
        if not ok:
            return False, why
        sign = aliases.get(aid)["alias"]
    lim = messaging.daily_limit(kind, sub_id)
    used = messaging.day_count(me["id"], kind, sub_id)
    chaos = _chaos(me, target, kind, content, sign) if smskinds.allows(sub_id, "chaos") else None
    original = content
    to_id = target["id"]
    if chaos:
        content, to_id = chaos["shown"], chaos["true_to"]
        if aid:                                              # 落款就是匿名，不出「落款写错」：换成真名会串线（同 aliases._chaos）
            chaos["sign"] = sign
        else:
            sign = chaos["sign"] if chaos["sign"] != me["name"] else sign
    lost = False
    if kind == "gift":
        lost, to_id = _gift_chaos(me, target)
    stray = bool(aid) and to_id != target["id"]               # 误投：第三个人不在这段匿名对话里
    mid = messaging.queue_message(kind, me["id"], to_id, gift, content, sign, alias_id=None if stray else aid, photo=photo, sub_id=sub_id)
    if stray:
        from .db import get_conn
        with get_conn() as conn:
            conn.execute("UPDATE messages SET orig_alias=? WHERE id=?", (aid, mid))
    if to_id != target["id"] or content != original:          # 出了岔子：发件人的小手机按他原本写的、原本发给谁显示，不穿帮
        messaging.set_original(mid, target["id"] if to_id != target["id"] else 0, original if content != original else None)
    for data in images:
        msgimages.save(mid, data)
    if chaos:                                                 # 后续（撕走的半截、公告）等真送到了再做，补送成功的也做
        from . import chaosletter
        chaosletter.attach(chaos.get("log_id", 0), mid, chaos)
    tail = f"（今天 {used + 1}/{lim}）" if lim > 0 else ""
    ok_text = f"{(smskinds.get(sub_id) or {}).get('name', '') if sub_id else ''}已送达「{target['name']}」。{tail}发错了 2 分钟内可以撤回。"
    blk = blocks.get_block(to_id, me["id"])          # 看的是最后真正会收到的人有没有拉黑我（送错了人就看那个人）
    if blk:
        messaging.mark_blocked(mid, bool(blk["silent"]))
        if blk["silent"]:    # 静默：发件人看到和正常送达一模一样的提示
            return True, ok_text
        from . import roles
        got = roles.get_role(to_id)
        return False, f"❌ {got['name'] if got else target['name']} 已拒绝你的联络。"
    from . import milestone
    milestone.bump(KIND_NAME[kind])                          # 「第 N 次记录」公告
    if lost:                 # 礼物在路上丢了：谁也没收到，送的人看到的和正常送达一样，次数和冷却照算
        messaging.mark_lost(mid)
        return True, ok_text
    if await messaging.deliver(mid, send_fn, shown_to=target["id"] if to_id != target["id"] and kind == "gift" else 0):
        await after_delivered(mid, send_fn)
        return True, ok_text
    if refused := messaging.refused_by_qq(mid, target["name"]):
        return refused
    return True, messaging.waiting_text(target["name"])


# ---------- 混乱短信（额外）：开着时短信可能出岔子 ----------

def _gift_chaos(me, target, rng=None) -> tuple[bool, int]:
    """开了「混乱短信」时礼物也可能出岔子：先掷「丢失」，没丢再掷「送错人」（随机换成另一位嘉宾）。
    返回 (丢了没有, 真正收到的人)。两个概率默认都是 0。"""
    import random

    from . import chaosletter, extensions
    rng = rng or random
    if not extensions.is_enabled("chaos_letter"):
        return False, target["id"]
    if rng.random() * 100 < chaosletter.pct("chaos_gift_lost", 0):
        return True, target["id"]
    if rng.random() * 100 < chaosletter.pct("chaos_gift_mis", 0):
        other = chaosletter.pick_others({me["id"], target["id"]}, rng)
        if other:
            return False, other
    return False, target["id"]


def _chaos(me, target, kind: str, content: str, sign: str):
    """开了「混乱短信」就按概率改这条短信；没出岔子（或没开、不是短信、只有图片）返回 None。"""
    from . import chaosletter, extensions
    if kind != "sms" or not content.strip() or not extensions.is_enabled("chaos_letter"):
        return None
    shown_from = dict(me) if not sign else {**dict(me), "name": sign}       # 自定义署名的，落款写错时换掉的是署名
    c = chaosletter.compose(shown_from, target, content)
    if sign:
        c["sign"], c["effects"] = sign, [e for e in c["effects"] if e != "落款写错"]
    if not c["effects"]:
        return None
    c["log_id"] = chaosletter.log(me["id"], target["id"], c, content)
    return c


async def after_delivered(mid: int, send_fn) -> None:
    """短信 / 礼物真送到对方群之后要做的事：截信器（发件人身上）、回音壁（收件人身上）、混乱短信的后续。
    当场送到的和后来自动重试送到的都走这里（messaging.retry_pending 回调）。匿名短信只做混乱后续，不触发截信器 / 回音壁（会露出化名背后是谁）。"""
    from .db import get_conn
    with get_conn() as c:
        m = c.execute("SELECT m.*, f.name AS from_name, t.name AS to_name FROM messages m JOIN roles f ON f.id=m.from_role_id "
                      "JOIN roles t ON t.id=m.to_role_id WHERE m.id=?", (mid,)).fetchone()
    if not m or m["kind"] != "sms":
        return
    shown_from = m["sign"] or m["from_name"]
    if not (m["alias_id"] or m["orig_alias"]) and smskinds.allows(m["sub_id"], "tap"):
        from . import specials
        specials.on_sms(m["from_role_id"], m["to_role_id"], shown_from, m["to_name"], m["content"] or "")
    c = await _chaos_after(mid, send_fn)
    if smskinds.allows(m["sub_id"], "drop"):
        await _public_drop(m, shown_from, c, send_fn)


async def _chaos_after(mid: int, send_fn) -> dict | None:
    """撕成两半的后半截送到第三个人。锦上添花，失败不影响短信本身。只做一次。返回这条短信出的岔子（没出岔子 None），公开掉落要用里面的收件人写法。"""
    from . import chaosletter
    c = chaosletter.take_after(mid)
    if not c:
        return None
    try:
        if c["torn"]:
            third, tail = c["torn"]
            chaosletter.log_torn(c["log_id"], third, tail, c["sign"])
            await messaging.push_to_role(third, f"📩 一条撕坏的短信飘到了你这里\n……{tail}\n落款：{c['sign']}", send_fn)
    except Exception as e:  # noqa: BLE001
        import logging
        logging.getLogger(__name__).warning("[混乱短信] 后续处理失败：%s", e)
    return c


def _shown_to(m) -> str:
    """公开掉落里写的收件人：回给化名的短信写化名，不写化名背后是谁。"""
    if m["alias_id"]:
        from . import aliases
        a = aliases.get(m["alias_id"])
        if a and m["to_role_id"] == a["owner_id"]:
            return a["alias"]
    return m["to_name"]


async def _public_drop(m, shown_from: str, chaos: dict | None, send_fn) -> None:
    """短信公开掉落：每条送到的短信都按「公开掉落的概率」掉到戏群 / 公告群，跟出没出岔子无关（作者 2026-12-07 定：出岔子管出岔子，掉落管掉落）。
    掉出去的是收件人看到的样子：出了岔子就掉改过的那版，不掉原文（作者定）。发不出去不影响短信本身。"""
    import random

    from . import announce, msgimages, publicfeed, season
    if get_config("letter_public_send", "0") != "1" or random.random() * 100 >= get_int("letter_public_chance", 50):
        return
    if season.phase() == "prep":                    # 筹备期不往群里掉（作者 2026-12-18：日程正式开始前不通报短信礼物）
        return
    targets = announce.broadcast_targets("letter")
    if not targets:
        return
    from .messaging import hide_sender
    to = "某人" if get_config("letter_hide_receiver", "0") == "1" else (chaos["to_name"] if chaos else _shown_to(m))   # 后台选了「匿名」就只写某人（作者 2026-12-13 定，默认实名）
    if hide_sender("letter"):
        shown_from = "有人"
    body = (m["content"] or "").strip() or ("（一张图片）" if msgimages.blobs(m["id"]) else "")
    line = f"📩 {m['sub'] or '有一条短信'}掉了出来……\n{shown_from} 发给 {to}：\n「{body}」"
    # 等待群回复时也要拦住另一端的撤回。全部失败才解除。
    if not messaging.mark_dropped(m["id"]):
        return
    if not await publicfeed.broadcast("letter", line, targets, send_fn):
        messaging.mark_dropped(m["id"], False)


async def recall(m) -> None:
    """撤回 messaging.last_recallable 找到的那一条：先撤文字（失败就抛出去，调用方告诉玩家），再撤跟着发的图片（撤不掉不影响）。
    对方根本没收到的（静默拉黑、路上丢了）群里没有消息可撤，只记成已撤回，发件人看到的跟平常一样。"""
    if messaging.dropped_block(m["from_role_id"], msg_id=m["id"]):
        raise RuntimeError(messaging.DROPPED_NO_RECALL)
    if m["status"] != "sent":
        messaging.mark_recalled(m["id"])
        return
    import nonebot

    from .qqsend import recall_group_message
    bot = nonebot.get_bots().get(m["delivered_bot"])
    if bot is None:
        raise RuntimeError("对方群所在的机器人现在不在线")
    await recall_group_message(bot, m["delivered_group"], m["delivered_msg_id"])
    for img in (m["delivered_img_ids"] or "").split(","):
        if img:
            try:
                await recall_group_message(bot, m["delivered_group"], img)
            except Exception as e:  # noqa: BLE001
                import logging
                logging.getLogger(__name__).warning("[撤回] 图片没撤掉：%s", e)
    messaging.mark_recalled(m["id"])


ASK_ADMIN = "请联系管理员帮你撤回。"          # 自己撤不了时都这么说（作者 2026-12-23 定）


def too_late_text(m) -> str:
    """发出去超过 2 分钟、机器人撤不了的短信 / 礼物：告诉玩家找管理员。"""
    return f"发给「{m['to_name']}」的{word_of(m)}已经超过 2 分钟，撤不回来了。{ASK_ADMIN}"


async def recall_rel(d, to_id: int, to_name: str) -> str:
    """关系线的一段从线里撤掉以后，把当时发到对方群里的那条消息也撤掉。d：被撤的那一段（rel_details 的一行）。
    返回要补给玩家看的话；群里那条一起撤了，或者本来就没发到群里，返回空串。"""
    import time

    import nonebot

    from .qqsend import RecallTooLate, recall_group_message
    late = f"⚠️ 不过之前发到「{to_name}」群里的那条消息已经超过 2 分钟，撤不回来了。{ASK_ADMIN}"
    if time.time() - d["created_ts"] > messaging.RECALL_WINDOW:
        return late if any(g["group_openid"] for g in messaging.list_groups(to_id)) else ""     # 对方没有能收消息的群：当时就没发出去
    if not d["told_group"]:
        return ""
    try:
        bot = nonebot.get_bots().get(d["told_bot"])
        if bot is None or not d["told_msg_id"]:
            raise RuntimeError("机器人不在线，或者没拿到那条消息的编号")
        await recall_group_message(bot, d["told_group"], d["told_msg_id"])
    except RecallTooLate:
        return late
    except Exception as e:  # noqa: BLE001
        import logging
        logging.getLogger(__name__).warning("[撤回] 关系线发到群里的那条没撤掉：%s", e)
        return f"⚠️ 不过之前发到「{to_name}」群里的那条消息没能撤掉。{ASK_ADMIN}"
    return ""


def word_of(m) -> str:
    """这条叫什么：短信 / 小纸条 / 礼物。"""
    return m["sub"] or KIND_NAME[m["kind"]]
