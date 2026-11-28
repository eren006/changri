"""催没绑 QQ 的玩家去绑（规则在 core/bindnag.py）：个人群里回完消息补一句提醒，每天定时 @ 一次。"""
import nonebot
from nonebot import logger
from nonebot.adapters.qq import Bot, GroupMessageCreateEvent
from nonebot.message import event_postprocessor

from changri.core import bindnag, roles
from changri.core.db import per_bot
from changri.core.qqsend import make_send

nonebot.require("nonebot_plugin_apscheduler")
from nonebot_plugin_apscheduler import scheduler  # noqa: E402


@event_postprocessor
async def _tail(bot: Bot, event: GroupMessageCreateEvent):
    """所有指令处理完以后再补这一句，排在机器人的回复后面。只在本人的个人群里补；正在绑的那条不补。"""
    try:
        if "绑定" in event.get_plaintext():
            return
        role = roles.find_role_for_sender(bot.self_id, event.group_openid, event.author.member_openid)
        if not role or not roles.is_own_group(role["id"], bot.self_id, event.group_openid):
            return
        text = bindnag.tail_text(role["id"])
        if text:
            await bot.send(event, text)
            bindnag.mark_tail(role["id"])            # 发出去了才算今天提醒过（被动回复次数用完之类发不出去的，下一条再试）
    except Exception as e:  # noqa: BLE001  提醒发不出去不能影响别的
        logger.warning(f"[绑定提醒] 补提醒失败：{e}")


@scheduler.scheduled_job("interval", seconds=60, id="bind_nag_tick", max_instances=1, coalesce=True)
@per_bot
async def _daily():
    if not nonebot.get_bots() or not bindnag.due_daily():
        return
    n = await bindnag.push_daily(make_send())
    if n:
        logger.info(f"[绑定提醒] 今天 @ 了 {n} 个还没绑 QQ 的人")
