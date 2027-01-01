"""第 1 步：角色、群绑定、短信、礼物（QQ 指令版）。

规则和数据都在 core/ 里，这里只负责解析指令、回话、调用发送。
官方机器人读不到真实群号，群靠「认群码」绑定（见 core/roles.py）。
"""
import re

import nonebot
from nonebot import logger, on_command, on_message
from nonebot.adapters.qq import Bot, GroupMessageCreateEvent
from nonebot.matcher import current_bot
from nonebot.params import CommandArg
from nonebot.typing import T_State

from changri.core.qqsend import download_images, make_send, reply_buttons, reply_long, send_to_group  # noqa: E402
from changri.core import admins, blocks, charprofile, datepick, formats, forms, gifts, messaging, minecard, msgimages, pool, qqmanager, roles, rooms, season, sendmsg, smskinds, undelivered, windows
from changri.core.buttons import Btn, card
from changri.core.qqsend import finish_too_fast, finish_usage, send_card
from changri.core.terms import base_of, tr
from changri.core.db import get_config, get_conn, get_int, per_bot
from changri.core.namehint import finish_unknown

nonebot.require("nonebot_plugin_apscheduler")
from nonebot_plugin_apscheduler import scheduler  # noqa: E402


def _bid() -> str:
    """当前处理这条消息的机器人 ID。一个平台可以接多个机器人，openid 是每个机器人各一套，所以认人、绑群都要带上它。"""
    return current_bot.get().self_id


def _sender(event: GroupMessageCreateEvent) -> str:
    return event.author.member_openid


def _sender_role(event: GroupMessageCreateEvent):
    return roles.find_role_for_sender(_bid(), event.group_openid, _sender(event))


def _make_send() -> messaging.Send:
    """发消息时按群所属的机器人选发送者（开头的 {{AT:…}} 由 make_send 处理，不处理就会原样显示成一串码）。"""
    return make_send()


def _cmd(name: str, aliases: set[str] | None = None):
    return on_command(name, aliases=aliases or set(), priority=10, block=True)


# ---------- 角色 ----------

create_role = _cmd("创建新角色")


@create_role.handle()
async def _(event: GroupMessageCreateEvent, args=CommandArg()):
    from changri.core import seasonroute
    live = season.running()            # 没有进行中的季度（筹备期也算进行中）就不能建角色
    if not live and seasonroute.keys_for_bot() and season.phase() == "ended":
        await create_role.finish("角色还没建成：这个群还属于已经结束的季度。请另建一个群，把机器人拉进去，再到新群里发；或者请管理员先给那个季度收尾。")
    if not live:
        await create_role.finish("现在没有进行中的季度，暂时不能创建新角色。等管理员开了季度（筹备期就可以）再来。")
    raw, target = seasonroute.new_role_args(seasonroute.strip_at(args.extract_plain_text()), [live["name"]])
    if target and target != live["name"]:
        await create_role.finish(f"角色还没建成：没有叫「{target}」的季度。请照着发一条消息：\n创建新角色 {raw or '你的角色名'} {live['name']}")
    if not raw or (raw == live["name"] and not target):
        await create_role.finish("角色还没建成：没写角色名字。请照着发，把「小林」换成你的角色名：\n创建新角色 小林")
    parts = raw.split()
    if len(parts) not in (1, 2):
        await create_role.finish("用法：创建新角色 名字 群号\n群号可以不写，只是给管理员看的标签。")
    if len(parts) == 2 and not seasonroute.number_available(parts[1]):
        await create_role.finish("这个群号已在其他季度使用，请先核对群号。")
    ok, msg = roles.create_role(parts[0], _bid(), event.group_openid, _sender(event), parts[1] if len(parts) == 2 else "")
    if not ok:
        await create_role.finish(msg)
    await _step_done(create_role, event, roles.get_role_by_name(parts[0]))


async def send_step(matcher, step: tuple) -> None:
    """发 formats.setup_step / welcome / no_role 给的那一条。"""
    text, md, btns, plain = step
    await reply_buttons(matcher, text, btns, md=md, plain=plain)


async def _step_done(matcher, event: GroupMessageCreateEvent, role) -> None:
    """建角色 / 认群之后：发下一步，再发一张群设置图。已经绑过 QQ 的这就算建完了，顺便试试这个群收不收得到机器人主动发的消息。"""
    await send_step(matcher, formats.setup_step(role))
    from changri.plugins import pushcheck
    bot = current_bot.get()
    if not (roles.qqs_of_role(role["id"]) and await pushcheck.check(matcher, bot, event, role)):      # 试了发不了的，教学里已经有图
        await pushcheck.show_settings(bot, event)
    await matcher.finish()


def _make_profile_cmd(prefix: str):
    """修改性别 / 年龄 / 皮相 / 签名 / 简称：五个指令共用。一条消息可以写多行一起改（每行一条）。"""
    m = _cmd(prefix)

    @m.handle()
    async def _(event: GroupMessageCreateEvent, args=CommandArg()):
        role = _sender_role(event)
        if not role:
            await m.finish("你还没有角色。在你的个人群里发「创建新角色 名字」就能创建。")
        await m.finish(charprofile.edit(role, prefix + " " + args.extract_plain_text().strip()))
    return m


for _p in charprofile.PREFIXES:
    _make_profile_cmd(_p)


edit_help = _cmd("改资料", {"修改资料", "我的资料"})


@edit_help.handle()
async def _(event: GroupMessageCreateEvent):
    """现在的资料 + 能改什么，一样一个按钮，点了填进输入框。"""
    role = _sender_role(event)
    if not role:
        await send_step(edit_help, formats.no_role())
        await edit_help.finish()
    text = f"「{role['name']}」的资料\n" + "\n".join(charprofile.summary_lines(role)) + "\n\n" + tr(charprofile.HELP)
    await reply_buttons(edit_help, text, [Btn("改" + p[2:], p + " ", enter=False) for p in charprofile.PREFIXES], per_row=3)
    await edit_help.finish()


look_wall = _cmd("查看皮相墙", {"皮相墙"})


@look_wall.handle()
async def _():
    await reply_long(look_wall, charprofile.look_wall())


roster_cmd = _cmd("好友列表", {"联系人", "玩家名单", "角色名单"})       # 「玩家名单」并进好友列表（core/contacts.py）


@roster_cmd.handle()
async def _(event: GroupMessageCreateEvent, args=CommandArg()):
    """「好友列表」：名单 + 一人一个按钮；「好友列表 张三」：张三的小卡片和能对 TA 做的事。"""
    from changri.core import contacts
    me = _sender_role(event)
    name = args.extract_plain_text().strip()
    if not name:
        text, items = contacts.list_card(me["id"] if me else None)
        if not items:
            await reply_long(roster_cmd, text)
            await roster_cmd.finish()
        await send_card(roster_cmd, text, items)
    if not me:
        await roster_cmd.finish("你还没有角色。在你的个人群里发「创建新角色 名字」就能创建。")
    target, dates = roles.get_role_by_name(name), ""
    if not target and " " in name and base_of(name.rsplit(None, 1)[1]) in ("约会", "电话"):          # 卡片上的「约会」「电话」：种类多，先选哪一种
        name, dates = name.rsplit(None, 1)
        target, dates = roles.get_role_by_name(name), base_of(dates)
    if not target:
        await finish_unknown(roster_cmd, event, [name], f"找不到叫「{name}」的角色。发「好友列表」看名单。")
    if target["id"] == me["id"]:
        await roster_cmd.finish("这是你自己。看自己的发「角色卡」。")
    await send_card(roster_cmd, *(contacts.date_card(me, target, dates) if dates else contacts.person_card(me, target)))


my_role = _cmd("我的角色", {"我的群"})


@my_role.handle()
async def _(event: GroupMessageCreateEvent):
    role = _sender_role(event)
    if not role:
        await my_role.finish("你还没有角色。在你的个人群里发「创建新角色 名字」就能创建。")
    lines = [f"角色：{role['name']}", *charprofile.summary_lines(role)]
    for i, g in enumerate(roles.list_groups(role["id"]), 1):
        kind = "个人群"
        tag = f"群号 {g['real_gid']}" if g["real_gid"] else "未登记群号"
        state = "" if g["group_openid"] else "（还没认群）"
        lines.append(f"{i}. {kind} · {tag}{state}")
    await my_role.finish("\n".join(lines))


mine = _cmd("我的")


@mine.handle()
async def _(event: GroupMessageCreateEvent, args=CommandArg()):
    """「我的」：等你办的事、下一场、今天的数量，能当场办的给按钮（core/minecard.py）；「我的更多」：别的自查。
    「我的xxx」里没有单独注册的（打错的）不理，免得刷屏。"""
    arg = args.extract_plain_text().strip()
    if arg and arg != "更多":
        from changri.plugins import cmdhint
        await cmdhint.answer(mine, current_bot.get(), event)          # 「/我的短信」：在自己的个人群里带前缀发的，猜一下 TA 想发什么
        await mine.finish()
    role = _sender_role(event)
    if not role:
        await send_step(mine, formats.no_role())
        await mine.finish()
    if arg:
        items = formats.mine_more()
        await reply_buttons(mine, "更多自查（点按钮，或者直接发指令）：\n" + formats.mine_text(items), [Btn(label, cmd) for label, cmd in items], per_row=4)
        await mine.finish()
    text, md, btns = minecard.build(role, roles.is_own_group(role["id"], _bid(), event.group_openid))
    await reply_buttons(mine, text, btns, md=md)
    await mine.finish()


help_cmd = _cmd("帮助")


@help_cmd.handle()
async def _(event: GroupMessageCreateEvent, args=CommandArg()):
    """「帮助」：最上层入口，格式、我的、时间线、看公知、看关系线……一排按钮。后面跟了别的字（打错的）不理，免得刷屏。
    按发指令的人换按钮：没交公知给「公知格式」，没有关系线给「开始关系线」（见 formats._hub_items）。"""
    if args.extract_plain_text().strip():
        from changri.plugins import cmdhint
        await cmdhint.answer(help_cmd, current_bot.get(), event)
        await help_cmd.finish()
    role = _sender_role(event)
    if not role and not admins.is_admin(_bid(), _sender(event)):          # 管理员常常没有角色，照旧给全部
        await send_step(help_cmd, formats.no_role())
        await help_cmd.finish()
    rid = role["id"] if role else None
    await reply_buttons(help_cmd, formats.hub_text(rid), [Btn(label, cmd) for label, cmd in formats.hub(rid)], per_row=4)
    await help_cmd.finish()


go_play = _cmd("去玩")


@go_play.handle()
async def _(args=CommandArg()):
    """「去玩」：礼品店、商城、抽取……开着的玩法一排按钮（formats.PLAY）。后面跟了别的字的不理，免得把聊天当成指令。"""
    if args.extract_plain_text().strip():
        await go_play.finish()
    await reply_buttons(go_play, formats.play_text(), [Btn(label, cmd, enter=enter) for label, cmd, enter, _d in formats.play()])
    await go_play.finish()


change_code = _cmd("换绑码")


@change_code.handle()
async def _(event: GroupMessageCreateEvent):
    role = _sender_role(event)
    if not role:
        await change_code.finish("你还没有角色。在你的个人群里发「创建新角色 名字」就能创建。")
    if not roles.is_own_group(role["id"], _bid(), event.group_openid):
        await change_code.finish("换绑码只能在你自己的个人群里要：这里别人也看得到，拿到码就能把你的角色认走。")
    code = roles.make_player_code(role["id"])
    await change_code.finish(f"换绑码：{code}（10 分钟内有效）\n把机器人拉进新群，在新群里发「认群 {code}」，原来的个人群会被换掉。")


claim = _cmd("认群")


@claim.handle()
async def _(event: GroupMessageCreateEvent, args=CommandArg()):
    code = args.extract_plain_text().strip()
    if not code.isdigit() or len(code) != 6:
        await claim.finish("用法：认群 6位认群码")
    rid = roles.code_role(code)
    first = rid is not None and not roles.has_group(rid)          # 第一次有个人群（后台建的 NPC）：接着引导绑 QQ、发回执
    ok, msg = roles.consume_bind_code(code, _bid(), event.group_openid, _sender(event))
    if ok and first:
        await _step_done(claim, event, roles.get_role(rid))
    await claim.finish(msg)


# ---------- 额外账号（小号）----------

extra_cmd = _cmd("额外账号", {"小号"})
EXTRA_USAGE = ("额外账号：把你的另一个 QQ 号（小号）挂到角色名下，小号发指令、发短信都算你的角色。\n"
               "1. 用主号在自己的个人群里发「额外账号」，拿一个码（10 分钟有效）\n"
               "2. 用小号到有这个机器人的群里发「额外账号 码 小号的QQ号」\n"
               "查看：主号发「额外账号」　拿掉：主号发「额外账号 删除 小号的QQ号」")


@extra_cmd.handle()
async def _(event: GroupMessageCreateEvent, args=CommandArg()):
    from changri.core import extra_accounts as extra
    parts = args.extract_plain_text().split()
    bid, me = _bid(), _sender(event)
    if parts and parts[0] in ("删除", "删", "解绑", "取消"):
        if extra.role_of(bid, me):
            await extra_cmd.finish("请用主号来拿掉额外账号。")
        role = _sender_role(event)
        if not role:
            await extra_cmd.finish("你还没有角色。在你的个人群里发「创建新角色 名字」就能创建。")
        if len(parts) != 2:
            await extra_cmd.finish("格式：额外账号 删除 小号的QQ号")
        ok = extra.remove(role["id"], parts[1])
        await extra_cmd.finish(f"✅ 已把 QQ {parts[1]} 从「{role['name']}」名下拿掉了。" if ok else f"「{role['name']}」名下没有 QQ {parts[1]} 这个额外账号。发「额外账号」看看挂了哪些。")
    if parts:
        if len(parts) == 1 and extra.looks_like_code(parts[0]):
            await extra_cmd.finish("还差小号的 QQ 号。格式：额外账号 码 小号的QQ号")
        if len(parts) != 2 or not extra.looks_like_code(parts[0]):
            await extra_cmd.finish(EXTRA_USAGE)
        ok, msg = extra.use_code(parts[0], parts[1], bid, me)
        await extra_cmd.finish(msg)
    owner = extra.role_of(bid, me)
    if owner:
        await extra_cmd.finish(f"你现在用的这个号是「{owner['name']}」的额外账号。要拿掉，请用主号发「额外账号 删除 QQ号」。")
    role = _sender_role(event)
    if not role:
        await extra_cmd.finish("你还没有角色。先用主号在个人群里发「创建新角色 名字」。\n" + EXTRA_USAGE)
    mine = extra.list_for(role["id"])
    have = ("现在挂着的额外账号：" + "、".join(f"QQ {e['qq']}" for e in mine) + "\n\n") if mine else "现在还没有额外账号。\n\n"
    if not roles.is_own_group(role["id"], bid, event.group_openid):
        await extra_cmd.finish(have + "拿码要回你自己的个人群：这里别人也看得到，别人拿到码就能用他的号冒充你的角色。")
    code = extra.make_code(role["id"])
    await extra_cmd.finish(have + f"你的码：{code}（10 分钟内有效，用一次就作废，别给别人）\n"
                           f"用小号到有这个机器人的群里发：额外账号 {code} 小号的QQ号")


# ---------- 短信 / 礼物 ----------

KIND_NAME = {"sms": "短信", "gift": "礼物"}


def _own_alias(me, p) -> bool:
    """署名是自己对这位收件人已经在用的匿名（小手机里建的也算）：没开放自定义署名也能接着用它回。"""
    from changri.core import aliases
    target = roles.get_role_by_name(p["to"]) if p["to"] else None
    return bool(target) and any(x["other"] == target["name"] and aliases.norm(x["alias"]) == aliases.norm(p["sign"])
                                for x in aliases.overview(me["id"])["mine"])


async def _social_rule(bot: Bot, event: GroupMessageCreateEvent, state: T_State) -> bool:
    """认「短信 …」「署名短信 …」「短信」换行「对象：…」「送礼 …」。带署名前缀的，署名得是自己的角色名（或管理员开放了自定义署名），
    否则多半是聊天里碰巧带了「短信」两个字，不理。
    竖着写的短信、送礼是明确在发指令：署名没开放时照常用角色名发出，回执里说一声（以前整条不理，玩家照模板填了署名就没反应）。"""
    p = forms.match_social(event.get_plaintext(), tuple(smskinds.names()))
    if not p:
        return False
    if p["sign"]:
        me = roles.find_role_for_sender(bot.self_id, event.group_openid, event.author.member_openid)
        if not (me and (p["sign"] == me["name"] or _own_alias(me, p))) and get_config("allow_custom_sign", "0") != "1":
            if not p.get("form"):
                return False
            p = {**p, "sign": "", "sign_dropped": True}
    p = {**p, "sub_id": 0, "gone": ""}
    if p["kind"] == "sms" and p["word"] != "短信":
        p["sub_id"], p["gone"] = smskinds.find(p["word"])
        if p["gone"] and not p.get("form") and not roles.get_role_by_name(p["to"]):      # 已经停掉的名字：后面跟的是人名才当成在发，免得平常聊天提到也回一句
            return False
    state["social"] = p
    return True


social_msg = on_message(rule=_social_rule, priority=9, block=True)


@social_msg.handle()
async def _(bot: Bot, event: GroupMessageCreateEvent, state: T_State):
    p = state["social"]
    kind = p["kind"]
    if p["gone"]:
        await social_msg.finish(p["gone"])
    images = []
    had_image = any(seg.type == "image" for seg in event.get_message())
    if had_image and msgimages.enabled():                    # 带图片：当场下载（QQ 的图片链接会过期）
        images = await download_images(event.get_message(), limit=1, max_bytes=msgimages.max_bytes())
    lost_note = ""                                           # 带了图却没带上：要说一声，不然玩家以为图也送到了
    if had_image and not images:
        lost_note = ("\n（管理员没有开放图片，这条没带上图片。）" if not msgimages.enabled()
                     else f"\n⚠️ 图片没带上：下载失败，或者超过了 {msgimages.max_bytes() // 1024 // 1024} MB。")
    if p["bad"] and not (p["to"] and images):                # 只有图片没有文字的短信（短信 对象）、只有图片的照片礼物（送礼 对象）也算
        name = p["word"] if kind == "sms" else "送礼"
        me = roles.find_role_for_sender(bot.self_id, event.group_openid, event.author.member_openid)
        if me and not p["to"] and not p.get("form") and not had_image:       # 只发「短信」「送礼」：选人卡片
            await send_card(social_msg, *datepick.form_card(name, me["id"]))
        await finish_usage(social_msg, forms.TEMPLATES.get(name) or forms.kind_template(name), formats.form_to(name, p["to"]) if p["to"] else formats.fill(name))
    me = roles.find_role_for_sender(bot.self_id, event.group_openid, event.author.member_openid)
    if not me:
        await social_msg.finish("你还没有角色。在你的个人群里发「创建新角色 名字」就能创建。")
    if kind == "gift" and MANY_SEP.search(p["to"]):           # 「送礼 张三、李四 巧克力」：一人一份，送几个人扣几次
        await _gift_many(event, me, p, images, lost_note)
    target = roles.get_role_by_name(p["to"])
    if not target:
        await _reply_alias(event, me, p, images, lost_note)          # 收信人写的是匿名：回给背后那个人；不是匿名就往下走
        await finish_unknown(social_msg, event, [p["to"]], f"没有叫「{p['to']}」的角色，也没有叫这个的匿名给你发过消息。")
    if target["id"] == me["id"]:
        await social_msg.finish("不能发给自己。")
    ok, text = await sendmsg.send(me, target, kind, p["gift"], p["content"], p["sign"], _make_send(), images, sub_id=p["sub_id"])
    if not ok and text.startswith(messaging.TOO_FAST):
        await finish_too_fast(social_msg, event, text + lost_note)
    if not ok and "\n今天还能发：" in text:                       # 这一种发完了：教一句换别的种类怎么写
        other = next(x["name"] for x in smskinds.left(me["id"]) if x["id"] != p["sub_id"] and x["left"] != 0)
        text += f"发「{other} {target['name']} 内容」。"
    await _sent(target["name"], text + ("\n🖼 图片已一起发送。" if images and ok else "") + lost_note
                + ("\n（管理员没有开放自定义署名，这条用你的角色名发出。）" if ok and p.get("sign_dropped") else ""))


def _recall_btn(name: str, label: str = "撤回") -> Btn:
    """「撤回 对方名」，只填进输入框：撤回不能反悔。名字全是数字的会被当成序号，就填「撤回」（撤最近一条）。"""
    return Btn(label, "撤回" if name.isdigit() else f"撤回 {name}", enter=False, style="secondary")


async def _sent(name: str, text: str) -> None:
    """短信、礼物的回执。送到了的下面挂「撤回」（作者 2026-12-26 定）；还没送到、没发出去的没有东西可撤，照旧只回文字。"""
    head, dot, rest = text.partition("。")
    if not dot or "已送达「" not in head:
        await social_msg.finish(text)
    await reply_buttons(social_msg, text, [_recall_btn(name)], plain=text, md=card(head, [], [rest]))
    await social_msg.finish()


MANY_SEP = re.compile(r"[、，,/]")
MANY_MAX = 10


async def _gift_many(event, me, p: dict, images: list, lost_note: str) -> None:
    """一次送给好几个人（作者 2026-12-10 要）：每人一份，送几个人扣几次礼物次数。
    今天剩的次数不够送给所有人：一份都不送，告诉玩家还能送几次。第二份起不看冷却（同一次送的），其他规则每份照查。"""
    names = list(dict.fromkeys(x.strip() for x in MANY_SEP.split(p["to"]) if x.strip()))
    if len(names) > MANY_MAX:
        await social_msg.finish(f"一次最多送给 {MANY_MAX} 个人，分几次送吧。")
    found = [(n, roles.get_role_by_name(n)) for n in names]
    missing = [n for n, r in found if not r]
    if missing:
        await finish_unknown(social_msg, event, missing, f"没有叫「{'、'.join(missing)}」的角色。")
    targets = list({r["id"]: r for _, r in found}.values())
    if any(t["id"] == me["id"] for t in targets):
        await social_msg.finish("不能送给自己，把自己的名字去掉再发。")
    lim, used = messaging.daily_limit("gift"), messaging.day_count(me["id"], "gift")
    if lim > 0 and used + len(targets) > lim:
        await social_msg.finish(f"送几个人就算几次礼物：这次要送 {len(targets)} 个人，今天只剩 {max(0, lim - used)} 次（已经送了 {used}/{lim}）。"
                                "少写几个人再发，这次一份都没送出去。")
    lines, sent, back = [], 0, []
    for i, t in enumerate(targets):
        ok, text = await sendmsg.send(me, t, "gift", p["gift"], p["content"], p["sign"], _make_send(), images, skip_cooldown=i > 0)
        if not ok and i == 0 and text.startswith(messaging.TOO_FAST):
            await finish_too_fast(social_msg, event, text + lost_note)
        if not ok and i == 0 and not sent:
            await social_msg.finish(text + lost_note)              # 第一份就不行（冷却、礼品店、违禁词……）：多半后面也一样，直接说
        sent += ok
        if ok and "已送达「" in text:
            back.append(_recall_btn(t["name"], f"撤回 {t['name']}"))
        lines.append(f"· {t['name']}：" + (text.split("。")[0] + "。" if ok else text))
    left = f"今天还能送 {max(0, lim - messaging.day_count(me['id'], 'gift'))} 次。" if lim > 0 else ""
    await reply_buttons(social_msg, f"🎁 一共送出 {sent} 份，送几个人算几次。{left}\n" + "\n".join(lines)
                        + "\n发错了 2 分钟内发「撤回 对方名」撤回某一份。" + lost_note, back, per_row=2)
    await social_msg.finish()


async def _reply_alias(event, me, p: dict, images: list, lost_note: str) -> None:
    """「短信 黑猫 内容」：黑猫是匿名给我发过消息的人，送回 TA 那里，落款是我的名字。回执只写匿名，不露真名。"""
    from changri.core import aliases, phonegate
    a = aliases.find_for(me["id"], p["to"])
    if not a:
        return
    if p["kind"] == "gift":
        await social_msg.finish(f"「{a['alias']}」是匿名，只能回短信，不能回礼。发「短信 {a['alias']} 内容」。")
    if p["sign"] and p["sign"] != me["name"]:
        await social_msg.finish(f"回匿名要用自己的名字，不能再署名。发「短信 {a['alias']} 内容」。")
    if images and not p["content"].strip():
        await social_msg.finish("回匿名只能发文字。")
    gate = phonegate.gate_send(me["name"], "匿名短信", "", p["content"], "", phone=False)
    if gate:
        await social_msg.finish(gate)
    ok, text = await aliases.send(me, a["id"], p["content"], _make_send(), sub_id=p["sub_id"])
    if not ok and text.startswith(messaging.TOO_FAST):
        await finish_too_fast(social_msg, event, text)
    await _sent(a["alias"], text + ("\n（回匿名只能发文字，图片没有带上。）" if ok and images else lost_note if ok else ""))


my_anon = _cmd("我的匿名", {"匿名列表"})


@my_anon.handle()
async def _(event: GroupMessageCreateEvent):
    """一眼看全：谁匿名找过我（点按钮就回）、我在用哪些匿名找谁。"""
    from changri.core import aliases
    role = _sender_role(event)
    if not role:
        await my_anon.finish("你还没有角色。在你的个人群里发「创建新角色 名字」就能创建。")
    if not roles.is_own_group(role["id"], _bid(), event.group_openid):
        await my_anon.finish("「我的匿名」只能在你自己的个人群里看：在这里发，别人就知道你用过哪些匿名了。")
    text, btns = formats.anon_card(aliases.overview(role["id"]))
    if btns:
        await reply_buttons(my_anon, text, btns, per_row=2)
    else:
        await my_anon.send(text)
    await my_anon.finish()


recall = _cmd("撤回")


async def _quoted_recall(event, me) -> bool:
    """在别的群里回复一条消息发「撤回」：要撤的多半是那条，不是短信。返回 True = 别再去撤短信。
    官方机器人自己管的约会群：它撤不了玩家的话，说清楚怎么办。小号管的约会群由小号撤（core/qqrecall.py），官方机器人碰巧也在的话不出声；
    这种群官方机器人认不出来，所以看发的人是不是管理员、是不是正在小号的群里写戏。"""
    bid = _bid()
    if rooms.room_of_group(bid, event.group_openid):
        await recall.finish("❌ 这个群里我撤不了大家发的消息。\n怎么办：请发的人自己长按那条点「撤回」；太久撤不了的，请群主或群管理员长按撤回。\n"
                            "复盘里的那句不会跟着消失：请管理员到后台「弧长与复盘」打开这一场，点那句旁边的「删除」。")
    if not qqmanager.status(bid)["connected"]:
        return False
    mine = rooms.my_open(me["id"]) if me else []
    return admins.is_admin(bid, _sender(event)) or any((g := rooms.group_info(r)) and g[1].startswith(pool.QQ_PREFIX) for r in mine)


@recall.handle()
async def _(event: GroupMessageCreateEvent, args=CommandArg()):
    me = _sender_role(event)
    if getattr(event, "msg_elements", None) and not (me and roles.is_own_group(me["id"], _bid(), event.group_openid)):
        if await _quoted_recall(event, me):
            return
    if not me:
        await recall.finish("你还没有角色。在你的个人群里发「创建新角色 名字」就能创建。")
    arg = args.extract_plain_text().strip()
    why = messaging.dropped_block(me["id"], arg)
    if why:
        await recall.finish(f"❌ {why}")
    m, rows = messaging.pick_recallable(me["id"], arg)
    late = None if m else messaging.too_late(me["id"], to_name="" if arg.isdigit() else arg)
    if late and (not rows or not arg.isdigit()):       # 要撤的那条已经过了 2 分钟
        more = f"\n2 分钟内还有 {len(rows)} 条能撤，发「撤回」撤最近的那条。" if rows else ""
        await recall.finish("❌ " + sendmsg.too_late_text(late) + more)
    if not rows:
        await recall.finish("没有可以撤回的：只能撤回自己 2 分钟内发出的短信/礼物。")
    if not m:                                  # 好几条可撤、没说撤哪条，或者写的序号/名字对不上：列出来让 TA 选
        lines = [f"{i}. 发给「{r['to_name']}」的{sendmsg.word_of(r)}：{(r['title'] or r['content'] or '（图片）')[:16]}"
                 for i, r in enumerate(rows, 1)]
        await recall.finish(f"没找到「{arg}」。2 分钟内能撤回的有这几条，发「撤回 序号」或「撤回 对方名」撤指定的那条：\n" + "\n".join(lines))
    from changri.core.qqsend import RecallTooLate
    try:
        await sendmsg.recall(m)
    except RecallTooLate:
        await recall.finish("❌ " + sendmsg.too_late_text(m))
    except Exception as e:  # noqa: BLE001
        logger.warning(f"[撤回] 失败：{e}")
        await recall.finish("❌ 撤回失败：可能已经超过 2 分钟、机器人刚好不在线，或者那条消息已经不在了。过一会儿再试一次；还不行，" + sendmsg.ASK_ADMIN + "")
    more = len(rows) - 1
    await recall.finish(f"✅ 已撤回发给「{m['to_name']}」的{sendmsg.word_of(m)}，今天的次数已返还。"
                        + (f"\n2 分钟内还有 {more} 条能撤，发「撤回 对方名」或「撤回 序号」撤指定的那条。" if more else ""))


fmt = _cmd("格式")


@fmt.handle()
async def _(args=CommandArg()):
    """「格式」= 菜单，只列开着的功能；「格式短信」（连写或空一格都行）= 直接给模板。"""
    t = args.extract_plain_text().strip()
    if t:
        st, text = formats.template(t)
        if st == "off":
            await fmt.finish(text)
        if st == "ok":
            f = formats.fill(t)             # 「✏️ 填入输入框」：只把指令开头填进输入框，不直接发出
            await reply_buttons(fmt, text, [Btn("填入输入框", f, enter=False)] if f else [], per_row=1)
            await fmt.finish()
    names = formats.available()
    await reply_buttons(fmt, formats.menu_text(names),
                        [Btn(n, formats.fill(n), enter=False) if formats.fill(n) else Btn(n, "格式" + n, style="secondary") for n in names], per_row=4)
    await fmt.finish()


album = _cmd("我的图鉴", {"图鉴"})
my_gifts = _cmd("我的礼物")


def _received_text(me) -> str:
    rows = gifts.received(me["id"])
    if not rows:
        return "还没有人送过你礼物。"
    return f"🎁 「{me['name']}」收到过的礼物（共 {sum(r['n'] for r in rows)} 件）：\n" + "\n".join(f"{'📷 ' if r['photo'] else ''}{r['title']} ×{r['n']}" for r in rows)


@album.handle()
async def _(event: GroupMessageCreateEvent, args=CommandArg()):
    """礼品店开着：图鉴 = 逛礼品店收集到的礼物（「图鉴 #编号」看详细）；关着：图鉴 = 收到过的礼物（老样子）。"""
    me = _sender_role(event)
    if not me:
        await album.finish("你还没有角色。在你的个人群里发「创建新角色 名字」就能创建。")
    if not gifts.enabled():
        await reply_long(album, _received_text(me).replace("还没有人送过你礼物。", "图鉴还是空的，还没有人送过你礼物。"))
        return
    total = len(gifts.items())
    if not total:
        await album.finish("📚 图鉴暂无礼物，管理员还没有在礼品店上架任何礼物。")
    mine = gifts.unlocked(me["id"])
    heat = gifts.heat()
    rank = {name: 1 + sum(1 for v in heat.values() if v > heat.get(name, 0)) for name in (x["name"] for x in gifts.items())}
    q = gifts.parse_code(args.extract_plain_text())
    if q is not None:
        hit = next((x for x in mine if x["id"] == q), None)
        if not hit:
            await album.finish(f"🔒 {gifts.code(q)} 不在你的图鉴里。")
        await album.finish(f"📖 {gifts.code(hit['id'])}「{hit['name']}」\n🔥 热度第 {rank[hit['name']]} 名\n{'━' * 14}\n{hit['note'] or '（没有描述）'}")
    if not mine:
        await album.finish(f"📚 图鉴（0/{total}）\n发「礼品店」开始收集！")
    text = f"📚 我的图鉴（{len(mine)}/{total}）\n{'━' * 14}\n💌 图鉴里的礼物可以无限送：送礼 对方名 #编号\n发「图鉴 #编号」看详细描述\n"
    text += "\n".join(f"{gifts.code(x['id'])}「{x['name']}」 🔥第{rank[x['name']]}名" for x in mine)
    await reply_long(album, text)


@my_gifts.handle()
async def _(event: GroupMessageCreateEvent):
    me = _sender_role(event)
    if not me:
        await my_gifts.finish("你还没有角色。在你的个人群里发「创建新角色 名字」就能创建。")
    await reply_long(my_gifts, _received_text(me))


# ---------- 拉群 ----------
# 被拉进新群时不发欢迎语：刚进群群主还来不及打开「机器人主动在群聊内发言」，发了也是被 QQ 拦下、报「主动消息失败, 无权限」。
# 玩家发「格式」「创建新角色」时机器人照常回复。

# ---------- 重试 ----------

@scheduler.scheduled_job("interval", seconds=10, id="phone_webpush", max_instances=1, coalesce=True)
@per_bot
async def _webpush():
    """小手机网页推送：扫一次新消息，给开了提醒的人各推一条（照老系统，约 10 秒一次；只说收到了什么，不写是谁、写了什么）。"""
    from changri.core import extensions, webpush
    if not extensions.is_enabled("phone"):
        return
    import asyncio
    try:
        n = await asyncio.to_thread(webpush.scan_once)
        if n:
            logger.info(f"[网页推送] 推给了 {n} 个人")
    except Exception as e:  # noqa: BLE001
        logger.warning(f"[网页推送] 出错：{e}")


@scheduler.scheduled_job("interval", seconds=15, id="record_announce", max_instances=1, coalesce=True)
@per_bot
async def _record_announce():
    """「第 N 次记录」公告：规则代码里排好的话，在这里发到公告群。"""
    if not nonebot.get_bots():
        return
    try:
        from changri.core import milestone
        await milestone.flush(_make_send())
    except Exception as e:  # noqa: BLE001
        logger.warning(f"[第N次记录] 出错：{e}")


@scheduler.scheduled_job("interval", seconds=60, id="messaging_retry", max_instances=1, coalesce=True)
@per_bot
async def _retry():
    if not nonebot.get_bots():
        return
    try:
        n = await messaging.retry_pending(_make_send(), on_delivered=sendmsg.after_delivered)
        n += await undelivered.retry(_make_send())
        if n:
            logger.info(f"[补送] 送达 {n} 条")
    except Exception as e:  # noqa: BLE001
        logger.warning(f"[短信] 重试出错：{e}")
