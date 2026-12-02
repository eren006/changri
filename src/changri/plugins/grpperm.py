"""记下哪些群打开了「获取群内全部消息」：收到一条不 @ 机器人的群消息就说明开着（规则在 core/grpperm.py）。只记不拦。"""
from nonebot import logger, on_message
from nonebot.adapters.qq import GroupMessageCreateEvent

from changri.core import grpperm


@on_message(priority=0, block=False).handle()
async def _(event: GroupMessageCreateEvent):
    if type(event) is not GroupMessageCreateEvent:      # @ 机器人的那种（GroupAtMessageCreateEvent）不算：没开也收得到
        return
    try:
        grpperm.note_plain(event.group_openid)
    except Exception as e:  # noqa: BLE001  记录出错不能影响正常处理
        logger.warning(f"[群开关] 记录失败：{e}")
