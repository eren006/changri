"""房间群里「回复某条消息 + 撤回」：由 QQ 小号把被回复的那条撤掉，复盘里的那句一起删，字数、轮到谁回都跟着变。

谁能撤：管理员（认过管理员、绑了 QQ 的，或后台授权的 QQ 号）撤谁的都行；玩家只能撤自己发的，而且这场还没结束。
小号要是群主或管理员才撤得了别人的；群主和别的管理员发的，只有小号是群主时才撤得了（QQ 的规矩）。
先查清楚身份再动手：有的小号程序撤不掉也说撤好了，那样复盘里的会被误删。"""
import logging
import re

from . import admins, pool, qqmanager, qqpool, roomlog, rooms
from .db import use_bot
from .qqlink import QQLinkError, QQLinkTimeout

log = logging.getLogger("qqrecall")

_CMD = re.compile(r"[/.。]?撤回[。.！!]?")

HOW = "长按要撤的那条消息，点「回复」，发「撤回」两个字。"
KEEP = "那条还在群里，复盘里也没动。"
IN_REVIEW = "只想让它不出现在复盘里：到后台「弧长与复盘」打开这一场，点那句旁边的「删除」。"


def is_recall(m) -> bool:
    """去掉 @ 以后只剩「撤回」两个字才算。@ 了谁都不管：玩家会 @ 小号，QQ 回复时还会自动 @ 原发送人。"""
    return bool(_CMD.fullmatch((m.plain or m.text or "").strip()))


async def handle(app_id: str, m) -> str | None:
    """不是撤回指令返回 None；撤好了返回空串（群里不用再说话）；没撤成返回要在群里说的话。"""
    if not is_recall(m):
        return None
    with use_bot(app_id):
        if not pool.is_pool_group(app_id, pool.QQ_PREFIX + m.group_id):       # 只管约会用的群；跑团群、只旁听的群不管
            return None
        is_open = rooms.room_of_group(app_id, pool.QQ_PREFIX + m.group_id) is not None
        boss = admins.qq_is_admin(app_id, m.user_id) or m.user_id in qqpool.auth_qqs()
        if not m.reply_id:
            return "要撤哪一条？" + HOW if is_open else None
        link = qqmanager.link_heard(app_id, m)
        if link is None:
            return None
        try:
            src = await link.message_of(m.reply_id)
        except QQLinkError as e:
            log.info("[撤回] 查不到被回复的那条：%s", e)
            src = {"qq": roomlog.sender_of(m.reply_id), "group_id": ""}
        if src["group_id"] and src["group_id"] != m.group_id:
            return "❌ 这条不是在这个群里发的，撤不了。"
        author = src["qq"]
        if not boss:
            if not author:
                return "❌ 认不出这条是谁发的，没有撤。" + KEEP + "想撤的话，请找管理员来撤。"
            if author != m.user_id:
                return ("❌ 只能撤你自己发的。别人发的，请找管理员来撤。\n"
                        "你就是管理员的话：先在自己的个人群发「绑定QQ 你的QQ号」，再发「认管理员 码」（码在后台「QQ 管理员」页生成），然后回来再撤一次。")
            if not is_open:
                return "❌ 这场已经结束了，自己撤不了。请找管理员来撤。"
        return await _do(link, m, author, boss)


async def _do(link, m, author: str, boss: bool) -> str:
    try:
        role = {r["qq"]: r["role"] for r in await link.member_rows(m.group_id)}
    except QQLinkError as e:
        log.info("[撤回] 查不到群成员：%s", e)
        role = {}
    me = role.get(link.self_id, "")
    tail = "\n" + IN_REVIEW if boss else ""
    if author != link.self_id:
        if me == "member":
            return ("❌ 没撤成：QQ 小号还不是这个群的管理员，撤不了别人的消息。" + KEEP + "\n"
                    "怎么办：请群主把小号设成管理员，再撤一次。" + tail)
        if me == "admin" and role.get(author) in ("owner", "admin"):
            return ("❌ 没撤成：发这条的人是群主或群管理员，QQ 不让小号撤 TA 的消息。" + KEEP + "\n"
                    "怎么办：请 TA 自己撤，或者请群主长按那条点「撤回」。" + tail)
    try:
        await link.delete_msg(m.reply_id)
    except QQLinkTimeout:
        return "❌ 小号没有回应，不知道撤掉没有。请看看那条还在不在，还在就过一会儿再撤一次。"
    except QQLinkError as e:
        log.warning("[撤回] 群 %s 没撤成：%s", m.group_id, e)
        return ("❌ 没撤成：QQ 没让小号撤这条。可能是它已经被撤掉了，或者发得太久了。\n"
                "怎么办：请发的人自己撤，或者请群主、群管理员长按那条点「撤回」。" + tail)
    n = roomlog.recall(m.reply_id)
    log.info("[撤回] 群 %s：撤掉一条，复盘里删了 %s 句", m.group_id, n)
    if m.user_id == link.self_id or me == "owner" or role.get(m.user_id) == "member":      # 群主、管理员发的这句「撤回」，小号也撤不了
        try:
            await link.delete_msg(m.message_id)
        except QQLinkError as e:
            log.info("[撤回] 「撤回」这句没撤掉：%s", e)
    return ""
