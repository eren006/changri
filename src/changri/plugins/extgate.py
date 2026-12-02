"""扩展开关按机器人生效：官方扩展的指令全部加载着，消息进来时看「这个机器人」开没开这个扩展，没开就当没有这条指令。
定时任务那一侧在 core/db.py 的 per_bot 里拦（同一个 module_allowed）。"""
from nonebot.exception import IgnoredException
from nonebot.matcher import Matcher
from nonebot.message import run_preprocessor

from changri.core import extensions


@run_preprocessor
async def _gate(matcher: Matcher):
    if not extensions.module_allowed(getattr(matcher, "module_name", "") or ""):
        raise IgnoredException("这个机器人没开这个扩展")
