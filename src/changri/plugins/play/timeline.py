"""时间线：查看、删除、修改 / 同意时间线，拒绝约会（整场取消），我的待回、我的数量、弧长。"""

import re

from nonebot import logger
from nonebot.adapters.qq import Bot, GroupMessageCreateEvent
from nonebot.params import CommandArg

from changri.core import pool, qqmanager, qqpool, roles, rooms, season, storycal
from changri.core.buttons import Btn
from changri.core.qqsend import BTN_MD_MAX, IMG, reply_buttons, reply_long, reply_parts
from changri.core.textutil import hm_text, join_time_range

from .common import NEED_ROLE, _cmd, _end_btn, _is_admin, _me, _push
from .finish import _finish_room, _room_arg, remove_room
from changri.core.terms import room_kind, tr
from changri.core.namehint import finish_unknown


# ================= 时间线 / 待回 =================

tl = _cmd("时间线")


def _timeline_text(role, day: int | None = None) -> str:
    """day 给了就只要这一天的。没有安排返回空串。"""
    rs = rooms.timeline(role["id"], day)
    if not rs:
        return ""
    lines, cur = [f"📅 {role['name']} 的时间线"], None
    for r in rs:
        if r["day"] != cur:
            cur = r["day"]; lines.append(f"\nD{cur}" + ("（今天）" if cur == season.current_day() else ""))
        others = "、".join(m["name"] for m in rooms.members(r["id"]) if m["role_id"] != role["id"])
        st = {"open": "进行中", "ended": "已结束"}.get(r["status"], r["status"])
        lines.append(f"  {hm_text(r['start_hm'], r['end_hm'])} {room_kind(r)}{' @' + r['place'] if r['place'] else ''}{' 与 ' + others if others else ''}（R{r['id']} {st}）")
    return "\n".join(lines)


ALL_WORDS = {"全部", "完整", "所有"}
IMG_WORDS = {"图片", "长图"}


def parse_tl(text: str) -> tuple[str, str, bool]:
    """「乙 D2 图片」→ (角色名, "D2" / "全部" / ""（今天）, 要不要图片)。D2图片、d2 也认。"""
    name, which, img = [], "", False
    for w in re.sub(r"(图片|长图)\s*$", r" \1", text or "").split():
        if w in IMG_WORDS:
            img = True
        elif w in ALL_WORDS:
            which = "全部"
        elif re.fullmatch(r"[DdＤｄ]\d{1,4}", w):
            which = f"D{int(w[1:])}"
        else:
            name.append(w)
    return " ".join(name), which, img


async def _show_timeline(matcher, bot: Bot, group_openid: str, role, which: str, img: bool, other: str = "") -> None:
    """默认只发今天的；D几 = 那一天；全部 = 整季。下面的按钮能换别的天、看全部、要长图。other：管理员看别人的，按钮里要带上名字。"""
    days: dict[int, int] = {}
    for r in rooms.timeline(role["id"]):
        days[r["day"]] = days.get(r["day"], 0) + 1
    if not days:
        await matcher.finish(f"{other} 的时间线还是空的。" if other else "你的时间线还是空的。")
    today = season.current_day()
    if which.startswith("D"):
        day = int(which[1:])
    else:
        day = None if which == "全部" else today           # 筹备期还没有「今天」：直接发全部
    text = _timeline_text(role, day)
    pre = f"时间线 {other} ".replace("  ", " ") if other else "时间线 "
    now = "全部" if day is None else f"D{day}"
    if img:
        if not text:
            await matcher.finish(f"D{day} 没有安排。")
        await reply_long(matcher, IMG + text)
        return
    if not text:
        text = f"📅 {role['name']} 的时间线\n\nD{day}" + ("（今天）" if day == today else "") + " 没有安排。"
    rest = [d for d in days if d != day] if day is not None else []
    if rest:
        text += "\n\n别的天：" + "、".join(f"D{d}（{days[d]} 场）" for d in rest) + f"\n看某一天：{pre}D{rest[0]}　看全部：{pre}全部"
    near = sorted(rest, key=lambda d: (d < (day or 0), abs(d - (day or 0))))[:8]      # 按钮放不下那么多天：先放后面最近的几天
    btns = [Btn(f"D{d}", f"{pre}D{d}") for d in sorted(near)]
    if rest:
        btns.append(Btn("全部", pre + "全部", style="secondary"))
    btns.append(Btn("图片", f"{pre}{now} 图片", style="secondary"))
    if len(text) <= BTN_MD_MAX:
        await reply_buttons(matcher, text, btns, per_row=5)
        return
    from changri.core import recapmd
    from changri.core.buttons import markdown
    segs = [("", markdown(b) if i == 0 else markdown("\n" + b).strip()) for i, b in enumerate(text.split("\n\n"))]     # 一天一段，不拆开
    await reply_parts(matcher, bot, group_openid, recapmd.pack(segs), btns, text, f"{pre}{now} 图片")


async def _timeline_cmd(matcher, bot: Bot, event: GroupMessageCreateEvent, raw: str) -> None:
    name, which, img = parse_tl(raw)
    if name:                                             # 管理员：时间线 角色名，看别人的
        if not _is_admin(bot, event):
            await matcher.finish("❌ 只有管理员能看别人的时间线。看自己某一天的发「时间线 D2」。")
        who = roles.get_role_by_name(name)
        if not who:
            await finish_unknown(matcher, event, [name], f"❌ 找不到角色「{name}」。")
        await _show_timeline(matcher, bot, event.group_openid, who, which, img, who["name"])
        return
    me = _me(bot, event)
    if not me:
        await matcher.finish(NEED_ROLE)
    await _show_timeline(matcher, bot, event.group_openid, me, which, img)


@tl.handle()
async def _(bot: Bot, event: GroupMessageCreateEvent, args=CommandArg()):
    await _timeline_cmd(tl, bot, event, args.extract_plain_text())


full_tl = _cmd("完整时间线", {"全部时间线"})


@full_tl.handle()
async def _(bot: Bot, event: GroupMessageCreateEvent, args=CommandArg()):
    await _timeline_cmd(full_tl, bot, event, args.extract_plain_text() + " 全部")


del_slot = _cmd("删除时间线")


@del_slot.handle()
async def _(bot: Bot, event: GroupMessageCreateEvent, args=CommandArg()):
    if not _is_admin(bot, event):
        await del_slot.finish("❌ 这条指令只有管理员能用。")
    p = args.extract_plain_text().split()
    if len(p) != 2 or not _room_arg(p[1]):
        await del_slot.finish("用法：删除时间线 角色名 R房间号（房间号在「时间线 角色名」里看）\n会把这个房间连同所有人的时间线和复盘记录一起删掉。")
    who = roles.get_role_by_name(p[0])
    if not who:
        await del_slot.finish(f"❌ 找不到角色「{p[0]}」。")
    ok, msg = await remove_room(who["id"], _room_arg(p[1]))
    await del_slot.finish(("✅ " if ok else "❌ ") + msg)


todo = _cmd("我的待回")


@todo.handle()
async def _(bot: Bot, event: GroupMessageCreateEvent):
    me = _me(bot, event)
    if not me:
        await todo.finish(NEED_ROLE)
    from changri.core.overview import join_msg, lingering, todo_gids, todo_items
    items = todo_items(me, await lingering(me))
    ends = [_end_btn(r, f"结束 R{r['id']}") for r in rooms.my_open(me["id"]) if rooms.started(r["id"])]      # 已经开始写的，聊完可以直接在这里结束
    await reply_buttons(todo, "📋 你的待回\n" + ("\n".join(f"· {x}" for x in items) if items else "没有要回的事。"), [b for b in ends if b][:6])
    gids = join_msg(todo_gids(me))
    if gids:
        await todo.finish(gids)                           # 上面那条可能是长图：没进的群另发一条普通文字，群号才会变蓝、能点


chg = _cmd("修改时间线")


def _when(room) -> str:
    if room["day"] is None:                       # 微信没有天数和时间
        return "不占时间线"
    return f"D{room['day']} {hm_text(room['start_hm'], room['end_hm'])}"


CHG_USAGE = "用法：修改时间线 房间号 D几 时间（D几 可以不写；在房间群里发可以不写房间号；在个人群发要带上）\n例：修改时间线 R12 D1 {t}"


@chg.handle()
async def _(bot: Bot, event: GroupMessageCreateEvent, args=CommandArg()):
    """在房间群里发：改这个房间。在别的群（个人群）发：带上 R房间号。申请会推到其他参与者的个人群，下面挂同意/拒绝。"""
    p = join_time_range(args.extract_plain_text()).split()
    rid = next((int(x[1:]) for x in p if re.fullmatch(r"[Rr]\d+", x)), None)
    p = [x for x in p if not re.fullmatch(r"[Rr]\d+", x)]
    here = rooms.room_of_group(bot.self_id, event.group_openid)
    room = rooms.get(rid) if rid else here
    if not room:
        await chg.finish(("❌ 没有房间 R%d。" % rid if rid else f"请在{tr('约会')}房间的群里发，或带上房间号。\n") + CHG_USAGE.format(t=storycal.example_time()))
    me = _me(bot, event)
    if not me or not any(m["role_id"] == me["id"] for m in rooms.members(room["id"])):
        await chg.finish("你不是这个房间的参与者。")
    day = room["day"]
    if p and re.fullmatch(r"[Dd]\d+", p[0]):
        day = int(p.pop(0)[1:])
    hm = rooms.parse_hm(p[0], day) if p else None
    if not hm:
        await chg.finish(CHG_USAGE.format(t=storycal.example_time()))
    ok, why = rooms.propose_change(room["id"], me["id"], day, *hm)
    if not ok:
        await chg.finish(f"❌ {why}")
    r = room["id"]
    old, new = _when(room), f"D{day} {hm[0]}-{hm[1]}"
    if not [m for m in rooms.members(r) if m["role_id"] != me["id"]]:      # 只有自己（踩点）：不用等谁同意，直接生效
        await chg.finish(await _vote_result(room, me, True, bool(here and here["id"] == r)))
    vote_btns = [Btn("同意", f"同意时间线 R{r}"), Btn("不同意", f"不同意改时间 R{r}", style="secondary")]          # 「拒绝约会」是整场取消，不放在这里免得误点
    ref = f"change:{r}:{rooms.get(r)['pending_change']}"
    others = [m for m in rooms.members(r) if m["role_id"] != me["id"]]
    if here and here["id"] == r:            # 在房间群里：大家都看得到，直接在群里挂按钮
        await reply_buttons(chg, _propose_in_room(me, room, others, day, hm),
                            [Btn("同意", "同意时间线"), Btn("不同意", "不同意改时间", style="secondary")], per_row=2)
        await chg.finish()
    for m in others:                        # 在个人群发的：房间里的人看不到，推到他们各自的个人群
        await _push(m["role_id"], f"📝 {me['name']} 申请把 R{r} {room_kind(room)}的时间线改成 {new}（原来 {old}）。\n"
                                  f"同意发「同意时间线 R{r}」，全部同意后生效；不同意发「不同意改时间 R{r}」，时间不变。", buttons=vote_btns, ref=ref)
    await chg.finish(f"📝 已申请把 R{r} 的时间线从 {old} 改成 {new}，已通知" + "、".join(m["name"] for m in others) + "，全部同意后生效。\n"
                     f"在那之前时间线还是 {old}。")


async def _vote_result(room, me, agree: bool, in_room: bool) -> str:
    """同意时间线：记票、通知相关的人、生效时改房间群名，返回给投票人的回执。卡拉在群里和 QQ 号听到的两条路共用。"""
    rid, old = room["id"], _when(room)
    st, ch = rooms.vote_change(rid, me["id"], agree)
    if st == "none":
        return f"R{rid} 现在没有待处理的时间线申请（可能已经生效或被拒绝了）。发「时间线」看当前安排。"
    new = f"D{ch['day']} {ch['a']}-{ch['b']}"
    by = roles.get_role(ch["by"])
    by_name = by["name"] if by else "对方"
    if st == "rejected":
        for m in rooms.members(rid):        # 申请人和其他收到申请的人都告诉一声，免得还在等
            if m["role_id"] != me["id"]:
                mine = m["role_id"] == ch["by"]
                await _push(m["role_id"], f"❌ {me['name']} 拒绝了{'你' if mine else ' ' + by_name + ' '}把 R{rid} 改到 {new} 的申请，"
                                          f"时间线保持 {old}。", ref="say")
        return f"已拒绝 {by_name} 的申请（改到 {new}），R{rid} 的时间线保持 {old}。" + ("" if in_room else "已通知其他参与者。")
    if st == "conflict":
        for m in rooms.members(rid):
            if m["role_id"] != me["id"]:
                await _push(m["role_id"], f"⚠️ R{rid} 改到 {new} 的申请没能生效：{ch['clash']}。时间线保持 {old}。", ref="say")
        return f"大家都同意了，但{ch['clash']}，改到 {new} 的申请作废，R{rid} 的时间线保持 {old}。"
    if st == "waiting":
        wait = [m["name"] for m in rooms.members(rid) if not m["agree"]]
        return f"已记下你同意改到 {new}。还在等：{'、'.join(wait)}。全部同意后生效。"
    for m in rooms.members(rid):
        await _push(m["role_id"], f"✅ R{rid} {room_kind(room)}的时间线已从 {old} 改为 {new}，所有人的时间线都已更新。", ref=f"room:{rid}")
    r2 = rooms.get(rid)
    gi = rooms.group_info(r2) if r2 else None
    if gi and gi[1].startswith(pool.QQ_PREFIX):             # 房间群群名里带着时间，改了要跟着改
        try:
            await qqmanager.room_rename(gi[0], pool.get(r2["pool_id"]), qqpool.room_name(r2, [m["name"] for m in rooms.members(rid)]))
        except Exception as e:  # noqa: BLE001
            logger.warning(f"[房间] 改时间后改群名失败：{e}")
    return f"✅ 全部同意，时间线已改为 {new}（原来 {old}）。"


def _propose_in_room(me, room, others, day: int, hm) -> str:
    return (f"📝 {me['name']} 申请把时间线改成 D{day} {hm[0]}-{hm[1]}（原来 {_when(room)}）。\n"
            f"要 {'、'.join(m['name'] for m in others)} 都发「同意时间线」才生效；不同意发「不同意改时间」，时间不变。（「拒绝{tr('约会')}」是整场取消，不是不同意改时间。）")


async def _decline(room, me, in_room: bool) -> str:
    """「拒绝约会」（0.23 前叫「拒绝时间线」）= 不想参加（照老系统，作者定的更严）：开始写戏之前，任何一个参与者发，整场取消、所有人的时间线拿掉、群放回去；
    多人房也整场解散；有人申请改时间也一样直接取消（不再是对申请投反对票：不同意改时间发「不同意改时间」）。官约 / 官电 / 心愿不能拒。"""
    why = rooms.decline_check(room, me["id"])
    if why:
        return f"❌ {why}"
    rid = room["id"]
    others = [m["name"] for m in rooms.members(rid) if m["role_id"] != me["id"]]
    await _finish_room(rid, "cancelled", f"（{me['name']} 拒绝了，整场取消）")
    return f"✅ 已取消 R{rid}（{_when(room)}），所有人的时间线上都拿掉了" + (f"，也通知了{'、'.join(others)}" if others else "") + "。"


async def _vote(matcher, bot: Bot, event: GroupMessageCreateEvent, args, what: str):
    """what：agree 同意时间线 / disagree 不同意改时间 / cancel 拒绝约会（整场取消）。"""
    me = _me(bot, event)
    room = rooms.room_of_group(bot.self_id, event.group_openid)
    if not room:
        rid = _room_arg(args.extract_plain_text()) if args else None
        room = rooms.get(rid) if rid else None
    if not me or not room:
        await matcher.finish(f"请在{tr('约会')}房间的群里发（或带上房间号：{({'agree': '同意时间线', 'disagree': '不同意改时间'}.get(what) or tr('拒绝约会'))} R12）。")
    if not any(m["role_id"] == me["id"] for m in rooms.members(room["id"])):
        await matcher.finish("你不是这个房间的参与者。")
    in_room = rooms.room_of_group(bot.self_id, event.group_openid) is not None
    await matcher.finish(await (_decline(room, me, in_room) if what == "cancel" else _vote_result(room, me, what == "agree", in_room)))


agree_tl = _cmd("同意时间线")
disagree_tl = _cmd("不同意改时间", {"不同意时间线"})       # 只驳回这次改时间，约会照旧（作者 2026-12-26 定；以前是「不同意就不用理」，申请的人只能干等）
reject_tl = _cmd("拒绝约会", {"取消约会"})            # 整场取消；以前叫「拒绝时间线」，容易当成「不同意改时间」误发
old_reject = _cmd("拒绝时间线")


def old_reject_hint(room) -> str:
    """老指令「拒绝时间线」不再取消房间，只回一句该怎么做。有人申请改时间时先说不同意怎么办。"""
    rid = f" R{room['id']}" if room else " R房间号"
    cancel = f"整场取消请发「拒绝{tr('约会')}{rid}」（只能在开始写戏之前）。"
    if room and room["pending_change"]:
        return f"不同意改时间：发「不同意改时间{rid if room else ''}」，时间不变。\n{cancel}"
    return f"「拒绝时间线」已改名。{cancel}"


@agree_tl.handle()
async def _(bot: Bot, event: GroupMessageCreateEvent, args=CommandArg()):
    await _vote(agree_tl, bot, event, args, "agree")


@disagree_tl.handle()
async def _(bot: Bot, event: GroupMessageCreateEvent, args=CommandArg()):
    await _vote(disagree_tl, bot, event, args, "disagree")


@reject_tl.handle()
async def _(bot: Bot, event: GroupMessageCreateEvent, args=CommandArg()):
    await _vote(reject_tl, bot, event, args, "cancel")


@old_reject.handle()
async def _(bot: Bot, event: GroupMessageCreateEvent, args=CommandArg()):
    room = rooms.room_of_group(bot.self_id, event.group_openid)
    if not room:
        rid = _room_arg(args.extract_plain_text()) if args else None
        room = rooms.get(rid) if rid else None
    await old_reject.finish(old_reject_hint(room))


my_count = _cmd("我的数量")


@my_count.handle()
async def _(bot: Bot, event: GroupMessageCreateEvent):
    me = _me(bot, event)
    if not me:
        await my_count.finish(NEED_ROLE)
    from changri.core.overview import my_counts
    mine, totals = my_counts(me["id"])
    lines = [f"📊 {me['name']} 今天（{season.day_label() if season.running() else '自然日'}）的数量"]
    lines += [f"{label} {n}/{lim}" if lim > 0 else f"{label} {n}（不限）" for label, n, lim in mine]
    lines.append("🌐 全员今天：" + "｜".join(f"{k} {n}" for k, n in totals))
    await my_count.finish("\n".join(lines))


my_arc = _cmd("我的弧长")


@my_arc.handle()
async def _(bot: Bot, event: GroupMessageCreateEvent):
    me = _me(bot, event)
    if not me:
        await my_arc.finish(NEED_ROLE)
    from changri.core import arclen
    await reply_long(my_arc, arclen.report(me["id"]))


see_arc = _cmd("查看弧长")


@see_arc.handle()
async def _(bot: Bot, event: GroupMessageCreateEvent, args=CommandArg()):
    if not _is_admin(bot, event):
        await see_arc.finish("只有管理员可以查看别人的弧长。自己的发「我的弧长」。")
    name = args.extract_plain_text().strip()
    if not name:
        await see_arc.finish("用法：查看弧长 角色名")
    r = roles.get_role_by_name(name)
    if not r:
        await finish_unknown(see_arc, event, [name], f"没有叫「{name}」的角色。")
    from changri.core import arclen
    await reply_long(see_arc, arclen.report(r["id"]))
