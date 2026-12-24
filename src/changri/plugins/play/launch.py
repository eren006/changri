"""发起房间：约会 / 电话 / 踩点 / 微信，发起官约 / 官电，计划官约 / 执行官约。"""

import json
import re

from nonebot.adapters.qq import Bot, GroupMessageCreateEvent
from nonebot.params import CommandArg

from changri.core import datekinds, datepick, messaging, roles, rooms, season, storycal
from changri.core.db import get_config, set_config
from changri.core.overview import group_line as _group_line, slot_text as _slot
from changri.core.buttons import CARD_PER_ROW, Btn
from changri.core.qqsend import finish_usage, make_send, reply_buttons, reply_long
from changri.core.textutil import hm_text, join_time_range

from .common import NEED_ROLE, NOT_ADMIN, _announce_in_room, _cmd, _invite, _is_admin, _me, _missed_line, _names, _own_clash, _push, _push_group, _qq_hint, _resolve, WECHAT_TIP, finish_with_gid
from .finish import NO_GROUP_TEXT, _ensure_clean
from changri.core.terms import chat_name, room_kind, tr
from changri.core.namehint import finish_unknown


# ================= 发起房间 =================

async def start_room(kind: str, me, targets: list, time_text: str, place: str = "", note: str = "", split: bool = False, sub: int = 0) -> tuple[bool, str, int]:
    """发起约会/电话/微信并通知对方（QQ 指令和网页小手机共用）。返回 (成功, 文字, 房间号)。
    sub：约会、电话的小类编号（0 = 默认）。split：有群号时文字里不写，由调用方用 finish_with_gid 另发一条。"""
    from changri.core import letters                  # 写信综开着、设了「发起约会要几个写信币」：不够就不让发，开成了才扣
    why = letters.check_cost(me["id"], "date") if kind == "约会" else ""
    if why:
        return False, why, 0
    label = (datekinds.get(sub, kind) or {}).get("name") if sub else ""
    label = label or tr(kind)
    ok, info, room_id = rooms.create(kind, me["id"], [t["id"] for t in targets], time_text, place, note, sub=sub)
    if room_id and not await _ensure_clean(room_id):
        return False, NO_GROUP_TEXT.format(kind=label), 0
    if not ok:
        miss = rooms.pop_missed(me["id"])              # 对方那个时间已经有安排：在对方个人群留一句，谁想约、什么时候、没约成
        if miss:
            await _push(miss["role_id"], f"📅 {me['name']} 想在 D{miss['day']} {hm_text(miss['start_hm'], miss['end_hm'])} 约你（{room_kind(miss)}），"
                                         "但这个时间你已经有安排了，没约成。")
        return False, info, 0
    room = rooms.get(room_id)
    for t in targets:
        await _invite(t["id"], room, me["name"])
        await _tell_wish_clash(t["id"], room)
    await _announce_in_room(room_id)
    refused = info.partition("\n")[2]           # 多人邀约里有人拉黑了你：create 在提示后面附了一行
    paid = letters.pay(me["id"], "date", f"发起{label} R{room_id}") if kind == "约会" else ""
    refused = "\n".join(x for x in (refused, paid) if x)
    hint = _qq_hint(me["id"], room)
    if kind == "微信":
        hint = "\n" + tr(WECHAT_TIP) + hint
    where = "" if split and rooms.real_gid(room) else f"\n{_group_line(room)}"
    if kind in rooms.SOLO_KINDS:
        return True, f"✅ {label}已发起，房间号 R{room_id}（只有你一个人）。\n{_slot(room)}{where}\n聊完在群里发「结束{tr(kind)}」。" + hint, room_id
    return True, f"✅ {label}已发起，房间号 R{room_id}。\n{_slot(room)}{where}\n对方已收到通知。" + (f"\n{refused}" if refused else "") + hint, room_id


async def _tell_wish_clash(role_id: int, room) -> None:
    """被约的人自己挂着的心愿跟这场撞了：约的人不知道（心愿是匿名的），只在 TA 的个人群里说一声。"""
    from changri.core import wishes
    for w in wishes.clashing(role_id, room):
        no = f"不想去这场：发「拒绝{tr('约会')} R{room['id']}」。\n" if not rooms.is_official(room) else ""
        await _push(role_id, f"🌠 你挂着的{tr('心愿')} #{w['id']} 跟 R{room['id']} 时间撞了，这场在的时候，那条{tr('心愿')}别人摘不了。\n"
                             f"{no}想去这场：可以发「撤{tr('心愿')} {w['id']}」，换个时间再挂。")


async def notify_join_request(me, room, qid: int) -> None:
    for m in rooms.members(room["id"]):
        await _push(m["role_id"], f"🙋 {me['name']} 想加入 R{room['id']} {room_kind(room)}（{_slot(room)}）。\n同意发「同意加入 {qid}」，拒绝发「拒绝加入 {qid}」（「加入请求」可以看全部）。")


async def notify_join_answer(me, q, accept: bool) -> None:
    room = rooms.get(q["room_id"])
    if accept:
        await _push(q["role_id"], f"✅ {me['name']} 同意了你加入 R{room['id']} {room_kind(room)}。\n{_slot(room)}" + _qq_hint(q["role_id"], room))
        await _push_group(q["role_id"], room)
    else:
        await _push(q["role_id"], f"❌ 你加入 R{room['id']} 的申请被拒绝了。")


async def _start_room(matcher, bot: Bot, event: GroupMessageCreateEvent, kind: str, time_text: str, place: str, names: list[str], sub: int = 0):
    me = _me(bot, event)
    if not me:
        await matcher.finish(NEED_ROLE)
    if re.fullmatch(r"[Dd]\d+", time_text):          # 「约会 D2 1400-1500 …」：玩家只能约当天，不然后面的字整体错位，报成「找不到角色」
        await matcher.finish(f"❌ {_label(kind, sub)}只能约当天，不用写 {time_text.upper()}。\n"
                             f"想约到别的天：先约当天，再在房间里发「修改时间线 R房间号 {time_text.upper()} 新时间」，所有人同意后生效。")
    targets, missing = _resolve(names)
    if missing:
        await finish_unknown(matcher, event, missing, f"❌ 找不到角色：{missing}。")
    ok, text, rid = await start_room(kind, me, targets, time_text, place, split=True, sub=sub)
    if not ok:
        shown = _own_clash(bot, event, me, text)          # 别人看得到的群里，不写自己那场是什么安排
        if text != NO_GROUP_TEXT.format(kind=_label(kind, sub)) and datepick.time_problem(kind, [me["id"]] + [t["id"] for t in targets], time_text):
            await _ask_time(matcher, f"❌ {shown}", kind, "/".join(names), "" if place == "地点" else place, _label(kind, sub), "重新写时间")
        await matcher.finish(f"❌ {shown}")
    await finish_with_gid(matcher, text, rooms.get(rid))


def _label(kind: str, sub: int = 0) -> str:
    x = datekinds.get(sub, kind) if sub else None
    return x["name"] if x else tr(kind)


async def _ask_time(matcher, text: str, kind: str, names: str, place: str, word: str, label: str = "填入输入框") -> None:
    """只差时间（没写、写错、撞了）：对方和地点放回输入框，玩家接着写时间就能发，不用复制（复制出来的 @机器人 是假的，收不到）。"""
    need = "时间" if place or kind == "电话" else "地点和时间"
    eg = datepick.sample(kind, names, place or ("大图书馆" if kind == "踩点" else ""), word)
    await reply_buttons(matcher, f"{text}\n点下面的按钮，前面的会填好，在最后接着写{need}再发，比如：\n{eg}",
                        [Btn(label, datepick.fill_for(kind, names, place, word), enter=False)], per_row=1, plain=f"{text}\n照这样发：{eg}")
    await matcher.finish()


async def _pick(matcher, bot: Bot, event: GroupMessageCreateEvent, kind: str, sub: int = 0) -> None:
    """「约会」「电话」后面什么都不写：选人卡片（core/datepick.py），点名字把指令填进输入框。没有角色就照旧给用法。"""
    me = _me(bot, event)
    if not me:
        await matcher.finish(NEED_ROLE)
    await _send_card(matcher, *datepick.card(kind, me["id"], _label(kind, sub)))


SECONDARY = ("自己写", "帮助", "别的地方", "换个人")


async def _send_card(matcher, text: str, items, plain: str = "") -> None:
    await reply_buttons(matcher, text, [Btn(label, cmd, enter=send, style="secondary" if label in SECONDARY else "primary")
                                        for label, cmd, send in items], per_row=CARD_PER_ROW, plain=plain)
    await matcher.finish()


async def _pick_place(matcher, bot: Bot, event: GroupMessageCreateEvent, names_text: str, sub: int = 0, when: str = "") -> bool:
    """「约会 张三」（选人卡片第一步点出来的）：对象都认得、又有预设地点，就回地点卡片，返回 True；否则 False，照旧给用法。"""
    from changri.core import charprofile
    me = _me(bot, event)
    if not me:
        return False
    names = _names(names_text)
    targets, missing = _resolve(names)
    if missing or not targets or not datepick.places_for(me["id"]):
        return False
    label = "、".join(charprofile.btn_name(t["name"], charprofile.get(t["id"])["short"]) for t in targets)
    await _send_card(matcher, *datepick.place_card(me["id"], "/".join(t["name"] for t in targets), label, _label("约会", sub), when))
    return True


def _first_text(event) -> str:
    """消息开头那段文字的原文：认指令时小类的名字已经换成「约会」了（core/terms.install），是哪个小类要看这里。"""
    msg = event.get_message()
    return str(msg[0].data.get("text", "")) if msg and msg[0].is_text() else ""


private = _cmd("约会", {"私约"})                 # 0.21 起私约改名约会，老叫法照样认


@private.handle()
async def _(bot: Bot, event: GroupMessageCreateEvent, args=CommandArg()):
    sub, why = datekinds.match(_first_text(event))
    me = _me(bot, event)
    why = why or datekinds.closed(sub, role_id=me["id"] if me else None)
    if why:                                         # 停用了、今天不开放、已经删掉的小类：先说清楚，别让人填了半天才知道
        await private.finish(f"❌ {why}")
    p = join_time_range(args.extract_plain_text()).split(None, 2)
    if not p:
        await _pick(private, bot, event, "约会", sub)
    w = _label("约会", sub)
    new = datepick.split_args("约会", args.extract_plain_text())      # 时间写在最后的写法；None = 以前时间写在最前面的写法
    if new:
        when, place, names = new
        if not place:
            await _pick_place(private, bot, event, names, sub, when)
        if not when or not place:
            miss = "、".join(x for x, has in (("地点", place), ("时间", when)) if not has)
            await _ask_time(private, f"还差{miss}没写。", "约会", names, place, w)
        await _start_room(private, bot, event, "约会", when, place, _names(names), sub)
    if len(p) < 3:
        await finish_usage(private, f"用法：{w} 对方 地点 时间（多人用 / 隔开，时间写在最后）\n例：{datepick.sample('约会', '张三/李四', word=w)}", f"{w} ")
    await _start_room(private, bot, event, "约会", p[0], p[1], _names(p[2]), sub)


phone = _cmd("电话")


@phone.handle()
async def _(bot: Bot, event: GroupMessageCreateEvent, args=CommandArg()):
    sub, why = datekinds.match(_first_text(event), "电话")
    me = _me(bot, event)
    why = why or datekinds.closed(sub, "电话", me["id"] if me else None)
    if why:
        await phone.finish(f"❌ {why}")
    p = join_time_range(args.extract_plain_text()).split(None, 1)
    if not p:
        await _pick(phone, bot, event, "电话", sub)
    w = _label("电话", sub)
    new = datepick.split_args("电话", args.extract_plain_text())
    if new:
        when, _place, names = new
        if not when:
            await _ask_time(phone, "还差时间没写。", "电话", names, "", w)
        await _start_room(phone, bot, event, "电话", when, "", _names(names), sub)
    if len(p) < 2:
        await finish_usage(phone, f"用法：{w} 对方 时间（多人用 / 隔开，时间写在最后）\n例：{datepick.sample('电话', '张三', word=w)}", f"{w} ")
    await _start_room(phone, bot, event, "电话", p[0], "", _names(p[1]), sub)


stakeout = _cmd("踩点")


@stakeout.handle()
async def _(bot: Bot, event: GroupMessageCreateEvent, args=CommandArg()):
    if not rooms.stakeout_enabled():
        await stakeout.finish(f"❌ {tr('踩点')}没有开放。")
    p = join_time_range(args.extract_plain_text()).split(None, 1)
    new = datepick.split_args("踩点", args.extract_plain_text())
    if new:
        if not new[0]:
            await _ask_time(stakeout, "还差时间没写。", "踩点", "", new[1], tr("踩点"))
        await _start_room(stakeout, bot, event, "踩点", new[0], new[1], [])
    if len(p) < 2:
        await finish_usage(stakeout, f"用法：{tr('踩点')} 地点 时间（一个人的群，不带别人，时间写在最后）\n例：{datepick.sample('踩点', '', '大图书馆')}", f"{tr('踩点')} ")
    await _start_room(stakeout, bot, event, "踩点", p[0], p[1].strip(), [])


wechat = _cmd("微信")


@wechat.handle()
async def _(bot: Bot, event: GroupMessageCreateEvent, args=CommandArg()):
    if not rooms.wechat_qq():
        await wechat.finish(f"{chat_name()}已经搬到小手机里了：小手机 → 发现 → 邀约 → 发起{chat_name()}（需要管理员在小手机设置里打开）。")
    names = args.extract_plain_text().strip()
    if not names:
        await finish_usage(wechat, f"用法：{tr('微信')} 对方（多人用 / 隔开；不占时间线，不用写时间地点）\n例：{tr('微信')} 张三/李四", f"{tr('微信')} ")
    await _start_room(wechat, bot, event, "微信", "", "", _names(names))


_EMPTY_PLACE = {"无", "空", "-", "—"}


def parse_official(text: str, call: bool = False):
    """「[D几] 名字/名字 [地点] 时间」→ (day, 时间, 地点, 名字列表)；地点可以不写（官电本来就没有）。格式不对返回 None。
    以前时间写在前面的「[D几] 时间 [地点] 名字/名字」也认。"""
    ds = re.findall(r"(?<!\S)[Dd](\d+)(?!\S)", text)
    new = datepick.split_args("电话" if call else "约会", re.sub(r"(?<!\S)[Dd]\d+(?!\S)", " ", text))
    if new:
        t, place, names = new
        day = int(ds[0]) if ds else None
        if not t or not names or not rooms.parse_hm(t, day):
            return None
        return day, t, "" if place in _EMPTY_PLACE else place, _names(names)
    p = join_time_range(text).split()
    day = None
    if p and re.fullmatch(r"[Dd]\d+", p[0]):
        day, p = int(p[0][1:]), p[1:]
    if not p or not rooms.parse_hm(p[0], day):
        return None
    t, rest = p[0], p[1:]
    if not rest:
        return None
    place = ""
    if not call and len(rest) >= 2 and not roles.get_role_by_name(rest[0]):       # 第一段本身是角色名就当没写地点
        place, rest = rest[0], rest[1:]
    if place in _EMPTY_PLACE:
        place = ""
    names = _names(" ".join(rest))
    return (day, t, place, names) if names else None


def _official_fix(room) -> tuple[str, str]:
    return (f"💌 {tr('电话')}", f"📞 {tr('官电')}") if room["kind"] == "电话" else (f"💌 {tr('官约')}", f"🏢 {tr('官约')}")


async def _send_official_invites(room_id: int) -> list[tuple[str, str]]:
    """给官约 / 官电的每个人发邀请（带群号），再在房间群里发说明。返回没发到的 [(名字, 原因)]。"""
    room = rooms.get(room_id)
    missed = []
    for m in rooms.members(room_id):
        ok, info = await _invite(m["role_id"], room, fix=_official_fix(room))
        await _tell_wish_clash(m["role_id"], room)
        if not ok:
            missed.append((m["name"], info))
    await _announce_in_room(room_id)
    return missed


async def _launch_official(targets: list, time_text: str, place: str = "", day: int | None = None, call: bool = False) -> tuple[bool, str, int, list]:
    """launch_official 的内部版本，多返回没发到的 [(名字, 原因)]（执行官约的汇总要用）。
    排到以后几天的（D几 比今天大）：先只占时间线、发一条预告，到那天再领群、发邀请（_tick_deferred）。"""
    label = tr("官电" if call else "官约")
    if len(targets) < 2:
        return False, f"{label}至少要两位角色。", 0, []
    kind = "电话" if call else "官约"
    today = season.current_day()
    defer = day is not None and today is not None and day > today
    ok, info, room_id = rooms.create(kind, targets[0]["id"], [t["id"] for t in targets[1:]], time_text, "" if call else place, "官电" if call else "",
                                     official=True, day=day, defer=defer)
    if room_id and not await _ensure_clean(room_id):
        return False, NO_GROUP_TEXT.format(kind=tr(kind)), 0, []
    if not ok:
        return False, info, 0, []
    room = rooms.get(room_id)
    missed = []
    if defer:
        at = rooms.defer_open_hm(room)
        for t in targets:
            others = "、".join(x["name"] for x in targets if x["id"] != t["id"])
            ok_, why = await messaging.push_to_role(t["id"], f"📅 {label}预告：管理员给你排了一场{label}，和 {others}。\n{_slot(room)}\n房间号 R{room_id}\n"
                                                            f"这段时间已经记在你的时间线上；D{day} 当天 {at} 左右再发群号和邀请。\n时间由管理员安排，来不了请联系管理员。",
                                                    make_send(), True)
            if not ok_:
                missed.append((t["name"], why))
        sent = len(targets) - len(missed)
        text = (f"✅ {label}已排好，房间号 R{room_id}（还没到 D{day}）。\n{_slot(room)}\n"
                f"先只占时间线，D{day} 当天 {at} 左右再分群、发邀请。已发预告给 {sent} 人。")
    else:
        missed = await _send_official_invites(room_id)
        sent = len(targets) - len(missed)
        text = f"✅ {label}已发起，房间号 R{room_id}，已通知 {sent} 人。\n{_slot(room)}\n{_group_line(room)}"
    note = _missed_line(missed)
    return True, text + (f"\n{note}" if note else ""), room_id, missed


async def launch_official(targets: list, time_text: str, place: str = "", day: int | None = None, call: bool = False) -> tuple[bool, str, int]:
    """发起官约/官电并通知所有人（QQ 指令和后台页面共用）。返回 (成功, 给管理员看的文字, 房间号)。
    给管理员的回执按真正发到的人数说，没发到的点名。"""
    ok, text, rid, _missed = await _launch_official(targets, time_text, place, day, call)
    return ok, text, rid


OFFICIAL_USAGE = ("用法：发起官约 D几 名字/名字 地点 时间（至少两人，时间写在最后；地点可以不写，D几 不写就是今天）\n"
                  f"例：发起官约 张三/李四 后山 {storycal.example_time()}\n例：发起官约 D3 张三/李四 {storycal.example_time()}（不写地点）")
OFFICIAL_CALL_USAGE = "用法：发起官电 D几 名字/名字 时间（至少两人，时间写在最后；D几 不写就是今天）\n例：发起官电 D2 张三/李四 2000-2100"

official = _cmd("发起官约")


@official.handle()
async def _(bot: Bot, event: GroupMessageCreateEvent, args=CommandArg()):
    if not _is_admin(bot, event):
        await official.finish(NOT_ADMIN)
    parsed = parse_official(args.extract_plain_text())
    if not parsed:
        await official.finish(tr(OFFICIAL_USAGE))
    day, t, place, names = parsed
    targets, missing = _resolve(names)
    if missing:
        await finish_unknown(official, event, missing, f"❌ 找不到角色：{missing}。")
    ok, text, _rid = await launch_official(targets, t, place, day)
    await official.finish(text if ok else f"❌ {text}")


official_phone = _cmd("发起官电")


@official_phone.handle()
async def _(bot: Bot, event: GroupMessageCreateEvent, args=CommandArg()):
    if not _is_admin(bot, event):
        await official_phone.finish(NOT_ADMIN)
    parsed = parse_official(args.extract_plain_text(), call=True)
    if not parsed:
        await official_phone.finish(tr(OFFICIAL_CALL_USAGE))
    day, t, _place, names = parsed
    targets, missing = _resolve(names)
    if missing:
        await finish_unknown(official_phone, event, missing, f"❌ 找不到角色：{missing}。")
    ok, text, _rid = await launch_official(targets, t, "", day, call=True)
    await official_phone.finish(text if ok else f"❌ {text}")


def _plans() -> list[dict]:
    try:
        return json.loads(get_config("official_plans", "[]"))
    except ValueError:
        return []


def _plan_line(i: int, p: dict) -> str:
    return f"{i}. {'D' + str(p['day']) + ' ' if p.get('day') else ''}{p['time']}{' @' + p['place'] if p['place'] else ''} {p['names']}"


plan_cmd = _cmd("计划官约")
run_plan = _cmd("执行官约")


@plan_cmd.handle()
async def _(bot: Bot, event: GroupMessageCreateEvent, args=CommandArg()):
    if not _is_admin(bot, event):
        await plan_cmd.finish(NOT_ADMIN)
    t = args.extract_plain_text().strip()
    if t in ("", "查看"):
        ps = _plans()
        await plan_cmd.finish(f"📝 已计划的{tr('官约')}\n" + "\n".join(_plan_line(i + 1, p) for i, p in enumerate(ps)) + f"\n发「执行{tr('官约')}」一次性发起。" if ps else f"还没有计划的{tr('官约')}。写法：计划{tr('官约')} D几 名字/名字 地点 时间（D几、地点可以不写）")
    if t.startswith("清空"):
        set_config("official_plans", "[]")
        await plan_cmd.finish("✅ 已清空计划。")
    parsed = parse_official(t)
    if not parsed:
        await plan_cmd.finish(f"用法：计划{tr('官约')} D几 名字/名字 地点 时间（D几、地点可以不写）\n例：计划{tr('官约')} D2 张三/李四 后山 {storycal.example_time()}\n（先攒着，发「执行{tr('官约')}」一起发起；「计划{tr('官约')} 清空」清掉）")
    day, tm, place, names = parsed
    targets, missing = _resolve(names)
    if missing:
        await finish_unknown(plan_cmd, event, missing, f"❌ 找不到角色：{missing}。")
    if len(targets) < 2:
        await plan_cmd.finish(f"❌ {'找不到角色：' + missing if missing else tr('官约至少要两位角色。')}")
    set_config("official_plans", json.dumps(_plans() + [{"day": day, "time": tm, "place": place, "names": "/".join(names)}], ensure_ascii=False))
    await plan_cmd.finish(f"✅ 已记下，现在共 {len(_plans())} 条计划。")


@run_plan.handle()
async def _(bot: Bot, event: GroupMessageCreateEvent):
    if not _is_admin(bot, event):
        await run_plan.finish(NOT_ADMIN)
    ps = _plans()
    if not ps:
        await run_plan.finish(f"没有计划的{tr('官约')}。")
    done, fail, left = [], [], []
    for p in ps:
        targets, _ = _resolve(_names(p["names"]))
        ok, info, rid, missed = await _launch_official(targets, p["time"], p["place"], p.get("day"))
        if ok:
            done.append(f"R{rid} {_plan_line(0, p)[3:]}" + ("（还没到那天，先占时间线）" if rooms.is_deferred(rooms.get(rid)) else "")
                        + (f"\n　{_missed_line(missed)}" if missed else ""))
        else:
            fail.append(f"{_plan_line(0, p)[3:]}：{info}")
            left.append(p)
    set_config("official_plans", json.dumps(left, ensure_ascii=False))     # 失败的留着，改好再执行
    await reply_long(run_plan, f"✅ 已发起 {len(done)} 场\n" + "\n".join(done) + (f"\n\n❌ 失败 {len(fail)} 场（保留在计划里）\n" + "\n".join(fail) if fail else ""))
