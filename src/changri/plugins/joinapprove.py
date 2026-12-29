"""自动批准入群，官方机器人这一半（规则在 core/joinapprove.py；小号那一半在 core/qqmanager.py）。"""
import nonebot
from nonebot import logger, on_notice
from nonebot.adapters.qq import Bot
from nonebot.adapters.qq.exception import ActionFailed
from nonebot.drivers import Request

from changri.core import joinapprove as ja
from changri.core.db import current_bot, per_bot
from changri.core.qq_compat import JOIN_EVENT

nonebot.require("nonebot_plugin_apscheduler")
from nonebot_plugin_apscheduler import scheduler  # noqa: E402


def _url(bot: Bot, *parts: str):
    return bot.adapter.get_api_base().joinpath("v2", "groups", *parts)


async def approve(bot: Bot, gid: str, req: dict) -> bool:
    """批一条申请。不归这个机器人管、不该批、刚批过的返回 False；接口报错只记日志。"""
    if not ja.allowed(bot.self_id, gid):
        return False
    why = ja.skip_reason(req)
    if why:
        logger.debug(f"[自动入群] 群 {gid[:8]} 的申请没批：{why}")
        return False
    key = (bot.self_id, gid, req["member_openid"], req["join_request_id"])
    if not ja.claim(*key):
        return False
    try:
        await bot._request(Request("POST", _url(bot, gid, "approval_join_request", req["member_openid"]),
                                   json={"op": "approve", "join_request_id": req["join_request_id"]}))
    except Exception as e:  # noqa: BLE001
        ja.release(*key)
        ja.back_off(bot.self_id, gid)
        logger.warning(f"[自动入群] 群 {gid[:8]} 没批成（官方机器人要是这个群的管理员）：{e}")
        return False
    logger.info(f"[自动入群] 官方机器人批准了 {req.get('username') or req['member_openid'][:8]} 进群 {gid[:8]}")
    return True


async def _is_join_request(event: nonebot.internal.adapter.Event) -> bool:
    return event.get_event_name() == JOIN_EVENT


_req = on_notice(rule=_is_join_request, priority=5, block=False)


@_req.handle()
async def _on_request(bot: Bot, event: nonebot.internal.adapter.Event):
    await approve(bot, event.group_openid, event.model_dump())


@scheduler.scheduled_job("interval", seconds=60, id="join_approve_poll", max_instances=1, coalesce=True)
@per_bot
async def _poll():
    """补漏：断线期间的申请、没订阅上事件的机器人，都靠这里。"""
    bot = nonebot.get_bots().get(current_bot()) if ja.any_enabled() else None
    if not bot:
        return
    for gid in ja.groups_to_poll(bot.self_id):
        try:
            data = await bot._request(Request("GET", _url(bot, gid, "join_request_list")))
        except ActionFailed as e:
            ja.back_off(bot.self_id, gid)
            logger.debug(f"[自动入群] 群 {gid[:8]} 拉不到申请列表，10 分钟后再试：{e}")
            continue
        except Exception as e:  # noqa: BLE001  网络问题：这一轮不拉了
            logger.debug(f"[自动入群] 拉申请列表失败：{e}")
            return
        for req in (data or {}).get("list") or []:
            await approve(bot, gid, req)
