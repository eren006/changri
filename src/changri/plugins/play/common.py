"""公用的：常量、找角色、往个人群 / 房间群推消息、邀请文案。"""

import re
from changri.core.terms import room_kind, tr

import nonebot
from nonebot import logger, on_command
from nonebot.adapters.qq import Bot, GroupMessageCreateEvent

from changri.core.buttons import Btn, card
from changri.core import admins, messaging, pool, qqmanager, qqpool, roles, roomlog, rooms, undelivered
from changri.core.errlog import is_content_error
from changri.core.qqsend import make_send, reply_buttons, send_to_group


NEED_ROLE = "你还没有角色。在你的个人群里发「创建新角色 名字」就能创建。"
NOT_ADMIN = "❌ 这条指令只有管理员能用。"
SEP = re.compile(r"[/、，,]")


def _cmd(name: str, aliases: set[str] | None = None):
    return on_command(name, aliases=aliases or set(), priority=10, block=True)


def _me(bot: Bot, event: GroupMessageCreateEvent):
    return roles.find_role_for_sender(bot.self_id, event.group_openid, event.author.member_openid)


def _is_admin(bot: Bot, event: GroupMessageCreateEvent) -> bool:
    return admins.is_admin(bot.self_id, event.author.member_openid)


def _names(text: str) -> list[str]:
    return [x.strip() for x in SEP.split(text) if x.strip()]


def _resolve(names: list[str]) -> tuple[list, str]:
    found, missing = [], []
    for n in names:
        r = roles.get_role_by_name(n)
        (found if r else missing).append(r or n)
    return found, ("、".join(missing) if missing else "")


async def _push(role_id: int, text: str, at: bool = True, buttons=None, md: str = "", ref: str = "") -> bool:
    """ref：给了的话，没送到就先留着，等 TA 的群能收了再补送（core/undelivered.save）。"""
    ok, _ = await _push_keep(role_id, text, at, buttons, md, ref)
    return ok


async def _push_keep(role_id: int, text: str, at: bool = True, buttons=None, md: str = "", ref: str = "") -> tuple[bool, str]:
    ok, info = await messaging.push_to_role(role_id, text, make_send(), at, buttons, md)     # 发到角色群时默认自动 @ 本人（见 messaging.push_to_role_ex）
    if not ok and ref and not is_content_error(info):
        undelivered.save(role_id, text, ref, at, buttons, md)
    return ok, info


def _own_clash(bot: Bot, event: GroupMessageCreateEvent, me, text: str) -> str:
    """指令没成的提示：不在自己的个人群里发的，去掉「你在几点有什么安排」的细节，免得群里别人看到（rooms.hide_own_clash）。"""
    return text if roles.is_own_group(me["id"], bot.self_id, event.group_openid) else rooms.hide_own_clash(text)


def _qq_hint(role_id: int, room) -> str:
    """房间分到的是 QQ 小号管的群（卡拉不在里面，靠绑定的 QQ 认人），这个人又还没绑 QQ：提醒一句，不然他在群里说话不算到场、发指令也认不出。"""
    if not room or not room["pool_id"]:
        return ""
    g = pool.get(room["pool_id"])
    if not g or not pool.is_qq_only(g) or roles.qqs_of_role(role_id):
        return ""
    return "\n⚠️ 你还没绑 QQ：这个房间群里认人靠 QQ 号，不绑的话说话不算到场、群里发指令也认不出你。先在个人群发「绑定QQ 你的QQ号」。"


async def finish_with_gid(matcher, text: str, room) -> None:
    """回执里不写群号（回执太长会变成图，图里的点不了），群号另回一条普通文字。没有群号的只发回执。
    回执下面挂「改时间」「取消」，发起的人不用去记房间号怎么写（作者 2026-12-26 定）。"""
    gid = rooms.real_gid(room) if room else ""
    btns, note = _room_btns(room, "取消") if room else ([], "")
    if btns:
        await reply_buttons(matcher, f"{text}\n{note}", btns, plain=text)
    else:
        await matcher.send(text)
    await matcher.finish(join_msg([gid]) if gid else None)


async def _push_group(role_id: int, room) -> bool:
    """分配到群号的通知拆成两条里的第二条：不 @、纯文字，群号独占一行（QQ 会标蓝，点一下就能申请加群，见 overview.join_msg）。"""
    return await _push(role_id, _join_line(room), at=False, ref=f"room:{room['id']}")


async def _to_group(bot_id: str, group_openid: str, text: str, buttons=None) -> bool:
    """往房间群里说一句。返回是否发出去了。buttons：官方机器人在的群才挂得上，QQ 小号说话不能带按钮。"""
    if group_openid.startswith(pool.QQ_PREFIX):          # 只有群号的房间群：卡拉不在里面，由监听的 QQ 号在群里说
        err = await qqmanager.room_say(bot_id, group_openid[len(pool.QQ_PREFIX):], text, [])
        if err:
            logger.warning(f"[房间] 群里发话失败：{err}")
        return not err
    bot = nonebot.get_bots().get(bot_id)
    if bot is None:
        return False
    try:
        if buttons:
            await make_send()(bot_id, group_openid, text, buttons)
        else:
            await send_to_group(bot, group_openid, text)
        return True
    except Exception as e:  # noqa: BLE001
        logger.warning(f"[房间] 发群失败：{e}")
        return False


from changri.core.overview import group_line as _group_line, join_line as _join_line, join_msg, slot_text as _slot  # noqa: E402


RP_FORMAT_TIP = "✍️ 写戏的格式：先写角色名，再写正文，中间用冒号、空格或换行隔开都行。不按这个格式写的算闲聊，不进存档，也不算字数"

PHONE_COLON_TIP = "。电话里可以不写名字，直接用冒号开头，比如「：喂？是我」"


WECHAT_TIP = "💬 微信随便聊：不复盘、不记弧长、不算字数，也没有结戏奖励。要回看可以发「复盘 房间号」，整句写在括号里的话不放"     # 作者 2026-11-27：开微信的时候就说清楚
WECHAT_REVIEW_TIP = "💬 微信随便聊：不记弧长、不算字数，也没有结戏奖励；结束后会发复盘，说的话都会放进去，不想放的写在括号里"     # 后台打开了「微信也复盘」


def _room_text(room, who_from: str = "") -> str:
    """通知的第一条：@ 本人 + 类型、时间地点、参与者 + 须知（跟长日系统一样）。群号另发第二条（_push_group）。"""
    mem = "、".join(m["name"] for m in rooms.members(room["id"]))
    head = f"💌 {who_from} 向你发起了{room_kind(room)}" if who_from else f"💌 {room_kind(room)}"
    tips = [tr(WECHAT_REVIEW_TIP if rooms.wechat_review() else WECHAT_TIP) if room["kind"] == "微信" else RP_FORMAT_TIP + (tr(PHONE_COLON_TIP) if room["kind"] in roomlog.COLON_KINDS else "")]
    gi = rooms.group_info(room)
    date = room_kind(room) if room["kind"] == "约会" else tr("约会")
    if gi and not gi[1].startswith(pool.QQ_PREFIX):                     # 官方机器人的群：它查不了群成员，要说过话才算到场
        tips.append("到场 ➜ 进群后随便说一句，才算到场")
    if rooms.is_official(room):                                          # 官约 / 官电：玩家改不了时间，也不能拒（rooms.decline_check）
        tips.append("时间由管理员安排，来不了请联系管理员")
    elif room["kind"] in rooms.NO_DECLINE_KINDS:                         # 心愿这类也不能拒，只写改时间
        tips.append(f"修改时间 ➜ 修改时间线 R{room['id']} D{room['day']} 新时间（个人群里也能发）")
    elif room["kind"] not in rooms.NO_TIMELINE:
        tips += [f"修改时间 ➜ 修改时间线 R{room['id']} D{room['day']} 新时间（个人群里也能发）", f"不想参加 ➜ 拒绝{date} R{room['id']}（只能在开始写戏之前；整场取消，所有人的时间线都拿掉）"]
    tips.append(f"结束互动 ➜ 在{date}群里直接发「结束{room_kind(room)}」")
    return f"{head}\n{_slot(room)}\n参与者：{mem}\n房间号 R{room['id']}\n\n" + "\n".join(tips)


def _end_btn(room, label: str = "") -> Btn | None:
    """「结束约会 R12」，只填进输入框：结束了不能反悔。节目组排的、还不到能提前结束的时候没有（rooms.early_end_why）。"""
    if rooms.early_end_why(room):
        return None
    word = f"结束{room_kind(room)}"
    return Btn(label or word, f"{word} R{room['id']}", enter=False, style="secondary")


def _room_btns(room, off: str = "不去了") -> tuple[list[Btn], str]:
    """一场约会下面的「改时间」和「不去了 / 取消」，只填进输入框；返回 (按钮, 一句说明)。
    节目组排的、不占时间线的（微信）没有；心愿不能单方面取消，只有「改时间」。能不能做的判断跟 rooms.decline_check 一样。"""
    if rooms.is_official(room) or room["kind"] in rooms.NO_TIMELINE:
        return [], ""
    rid, kind = room["id"], room_kind(room)
    btns = [Btn("改时间", f"修改时间线 R{rid} D{room['day']} ", enter=False)]
    note = "改时间：点一下，在最后接着写新时间再发" + ("。" if room["kind"] in rooms.SOLO_KINDS else "，大家都同意才生效。")
    if room["kind"] not in rooms.NO_DECLINE_KINDS:
        date = kind if room["kind"] == "约会" else tr("约会")
        btns.append(Btn(off, f"拒绝{date} R{rid}", enter=False, style="secondary"))
        note += f"{off}：会取消整场，开始写戏以后就不能取消了。"
    return btns, note


def _room_card(room, who_from: str = "", extra: str = "") -> tuple[str, list[Btn]]:
    """邀请的排版版（作者 2026-12-26 看过示意图）：标题、引用块里的时间地点人物、两三句须知，按钮只填进输入框。
    内容跟 _room_text 对应，那一份留着给发不了按钮时用；能不能改时间、能不能不去，两边的判断要一样。"""
    rid, kind = room["id"], room_kind(room)
    head = f"💌 {who_from} 向你发起了{kind}" if who_from else f"💌 {kind}"
    place = room["place"] or ""
    when = _slot(room).removesuffix(f" @{place}") if place else _slot(room)
    quote = [when, place, "、".join(m["name"] for m in rooms.members(rid)), f"房间号 R{rid}"]
    if room["kind"] == "微信":
        body = [tr(WECHAT_REVIEW_TIP if rooms.wechat_review() else WECHAT_TIP)]
    else:
        body = ["写戏：先写角色名，再写正文，比如「阿青：你来啦」。不这样写的算闲聊，不进存档，也不算字数。"
                + (tr("电话里可以不写名字，直接用冒号开头。") if room["kind"] in roomlog.COLON_KINDS else "")]
    gi = rooms.group_info(room)
    if gi and not gi[1].startswith(pool.QQ_PREFIX):
        body.append("进群后随便说一句，才算到场。")
    body.append(f"聊完在群里发「结束{kind}」。")
    btns, note = _room_btns(room)
    if rooms.is_official(room):
        body.append("时间由管理员安排，来不了请联系管理员。")
    if extra.strip():
        body.append(extra.strip())
    return card(head, [x for x in quote if x], body, note), btns


async def _invite(role_id: int, room, who_from: str = "", fix=None) -> tuple[bool, str]:
    """发邀请：第一条 @ + 时间地点人物 + 须知，第二条纯文字、群号独占一行。fix 可对第一条做替换（官约、官电的标题）。
    返回第一条（邀请正文）有没有发到、没发到的原因。"""
    text = _room_text(room, who_from)
    if fix:
        text = text.replace(*fix)
    hint = _qq_hint(role_id, room)
    md, btns = _room_card(room, who_from, hint)
    if fix:
        md = md.replace(*fix, 1)
    ok, info = await _push_keep(role_id, text + hint, True, btns, md, ref=f"room:{room['id']}")
    await _push_group(role_id, room)
    return ok, info


def _why_missed(info: str) -> str:
    """推送没发到的原因，说成管理员看得懂的话。"""
    if "没有可用的群" in info:
        return "TA 还没有认个人群"
    if "不在线" in info:
        return "机器人当时不在线"
    return "可能是 TA 的个人群没开主动发言"


def _missed_line(missed: list[tuple[str, str]]) -> str:
    """[(名字, 原因)] → 「⚠️ 没发到：乙、丙（可能是 TA 的个人群没开主动发言）」，同一个原因的合在一起。没有返回空串。"""
    if not missed:
        return ""
    by: dict[str, list[str]] = {}
    for name, info in missed:
        by.setdefault(_why_missed(info), []).append(name)
    return "⚠️ 没发到：" + "；".join(f"{'、'.join(ns)}（{why}）" for why, ns in by.items()) + "。请私下告诉 TA；没开主动发言的，请 TA 在个人群设置里打开「机器人主动在群聊内发言」。"


def notified_line(missed: list[tuple[str, str]]) -> str:
    """发起人看到的最后一句：都送到了才说「对方已收到通知」，有人没收到就照实说（作者 2026-12-26 定）。missed：[(名字, 原因)]。"""
    if not missed:
        return "对方已收到通知。"
    names = "、".join(n if n == "对方" else f"「{n}」" for n, _ in missed)
    if all(is_content_error(why) for _, why in missed):
        return f"⚠️ {names}没收到通知：里面有 QQ 不让发的字（多半是地点）。请私下告诉 TA。"
    return f"⚠️ {names}还没收到通知：TA 的群现在收不到机器人的消息。能收了会自动补送，着急的话先私下告诉 TA。"


async def _warn_name(room, g, err: str) -> None:
    """房间开了但群名没改成：马上告诉后台群（不等掉线满 30 分钟的提醒）。没设后台群或没发出去，就只在本机后台提醒，不退回公告群。"""
    from changri.core import announce, errlog
    off = "没有连上" in err or "没有回应" in err or not pool.link_ready(g)      # 有时小号已经掉了、程序还说连着，只是不回应：也算掉线
    why = ("QQ 小号多半掉线了。\n怎么办：到登录小号的那个程序里看一眼，掉了就重新扫码登录。" if off else
           "小号多半不是这个群的管理员。\n怎么办：请群主在 QQ 里把小号设为这个群的管理员。")
    text = (f"⚠️ R{room['id']} {room_kind(room)}已经开好了，但群 {g['real_gid']} 的群名没改成。\n{why}\n"
            "弄好以后群名会自动补上，不用重新开房。着急的话，也可以在 QQ 里手动改群名，不影响使用。")
    staff = announce.get_backstage()
    if not (staff and await _to_group(staff[0], staff[1], text)):
        errlog.note_setup("群名没改成", text.lstrip("⚠️ "))


async def _announce_in_room(room_id: int) -> None:
    """房间领到群后，在那个群里发一条说明。"""
    r = rooms.get(room_id)
    gi = rooms.group_info(r) if r else None
    if not gi:
        return
    mem = "、".join(m["name"] for m in rooms.members(room_id))
    if gi[1].startswith(pool.QQ_PREFIX):                                 # 房间群：只改群名，不发言
        g = pool.get(r["pool_id"])
        err = await qqmanager.room_rename(gi[0], g, qqpool.room_name(r, [m["name"] for m in rooms.members(room_id)]))
        if err:
            await _warn_name(r, g, err)
        return
    await _to_group(gi[0], gi[1], f"📌 R{room_id} {room_kind(r)}\n{_slot(r)}\n参与者：{mem}\n参与者请进群后在这里聊；聊完发「结束{room_kind(r)}」。群里没有的人，进群后随便说一句就算到场。",
                    [b for b in (_end_btn(r),) if b])
