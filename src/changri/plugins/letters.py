"""写信综（个性化模块）的群指令。规则在 core/letters.py。"""
from nonebot.adapters.qq import Bot, GroupMessageCreateEvent
from nonebot.params import CommandArg

from changri.core.terms import tr
from changri.core import letters, messaging, roles
from changri.core.buttons import Btn
from changri.core.qqsend import IMG, make_send, send_card
from changri.plugins.play import NEED_ROLE, _cmd, _is_admin, _me
from changri.core.textutil import parse_id

send_letter = _cmd("发送信件", {"写信"})
reply_letter = _cmd("回信")
letter_status = _cmd("信件状态")
quill_edit = _cmd("羽毛笔修改")
use_telescope = _cmd("使用望远镜")
use_quill = _cmd("使用羽毛笔")
guide = _cmd("写信综指南")
register_items = _cmd("注册写信综基础道具")


async def _deliver(role_id: int, text: str, code: str = "") -> bool:
    """发到收件人的个人群：信一律画成信纸图（跟老版合并转发的信一个样子，长短都一样，作者 2026-12-02 定）。
    code：这封信的回信暗号，有就在图下面另发一条 @收信人 的回信提示，挂「回信」按钮（填进输入框，收信人接着写）；
    按钮发不了时提示里写着怎么手打。没有暗号的（望远镜抄送）图前面单发一条 @。"""
    if not code:
        ok, _ = await messaging.push_to_role(role_id, IMG + text, make_send())
        return ok
    hint = letters.reply_hint(code)
    body = text[:-len(hint)] if text.endswith(hint) else text
    ok, _ = await messaging.push_to_role(role_id, IMG + body, make_send(), at=False)
    if ok:
        await messaging.push_to_role(role_id, hint.strip(), make_send(), buttons=[Btn("回信", letters.reply_cmd(code), enter=False)])
    return ok


async def _send_out(matcher, ok: bool, reply: str, out: dict):
    if not ok:
        await matcher.finish("❌ " + reply)
    if out["deliver"] and not await _deliver(*out["deliver"]):
        reply += "\n（对方那边暂时收不到，信丢了……）"
    if out["copy"]:
        await _deliver(*out["copy"])
    if out["held"]:
        await messaging.push_to_role(out["held"][0], out["held"][1], make_send())
    await matcher.finish(reply)


@send_letter.handle()
async def _(bot: Bot, event: GroupMessageCreateEvent, args=CommandArg()):
    me = _me(bot, event)
    if not me:
        await send_letter.finish(NEED_ROLE)
    text = args.extract_plain_text()
    if not text.strip():                                  # 只发「发送信件」：选人卡片，点名字填好收件人
        await send_card(send_letter, *letters.pick_card(me["id"]))
    p = letters.parse(text)
    if not p["to"]:
        await send_letter.finish("⚠️ 要写【收件人】。照这个格式发：\n" + letters.TEMPLATE)
    to = roles.get_role_by_name(p["to"])
    if not to:
        await send_letter.finish(f"⚠️ 找不到角色「{p['to']}」。")
    await _send_out(send_letter, *letters.compose(me, to, p))


@reply_letter.handle()
async def _(bot: Bot, event: GroupMessageCreateEvent, args=CommandArg()):
    me = _me(bot, event)
    if not me:
        await reply_letter.finish(NEED_ROLE)
    code, p = letters.parse_reply(args.extract_plain_text())
    if not code:
        await reply_letter.finish(letters.REPLY_USAGE)
    await _send_out(reply_letter, *letters.reply(me, code, p))


@letter_status.handle()
async def _(bot: Bot, event: GroupMessageCreateEvent):
    me = _me(bot, event)
    if not me:
        await letter_status.finish(NEED_ROLE)
    await letter_status.finish(letters.status(me["id"]))


@quill_edit.handle()
async def _(bot: Bot, event: GroupMessageCreateEvent, args=CommandArg()):
    me = _me(bot, event)
    if not me:
        await quill_edit.finish(NEED_ROLE)
    text = args.extract_plain_text().strip()
    if not text:
        await quill_edit.finish(letters.held_list(me["id"]))
    idx, _, content = text.partition(" ")
    n = parse_id(idx)
    if not n:
        await quill_edit.finish("用法：羽毛笔修改 序号 新内容，例：羽毛笔修改 2 改好的内容（只发「羽毛笔修改」看清单）")
    ok, reply, letter = letters.quill_edit(me["id"], n, content)
    if ok and letter:
        await _deliver(*letter)
    await quill_edit.finish(reply if ok else "❌ " + reply)


def _use(matcher, kind: str):
    @matcher.handle()
    async def _(bot: Bot, event: GroupMessageCreateEvent, args=CommandArg()):
        me = _me(bot, event)
        if not me:
            await matcher.finish(NEED_ROLE)
        name = args.extract_plain_text().strip()
        target = roles.get_role_by_name(name) if name else None
        if not target:
            await matcher.finish(f"用法：{'使用望远镜' if kind == 'telescope' else '使用羽毛笔'} 角色名" + (f"（找不到「{name}」）" if name else ""))
        ok, reply = letters.apply_item(me, target, kind)
        await matcher.finish(reply if ok else "❌ " + reply)


_use(use_telescope, "telescope")
_use(use_quill, "quill")


@guide.handle()
async def _():
    await guide.finish(tr(letters.GUIDE))


@register_items.handle()
async def _(bot: Bot, event: GroupMessageCreateEvent):
    if not _is_admin(bot, event):
        await register_items.finish("❌ 这条指令只有管理员能用。")
    letters.ensure_items()
    await register_items.finish("✅ 写信币、望远镜、羽毛笔都在物品库里了（已有的跳过）。可以在后台「物品与商城」上架或发放。")
