"""扩展：心动信（投递、撤回、派送、信箱统计、定时派送）。"""
import re

import nonebot
from nonebot import logger, on_command
from nonebot.adapters.qq import Bot, GroupMessageCreateEvent
from nonebot.matcher import current_bot
from nonebot.params import CommandArg

from changri.core.qqsend import download_images, finish_usage, make_send, reply_long, send_card  # noqa: E402
from changri.core import admins, lovemail, messaging, msgimages, roles, season
from changri.core.announce import get_announce
from changri.core.db import get_config, get_int, per_bot, set_config
from changri.core.schedule import run_lovemail_tick

nonebot.require("nonebot_plugin_apscheduler")
from nonebot_plugin_apscheduler import scheduler  # noqa: E402
from changri.core.textutil import parse_id
from changri.core.namehint import finish_unknown

NEED_ROLE = "你还没有角色。在你的个人群里发「创建新角色 名字」就能创建。"


def _bid() -> str:
    """当前处理这条消息的机器人 ID（openid 是每个机器人各一套，认人要带上它）。"""
    return current_bot.get().self_id


def _sender(event: GroupMessageCreateEvent) -> str:
    return event.author.member_openid


def _me(event):
    return roles.find_role_for_sender(_bid(), event.group_openid, _sender(event))


def _send_fn() -> messaging.Send:
    return make_send()


def _cmd(name: str, aliases: set[str] | None = None):
    return on_command(name, aliases=aliases or set(), priority=10, block=True)


def _name_args(args) -> list[str]:
    return args.extract_plain_text().split()


def _admin_only(matcher_name: str):
    return "❌ 这条指令只有管理员能用。"


# ================= 心动信 =================

post_mail = _cmd("发送心动信", {"心动信"})


@post_mail.handle()
async def _(event: GroupMessageCreateEvent, args=CommandArg()):
    me = _me(event)
    if not me:
        await post_mail.finish("你还没有角色。在你的个人群里发「创建新角色 名字」就能创建。")
    text = args.extract_plain_text()
    images, img_note = [], ""
    if any(seg.type == "image" for seg in event.get_message()):         # 附图：当场下载（QQ 的图片链接会过期）
        if not msgimages.mail_enabled():
            await post_mail.finish("⚠️ 现在心动信不能附图片。把图去掉再投一次吧。")
        images = await download_images(event.get_message(), limit=1, max_bytes=msgimages.max_bytes())
        if not images:
            await post_mail.finish(f"⚠️ 图片没下载下来，或者超过了 {msgimages.max_bytes() // 1024 // 1024} MB，这封信没有投出去，换一张再试试。")
        img_note = "\n🖼 附了一张图，派送时一起送到。"
    if not text.strip() and not images:                  # 只发「心动信」：选人卡片，点名字填好「发送对象」，署名空着（匿名）
        from changri.core import datepick
        await send_card(post_mail, *datepick.form_card("心动信", me["id"]))
    receiver, content, signature = lovemail.parse_post(text)
    if not receiver and images and len(text.split()) == 1 and "【" not in text:     # 只附图不写字：发送心动信 收信人 + 图
        receiver = text.strip()
    if not receiver:
        await finish_usage(post_mail, "⚠️ 要写清楚寄给谁。简单写法（署名是「匿名」）：发送心动信 角色名 想说的话\n"
                                      "想写署名用这种：\n发送心动信\n发送对象：角色名\n内容：想说的话\n署名：自定义昵称（不写就是「匿名」）",
                           "发送心动信\n发送对象：\n内容：\n署名：")
    target = roles.get_role_by_name(receiver)
    if not target:
        await finish_unknown(post_mail, event, [receiver], f"⚠️ 找不到叫「{receiver}」的角色，核对一下名字。")
    signature = signature or "匿名"                 # 不写署名就是匿名（一行写的、一行一栏的、选人卡片都一样）
    ok, msg, left = lovemail.add_mail(me["id"], target["id"], signature, content, images)
    if not ok:
        await post_mail.finish(msg)
    limit = lovemail.today_limit()
    await post_mail.finish(
        f"💌 心动信已成功投递至「{target['name']}」的信箱！\n📝 署名：{signature}{img_note}\n"
        + (f"{msg}\n📅 明天剩余次数：{left}/{lovemail.limit_for(lovemail.post_key())}" if msg else f"📅 今日剩余次数：{left}/{limit}")
        + "\n✨ 提示：派送前想取消，发「撤回心动信」就行。" + season.prep_note("还没派送的心动信"))


my_mails = _cmd("我的心动信")


@my_mails.handle()
async def _(event: GroupMessageCreateEvent):
    me = _me(event)
    if not me:
        await my_mails.finish(NEED_ROLE)
    pool = lovemail.my_pool(me["id"])
    if not pool:
        await my_mails.finish("📭 你目前没有待投递的信件。")
    pics = msgimages.mail_ids_by_mail([m["id"] for m in pool])
    text = "📄 你待投递的信件如下：\n" + "".join(f"\n#{i} | 接收者: {m['to_name']}\n内容: {lovemail.shown_content(m['content'])}{' 📎附图' if pics.get(m['id']) else ''}\n" for i, m in enumerate(pool, 1))
    await reply_long(my_mails, text)
    await my_mails.finish()


revoke_mail = _cmd("撤回心动信")


@revoke_mail.handle()
async def _(event: GroupMessageCreateEvent, args=CommandArg()):
    me = _me(event)
    if not me:
        await revoke_mail.finish("你还没有角色。在你的个人群里发「创建新角色 名字」就能创建。")
    parts = _name_args(args)
    n = parse_id(parts[0]) if parts else None
    if not n:
        mine = lovemail.my_pool(me["id"])
        if not mine:
            await revoke_mail.finish("📭 你没有还没派送的心动信，不用撤回。")
        if parts or len(mine) > 1:               # 有好几封：列出来让 TA 挑，不替 TA 猜
            await revoke_mail.finish("你有这些还没派送的信，想撤回哪一封，就在后面写上它前面的数字：\n"
                                     + "\n".join(f"{i}. 给「{m['to_name']}」：{lovemail.shown_content(m['content'])[:20]}" for i, m in enumerate(mine, 1))
                                     + "\n例：撤回心动信 1")
        n = 1
    _, msg = lovemail.revoke(me["id"], n)
    await revoke_mail.finish(msg)


deliver_cmd = _cmd("统一送心动信")


@deliver_cmd.handle()
async def _(bot: Bot, event: GroupMessageCreateEvent):
    if not admins.is_admin(_bid(), _sender(event)):
        await deliver_cmd.finish(_admin_only("统一送心动信"))
    res = await lovemail.deliver_all(_send_fn(), get_announce())
    if res.get("busy"):
        await deliver_cmd.finish("本季度正在派送心动信，请稍后查看结果。")
    if res["empty"]:
        await deliver_cmd.finish("🕊️ 此时的邮局静悄悄的，还没有待投递的心意。")
    from changri.core.announce import get_backstage
    detail = lovemail.drop_note(res) if get_backstage() == (_bid(), event.group_openid) else ""
    await deliver_cmd.finish(f"✅ 派送完成：成功 {res['success']} 封，失败 {res['fail']} 封（失败的留在信池里）。" + detail)


limit_cmd = _cmd("设置信箱上限")


@limit_cmd.handle()
async def _(event: GroupMessageCreateEvent, args=CommandArg()):
    """。设置信箱上限 D0:3 D1:5 / 默认 4 / 清空：按游戏天数设每天的投稿上限，没设的天用默认。"""
    if not admins.is_admin(_bid(), _sender(event)):
        await limit_cmd.finish(_admin_only("设置信箱上限"))
    arg = args.extract_plain_text().strip()
    default = lovemail.get_int("lovemail_default_limit", 3)
    if not arg:
        days = lovemail.day_limits()
        lines = [f"📮 心动信投稿上限：", f"• 默认：{default} 封/天"]
        lines += [f"• D{d}：{n} 封" for d, n in sorted(days.items())] or ["• 暂无按天的特殊设置"]
        await limit_cmd.finish("\n".join(lines) + "\n\n用法：。设置信箱上限 D0:3 D1:5 ｜ 默认 4 ｜ 清空")
    if arg == "清空":
        set_config("lovemail_day_limits", "")
        await limit_cmd.finish("✅ 已清空按天设置，只用默认上限。")
    if arg.startswith("默认"):
        n = arg[2:].strip()
        if not n.isdigit():
            await limit_cmd.finish("❌ 默认上限要写数字，例如：。设置信箱上限 默认 4")
        set_config("lovemail_default_limit", n)
        await limit_cmd.finish(f"✅ 默认上限改为 {n} 封/天。")
    parts = arg.replace("：", ":").split()
    new = {}
    for part in parts:
        m = re.fullmatch(r"[Dd](\d+):(\d+)", part)
        if not m:
            await limit_cmd.finish("❌ 格式错误，例如：。设置信箱上限 D0:3 D1:5")
        new[int(m.group(1))] = int(m.group(2))
    days = lovemail.day_limits()
    days.update(new)
    set_config("lovemail_day_limits", " ".join(f"D{d}:{n}" for d, n in sorted(days.items())))
    await limit_cmd.finish("✅ 已更新：" + "、".join(f"D{d} → {n} 封" for d, n in sorted(new.items())))


stat_mail = _cmd("信箱统计")


@stat_mail.handle()
async def _(event: GroupMessageCreateEvent):
    if not admins.is_admin(_bid(), _sender(event)):
        await stat_mail.finish(_admin_only("信箱统计"))
    pool = lovemail.pool_all()
    if not pool:
        await stat_mail.finish("🕊️ 此时的邮局静悄悄的，还没有待投递的心意。")
    per: dict[str, int] = {}
    for m in pool:
        per[m["to_name"]] = per.get(m["to_name"], 0) + 1
    lines = "\n".join(f"· {n}：{c} 封" for n, c in sorted(per.items(), key=lambda x: -x[1]))
    await stat_mail.finish(f"🌸 此时此刻，共有 {len(pool)} 份心意正在等待传递\n📮 {len(per)} 位收件人：\n{lines}")


# ================= 心动信定时派送（对齐长日系统：10 分钟前提醒个人群，5 分钟前提醒公告群，到点派送） =================

@scheduler.scheduled_job("interval", seconds=30, id="lovemail_tick", max_instances=1, coalesce=True)
@per_bot
async def _lovemail_tick():
    if not nonebot.get_bots():
        return
    try:
        await run_lovemail_tick(_send_fn())
    except Exception as e:  # noqa: BLE001
        logger.warning(f"[心动信] 定时任务出错：{e}")


# ---------- 往「我的待回」里登记 ----------
from changri.core import pending  # noqa: E402


def _pending_mail(role) -> list[str]:
    if not lovemail.enabled():
        return []
    n = lovemail.day_count(role["id"])
    mine = len(lovemail.my_pool(role["id"]))
    text = f"心动信：今天你已投 {n} 封，投递池里还有 {mine} 封没派送（我的心动信）"
    return [(f"p:心动信:{n}:{mine}", text, {"title": "心动信", "tag": "等派送", "tone": "off", "goto": "lovemail",
                                         "note": f"今天投了 {n} 封，还有 {mine} 封没派送"})] if (n or mine) else []


pending.register("心动信", _pending_mail)
