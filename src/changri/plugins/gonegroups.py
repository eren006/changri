"""机器人在某个群里又收到消息（重新拉进群、有人说话）：把它从「发不进去的群」里去掉（见 core/gonegroups.py）。只看不拦。"""
from nonebot import logger
from nonebot.message import event_preprocessor

from changri.core import gonegroups


@event_preprocessor
async def _back(bot, event):
    gid = getattr(event, "group_openid", None)
    if not gid:
        return
    try:
        if gonegroups.clear(bot.self_id, gid):
            logger.info("[群] 之前发不进去的群又有动静了，恢复照常发")
    except Exception as e:  # noqa: BLE001 不能影响正常处理
        logger.warning(f"[群] 去掉「发不进去的群」记录失败：{e}")
