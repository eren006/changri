"""定时收集的玩家入口：「收集」看正在收集什么，「收集 内容」提交，「看收集」看大家交的（新建时开了「大家都能看」的才有）。创建/关闭/查看都在后台「收集」页。规则在 core/collect.py。"""
import nonebot
from nonebot import logger
from nonebot.adapters.qq import Bot, GroupMessageCreateEvent
from nonebot.params import CommandArg

from changri.core import collect, collectnotice, phonegate
from changri.core.db import per_bot
from changri.core.qqsend import make_send, reply_long
from changri.plugins.play import NEED_ROLE, _cmd, _me
from changri.core.textutil import parse_id

nonebot.require("nonebot_plugin_apscheduler")
from nonebot_plugin_apscheduler import scheduler  # noqa: E402

cmd = _cmd("收集")


@cmd.handle()
async def _(bot: Bot, event: GroupMessageCreateEvent, args=CommandArg()):
    me = _me(bot, event)
    if not me:
        await cmd.finish(NEED_ROLE)
    text = args.extract_plain_text().strip()
    if not text:
        await cmd.finish(collect.describe_open())
    head, _, rest = text.partition(" ")
    cid = None
    n = parse_id(head)
    if n and rest.strip() and collect.get(n):       # 第一个词是存在的收集编号才当编号，否则整段都是内容
        cid, text = n, rest.strip()
    opens = collect.open_now()
    col = collect.get(cid) if cid else opens[0] if len(opens) == 1 else None
    if col and col["shared"] and phonegate.blocked_hit(me["name"], "收集", text):       # 别人看得到的，过一遍违禁词
        await cmd.finish("内容里有不能发送的词，请改一改再发。")
    ok, tip = collect.submit(me["id"], text, cid)
    await cmd.finish(tip)


look = _cmd("看收集")


@look.handle()
async def _(bot: Bot, event: GroupMessageCreateEvent, args=CommandArg()):
    if not _me(bot, event):
        await look.finish(NEED_ROLE)
    text = args.extract_plain_text().strip()
    n = parse_id(text) if text else None
    if text and not n:
        await look.finish("后面写编号就行，例：看收集 3\n只发「看收集」能看到有哪些。")
    await reply_long(look, collect.shared_text(n))


@scheduler.scheduled_job("interval", seconds=20, id="collect_tick", max_instances=1, coalesce=True)
@per_bot
async def _collect_tick():
    """开始收时告诉玩家，有人交了告诉后台群（core/collectnotice.py）。"""
    if not nonebot.get_bots():
        return
    for job in (collectnotice.tell_players, collectnotice.tell_staff):
        try:
            await job(make_send())
        except Exception as e:  # noqa: BLE001 一样出错不耽误另一样
            logger.warning(f"[收集] 通知出错：{e}")
