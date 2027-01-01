"""核心：拉黑、认管理员、公告群 / 后台群 / 水群。这些是别的功能的地基，不属于任何可关闭的扩展。"""
import nonebot
from nonebot import logger, on_command
from nonebot.adapters.qq import Bot, GroupMessageCreateEvent
from nonebot.matcher import current_bot
from nonebot.params import CommandArg

from changri.core import admins, blocks, roles
from changri.core.db import get_int
from changri.core import announce as announce_core
from changri.core.terms import tr

NEED_ROLE = "你还没有角色。在你的个人群里发「创建新角色 名字」就能创建。"


def _bid() -> str:
    """当前处理这条消息的机器人 ID（openid 是每个机器人各一套，认人要带上它）。"""
    return current_bot.get().self_id


def _sender(event: GroupMessageCreateEvent) -> str:
    return event.author.member_openid


def _me(event):
    return roles.find_role_for_sender(_bid(), event.group_openid, _sender(event))


def _cmd(name: str, aliases: set[str] | None = None):
    return on_command(name, aliases=aliases or set(), priority=10, block=True)


def _name_args(args) -> list[str]:
    return args.extract_plain_text().split()


def _admin_only(matcher_name: str):
    return "❌ 这条指令只有管理员能用。"


# ================= 拉黑 =================

block_cmd = _cmd("拉黑")


@block_cmd.handle()
async def _(event: GroupMessageCreateEvent, args=CommandArg()):
    me = _me(event)
    if not me:
        await block_cmd.finish(NEED_ROLE)
    parts = _name_args(args)
    if not parts:
        await block_cmd.finish("⚠️ 格式：拉黑 角色名（后面可以再写 静默 或 不静默）\n例：拉黑 张三\n例：拉黑 张三 静默")
    target = roles.get_role_by_name(parts[0])
    if not target:
        await block_cmd.finish(f"❌ 未找到角色「{parts[0]}」")
    if target["id"] == me["id"]:
        await block_cmd.finish("❌ 不能拉黑自己")
    silent = len(parts) > 1 and parts[1] == "静默"
    blocks.block(me["id"], target["id"], silent)
    await block_cmd.finish(
        f"🚫 已拉黑「{target['name']}」（{'静默' if silent else '不静默'}模式），TA 之后发起的短信/礼物都不会再送达你。"
        f"\n不影响你主动联系对方。拉黑满 {get_int('block_undo_hours', 2)} 小时后可用「取消拉黑 {target['name']}」解除。")


unblock_cmd = _cmd("取消拉黑")


@unblock_cmd.handle()
async def _(event: GroupMessageCreateEvent, args=CommandArg()):
    me = _me(event)
    if not me:
        await unblock_cmd.finish(NEED_ROLE)
    parts = _name_args(args)
    if not parts:
        await unblock_cmd.finish("⚠️ 格式：取消拉黑 角色名")
    target = roles.get_role_by_name(parts[0])
    if not target:
        await unblock_cmd.finish(f"❌ 未找到角色「{parts[0]}」")
    ok, info = blocks.unblock(me["id"], target["id"])
    if ok:
        await unblock_cmd.finish(f"✅ 已取消拉黑「{target['name']}」")
    if info == "not_blocked":
        await unblock_cmd.finish(f"❓ 你并没有拉黑「{target['name']}」")
    await unblock_cmd.finish(f"⏳ 拉黑满 {get_int('block_undo_hours', 2)} 小时才能解除，还要等 {info.split(':')[1]} 分钟")


blocklist_cmd = _cmd("拉黑列表")


@blocklist_cmd.handle()
async def _(event: GroupMessageCreateEvent):
    me = _me(event)
    if not me:
        await blocklist_cmd.finish(NEED_ROLE)
    rows = blocks.list_blocks(me["id"])
    if not rows:
        await blocklist_cmd.finish("你当前没有拉黑任何人")
    await blocklist_cmd.finish("【你拉黑的人】\n" + "\n".join(f"- {r['blocked_name']}（{'静默' if r['silent'] else '不静默'}）" for r in rows))


# ================= 管理员 =================

claim_admin = _cmd("认管理员")


@claim_admin.handle()
async def _(event: GroupMessageCreateEvent, args=CommandArg()):
    parts = _name_args(args)
    if not parts:
        await claim_admin.finish("用法：认管理员 6位管理员码（码在设置平台「管理员」页生成）")
    _, msg = admins.claim(parts[0], _bid(), _sender(event), event.group_openid)
    await claim_admin.finish(msg)


def _admin_only(matcher_name: str):
    return f"❌ 这条指令只有管理员能用。"


def _whose() -> str:
    """几个季度并行时写明设的是哪一季的，免得设错了看不出来；平时是空串。"""
    from changri.core import seasonstaff
    name = seasonstaff.title()
    return f"{name}的" if name else ""


def _replaced(event, old, label: str) -> str:
    """几个季度并行时，顶掉了这一季原来的群要说一声：多半是忘了写季度名、设错了季度。"""
    if not _whose() or old in (None, (_bid(), event.group_openid)):
        return ""
    name = _whose()[1:-2]
    return f"\n\n注意：「{name}」原来的{label}已经换成这里，那边不再收播报。如果设错了，请到原来的{label}里发「设为{label} {name}」改回去。"


def _cancel_why(command: str, args) -> str:
    """有好几个季度没收尾时，取消也要写季度名（作者 2026-12-31 定）。返回不能取消的原因，可以就是空串。"""
    from changri.core import seasonstaff
    return seasonstaff.check(command, args.extract_plain_text(), seasonstaff.names(), exact=seasonstaff.enabled())[1]


def _missing(label: str) -> str:
    """几个季度并行时，取消以后提醒那一季现在没有这个群了。"""
    if not _whose():
        return ""
    name = _whose()[1:-2]
    return f"「{name}」现在没有{label}了，请到它自己的群里发「设为{label} {name}」。"


set_announce = _cmd("设为公告群")


@set_announce.handle()
async def _(event: GroupMessageCreateEvent):
    if not admins.is_admin(_bid(), _sender(event)):
        await set_announce.finish(_admin_only("设为公告群"))
    from changri.core import seasonstaff
    if announce_core.get_stage() == (_bid(), event.group_openid):   # 戏群和公告群不能是同一个群（作者 2026-12-02 定）
        await set_announce.finish("❌ 这个群已经是戏群了，戏群和公告群不能是同一个群。\n"
                                  "请到全员大群里发「设为公告群{0}」。如果就是想把这个群改成公告群，先在这里发「取消戏群{0}」，再到别的群发「设为戏群{0}」。".format(seasonstaff.suffix()))
    old = announce_core.get_announce()
    announce_core.set_announce(_bid(), event.group_openid)
    await set_announce.finish(f"✅ 已把这个群设为{_whose()}公告群：心动信的提醒、曝光、派送播报都会发到这里。" + _replaced(event, old, "公告群") + announce_core.PUSH_HINT)


unset_announce = _cmd("取消公告群")


@unset_announce.handle()
async def _(event: GroupMessageCreateEvent, args=CommandArg()):
    if not admins.is_admin(_bid(), _sender(event)):
        await unset_announce.finish(_admin_only("取消公告群"))
    if why := _cancel_why("取消公告群", args):
        await unset_announce.finish(why)
    announce_core.set_announce("", "")
    await unset_announce.finish(f"✅ 已取消{_whose()}公告群。" + _missing("公告群"))


set_stage = _cmd("设为戏群")


@set_stage.handle()
async def _(event: GroupMessageCreateEvent):
    """以前放在「出场」扩展里，出场关着时这条指令一声不吭（2026-12-20 有团碰到）。戏群论坛、点歌、掉落、心愿都用，挪到这里。"""
    if not admins.is_admin(_bid(), _sender(event)):
        await set_stage.finish(_admin_only("设为戏群"))
    from changri.core import seasonstaff
    if "公告群" in announce_core.roles_of(_bid(), event.group_openid):     # 戏群和公告群不能是同一个群（作者 2026-12-02 定）
        await set_stage.finish("❌ 这个群已经是公告群了，戏群和公告群不能是同一个群。\n"
                               "请到真正演戏的那个群里发「设为戏群{0}」。如果就是想把这个群改成戏群，先在这里发「取消公告群{0}」，再到别的群发「设为公告群{0}」。".format(seasonstaff.suffix()))
    from changri.core import entrance
    old = announce_core.get_stage()
    entrance.set_stage(_bid(), event.group_openid)
    also = announce_core.roles_of(_bid(), event.group_openid)
    note = f"\n\n注意：这个群同时也是{'、'.join(also)}。" if also else ""
    await set_stage.finish(f"✅ 已把这个群设为{_whose()}戏群：出场、论坛新帖、点歌，还有礼物、短信、心动信的公开掉落，都会发到这里。"
                           + note + _replaced(event, old, "戏群") + announce_core.PUSH_HINT)


unset_stage = _cmd("取消戏群")


@unset_stage.handle()
async def _(event: GroupMessageCreateEvent, args=CommandArg()):
    if not admins.is_admin(_bid(), _sender(event)):
        await unset_stage.finish(_admin_only("取消戏群"))
    if why := _cancel_why("取消戏群", args):
        await unset_stage.finish(why)
    from changri.core import entrance
    entrance.set_stage("", "")
    await unset_stage.finish(f"✅ 已取消{_whose()}戏群。" + _missing("戏群"))


def _also(event, label: str) -> str:
    """这个群如果还兼着别的身份，提醒一句（不拦，一个群兼公告群和后台群也是常见用法）。"""
    others = [x for x in announce_core.roles_of(_bid(), event.group_openid) if x != label]
    return f"\n（这个群同时也是{'、'.join(others)}）" if others else ""


set_backstage = _cmd("设为后台群", {"设后台群"})


@set_backstage.handle()
async def _(event: GroupMessageCreateEvent):
    if not admins.is_admin(_bid(), _sender(event)):
        await set_backstage.finish(_admin_only("设为后台群"))
    from changri.core import seasonstaff
    if seasonstaff.enabled() and announce_core.get_backstage() not in (None, (_bid(), event.group_openid)):
        await set_backstage.finish(f"这个季度已经有后台群。要换群，请先到原来的后台群里发「取消后台群{seasonstaff.suffix()}」。")
    announce_core.set_backstage(_bid(), event.group_openid)
    if seasonstaff.enabled():
        await set_backstage.finish(f"已把这里设为{seasonstaff.title()}的后台群。管理季度时请在这里发指令。")
    await set_backstage.finish("✅ 已把这个群设为后台群：QQ 号掉线等给管理组的提醒会发到这里（没设后台群时发公告群）。"
                               + _also(event, "后台群") + announce_core.PUSH_HINT)


unset_backstage = _cmd("取消后台群")


@unset_backstage.handle()
async def _(event: GroupMessageCreateEvent, args=CommandArg()):
    if not admins.is_admin(_bid(), _sender(event)):
        await unset_backstage.finish(_admin_only("取消后台群"))
    if why := _cancel_why("取消后台群", args):
        await unset_backstage.finish(why)
    from changri.core import seasonstaff
    if not seasonstaff.allowed(_bid(), event.group_openid):
        await unset_backstage.finish("这里不是这个季度的后台群，请到原后台群里取消。")
    announce_core.set_backstage("", "")
    await unset_backstage.finish("✅ 已取消后台群，给管理组的提醒改回发公告群。")


set_water = _cmd("设为水群", {"设水群"})


@set_water.handle()
async def _(event: GroupMessageCreateEvent):
    if not admins.is_admin(_bid(), _sender(event)):
        await set_water.finish(_admin_only("设为水群"))
    old = announce_core.get_water()
    announce_core.set_water(_bid(), event.group_openid)
    await set_water.finish(f"✅ 已把这个群设为{_whose()}水群：这个群不会被放进群池当{tr('约会')}房间。" + _also(event, "水群") + _replaced(event, old, "水群") + announce_core.PUSH_HINT)


unset_water = _cmd("取消水群")


@unset_water.handle()
async def _(event: GroupMessageCreateEvent, args=CommandArg()):
    if not admins.is_admin(_bid(), _sender(event)):
        await unset_water.finish(_admin_only("取消水群"))
    if why := _cancel_why("取消水群", args):
        await unset_water.finish(why)
    announce_core.set_water("", "")
    await unset_water.finish(f"✅ 已取消{_whose()}水群。")


# ================= 设置状态 =================

set_status = _cmd("设置状态", {"查看设置", "当前设置"})


@set_status.handle()
async def _(event: GroupMessageCreateEvent):
    """后台群里谁发都行（里面都是管理组的人）；没设后台群时，管理员在哪个群发就回在哪；设了就请 TA 去后台群，免得玩家看到。"""
    staff, here = announce_core.get_backstage(), (_bid(), event.group_openid)
    if staff != here:
        if not admins.is_admin(_bid(), _sender(event)):
            await set_status.finish(_admin_only("设置状态"))
        if staff:
            await set_status.finish("设置的内容不方便给玩家看到，请到后台群里发「设置状态」。")
    from changri.core import setstatus
    from changri.core.buttons import Btn
    from changri.core.qqsend import reply_buttons
    await reply_buttons(set_status, setstatus.text(), [Btn("再看一次", "设置状态"), Btn("季度状态", "季度状态", style="secondary")])
