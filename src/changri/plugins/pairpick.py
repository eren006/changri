"""双选的群指令和定时发送。规则、文字都在 core/pairpick.py。只在自己的个人群里能选：别的群里说出来就不是悄悄选了。"""
import nonebot
from nonebot import logger
from nonebot.adapters.qq import Bot, GroupMessageCreateEvent
from nonebot.params import CommandArg

nonebot.require("nonebot_plugin_apscheduler")
from nonebot_plugin_apscheduler import scheduler  # noqa: E402

from changri.core import pairpick, pending, roles  # noqa: E402
from changri.core.db import per_bot  # noqa: E402
from changri.core.qqsend import make_send, reply_buttons  # noqa: E402
from changri.plugins.play import NEED_ROLE, _cmd, _me  # noqa: E402

pick = _cmd("双选")                  # 直接写字，不用 pairpick.CMD：扩展重名检查是扫源码里的字的


async def _show(matcher, role_id: int, head: str = "") -> None:
    told = (pairpick.state(role_id) or {}).get("told")          # 先看再排：排好以后才公布的，这张卡片上没有结果，那条不能省
    plain, md, btns = pairpick.view(role_id, head)
    await reply_buttons(matcher, plain, btns, per_row=getattr(btns, "per_row", 3), md=md, plain=plain)
    if told:
        pairpick.seen(role_id)
    await matcher.finish()


@pick.handle()
async def _(bot: Bot, event: GroupMessageCreateEvent, args=CommandArg()):
    me = _me(bot, event)
    if not me:
        await pick.finish(NEED_ROLE)
    if not roles.is_own_group(me["id"], bot.self_id, event.group_openid):
        await pick.finish("双选要悄悄选，请到你自己的个人群里发「双选」。")
    what = args.extract_plain_text().strip()
    if not what:
        await _show(pick, me["id"])
    if what == pairpick.NONE:
        ok, msg = pairpick.finish(me["id"], nobody=True)
    elif what == pairpick.DONE:
        ok, msg = pairpick.finish(me["id"])
    elif what == pairpick.REDO:
        ok, msg = pairpick.redo(me["id"])
    else:
        ok, msg = pairpick.choose(me["id"], what)
    await _show(pick, me["id"], "" if ok else msg)


@scheduler.scheduled_job("interval", seconds=5, id="pairpick_tick", max_instances=1, coalesce=True)
@per_bot
async def _tick():
    if not nonebot.get_bots():
        return
    try:
        if n := await pairpick.tick(make_send()):
            logger.info(f"[双选] 发出去 {n} 条")
    except Exception as e:  # noqa: BLE001
        logger.warning(f"[双选] 定时任务出错：{e}")


# ---------- 往「我的待回」里登记 ----------

def _waiting(role) -> list[tuple]:
    st = pairpick.state(role["id"])
    if not st or not st["open"] or st["done"]:
        return []
    return [(f"p:双选:{st['round']}", "双选在等你选人（双选）", {"title": "双选", "tag": "等你选", "tone": "live", "note": "悄悄选一个人，互相选了才算配成", "goto": "pairpick"})]


pending.register("双选", _waiting)
