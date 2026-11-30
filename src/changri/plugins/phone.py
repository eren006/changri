"""小手机：玩家在个人群里发「手机码」，机器人回网页链接和激活码。网页本身在 phone/ 下，和机器人同进程。"""
from nonebot import logger, on_command
from nonebot.adapters.qq import Bot, GroupMessageCreateEvent

from changri.core import phonecodes, roles
from changri.core.db import get_config


def phone_url() -> str:
    from changri.core import phoneserver
    return phoneserver.player_url()


cmd = on_command("手机码", aliases={"我的手机", "小手机"}, priority=10, block=True)


@cmd.handle()
async def _(bot: Bot, event: GroupMessageCreateEvent):
    if get_config("phone_enabled", "0") != "1":
        await cmd.finish("小手机现在没有开放。")
    role = roles.find_role_for_sender(bot.self_id, event.group_openid, event.author.member_openid)
    if not role:
        await cmd.finish("你还没有角色。在你的个人群里发「创建新角色 名字」就能创建。")
    if not roles.is_own_group(role["id"], bot.self_id, event.group_openid):
        await cmd.finish("手机码只能在你自己的个人群里要：这里别人也看得到，拿到激活码就能登录你的小手机。")
    code = phonecodes.code_for_role(role["id"])
    url = phone_url()
    where = f"🔗 点开就能用：{url}#code={code}" if url else "🔗 小手机网址还没设好，请向管理员要"
    await cmd.send(f"📱 {role['name']} 的小手机\n{where}\n🔑 激活码：{code}（链接打不开时手动输入）\n链接和激活码只属于你，别发给别人。")
    from changri.core import phonecard, season
    running = season.running()
    card = phonecard.body(role["name"], url, code, running["name"] if running else "")
    if card:                                        # 文字先发（链接、激活码都在里面），卡片发不出去也不影响登录
        try:
            from changri.core.qqsend import reply_card
            await reply_card(bot, event, card)
        except Exception as e:  # noqa: BLE001
            logger.warning(f"[小手机] 图文卡片没发出去：{type(e).__name__} " + ascii(str(e))[:200])
    await cmd.finish()
