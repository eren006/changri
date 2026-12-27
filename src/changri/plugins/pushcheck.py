"""个人群能不能收到机器人主动发的消息：建好角色就发一张设置图（作者 2026-12-26 定），绑完 QQ 当场试，收不到就教玩家打开；能收了把等着的补给 TA（core/undelivered.py）。"""
from pathlib import Path

from nonebot import logger, on_command, on_notice
from nonebot.adapters.qq import Bot, GroupMessageCreateEvent, MessageSegment
from nonebot.adapters.qq.event import GroupMsgReceiveEvent, GroupMsgRejectEvent
from nonebot.message import event_postprocessor

from changri.core import grpperm, messaging, roles, undelivered
from changri.core.buttons import Btn
from changri.core.db import get_conn
from changri.core.errlog import is_no_push_error
from changri.core.qqsend import make_reply_send, make_send, reply_buttons

PIC = Path(__file__).resolve().parent.parent / "admin" / "static" / "qq-bot-group-permissions.jpg"
STEPS = "1. 点群右上角的 ≡，进群设置\n2. 点「群机器人」，再点「管理」\n3. 点我的名字\n4. 第一项选「获取群内全部消息」，第二项「机器人主动在群聊内发言」打开"
HOW = f"请群主照图设好这两项：\n{STEPS}\n设好以后点下面的按钮，我再试一次。"
SHOW = f"再请群主照这张图设好两项，不然别人约你、给你发消息，你会收不到：\n{STEPS}"
REPLY_MAX = 5              # QQ：一条消息最多回 5 次


async def _try(role_id: int) -> str:
    """往个人群主动发一句。返回 ok / no（没打开开关）/ unknown（掉线、限频这类，说不准）。"""
    ok, info = await messaging.push_to_role(role_id, "📮 以后有人约你、给你发短信，我会在这个群里告诉你。", make_send())
    return "ok" if ok else "no" if is_no_push_error(info) else "unknown"


async def _teach(matcher, bot: Bot, event, head: str) -> None:
    await reply_buttons(matcher, f"{head}\n{HOW}", [Btn("我打开了", "我打开了")], per_row=1, plain=f"{head}\n" + HOW.replace("点下面的按钮", "发「我打开了」"))
    try:
        await bot.send(event, MessageSegment.file_image(PIC.read_bytes()))
    except Exception as e:  # noqa: BLE001  图只是帮忙看的，发不出去不要紧
        logger.warning(f"[主动发言] 教学图没发出去：{e}")


async def show_settings(bot: Bot, event) -> None:
    """建好角色后直接发设置图，步骤写在同一条里。图发不出去就只发步骤。"""
    try:
        await bot.send(event, MessageSegment.text(SHOW) + MessageSegment.file_image(PIC.read_bytes()))
        return
    except Exception as e:  # noqa: BLE001
        logger.warning(f"[主动发言] 设置图没发出去，改发文字：{e}")
    try:
        await bot.send(event, SHOW.replace("照这张图", "按下面的步骤"))
    except Exception as e:  # noqa: BLE001  不能影响建角色
        logger.warning(f"[主动发言] 设置步骤也没发出去：{e}")


async def check(matcher, bot: Bot, event: GroupMessageCreateEvent, role) -> bool:
    """绑完 QQ 时叫一次。已经知道能发的群不再试；试不出来就不说。返回有没有发教学（里面带着设置图）。"""
    try:
        if not role or not roles.is_own_group(role["id"], bot.self_id, event.group_openid) or grpperm.status(event.group_openid)["push"] is True:
            return False
        if await _try(role["id"]) == "no":
            await _teach(matcher, bot, event, "⚠️ 我现在还不能主动给你发消息。别人约你、给你发短信，你会收不到。")
            return True
    except Exception as e:  # noqa: BLE001  试不了不能影响建角色
        logger.warning(f"[主动发言] 建角色时没试成：{e}")
    return False


opened = on_command("我打开了", priority=10, block=True)


@opened.handle()
async def _(bot: Bot, event: GroupMessageCreateEvent):
    role = roles.find_role_for_sender(bot.self_id, event.group_openid, event.author.member_openid)
    if not role or not roles.is_own_group(role["id"], bot.self_id, event.group_openid):
        await opened.finish("请在你自己的个人群里发。")
    got = await _try(role["id"])
    if got == "ok":
        await undelivered.flush(role["id"], make_send())
        await opened.finish("✅ 好了，以后的消息都能收到。")
    if got == "no":
        await _teach(opened, bot, event, "还是发不了，开关好像没打开。")
        await opened.finish()
    await opened.finish("刚才没试成，过一会儿再发一次「我打开了」。")


# ---------- 补送 ----------

switch = on_notice(priority=5, block=False)


@switch.handle()
async def _(bot: Bot, event: GroupMsgReceiveEvent):
    """群主打开了「机器人主动在群聊内发言」：QQ 会来说一声，把等着的马上补过去。"""
    grpperm.note_push(event.group_openid, True)
    with get_conn() as c:
        ids = [r["role_id"] for r in c.execute("SELECT role_id FROM role_groups WHERE bot_id=? AND group_openid=?", (bot.self_id, event.group_openid))]
    for rid in ids:
        await undelivered.flush(rid, make_send())


@switch.handle()
async def _(event: GroupMsgRejectEvent):
    grpperm.note_push(event.group_openid, False)


@event_postprocessor
async def _on_talk(bot, event):
    """TA 在自己的个人群说话了：趁机用「回复」把等着的补给 TA，不需要开主动发言。放在所有指令处理完之后。"""
    if not isinstance(event, GroupMessageCreateEvent):
        return
    try:
        role = roles.find_role_for_sender(bot.self_id, event.group_openid, event.author.member_openid)
        if not role or not roles.is_own_group(role["id"], bot.self_id, event.group_openid):
            return
        room = min(3, REPLY_MAX - getattr(event, "_reply_seq", 0))
        if room > 0:
            await undelivered.flush(role["id"], make_reply_send(bot, event), limit=room)
    except Exception as e:  # noqa: BLE001  补不了下次再补
        logger.warning(f"[补送] 趁玩家说话补送时出错：{e}")
