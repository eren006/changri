"""扩展开关按机器人生效：官方扩展的指令全部加载着，消息进来时看「这个机器人」开没开这个扩展，没开就当没有这条指令。
定时任务那一侧在 core/db.py 的 per_bot 里拦（同一个 module_allowed）。"""
from nonebot.exception import IgnoredException
from nonebot.matcher import Matcher
from nonebot.message import run_preprocessor

from changri.core import extensions


@run_preprocessor
async def _gate(matcher: Matcher):
    # 心愿、漂流瓶这些的指令是用 play/common.py 的 _cmd 建的，matcher.module_name 记成了 play.common，光看它就拦不住：处理函数写在哪个模块也要看
    mods = {getattr(matcher, "module_name", "") or ""} | {getattr(h.call, "__module__", "") or "" for h in matcher.handlers}
    if not all(extensions.module_allowed(m) for m in mods):
        raise IgnoredException("这个机器人没开这个扩展")
