"""跑团模块（第 1 步）：群模式切换、角色卡（st / pc / nn）、/我是谁。设计见 docs/跑团模块设计.md。

跑团模式的群里：恋综的指令不响应；st / pc / nn 管跑团角色卡；骰子（plugins/dice.py）读当前卡的属性。
恋综模式的群、单聊：什么都不变。
"""
import hashlib

from nonebot import logger, on_command
from nonebot.adapters.qq import GroupMessageCreateEvent, MessageEvent
from nonebot.exception import IgnoredException
from nonebot.matcher import Matcher, current_bot
from nonebot.message import run_preprocessor
from nonebot.params import CommandArg
from nonebot.rule import Rule

from changri.core import admins, roles, trpg, trpglog
from changri.core.roles import bind_qq as roles_bind
from changri.plugins._logtap import tap_reply
from changri.plugins._mentions import mentioned
from changri.core.qqsend import reply_buttons, reply_long
from changri.core.terms import tr

# 跑团模式的群里不响应的插件（恋综玩法）
ROMANCE_PLUGINS = {"play", "lovemail", "relations", "rpg", "charcard", "places", "forum", "entrance", "social", "phone"}


def _in_trpg_group(event) -> bool:
    return isinstance(event, GroupMessageCreateEvent) and trpg.get_mode(event.group_openid) == "trpg"


@run_preprocessor
async def _mute_romance(matcher: Matcher, event):
    if matcher.plugin_name in ROMANCE_PLUGINS and isinstance(event, GroupMessageCreateEvent) \
            and trpg.get_mode(event.group_openid) in ("trpg", "longterm"):
        raise IgnoredException("跑团 / 长期群模式的群里不响应恋综指令")


async def _trpg_rule(event: MessageEvent) -> bool:
    return _in_trpg_group(event)


async def _group_rule(event: MessageEvent) -> bool:
    return isinstance(event, GroupMessageCreateEvent)


def _cmd(name: str, aliases: set[str] | None = None, rule=_trpg_rule):
    return on_command(name, aliases=aliases or set(), rule=Rule(rule), priority=15, block=True)


def _dice_rule(event: GroupMessageCreateEvent) -> str:
    """这个群掷骰用的规则（和 plugins/dice.py 的 _rule 同一个设置）：新建的卡默认跟它走。"""
    from changri.core.db import get_config
    r = get_config(f"dice_rule:{current_bot.get().self_id}|{event.group_openid}", "") or get_config("dice_default_rule", "coc")
    return r if r in trpg.RULES else "coc"


def _me(event: GroupMessageCreateEvent) -> int:
    return trpg.player_for(event.author.member_openid, event.group_openid)


# ---------- 模式 ----------

mode_cmd = _cmd("模式", {"切换模式"}, rule=_group_rule)


@mode_cmd.handle()
async def _(event: GroupMessageCreateEvent, args=CommandArg()):
    text = args.extract_plain_text().strip().lower()
    cur = trpg.get_mode(event.group_openid)
    if not text:
        await mode_cmd.finish(f"这个群现在是「{trpg.MODES[cur]}模式」。\n切换：/模式 恋综、/模式 跑团" + ("、/模式 长期群" if trpg.longterm_enabled() else "") + "（需要机器人管理员）。\n"
                              f"跑团模式：用 /st 录角色卡属性，恋综的指令（短信、礼物、{tr('约会')}……）不响应。\n"
                              + ("长期群模式：接到后台建的长期群，玩家注册、交字数换货币、属性面板、背包。" if trpg.longterm_enabled() else ""))
    new = trpg.MODE_ALIASES.get(text)
    if new is None:
        await mode_cmd.finish("只有「恋综」「跑团」「长期群」三种。")
    if new == "longterm" and not trpg.longterm_enabled():
        await mode_cmd.finish("长期群模式没打开：在设置平台「功能 → 个性化模块」里打开「长期群」，重启后再切。")
    if not admins.is_admin(current_bot.get().self_id, event.author.member_openid):
        await mode_cmd.finish("切换模式需要机器人管理员。")
    if new == cur:
        await mode_cmd.finish(f"本来就是「{trpg.MODES[cur]}模式」。")
    trpg.set_mode(event.group_openid, new)
    if new == "trpg":
        tail = "用 /st 力量60 敏捷70 录属性，/ra 侦查 检定；恋综的指令在这个群里先收起来。"
    elif new == "longterm":
        from changri.core import longterm
        g = longterm.bound_group(event.group_openid)
        names = "、".join(x["name"] for x in longterm.list_groups())
        tail = (f"现在接的是长期群「{g['name']}」，换一个用 /切换长期群 名字。" if g
                else "下一步：/切换长期群 名字" + (f"（现有：{names}）" if names else "（先在后台「长期群」页建一个）")) + "\n恋综的指令在这个群里先收起来。"
    else:
        tail = "恋综的指令恢复；角色卡和属性都保留着，切回去还在。"
    await mode_cmd.finish(f"好，这个群改成「{trpg.MODES[new]}模式」。{tail}")


# ---------- 绑定 QQ 号（QQ 号监听听到的发言靠它对上人）----------

bindqq_cmd = _cmd("绑定qq", {"绑定QQ", "绑QQ"}, rule=_group_rule)


@bindqq_cmd.handle()
async def _(event: GroupMessageCreateEvent, args=CommandArg()):
    text = args.extract_plain_text().strip()
    if not text:
        await bindqq_cmd.finish("格式：/绑定QQ 你的QQ号。绑定后，QQ 小号在群里听到你的发言，会算在你自己名下（跑团 log 记在你的名字下，房间群里说话算到场）。")
    done = []
    role = roles.find_role_for_sender(current_bot.get().self_id, event.group_openid, event.author.member_openid)
    first = False
    if role:
        from changri.core.roles import qqs_of_role
        first = not qqs_of_role(role["id"])                  # 建角色的第 2 步：绑好就发最后那张短卡片
        err = roles_bind(role["id"], text)
        if err:
            await bindqq_cmd.finish(err)
        done.append(f"角色「{role['name']}」")
    if _in_trpg_group(event):
        err = trpg.bind_qq(_me(event), text)
        if err:
            await bindqq_cmd.finish(err)
        done.append("跑团身份")
    if first:
        from changri.core import formats
        from changri.plugins import pushcheck
        body, md, btns, plain = formats.welcome(role)
        await reply_buttons(bindqq_cmd, body, btns, md=md, plain=plain)
        await pushcheck.check(bindqq_cmd, current_bot.get(), event, role)
        await bindqq_cmd.finish()
    await bindqq_cmd.finish(f"好，QQ {text} 认到你的" + "、".join(done) + "名下了。" if done else "这里认不出你是谁：恋综要先有角色，跑团的群要先 /st 或 /pc new 建过卡。")


# ---------- 认人：同一个人在不同群里认成一位（跟 QQ 号无关，没有恋综角色也能用）----------

link_cmd = _cmd("认人", {"认我"}, rule=_group_rule)


@link_cmd.handle()
async def _(event: GroupMessageCreateEvent, args=CommandArg()):
    code = args.extract_plain_text().strip()
    if not code:
        pid = trpg.player_for_sender(current_bot.get().self_id, event.group_openid, event.author.member_openid)
        c = trpg.make_link_code(pid)
        await link_cmd.finish(f"你的认人码：{c}\n5 分钟内到另一个群发「认人 {c}」，两个群里的你就认成同一个人"
                              "（跑团卡、插件里按人记的东西都通用）。码只能用一次，别给别人。\n有恋综角色的人不用认，机器人自己认得。")
    ok, msg = trpg.use_link_code(event.author.member_openid, event.group_openid, code)
    await link_cmd.finish(("✅ " if ok else "") + msg)


# ---------- 我是谁（认人实验）----------

whoami_cmd = _cmd("我是谁", {"whoami"}, rule=_group_rule)


@whoami_cmd.handle()
async def _(event: GroupMessageCreateEvent):
    mid = hashlib.sha1(event.author.member_openid.encode()).hexdigest()[:8]
    gid = hashlib.sha1(event.group_openid.encode()).hexdigest()[:8]
    await whoami_cmd.finish(f"你的标识指纹：{mid}\n这个群的指纹：{gid}\n在两个群各发一次，看「你的」是否一样。")


# ---------- 角色卡 ----------

def _status_tail(card: dict) -> str:
    """改完数值后面带的一行状态（后台开了才有）；出错不能影响 /st 的回复。"""
    try:
        status = trpg.status_text(card) if trpg.status_on() else ""
    except Exception as e:  # noqa: BLE001
        logger.warning(f"[跑团] 状态栏出错，这次不加：{e}")
        return ""
    return f"\n\n当前：{status}" if status else ""


st_cmd = _cmd("st", {"录卡", "录属性", "设置属性", "看卡", "角色卡"})
ST_DEL = ("del ", "rm ", "删 ", "删除 ")


async def _st_other(event: GroupMessageCreateEvent, text: str, others: list[str]) -> None:
    """管理员看、改被 @ 的人当前的卡。不替 TA 建卡（@ 错人会凭空多一张），也不能清空别人的卡。"""
    if not admins.is_admin(current_bot.get().self_id, event.author.member_openid):
        await st_cmd.finish("看、改别人的卡需要机器人管理员。没有改动任何人的卡。")
    if len(others) > 1:
        await st_cmd.finish("一次只能 @ 一个人。要一起改全队，用 /team 队伍名 st 生命-3。")
    pid = trpg.player_for(others[0], event.group_openid, create=False)
    card = trpg.active_card(event.group_openid, pid) if pid else None
    if not card:
        await st_cmd.finish("被 @ 的这位还没有角色卡，让 TA 先 /st 录属性。")
    low = text.lower()
    if low in ("", "show", "查看", "看"):
        await reply_long(st_cmd, trpg.format_card(card))
        return
    if low in ("clr", "clear", "清空"):
        await st_cmd.finish("不能清空别人的卡，让 TA 自己 /st clr。")
    for key in ST_DEL:
        if low.startswith(key):
            name = text[len(key):].strip()
            ok = bool(name) and trpg.delete_attr(card["id"], name, source=trpg.SOURCE_KP)
            await st_cmd.finish(f"已删掉「{card['name']}」的「{name}」。" if ok else f"「{card['name']}」没有「{name}」这个属性。")
    items = trpg.parse_st(text)
    if not items:
        val = trpg.get_attr(card["id"], text)
        await st_cmd.finish(f"「{card['name']}」的{trpg.canon(text)}：{val}" if val is not None
                            else "格式：/st 生命-3 @某人（增减）　/st 理智50 @某人（改成）　/st @某人（看卡）")
    log_id = trpglog.recording_id(event.group_openid)
    ok, lines = trpg.apply_st(card["id"], items, source=trpg.SOURCE_KP, log_id=log_id)
    if not ok:
        await st_cmd.finish(lines[0])
    if log_id:
        trpglog.add_member(log_id, pid, card["id"])
    out = f"「{card['name']}」（管理员修改）\n" + "\n".join(lines)
    tap_reply(st_cmd, out)
    await reply_long(st_cmd, out + _status_tail(card), tap=False)            # 状态栏只给群里看，不进 log


@st_cmd.handle()
async def _(event: GroupMessageCreateEvent, args=CommandArg()):
    text = args.extract_plain_text().strip()
    others = [o for o in mentioned(event) if o != event.author.member_openid]
    if others:                                                # /st 生命-3 @某人：KP（机器人管理员）看、改别人的卡
        await _st_other(event, text, others)
        return
    pid = _me(event)
    low = text.lower()
    if low in ("", "show", "查看", "看"):
        card = trpg.active_card(event.group_openid, pid)
        if not card:
            await st_cmd.finish("你还没有角色卡。用 /st 力量60 敏捷70 录属性（会自动建一张），或 /pc new 名字 先建卡。")
        marks = trpg.growth_marks(card["id"])
        await reply_long(st_cmd, trpg.format_card(card) + (f"\n📌 成长标记：{'、'.join(marks)}（团后 /en 一起掷）" if marks else ""))
        return
    card = trpg.active_card(event.group_openid, pid, create=True, rule=_dice_rule(event))
    if not card:
        await st_cmd.finish("建卡失败了，请稍后再试。")
    if low in ("clr", "clear", "清空"):
        await st_cmd.finish(f"已清空「{card['name']}」的 {trpg.clear_attrs(card['id'])} 项属性。")
    for key in ST_DEL:
        if low.startswith(key):
            name = text[len(key):].strip()
            ok = bool(name) and trpg.delete_attr(card["id"], name)
            await st_cmd.finish(f"已删掉「{name}」。" if ok else f"没有「{name}」这个属性。")
    items = trpg.parse_st(text)
    if not items:
        name = text.strip()
        val = trpg.get_attr(card["id"], name) if name else None
        if val is not None:
            await st_cmd.finish(f"「{card['name']}」的{trpg.canon(name)}：{val}")
        await st_cmd.finish("格式：/st 力量60 敏捷70 SAN55\n增减：/st 生命-3 SAN-1d6\n查看：/st　删除：/st del 力量　清空：/st clr")
    log_id = trpglog.recording_id(event.group_openid)
    ok, lines = trpg.apply_st(card["id"], items, log_id=log_id)
    if ok and log_id:
        trpglog.add_member(log_id, pid, card["id"])
    text_out = f"「{card['name']}」\n" + "\n".join(lines) if ok else lines[0]
    if ok:
        tap_reply(st_cmd, text_out)                       # 开着 log 时，属性变化也记进去
        text_out += _status_tail(card)                    # 状态栏只给群里看，放在记 log 之后
    await reply_long(st_cmd, text_out, tap=False)         # 一次录整张卡会很长：发不下就画成图


pc_cmd = _cmd("pc")


@pc_cmd.handle()
async def _(event: GroupMessageCreateEvent, args=CommandArg()):
    parts = args.extract_plain_text().split()
    pid = _me(event)
    sub = parts[0].lower() if parts else "list"
    cards = trpg.list_cards(pid)
    if sub in ("list", "列表", "ls"):
        if not cards:
            await pc_cmd.finish("你还没有角色卡。/pc new 名字 建一张。")
        cur = trpg.active_card(event.group_openid, pid)
        await reply_long(pc_cmd, "你的角色卡：\n" + "\n".join(
            f"{'▶ ' if cur and cur['id'] == c['id'] else '　'}{c['name']}（{trpg.dice.RULE_TITLE.get(c['rule'], c['rule'])}，{len(trpg.list_attrs(c['id']))} 项属性）" for c in cards))
        return
    if sub in ("new", "新建", "建"):
        if len(parts) < 2:
            await pc_cmd.finish("格式：/pc new 名字 coc（规则写 coc、dnd 或 dg，不写就跟这个群的规则）")
        rule = trpg.dice.RULE_NAMES.get(parts[2].lower(), "") if len(parts) > 2 else ""
        card, err = trpg.new_card(pid, parts[1], rule or _dice_rule(event))
        if not card:
            await pc_cmd.finish(err)
        trpg.set_active(event.group_openid, pid, card["id"])
        await pc_cmd.finish(f"已建卡「{card['name']}」，并在这个群里切到它。用 /st 力量60 …… 录属性。")
    if sub in ("切换", "switch", "tag", "选"):
        card = trpg.find_card(pid, parts[1]) if len(parts) > 1 else None
        if not card:
            await pc_cmd.finish("没有这张卡。看 /pc list。")
        trpg.set_active(event.group_openid, pid, card["id"])
        await pc_cmd.finish(f"这个群里改用「{card['name']}」。")
    if sub in ("del", "删除", "删"):
        card = trpg.find_card(pid, parts[1]) if len(parts) > 1 else None
        if not card:
            await pc_cmd.finish("没有这张卡。看 /pc list。")
        trpg.delete_card(card["id"])
        await pc_cmd.finish(f"已删掉「{card['name']}」。")
    await pc_cmd.finish("格式：/pc list　/pc new 名字　/pc 切换 名字　/pc del 名字")


nn_cmd = _cmd("nn", {"改名"})


@nn_cmd.handle()
async def _(event: GroupMessageCreateEvent, args=CommandArg()):
    name = args.extract_plain_text().strip()
    pid = _me(event)
    if not name:
        await nn_cmd.finish(f"你现在的名字是「{trpg.player_name(pid)}」。改名：/nn 新名字")
    ok, err = trpg.set_player_name(pid, name)
    await nn_cmd.finish(f"好，以后叫你「{name}」。" if ok else err)
