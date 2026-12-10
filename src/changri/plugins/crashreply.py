"""指令半路出错时，给发指令的人回一句人话。

以前指令里的代码一出错，NoneBot 只在日志里记一笔，群里的人什么也收不到，只会觉得「机器人没反应」、一遍遍重发。
现在回一句「出了什么事 → 怎么办」，不带任何错误原文（原文照旧进报错日志）。
同一个群（私聊算一个人）一分钟内只回一次，免得一连串出错刷屏；回不出去（没有回复权限、限频）就算了。"""
import time

from nonebot.adapters import Bot, Event
from nonebot.matcher import Matcher
from nonebot.message import run_postprocessor

TEXT = "刚才这条没办成，机器人这边出了点问题，已经自动记下来了。稍后再发一次试试；一直不行的话，告诉管理员。"
GAP = 60
_last: dict[tuple[str, str], float] = {}


def _where(bot: Bot, event: Event) -> tuple[str, str] | None:
    """(机器人, 群或人)；不是消息事件（进群、加好友这类）返回 None，不回。"""
    if getattr(event, "get_type", lambda: "")() != "message":
        return None
    place = getattr(event, "group_openid", None) or getattr(event, "channel_id", None)
    if not place:
        try:
            place = "u:" + event.get_user_id()
        except Exception:  # noqa: BLE001
            return None
    return str(getattr(bot, "self_id", "")), str(place)


def should_reply(key: tuple[str, str], now: float | None = None) -> bool:
    now = time.time() if now is None else now
    if now - _last.get(key, 0.0) < GAP:
        return False
    _last[key] = now
    if len(_last) > 2000:
        for k in [k for k, t in _last.items() if now - t >= GAP]:
            del _last[k]
    return True


@run_postprocessor
async def _tell_user(matcher: Matcher, exception: Exception | None, bot: Bot, event: Event):
    if exception is None:
        return
    from changri.core.errlog import is_dup_error
    if is_dup_error(str(exception)):            # QQ 说消息被去重：这条已经回过了（多半是另一处在跑），再说「没办成」反而不对
        return
    key = _where(bot, event)
    if key is None or not should_reply(key):
        return
    try:
        await bot.send(event, TEXT)
    except Exception:  # noqa: BLE001  回不出去就算了：原来的错已经记进日志
        pass
