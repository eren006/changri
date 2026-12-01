"""管理员 iPhone 的系统通知（core/adminpush.py）：每 2 分钟看一次有没有要说的。全部机器人共用，只跑一份。"""
import asyncio

import nonebot

nonebot.require("nonebot_plugin_apscheduler")
from nonebot_plugin_apscheduler import scheduler  # noqa: E402

from changri.core import adminpush  # noqa: E402


@scheduler.scheduled_job("interval", seconds=120, id="admin_push", max_instances=1, coalesce=True)
async def _tick():
    await asyncio.to_thread(adminpush.tick)
