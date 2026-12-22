"""晚餐（额外扩展，默认关闭）：管理员「开始晚餐 座位数 [风格]」，玩家「入座 座位号」，相邻座位「戳你一下 角色名」。规则在 core/dinner.py。
晚餐上的小游戏（开了晚餐就能玩）：围猎、巡逻，规则在 core/dinner_games.py；送甜点在 core/dinner_dessert.py；我有你没有在 core/dinner_ihave.py；偏执狂在 core/dinner_paranoia.py；叫号在 core/dinner_callnum.py。"""
import asyncio

import nonebot
from nonebot import logger, on_command
from nonebot.rule import Rule
from nonebot.adapters.qq import Bot, GroupMessageCreateEvent
from nonebot.adapters.qq.exception import ActionFailed, ApiNotAvailable
from nonebot.params import CommandArg
from nonebot_plugin_apscheduler import scheduler

from changri.core import dinner, dinner_callnum as callnum, dinner_dessert as dessert, dinner_ihave as ihave, dinner_games as games, dinner_paranoia as paranoia, drinking, messaging, roles
from changri.core.db import per_bot
from nonebot.adapters.qq import MessageSegment

from changri.core.buttons import Btn
from changri.core.errlog import is_dup_error, is_no_push_error, note_no_push
from changri.core.qqsend import at_markdown, make_send, make_send_image, reply_buttons, reply_long, send_at_many
from changri.plugins.play import NEED_ROLE, _cmd, _is_admin, _me
from changri.core.textutil import parse_id

start_cmd = _cmd("开始晚餐")
sit_cmd = _cmd("入座")
end_cmd = _cmd("结束晚餐")
poke_cmd = _cmd("戳你一下")


@start_cmd.handle()
async def _(bot: Bot, event: GroupMessageCreateEvent, args=CommandArg()):
    if not _is_admin(bot, event):
        await start_cmd.finish("❌ 这条指令只有管理员能用。")
    p = args.extract_plain_text().split()
    if not p or not p[0].isdigit():
        await start_cmd.finish("用法：开始晚餐 座位数 风格（风格可以不写）\n风格：" + "、".join(dinner.MENUS) + "、无菜\n例：开始晚餐 5 现代西餐")
    ok, msg = dinner.start(int(p[0]), p[1] if len(p) > 1 else "现代中餐", bot.self_id, event.group_openid)
    if not ok:
        await start_cmd.finish("❌ " + msg)
    await _with_seats(start_cmd, msg)


SEAT_MAX_BTNS = 25          # QQ 一条消息最多 25 个按钮


async def _with_seats(matcher, text: str) -> None:
    """座位表下面挂空位按钮：点了直接发「入座 N」（换座也是再点一个，点错了没关系）。
    QQ 改不了发出去的消息，旧座位表上的按钮还在；点到已经有人的位子会被告知换一个，所以每次都在最新一条上给现在的空位。"""
    free = dinner.free_seats()
    if not free:
        await matcher.finish(text + "\n\n座位都坐满了。")
    more = len(free) - SEAT_MAX_BTNS
    tip = "\n\n点空位入座（点了直接坐下，想换座再点一个）" + (f"\n还有 {more} 个空位没放下：直接发「入座 号码」" if more > 0 else "")
    await reply_buttons(matcher, text + tip, [Btn(f"{n}号", f"入座 {n}") for n in free[:SEAT_MAX_BTNS]], per_row=5)
    await matcher.finish()


@sit_cmd.handle()
async def _(bot: Bot, event: GroupMessageCreateEvent, args=CommandArg()):
    me = _me(bot, event)
    if not me:
        await sit_cmd.finish(NEED_ROLE)
    n = parse_id(args.extract_plain_text())
    if not n:
        s = dinner.state()
        if not s:
            await sit_cmd.finish("晚餐还没开始，等管理员「开始晚餐」。")
        await _with_seats(sit_cmd, dinner.render(s))                  # 只发「入座」：给座位表和空位按钮
    ok, msg = dinner.sit(me["name"], n)
    if not ok and not dinner.state():
        await sit_cmd.finish("❌ " + msg)
    dinner.note_openid(me["name"], event.author.member_openid, event.group_openid)
    await _with_seats(sit_cmd, msg if ok else "❌ " + msg)


@end_cmd.handle()
async def _(bot: Bot, event: GroupMessageCreateEvent):
    if not _is_admin(bot, event):
        await end_cmd.finish("❌ 这条指令只有管理员能用。")
    hunted = games.hunt_end()
    ihave_on = ihave.active() is not None
    also = "、".join(x for x, on in (("围猎", hunted), ("我有你没有", ihave_on), ("偏执狂", paranoia.active() is not None), ("叫号", callnum.active() is not None)) if on)
    await end_cmd.finish(("🏁 晚餐已结束。" + (f"进行中的{also}也一起结束了。" if also else "")) if dinner.stop() else "现在没有进行中的晚餐。")


@poke_cmd.handle()
async def _(bot: Bot, event: GroupMessageCreateEvent, args=CommandArg()):
    me = _me(bot, event)
    if not me:
        await poke_cmd.finish(NEED_ROLE)
    name = args.extract_plain_text().strip()
    if not name:                                  # 不带名字：给两边邻座的按钮，点了直接戳
        near = dinner.neighbors(me["name"])
        if not near:
            await poke_cmd.finish("用法：戳你一下 对方角色名（只能戳坐在你旁边的人）" + ("" if me["name"] in ((dinner.state() or {}).get("seats") or []) else "\n你还没入座，先发「入座」选个位子。"))
        from changri.core import charprofile
        await reply_buttons(poke_cmd, "戳谁？你旁边坐着：" + "、".join(near), [Btn(charprofile.btn_name_of(x), f"戳你一下 {x}") for x in near], per_row=2)
        await poke_cmd.finish()
    left = dinner.cooldown_left(me["id"])
    if left:
        await poke_cmd.finish(f"⏳ 你戳得太快了，请等 {(left + 59) // 60} 分钟后再试。")
    why, _ = dinner.poke_check(me["name"], name)
    if why:
        await poke_cmd.finish("❌ " + why)
    target = roles.get_role_by_name(name)
    dinner.mark_poked(me["id"])
    ok, _ = await messaging.push_to_role(target["id"], f"👆 {me['name']} 戳了你一下", make_send()) if target else (False, "")
    await poke_cmd.finish(f"✅ 你戳了 {name} 一下，消息已送达。" if ok else f"你戳了 {name} 一下（TA 那边暂时没收到）。")


# ================= 围猎 =================

hunt_start = _cmd("开始狩猎", {"开始围猎"})
hunt_track = _cmd("追踪")
hunt_trap = _cmd("设陷阱")
hunt_shoot = _cmd("开枪")
hunt_pass = _cmd("观望")
hunt_status = _cmd("狩猎状态", {"围猎状态"})
hunt_rank = _cmd("狩猎排行", {"围猎排行"})
hunt_rank_reset = _cmd("重置狩猎排行")
hunt_skip = _cmd("跳过狩猎", {"狩猎跳过"})
hunt_end = _cmd("结束狩猎", {"结束围猎"})

HUNT_HELP = ("用法：开始狩猎 轮流 边长 猎物名（只发「开始狩猎」也行，三样都可以不写）\n例：开始狩猎 轮流 5 白鹿\n边长写 4 到 7。不写「轮流」就是并发：每轮先侦查、再开火，大家同时出手。"
             "边长不写按入座人数定。要先「开始晚餐」并让大家入座。")


async def _hunt_reply(matcher, text: str) -> None:
    """叙述发文字，地图单独发一张图（不嵌在 Markdown 里）；出不了图就发带文字地图的版本。"""
    rest, had_map = games.split_map(text)
    png = games.hunt_map_png() if had_map else None
    if not png:
        await reply_long(matcher, games.plain(text))
        return
    if rest:
        await reply_long(matcher, rest)
    await matcher.send(MessageSegment.file_image(png))


async def _hunt_push(bot_id: str, group: str, text: str) -> None:
    """定时结算这类主动消息：同样文字一条、地图一张。"""
    rest, had_map = games.split_map(text)
    png = games.hunt_map_png() if had_map else None
    if not png:
        await make_send()(bot_id, group, games.plain(text))
        return
    if rest:
        await make_send()(bot_id, group, rest)
    await make_send_image()(bot_id, group, png)


@hunt_start.handle()
async def _(bot: Bot, event: GroupMessageCreateEvent, args=CommandArg()):
    if not _is_admin(bot, event):
        await hunt_start.finish("❌ 这条指令只有管理员能用。")
    a = args.extract_plain_text().split()
    if a and a[0] in ("帮助", "?", "？"):
        await hunt_start.finish(HUNT_HELP)
    ok, text = games.hunt_start(bot.self_id, event.group_openid, a)
    if not ok:
        await hunt_start.finish("❌ " + text + "\n" + HUNT_HELP)
    await _hunt_reply(hunt_start, text)


async def _hunt_here(matcher, event) -> None:
    g = games.hunt_active()
    if not g:
        await matcher.finish("现在没有进行中的围猎。")
    if g["group"] != event.group_openid:
        await matcher.finish("🏹 围猎在开局的那个群里进行，回那个群再来。")


def _hunt_cmd(matcher, action: str):
    @matcher.handle()
    async def _(bot: Bot, event: GroupMessageCreateEvent, args=CommandArg()):
        me = _me(bot, event)
        if not me:
            await matcher.finish(NEED_ROLE)
        await _hunt_here(matcher, event)
        ok, text, _ended = games.hunt_act(me["name"], action, args.extract_plain_text())
        if not ok:
            await matcher.finish("❌ " + text)
        await _hunt_reply(matcher, text)


_hunt_cmd(hunt_track, "追踪")
_hunt_cmd(hunt_trap, "设陷阱")
_hunt_cmd(hunt_shoot, "开枪")
_hunt_cmd(hunt_pass, "观望")


@hunt_status.handle()
async def _(bot: Bot, event: GroupMessageCreateEvent):
    await _hunt_reply(hunt_status, games.hunt_status())


@hunt_rank.handle()
async def _():
    await hunt_rank.finish(games.hunt_rank())


@hunt_rank_reset.handle()
async def _(bot: Bot, event: GroupMessageCreateEvent):
    if not _is_admin(bot, event):
        await hunt_rank_reset.finish("❌ 这条指令只有管理员能用。")
    games.hunt_rank_reset()
    await hunt_rank_reset.finish("🧹 已清空围猎排行榜。")


@hunt_skip.handle()
async def _(bot: Bot, event: GroupMessageCreateEvent):
    if not _is_admin(bot, event):
        await hunt_skip.finish("❌ 这条指令只有管理员能用。")
    ok, text, _ended = games.hunt_skip()
    if not ok:
        await hunt_skip.finish("❌ " + text)
    await _hunt_reply(hunt_skip, text)


@hunt_end.handle()
async def _(bot: Bot, event: GroupMessageCreateEvent):
    if not _is_admin(bot, event):
        await hunt_end.finish("❌ 这条指令只有管理员能用。")
    await hunt_end.finish("🏁 围猎已结束，这一局不计分。" if games.hunt_end() else "现在没有进行中的围猎。")


@scheduler.scheduled_job("interval", seconds=5, id="hunt_tick", max_instances=1, coalesce=True)
@per_bot
async def _hunt_tick():
    """并发模式到点结算，结果发回开局的群。"""
    if not nonebot.get_bots():
        return
    try:
        due = games.hunt_due()
        if due:
            bot_id, group, text, _ended = due
            await _hunt_push(bot_id, group, text)
    except Exception as e:  # noqa: BLE001
        logger.warning(f"[围猎] 到点结算出错：{e}")


# ================= 巡逻（捉迷藏淘汰赛） =================

guard_open = _cmd("巡逻开局")
guard_places = _cmd("巡逻设置地点")
guard_join = _cmd("巡逻报名")
guard_hide = _cmd("巡逻躲藏")
guard_call = _cmd("巡逻")
guard_status = _cmd("巡逻状态")
guard_end = _cmd("巡逻结束")


@guard_open.handle()
async def _(bot: Bot, event: GroupMessageCreateEvent):
    if not _is_admin(bot, event):
        await guard_open.finish("❌ 这条指令只有管理员能用。")
    ok, text = games.guard_open(bot.self_id, event.group_openid)
    await guard_open.finish(text if ok else "❌ " + text)


@guard_places.handle()
async def _(bot: Bot, event: GroupMessageCreateEvent, args=CommandArg()):
    if not _is_admin(bot, event):
        await guard_places.finish("❌ 这条指令只有管理员能用。")
    locs = args.extract_plain_text().split()
    if not locs:
        cur = games.guard_locations()
        await guard_places.finish(f"📍 现在的地点（{len(cur)} 个）：{'、'.join(cur)}\n用法：巡逻设置地点 地点1 地点2 …（空格隔开，至少 2 个）")
    ok, text = games.guard_set_locations(locs)
    await guard_places.finish(("✅ " if ok else "❌ ") + text)


@guard_join.handle()
async def _(bot: Bot, event: GroupMessageCreateEvent):
    me = _me(bot, event)
    if not me:
        await guard_join.finish(NEED_ROLE)
    ok, text = games.guard_join(me["id"], me["name"])
    await guard_join.finish(text if ok else "❌ " + text)


@guard_hide.handle()
async def _(bot: Bot, event: GroupMessageCreateEvent, args=CommandArg()):
    me = _me(bot, event)
    if not me:
        await guard_hide.finish(NEED_ROLE)
    place = args.extract_plain_text().strip()
    if not place:
        await guard_hide.finish("用法：巡逻躲藏 地点（在自己的个人群发，别人看不到）")
    ok, text = games.guard_hide(me["id"], place)
    await guard_hide.finish(text if ok else "❌ " + text)


@guard_call.handle()
async def _(bot: Bot, event: GroupMessageCreateEvent):
    if not _is_admin(bot, event):
        await guard_call.finish("❌ 这条指令只有管理员能用。")
    ok, r = games.guard_call()
    if not ok:
        await guard_call.finish("❌ " + r)
    send = make_send()
    for rid, place in r["caught"]:
        await messaging.push_to_role(rid, f"🚨 第 {r['round']} 轮：你在「{place}」被卫兵逮捕，已淘汰。", send)
        await asyncio.sleep(0.5)
    for rid in r["alive"]:
        tip = "🏆 巡逻赛结束，你是最后的幸存者！" if r["ended"] else (
            f"✅ 第 {r['round']} 轮幸存！选第 {r['round'] + 1} 轮的藏身处：「巡逻躲藏 地点」\n可选：{'、'.join(r['locations'])}")
        await messaging.push_to_role(rid, tip, send)
        await asyncio.sleep(0.5)
    if r["group"] != event.group_openid:
        try:
            await send(r["bot"], r["group"], r["text"])
        except Exception as e:  # noqa: BLE001
            logger.warning(f"[巡逻] 播报失败：{e}")
        await guard_call.finish("✅ 已结算，结果播报在开局的群里。")
    await guard_call.finish(r["text"])


@guard_status.handle()
async def _():
    await guard_status.finish(games.guard_status())


@guard_end.handle()
async def _(bot: Bot, event: GroupMessageCreateEvent):
    if not _is_admin(bot, event):
        await guard_end.finish("❌ 这条指令只有管理员能用。")
    await guard_end.finish("🧹 已清空巡逻赛。" if games.guard_end() else "现在没有巡逻赛。")


# ================= 送甜点（毒果） =================

dessert_claim = _cmd("领取甜点")
dessert_give = _cmd("送甜点")
dessert_mine = _cmd("我的甜点")
dessert_all = _cmd("全部甜点")
dessert_reveal = _cmd("揭晓甜点")

OWN_GROUP_ONLY = "🤫 这个指令只能在你自己的个人群里发，别人看不到。"


async def _dessert_me(matcher, bot: Bot, event: GroupMessageCreateEvent):
    """送甜点的玩家指令都要在本人个人群发：真假、谁送的都不能让群里别人看到。"""
    me = _me(bot, event)
    if not me:
        await matcher.finish(NEED_ROLE)
    if not roles.is_own_group(me["id"], bot.self_id, event.group_openid):
        await matcher.finish(OWN_GROUP_ONLY)
    return me


@dessert_claim.handle()
async def _(bot: Bot, event: GroupMessageCreateEvent):
    me = await _dessert_me(dessert_claim, bot, event)
    ok, text = dessert.claim(me["name"])
    await dessert_claim.finish(text if ok else "❌ " + text)


@dessert_give.handle()
async def _(bot: Bot, event: GroupMessageCreateEvent, args=CommandArg()):
    me = await _dessert_me(dessert_give, bot, event)
    p = args.extract_plain_text().split()
    to, name = (p[0], " ".join(p[1:])) if len(p) >= 2 else ("", "")
    ok, text = dessert.give(me["name"], to, name)
    if not ok:
        await dessert_give.finish("❌ " + text)
    send = make_send()
    target = roles.get_role_by_name(to)
    if target:
        await messaging.push_to_role(target["id"], f"🍰 {me['name']} 给你送来了一道「{name}」。是甜是毒，只有 TA 知道。", send)
    where = dessert.broadcast_target()
    if where:
        try:
            await send(where[0], where[1], f"🍰 有人给「{to}」送来了一道「{name}」。")
        except Exception as e:  # noqa: BLE001
            logger.warning(f"[送甜点] 播报失败：{e}")
    await dessert_give.finish(text)


@dessert_mine.handle()
async def _(bot: Bot, event: GroupMessageCreateEvent):
    me = await _dessert_me(dessert_mine, bot, event)
    await dessert_mine.finish(dessert.mine_text(me["name"]))


@dessert_all.handle()
async def _(bot: Bot, event: GroupMessageCreateEvent):
    if not _is_admin(bot, event):
        await dessert_all.finish("❌ 这条指令只有管理员能用。")
    await reply_long(dessert_all, dessert.all_text())


@dessert_reveal.handle()
async def _(bot: Bot, event: GroupMessageCreateEvent):
    if not _is_admin(bot, event):
        await dessert_reveal.finish("❌ 这条指令只有管理员能用。")
    ok, text = dessert.reveal()
    if not ok:
        await dessert_reveal.finish("❌ " + text)
    await reply_long(dessert_reveal, text)


# ================= 我有你没有 =================



def _in_ihave_group(event: GroupMessageCreateEvent) -> bool:
    """「发言」「不折」「下一轮」这些词太常见：只有一局正在进行、又是在开局的群里才算指令，
    别的时候、别的群里照常放过去（不然 block=True 会把台词吞掉，复盘记录收不到）。"""
    g = ihave.active()
    return bool(g) and g["group"] == event.group_openid


def _in_make_up_group(event: GroupMessageCreateEvent) -> bool:
    """补选：刚结束的那局所在的群也认，好告诉 TA 已经结束了。"""
    return _in_ihave_group(event) or ihave.over_in(event.group_openid)


def _icmd(name: str):
    return on_command(name, rule=Rule(_in_ihave_group), priority=10, block=True)


ihave_start = _cmd("开始我有你没有")
ihave_speak = _icmd("发言")
ihave_fold = _icmd("折手指")
ihave_keep = _icmd("不折")
ihave_fold_up = on_command("补折", rule=Rule(_in_make_up_group), priority=10, block=True)
ihave_keep_up = on_command("补不折", rule=Rule(_in_make_up_group), priority=10, block=True)
ihave_next = _icmd("下一轮")
ihave_status = _cmd("我有你没有状态")
ihave_end = _cmd("结束我有你没有")


def _ihave_seen(me, event) -> None:
    """玩家在开局的群里发指令时记下 openid，结算 @ 人要用。"""
    g = ihave.active()
    if g and me and g["group"] == event.group_openid:
        ihave.note_openid(me["name"], event.author.member_openid)


async def _reply_at(matcher, text: str, at: list[tuple[str, str]]) -> None:
    """回复里 @ 一串人：有 openid 的用 markdown 真 @，发不了或没记到 openid 就写「@名字」。"""
    if any(o for _, o in at):
        try:
            await matcher.send(MessageSegment.markdown(at_markdown(text, at)))
            return
        except Exception as e:  # noqa: BLE001
            logger.warning(f"[我有你没有] markdown @ 发不出去，改发纯文字：{e}")
    head = " ".join(f"@{n}" for n, _ in at)
    await reply_long(matcher, (head + "\n" if head else "") + text, as_image=False)


async def _ihave_post(matcher, msg: dict) -> None:
    """借回复发一条结算 / 提醒。没发出去就留着，定时任务接着发。"""
    try:
        await _reply_at(matcher, msg["text"], msg["at"])
    except Exception as e:  # noqa: BLE001
        logger.warning(f"[我有你没有] 结算没发出去，稍后重试：{e}")
        ihave.undelivered(msg["id"])
        return
    ihave.delivered(msg["id"])


async def _ihave_catch_up(matcher, event) -> None:
    """之前主动发没发出去的结算（群里没打开主动发言、限频……），借这条指令的回复补发。"""
    msg = ihave.unsent(event.group_openid)
    if msg:
        await _ihave_post(matcher, msg)


@ihave_start.handle()
async def _(bot: Bot, event: GroupMessageCreateEvent):
    me = _me(bot, event)
    admin = _is_admin(bot, event)
    if not me and not admin:
        await ihave_start.finish(NEED_ROLE)
    ok, text = ihave.start(me["name"] if me else "", admin, bot.self_id, event.group_openid)
    if not ok:
        await ihave_start.finish("❌ " + text)
    _ihave_seen(me, event)
    await ihave_start.finish(text)


@ihave_speak.handle()
async def _(bot: Bot, event: GroupMessageCreateEvent, args=CommandArg()):
    me = _me(bot, event)
    if not me:
        await ihave_speak.finish(NEED_ROLE)
    _ihave_seen(me, event)
    await _ihave_catch_up(ihave_speak, event)
    ok, text = ihave.speak(me["name"], args.extract_plain_text())
    await ihave_speak.finish(text if ok else "❌ " + text)


def _ihave_vote(matcher, fold: bool):
    @matcher.handle()
    async def _(bot: Bot, event: GroupMessageCreateEvent):
        me = _me(bot, event)
        if not me:
            await matcher.finish(NEED_ROLE)
        _ihave_seen(me, event)
        await _ihave_catch_up(matcher, event)
        why = ihave.vote(me["name"], fold)
        if why:
            await matcher.finish("❌ " + why)
        msg = ihave.settle_if_ready()                   # 成功不回执（人多时消息太多）；这是最后一个表态的就直接结算
        if msg:
            await _ihave_post(matcher, msg)
        await matcher.finish()


_ihave_vote(ihave_fold, True)
_ihave_vote(ihave_keep, False)


def _ihave_make_up(matcher, fold: bool):
    @matcher.handle()
    async def _(bot: Bot, event: GroupMessageCreateEvent, args=CommandArg()):
        me = _me(bot, event)
        if not me:
            await matcher.finish(NEED_ROLE)
        _ihave_seen(me, event)
        await _ihave_catch_up(matcher, event)
        want = ihave.parse_make_up(args.extract_plain_text(), fold)
        if not want:
            await matcher.finish("❌ " + ihave.MAKE_UP_HELP)
        ok, text = ihave.make_up(me["name"], want[1], want[0])
        if not ok:
            await matcher.finish("❌ " + text)
        msg = ihave.settle_if_ready()
        await matcher.send(text)
        if msg:
            await _ihave_post(matcher, msg)
        await matcher.finish()


_ihave_make_up(ihave_fold_up, True)
_ihave_make_up(ihave_keep_up, False)


@ihave_next.handle()
async def _(bot: Bot, event: GroupMessageCreateEvent):
    me = _me(bot, event)
    _ihave_seen(me, event)
    await _ihave_catch_up(ihave_next, event)
    ok, r = ihave.next_round(me["name"] if me else "", _is_admin(bot, event))
    if not ok:
        await ihave_next.finish("❌ " + r)
    await _ihave_post(ihave_next, r)


@ihave_status.handle()
async def _(event: GroupMessageCreateEvent):
    await _ihave_catch_up(ihave_status, event)
    await ihave_status.finish(ihave.status())


@ihave_end.handle()
async def _(bot: Bot, event: GroupMessageCreateEvent):
    if not _is_admin(bot, event):
        await ihave_end.finish("❌ 这条指令只有管理员能用。")
    ok, text = ihave.end()
    await ihave_end.finish(text if ok else "❌ " + text)


async def _push_game(game, bot, msg: dict) -> None:
    """主动发小游戏的一条消息到群里。被 QQ 拦下、限频就存着（见 core/dinner_ihave.py 开头）。game：dinner_ihave / dinner_paranoia。"""
    try:
        await send_at_many(bot, msg["group"], msg["at"], msg["text"])
    except (ActionFailed, ApiNotAvailable) as e:        # QQ 明确拒收：一定没发出去
        if not is_dup_error(str(e)):
            game.undelivered(msg["id"])
            if is_no_push_error(str(e)):
                note_no_push("晚餐小游戏的自动消息")
            else:
                logger.warning(f"[晚餐小游戏] 主动消息没发出去，稍后重试：{e}")
            return
    except Exception as e:  # noqa: BLE001 超时这类可能已经发出去了，不补发，免得重复
        logger.warning(f"[晚餐小游戏] 发送出现异常（可能已发出）：{type(e).__name__} {e}")
    game.delivered(msg["id"])


@scheduler.scheduled_job("interval", seconds=5, id="ihave_tick", max_instances=1, coalesce=True)
@per_bot
async def _ihave_tick():
    """到点结算、提醒出题，发回开局的群。"""
    g = ihave.active() or ihave.unsent_game()
    bot = nonebot.get_bots().get(g["bot"]) if g else None
    if not bot:                                         # 没开局，或机器人掉线：先不动，回来接着算
        return
    msg = ihave.tick()
    if msg:
        await _push_game(ihave, bot, msg)


# ================= 偏执狂 =================

def _para_player(bot: Bot, event: GroupMessageCreateEvent):
    """发指令的人在这局里、而且是在晚餐群或自己的个人群发的，返回 (角色, 是不是个人群)；否则 None。"""
    g = paranoia.active()
    me = _me(bot, event) if g else None
    if not me or me["name"] not in g["order"]:
        return None
    if event.group_openid == g["group"]:
        return me, False
    return (me, True) if roles.is_own_group(me["id"], bot.self_id, event.group_openid) else None


def _can_ask(bot: Bot, event: GroupMessageCreateEvent) -> bool:
    """「提问」「回答」是常用词：只认这局里的人；在晚餐群还得正轮到 TA，不然当普通发言放过去。"""
    p = _para_player(bot, event)
    g = paranoia.active() if p else None
    return bool(p) and (p[1] or (g["phase"] == "ask" and p[0]["name"] == paranoia.asker(g)))


def _can_answer(bot: Bot, event: GroupMessageCreateEvent) -> bool:
    p = _para_player(bot, event)
    g = paranoia.active() if p else None
    return bool(p) and (p[1] or (g["phase"] == "answer" and p[0]["name"] == paranoia.target(g)))


def _can_drink(bot: Bot, event: GroupMessageCreateEvent) -> bool:
    """「喝酒 7」留给喝酒游戏。"""
    return bool(paranoia.DRINK_RE.fullmatch(event.get_plaintext())) and _para_player(bot, event) is not None


def _only_see(event: GroupMessageCreateEvent) -> bool:
    """「看问题的角度……」是普通发言，只认光发这三个字。"""
    return event.get_plaintext().strip().lstrip("/.。").strip() == "看问题"


para_start = _cmd("开始偏执狂")
para_ask = on_command("提问", rule=Rule(_can_ask), priority=10, block=True)
para_answer = on_command("回答", rule=Rule(_can_answer), priority=10, block=True)
para_drink = on_command("喝酒", rule=Rule(_can_drink), priority=9, block=True)
para_see = on_command("看问题", rule=Rule(_only_see), priority=10, block=True)
para_skip = _cmd("偏执狂下一位")
para_status = _cmd("偏执狂状态")
para_end = _cmd("结束偏执狂")


async def _para_flush(bot: Bot, event: GroupMessageCreateEvent, matcher) -> None:
    """把要发到晚餐群的发出去：指令就是在晚餐群发的，用回复发（不占主动消息）；在个人群发的，主动发到晚餐群。"""
    here = paranoia.group_of_last() == event.group_openid
    msg = paranoia.take(force=here)
    if not msg:
        return
    if not here:
        await _push_game(paranoia, bot, msg)
        return
    try:
        await _reply_at(matcher, msg["text"], msg["at"])
    except Exception as e:  # noqa: BLE001
        logger.warning(f"[偏执狂] 没发出去，稍后重试：{e}")
        paranoia.undelivered(msg["id"])
        return
    paranoia.delivered(msg["id"])


def _para_seen(me, event) -> None:
    g = paranoia.active()
    if g and me and g["group"] == event.group_openid:
        paranoia.note_openid(me["name"], event.author.member_openid)


@para_start.handle()
async def _(bot: Bot, event: GroupMessageCreateEvent):
    me = _me(bot, event)
    admin = _is_admin(bot, event)
    if not me and not admin:
        await para_start.finish(NEED_ROLE)
    ok, text = paranoia.start(me["name"] if me else "", admin, bot.self_id, event.group_openid)
    if not ok:
        await para_start.finish("❌ " + text)
    _para_seen(me, event)
    await para_start.finish(text)


@para_ask.handle()
async def _(bot: Bot, event: GroupMessageCreateEvent, args=CommandArg()):
    me, own = _para_player(bot, event)
    if not own:
        _para_seen(me, event)
        await para_ask.finish("🤫 去你自己的个人群提问，这里大家都看得到。")
    ok, text, to = paranoia.ask(me["name"], args.extract_plain_text())
    if not ok:
        await para_ask.finish("❌ " + text)
    role = roles.get_role_by_name(to)
    sent, _ = await messaging.push_to_role(role["id"], paranoia.question_text(), make_send()) if role else (False, "")
    await _para_flush(bot, event, para_ask)
    await para_ask.finish(text + ("" if sent else f"\n没推送到 {to} 的个人群，群里会请 TA 到个人群发「看问题」自己看。"))


@para_answer.handle()
async def _(bot: Bot, event: GroupMessageCreateEvent, args=CommandArg()):
    me, own = _para_player(bot, event)
    _para_seen(me, event)
    ok, text = paranoia.answer(me["name"], args.extract_plain_text())
    if not ok:
        await para_answer.finish("❌ " + text)
    await _para_flush(bot, event, para_answer)
    await para_answer.finish(text if own else None)


@para_drink.handle()
async def _(bot: Bot, event: GroupMessageCreateEvent):
    me, own = _para_player(bot, event)
    _para_seen(me, event)
    m = paranoia.DRINK_RE.fullmatch(event.get_plaintext())
    no = next((int(x) for x in m.groups() if x), None)
    ok, text, _t = paranoia.drink(me["name"], no)
    if not ok:
        await para_drink.finish("❌ " + text)
    if own:
        await para_drink.send(text)
        await _para_flush(bot, event, para_drink)
        await para_drink.finish()
    sent, _ = await messaging.push_to_role(me["id"], text, make_send())
    await _para_flush(bot, event, para_drink)
    await para_drink.finish(None if sent else "问题没推送到你的个人群，去个人群发「看问题」就能看到。")


@para_see.handle()
async def _(bot: Bot, event: GroupMessageCreateEvent):
    me = await _dessert_me(para_see, bot, event)
    await para_see.finish(paranoia.my_questions(me["name"]))


@para_skip.handle()
async def _(bot: Bot, event: GroupMessageCreateEvent):
    if not _is_admin(bot, event):
        await para_skip.finish("❌ 这条指令只有管理员能用。")
    if not paranoia.skip():
        await para_skip.finish("❌ 现在没有进行中的偏执狂。")
    await _para_flush(bot, event, para_skip)
    await para_skip.finish()


@para_status.handle()
async def _(bot: Bot, event: GroupMessageCreateEvent):
    await _para_flush(bot, event, para_status)
    await para_status.finish(paranoia.status())


@para_end.handle()
async def _(bot: Bot, event: GroupMessageCreateEvent):
    if not _is_admin(bot, event):
        await para_end.finish("❌ 这条指令只有管理员能用。")
    ok, text = paranoia.end()
    await para_end.finish(text if ok else "❌ " + text)


@scheduler.scheduled_job("interval", seconds=5, id="paranoia_tick", max_instances=1, coalesce=True)
@per_bot
async def _paranoia_tick():
    """到点跳到下一位，没发出去的重试。"""
    bot = nonebot.get_bots().get(paranoia.game_bot())
    if not bot:
        return
    paranoia.tick()
    msg = paranoia.take()
    if msg:
        await _push_game(paranoia, bot, msg)


# ================= 叫号 =================

def _call_word(word: str):
    """「下一位」「跳过」是常用词：叫号进行中、在晚餐群、而且整条就这一个词才算指令。"""
    def check(event: GroupMessageCreateEvent) -> bool:
        g = callnum.active()
        return bool(g) and g["group"] == event.group_openid and event.get_plaintext().strip().lstrip("/.。").strip() == word
    return on_command(word, rule=Rule(check), priority=9, block=True)


call_start = _cmd("开始叫号")
call_next = _call_word("下一位")
call_skip = _call_word("跳过")
call_min = _cmd("叫号时长")
call_resume = _cmd("继续叫号")
call_end = _cmd("结束叫号")


async def _call_post(matcher, msg: dict) -> None:
    """借回复发。没发出去就留着，定时任务接着发。"""
    try:
        await _reply_at(matcher, msg["text"], msg["at"])
    except Exception as e:  # noqa: BLE001
        logger.warning(f"[叫号] 没发出去，稍后重试：{e}")
        callnum.undelivered(msg["id"])
        return
    callnum.delivered(msg["id"])


def _call_handler(matcher, act):
    """act(名字, 是不是管理员, bot, event, 参数) → (成功, 要回的文字 或 要发的消息)"""
    @matcher.handle()
    async def _(bot: Bot, event: GroupMessageCreateEvent, args=CommandArg()):
        me = _me(bot, event)
        admin = _is_admin(bot, event)
        if not me and not admin:
            await matcher.finish(NEED_ROLE)
        g = callnum.active()
        if g and g["group"] != event.group_openid:
            await matcher.finish("❌ 叫号在晚餐那个群里用，回那个群再发。")
        name = me["name"] if me else ""
        if me:
            dinner.note_openid(name, event.author.member_openid, event.group_openid)
        late = callnum.unsent(event.group_openid)           # 之前没发出去的，借这条回复先补发
        if late:
            await _call_post(matcher, late)
        ok, r = act(name, admin, bot, event, args.extract_plain_text())
        if ok and isinstance(r, dict):
            await _call_post(matcher, r)
        elif ok:
            await matcher.send(r)
        elif not late:                                      # 刚补发过「轮到谁」，不用再说一遍不是你
            await matcher.send("❌ " + r)
        await matcher.finish()


_call_handler(call_start, lambda n, a, bot, ev, t: callnum.start(n, a, bot.self_id, ev.group_openid, t))
_call_handler(call_next, lambda n, a, bot, ev, t: callnum.next_one(n))
_call_handler(call_skip, lambda n, a, bot, ev, t: callnum.skip(n, a))
_call_handler(call_min, lambda n, a, bot, ev, t: callnum.set_minutes(n, a, t))
_call_handler(call_resume, lambda n, a, bot, ev, t: callnum.resume(n, a))
_call_handler(call_end, lambda n, a, bot, ev, t: callnum.end(n, a))


@scheduler.scheduled_job("interval", seconds=5, id="callnum_tick", max_instances=1, coalesce=True)
@per_bot
async def _callnum_tick():
    """到点叫下一位，没发出去的重试。"""
    g = callnum.active()
    bot = nonebot.get_bots().get(g["bot"]) if g else None
    if not bot:                                             # 没开局，或机器人掉线：先不动
        return
    msg = callnum.tick()
    if msg:
        await _push_game(callnum, bot, msg)


# ================= 喝酒游戏（每个群一局） =================

drink_join = _cmd("加入喝酒游戏")
drink_start = _cmd("开始喝酒游戏")
drink_serve = _cmd("上酒")
drink_cmd = _cmd("喝酒")
drink_left = _cmd("可喝酒")
drink_status = _cmd("喝酒状态", {"喝酒游戏状态"})
drink_list = _cmd("醉酒名单")
drink_end = _cmd("结束喝酒游戏")
drink_reset = _cmd("重置喝酒游戏")
drink_limit = _cmd("设定醉酒阈值")


def _drink_me(matcher):
    @matcher.handle()
    async def _(bot: Bot, event: GroupMessageCreateEvent, args=CommandArg()):
        me = _me(bot, event)
        if not me:
            await matcher.finish(NEED_ROLE)
        g = event.group_openid
        if matcher is drink_join:
            ok, text = drinking.join(g, me["name"])
        else:
            ok, text = drinking.drink(g, me["name"], args.extract_plain_text())
        await matcher.finish(text if ok else "❌ " + text)


_drink_me(drink_join)
_drink_me(drink_cmd)


@drink_start.handle()
async def _(event: GroupMessageCreateEvent):
    ok, text = drinking.start(event.group_openid)
    await drink_start.finish(text if ok else "❌ " + text)


@drink_serve.handle()
async def _(event: GroupMessageCreateEvent):
    ok, text = drinking.serve(event.group_openid)
    if not ok:
        await drink_serve.finish("❌ " + text)
    await reply_long(drink_serve, text)


@drink_left.handle()
async def _(event: GroupMessageCreateEvent):
    await drink_left.finish(drinking.left(event.group_openid))


@drink_status.handle()
async def _(event: GroupMessageCreateEvent):
    await reply_long(drink_status, drinking.status(event.group_openid))


@drink_list.handle()
async def _(event: GroupMessageCreateEvent):
    await drink_list.finish(drinking.drunk_list(event.group_openid))


@drink_end.handle()
async def _(event: GroupMessageCreateEvent):
    ok, text = drinking.end(event.group_openid)
    if not ok:
        await drink_end.finish("❌ " + text)
    await reply_long(drink_end, text)


@drink_reset.handle()
async def _(bot: Bot, event: GroupMessageCreateEvent):
    if not _is_admin(bot, event):
        await drink_reset.finish("❌ 这条指令只有管理员能用。")
    drinking.reset(event.group_openid)
    await drink_reset.finish("🧹 这个群的喝酒游戏已重置。")


@drink_limit.handle()
async def _(bot: Bot, event: GroupMessageCreateEvent, args=CommandArg()):
    if not _is_admin(bot, event):
        await drink_limit.finish("❌ 这条指令只有管理员能用。")
    t = args.extract_plain_text().strip()
    if not t.isdigit():
        await drink_limit.finish(f"用法：设定醉酒阈值 500（现在是 {drinking.threshold()}）")
    ok, text = drinking.set_threshold(int(t))
    await drink_limit.finish(text if ok else "❌ " + text)
