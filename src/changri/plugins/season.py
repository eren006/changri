"""第 3 步：季度与游戏天数（指令 + 定时）。规则在 core/season.py，这里只解析指令和回话。"""
import time

import nonebot
from nonebot import logger, on_command
from nonebot.adapters.qq import GroupMessageCreateEvent
from nonebot.matcher import current_bot
from nonebot.params import CommandArg

from changri.core import admins, npc, season, seasonroute, seasonstaff
from changri.core.announce import get_announce, get_backstage
from changri.core.db import get_config, per_bot
from changri.core.qqsend import make_send, make_send_image

nonebot.require("nonebot_plugin_apscheduler")
from nonebot_plugin_apscheduler import scheduler  # noqa: E402
from changri.core.terms import tr

NO = "❌ 这条指令只有管理员能用。"


def _cmd(name: str, aliases: set[str] | None = None):
    return on_command(name, aliases=aliases or set(), priority=10, block=True)


def _is_admin(event: GroupMessageCreateEvent) -> bool:
    return admins.is_admin(current_bot.get().self_id, event.author.member_openid)


async def _staff(event, command):
    if not _is_admin(event):
        await command.finish(NO)
    if not seasonstaff.allowed(current_bot.get().self_id, event.group_openid):
        await command.finish("这里不能管理季度，请到对应的后台群里发送。")
    return seasonstaff.title()


async def _named(command, name, raw, mine, keep=lambda parts: 0, **kw):
    """去掉季度名，返回指令自己的内容。该写没写、写错了就回一句能照抄的，不执行。"""
    rest, why = seasonstaff.check(name, raw, mine, keep, **kw)
    if why:
        await command.finish(why)
    return rest


def _name(row):
    return [row["name"]] if row else []


def _status(backstage=False) -> str:
    text = _status_main()
    if season.phase() == "ended":
        return text
    if backstage:
        from changri.core.announce import public_off_notes
        for note in public_off_notes():
            text += "\n" + note
    warns = season.stage_warnings(include_drop=backstage)
    return text + ("\n\n⚠️ 还没准备好的：\n" + "\n".join(f"· {w}" for w in warns) if warns else "\n\n✅ 公告群、后台群、戏群、备用群池都设好了。")


def _status_main() -> str:
    s = season.running()
    p = season.phase()
    if seasonstaff.enabled() and p == "ended":
        return f"{seasonstaff.title()}已结束。发「收尾{seasonstaff.suffix()}」查看会清空哪些内容。"
    if p == "none":
        nxt = season.booked()
        tail = "预订中：" + "、".join(f"「{b['name']}」{b['start_date']}~{b['end_date']}" for b in nxt) if nxt else "还没有预订，发「预订季度 名字 MMDD-MMDD」或去设置平台「季度」页。"
        return f"📆 现在没有季度。\n{tail}\n下一步：发「开始季度」。"
    if p == "ended":
        return "📆 上一季已结束，还没收尾。\n下一步：核对存档后发「收尾」（先预览，再「收尾 确认」）；也可以直接「开始季度 确认」。"
    label = {"prep": "筹备期（开始日到了自动进 D0）", "playing": f"进行中（{season.day_label()}）", "over": f"档期已过（天数停在 {season.day_label()}）"}[p]
    lines = [f"📆 「{s['name']}」{label}",
             f"档期：{s['start_date']} ~ {s['end_date']}" + (f"，补戏到 {s['supp_end']}" if s["supp_end"] else ""),
             f"自动天数：{'开' if get_config('auto_day') == '1' else '关'}；心动信：{'开' if get_config('lovemail_enabled', '1') != '0' else '关'}",
             f"机器人的时钟：{time.strftime('%m-%d %H:%M')}（每天 23:59 按这个换天。和北京时间对不上的话，把装机器人那台电脑的日期、时间调准，时区选北京，再重新打开机器人）"]
    from changri.core import npc as npc_core, storycal
    if storycal.now_label():
        lines.append(f"故事里：{storycal.now_label()}（{storycal.stage_line(season.current_day())}）")
    if npc_core.names():
        lines.append("NPC：" + "、".join(npc_core.names()))
    lines.append("下一步：" + {"prep": "玩家创建角色，等开始日。", "playing": "正常进行；结束时发「结束季度」。", "over": "发「结束季度」。"}[p])
    if seasonstaff.enabled():
        lines[-1] = lines[-1].replace("「结束季度」", f"「结束季度{seasonstaff.suffix()}」")
    return "\n".join(lines)


book_cmd = _cmd("预订季度")


@book_cmd.handle()
async def _(event: GroupMessageCreateEvent, args=CommandArg()):
    await _staff(event, book_cmd)
    parts = args.extract_plain_text().split()
    usage = "用法：预订季度 名字 开始-结束 补戏日期（补戏可以不写）\n例：预订季度 长日将尽 1115-1120 补戏1123"
    if len(parts) < 2:
        await book_cmd.finish(usage)
    rng = season.parse_range(parts[1])
    if not rng:
        await book_cmd.finish("❌ 档期格式不对，要写成 MMDD-MMDD，例如 1115-1120。\n" + usage)
    rest = parts[2:]
    supp = ""
    if rest and (rest[0].startswith("补戏") or (len(rest[0]) == 4 and rest[0].isdigit())):
        supp = season.parse_mmdd(rest[0], after=rng[0]) or ""
        if not supp:
            await book_cmd.finish("❌ 补戏日期格式不对，写成 补戏1123。")
        rest = rest[1:]
    ok, msg = season.book(parts[0], rng[0], rng[1], supp)
    await book_cmd.finish(("✅ " if ok else "❌ ") + msg)


start_cmd = _cmd("开始季度")


@start_cmd.handle()
async def _(event: GroupMessageCreateEvent, args=CommandArg()):
    await _staff(event, start_cmd)
    parts = args.extract_plain_text().split()
    clear = "确认" in parts
    name = next((p for p in parts if p != "确认"), "")
    if seasonstaff.enabled():
        if clear or season.phase() == "ended":
            await start_cmd.finish("上一季的数据不能在开季时清空。请先核对上一季的收尾情况，再开始新季度。")
        mine = [r["name"] for r in season.booked()]
        if not mine:
            await start_cmd.finish("没有开始季度：" + (f"「{season.running()['name']}」已经在进行中了。" if season.running() else "这里没有预订好的季度，请先预订。"))
        raw = args.extract_plain_text()
        await _named(start_cmd, "开始季度", raw, mine, exact=True)
        name = next((n for n in mine if n == seasonroute.split_season(seasonroute.strip_at(raw), mine)[1]), mine[0])
    ok, msg = season.start(name, clear=clear)
    if not ok and msg == "NEEDS_WIPE" and seasonstaff.enabled():
        await start_cmd.finish("还有旧角色，请在后台核对并收尾后再开季。")
    if not ok and msg == "NEEDS_WIPE":
        await start_cmd.finish(f"⚠️ 上季的角色和互动记录还没清空（{', '.join(f'{k}{v}' for k, v in season.wipe_preview().items())}）。\n"
                               "先发「收尾」，或发「开始季度 确认」自动清空后开始。")
    with seasonstaff.receipt():
        await start_cmd.finish(msg if ok else "❌ " + msg)


end_cmd = _cmd("结束季度")


@end_cmd.handle()
async def _(event: GroupMessageCreateEvent, args=CommandArg()):
    await _staff(event, end_cmd)
    if seasonstaff.enabled() and not season.running():
        await end_cmd.finish("没有结束季度：这里现在没有进行中的季度。")
    await _named(end_cmd, "结束季度", args.extract_plain_text(), _name(season.running()), exact=seasonstaff.enabled())
    ok, msg = await season.end_and_report(make_send(), make_send_image())      # 复盘网页的链接在里面自动发到后台群
    await end_cmd.finish(msg if ok else "❌ " + msg)


async def _send_season_view(event, publish: bool = False, new_link: bool = False) -> str:
    """复盘网页的链接只发后台群（作者定的：不发公告群；没设后台群就不发，在这里直接回）。返回给发指令的人看的一句话。"""
    from changri.core import announce, seasonview
    last = seasonview.latest_ended()
    if not last:
        return "📖 还没有结束了的季度：复盘网页在「结束季度」以后才有。"
    if publish or new_link:
        seasonview.publish(last["id"], new_link=new_link)
    text = seasonview.message(last["id"])
    staff = announce.get_backstage()
    here = (current_bot.get().self_id, event.group_openid)
    if not seasonview.url(last["id"]) or not staff or staff == here:
        return text + ("" if staff else "\n（还没设后台群，链接只回在这里。）")
    await make_send()(staff[0], staff[1], text)
    return "📖 复盘网页的链接已发到后台群。"


sv_cmd = _cmd("复盘网页")


@sv_cmd.handle()
async def _(event: GroupMessageCreateEvent, args=CommandArg()):
    from changri.core import seasonview
    await _staff(event, sv_cmd)
    arg = args.extract_plain_text().strip()
    last = seasonview.latest_ended()
    label = ""
    if seasonstaff.enabled():
        if not last:
            await sv_cmd.finish("还没有结束的季度，请等季度结束后再查看复盘。")
        arg = await _named(sv_cmd, "复盘网页", arg, _name(last), lambda p: int(p[:1] in (["关闭"], ["换链接"])))
        if arg not in ("", "关闭", "换链接"):
            await sv_cmd.finish(f"没有改动复盘网页。要关掉就发「复盘网页 关闭{seasonstaff.suffix()}」，要换链接就发「复盘网页 换链接{seasonstaff.suffix()}」。")
        label = f"「{last['name']}」"
    if arg == "关闭":
        if last:
            seasonview.unpublish(last["id"])
        await sv_cmd.finish(label + "✅ 复盘网页已关闭，原来的链接打不开了。再发「复盘网页」重新打开（还是原来的链接）。")
    await sv_cmd.finish(label + await _send_season_view(event, publish=True, new_link=(arg == "换链接")))


wipe_cmd = _cmd("收尾")


@wipe_cmd.handle()
async def _(event: GroupMessageCreateEvent, args=CommandArg()):
    label = await _staff(event, wipe_cmd)
    if season.running():
        await wipe_cmd.finish("❌ 季度还在进行中，先「结束季度」。")
    if seasonstaff.enabled():
        row = season.latest_ended()
        if not row or season.phase() != "ended":
            await wipe_cmd.finish("没有待收尾的季度，请先核对季度状态。")
        raw = args.extract_plain_text()
        tail = seasonstaff.suffix()
        prompt = f"收尾 确认{tail}"
        rest = await _named(wipe_cmd, "收尾", raw, _name(row), lambda p: int(p[:1] == ["确认"]), need="确认" in raw)
        if not rest:
            pv = "、".join(f"{v}个{k}" for k, v in season.wipe_preview().items() if v)
            seasonstaff.preview(event.group_openid, event.author.member_openid, row)
            await wipe_cmd.finish(tr(f"{label}收尾会清空本季的角色、房间和互动记录。{pv}。\n"
                                  "戏录会存档。论坛、信件和心愿请先自行保存。专用群号组会恢复共用，未清场的群仍要等清场。\n"
                                  f"确认后无法撤销。请在五分钟内由本人在本群发「{prompt}」。"))
        if rest != "确认" or not seasonstaff.preview(event.group_openid, event.author.member_openid, row, confirm=True):
            await wipe_cmd.finish(f"没有清空{label}。请先在本群发「收尾{tail}」查看范围，再在五分钟内发「{prompt}」。")
        season.wipe()
        with seasonstaff.receipt():
            await wipe_cmd.finish(f"{label}已收尾，角色和互动记录已清空，其他季度不受影响。")
    if args.extract_plain_text().strip() != "确认":
        pv = "、".join(f"{k}{v}" for k, v in season.wipe_preview().items())
        await wipe_cmd.finish(f"⚠️ 收尾会清空：{pv}；还有晚餐小游戏、没执行的计划{tr('官约')}、插件的本季数据和按角色记的旧数据（会先备份）。\n"
                              f"房间的戏录会先存进往季档案；论坛帖子、信件、{tr('心愿')}不存档，要留的先自己存。\n"
                              "管理员、设置、季度记录会保留。确认请发「收尾 确认」。")
    season.wipe()
    await wipe_cmd.finish("✅ 已收尾，本季的角色和互动记录已清空。\n戏录已经存进往季档案：复盘网页的链接照样能打开，后台「季度与出场」的往季里也能看、能下载 TXT。")


status_cmd = _cmd("季度状态")


@status_cmd.handle()
async def _(event: GroupMessageCreateEvent):
    if not _is_admin(event):
        await status_cmd.finish(NO)
    await status_cmd.finish(_status(get_backstage() == (current_bot.get().self_id, event.group_openid)))


sched_cmd = _cmd("修改档期")


def _dates(parts) -> int:
    """「修改档期」后面开头有几段是日期：开始-结束，和可以不写的补戏日期。"""
    if not parts or not season.parse_range(parts[0]):
        return 0
    return 2 if len(parts) > 1 and (parts[1].startswith("补戏") or (len(parts[1]) == 4 and parts[1].isdigit())) else 1


@sched_cmd.handle()
async def _(event: GroupMessageCreateEvent, args=CommandArg()):
    label = await _staff(event, sched_cmd)
    now = season.running()
    parts = (await _named(sched_cmd, "修改档期", args.extract_plain_text(), _name(now), _dates, example="1115-1121 补戏1123")).split()
    rng = season.parse_range(parts[0], near=now["start_date"] if now else "") if parts else None
    if not rng or (seasonstaff.enabled() and len(parts) > 2):
        await sched_cmd.finish(f"没有修改档期。补戏日期可以不写，照着这样发：\n修改档期 1115-1121 补戏1123{seasonstaff.suffix()}")
    supp = season.parse_mmdd(parts[1], after=rng[0]) if len(parts) > 1 else ""
    if len(parts) > 1 and not supp:
        await sched_cmd.finish("❌ 补戏日期格式不对，写成 补戏1123。")
    ok, msg = season.update_schedule(rng[0], rng[1], supp or "")
    await sched_cmd.finish(label + ("✅ " if ok else "❌ ") + msg)


day_cmd = _cmd("设置天数")


@day_cmd.handle()
async def _(event: GroupMessageCreateEvent, args=CommandArg()):
    label = await _staff(event, day_cmd)
    t = (await _named(day_cmd, "设置天数", args.extract_plain_text(), _name(season.running()),
                      lambda p: int(bool(p) and p[0].upper().removeprefix("D").isdigit()), example="D3")).upper()
    if seasonstaff.enabled() and t.isdigit():
        t = "D" + t
    if not (t.startswith("D") and t[1:].isdigit()):
        await day_cmd.finish(f"用法：设置天数 D1{seasonstaff.suffix()}")
    if not season.running():
        await day_cmd.finish("❌ 现在没有进行中的季度，先「开始季度」。")
    season.set_day(int(t[1:]))
    await day_cmd.finish(f"{label}✅ 现在是 {t}，今天的投稿次数等计数已重新开始。")


auto_on = _cmd("开启自动天数")


@auto_on.handle()
async def _(event: GroupMessageCreateEvent, args=CommandArg()):
    label = await _staff(event, auto_on)
    if seasonstaff.enabled() and not season.running():
        await auto_on.finish("没有进行中的季度，请先开始季度。")
    await _named(auto_on, "开启自动天数", args.extract_plain_text(), _name(season.running()), exact=seasonstaff.enabled())
    season.set_auto_day(True)
    await auto_on.finish(label + "✅ 自动天数已开启：每天 23:59 加一天并重新计数。")


auto_off = _cmd("关闭自动天数")


@auto_off.handle()
async def _(event: GroupMessageCreateEvent, args=CommandArg()):
    label = await _staff(event, auto_off)
    if seasonstaff.enabled() and not season.running():
        await auto_off.finish("没有进行中的季度，请先开始季度。")
    await _named(auto_off, "关闭自动天数", args.extract_plain_text(), _name(season.running()), exact=seasonstaff.enabled())
    season.set_auto_day(False)
    await auto_off.finish(label + "⏸️ 自动天数已关闭。")


npc_set = _cmd("设为NPC", {"设为npc"})
npc_unset = _cmd("取消NPC", {"取消npc"})
npc_new = _cmd("创建NPC", {"创建npc"})
npc_list = _cmd("NPC列表", {"npc列表", "查看NPC", "查看npc"})
npc_del = _cmd("删除NPC", {"删除npc"})


async def _npc_args(matcher, command, args) -> str:
    """NPC 名字（删除时可能带「确认」）。群不属于没收尾的季度时不办，免得建到别的季度去。"""
    mine = seasonstaff.names()
    if seasonstaff.enabled() and not mine:
        await matcher.finish(f"没有{command}：这个群不属于现在的季度。请到要用 NPC 的那个季度的后台群里再发一次。")
    return await _named(matcher, command, args.extract_plain_text(), mine,
                        lambda p: 2 if command == "删除NPC" and p[1:2] == ["确认"] else 1, example="阿姨")


async def _npc_op(matcher, event, args, usage, fn):
    if not _is_admin(event):
        await matcher.finish(NO)
    name = await _npc_args(matcher, usage[3:8], args)
    if not name:
        await matcher.finish(usage + (f"。最后写上季度名，比如「{usage[3:8]} 阿姨{tail}」" if (tail := seasonstaff.suffix()) else ""))
    ok, msg = fn(name)
    await matcher.finish(("✅ " if ok else "❌ ") + msg)


@npc_set.handle()
async def _(event: GroupMessageCreateEvent, args=CommandArg()):
    await _npc_op(npc_set, event, args, "用法：设为NPC 角色名", lambda n: npc.set_flag(n, True))


@npc_unset.handle()
async def _(event: GroupMessageCreateEvent, args=CommandArg()):
    await _npc_op(npc_unset, event, args, "用法：取消NPC 角色名", lambda n: npc.set_flag(n, False))


@npc_new.handle()
async def _(event: GroupMessageCreateEvent, args=CommandArg()):
    await _npc_op(npc_new, event, args, "用法：创建NPC 名字（回执里有认群码，在给 NPC 用的群里发「认群 码」）", npc.create)


@npc_del.handle()
async def _(event: GroupMessageCreateEvent, args=CommandArg()):
    if not _is_admin(event):
        await npc_del.finish(NO)
    parts = (await _npc_args(npc_del, "删除NPC", args)).split()
    if not parts:
        await npc_del.finish("用法：删除NPC 名字（先告诉你会删掉什么，再发「删除NPC 名字 确认」才真删；删完可以重新创建NPC）"
                             + (f"。最后写上季度名，比如「删除NPC 阿姨{tail}」" if (tail := seasonstaff.suffix()) else ""))
    ok, msg = npc.delete(parts[0], len(parts) > 1 and parts[1] == "确认")
    await npc_del.finish(("✅ " if ok else "") + msg)


@npc_list.handle()
async def _(event: GroupMessageCreateEvent):
    if not _is_admin(event):
        await npc_list.finish(NO)
    ns = npc.listing()
    await npc_list.finish("🎭 NPC：" + "、".join(f"{n['name']}{'' if n['groups'] else '（无群）'}" for n in ns) if ns else "现在没有 NPC。用「创建NPC 名字」或「设为NPC 角色名」。")


async def _nightly_report() -> None:
    """每晚小结：到点往后台群发今天的数量和现在的设置。没设后台群不发，不退回公告群；机器人不在线就等下一轮再试。"""
    from changri.core import setstatus
    from changri.core.buttons import Btn
    try:
        staff = get_backstage()
        if not staff or staff[0] not in nonebot.get_bots() or not setstatus.report_due():
            return
        text = setstatus.text(report=True)
        setstatus.mark_report()                                     # 先记再发：发出去却报错时不会每 30 秒重发一遍
        await make_send()(*staff, text, buttons=[Btn("看最新的", "设置状态"), Btn("季度状态", "季度状态", style="secondary")])
        logger.info("[每晚小结] 已发到后台群")
    except Exception as e:  # noqa: BLE001
        logger.warning(f"[每晚小结] 没发出去：{e}")


@scheduler.scheduled_job("interval", seconds=30, id="season_tick", max_instances=1, coalesce=True)
@per_bot
async def _season_tick():
    if not nonebot.get_bots():
        return
    from changri.core import deadlines
    await _nightly_report()                                         # 放在换天前面：定在 23:59 的，数的还是今天
    try:
        send, target = make_send(), get_announce()
        if not target and (target := get_backstage()):             # 没设公告群：开演、换天的播报改发后台群，不再静悄悄丢掉
            raw = send

            async def send(bot_id, gid, text):
                await raw(bot_id, gid, "（还没设公告群，这条本该发到公告群）\n" + text)
        r = await season.tick(send, target)
        if r != "idle":
            logger.info(f"[季度] {r}")
    except Exception as e:  # noqa: BLE001
        logger.warning(f"[季度] 定时任务出错：{e}")
    try:                                                            # 公知到了截止时间：公告群播一句（只播一次）
        if await deadlines.tick(make_send(), get_announce()):
            logger.info("[公知] 已截止，公告群已播报")
    except Exception as e:  # noqa: BLE001
        logger.warning(f"[公知] 截止播报出错：{e}")
    try:                                                            # 公知、二表截止前：个人群催还没交的人
        if n := await deadlines.nag(make_send()):
            logger.info(f"[催交] 催了 {n} 个还没交公知 / 二表的人")
    except Exception as e:  # noqa: BLE001
        logger.warning(f"[催交] 出错：{e}")
    from changri.core import kickoff
    for what, job in (("开始前提醒确认关系线", kickoff.rel_nag), ("正式开始那天说一声", kickoff.d0_hello)):
        try:
            if n := await job(make_send()):
                logger.info(f"[{what}] 发给了 {n} 个人")
        except Exception as e:  # noqa: BLE001
            logger.warning(f"[{what}] 出错：{e}")
