"""心愿（官方扩展，可在「功能与设置」的「额外」里开关，默认关闭，改了要重启）：挂心愿、看心愿、摘心愿、撤心愿（悬赏心愿已去掉）。
规则和数据在 core/wishes.py；摘走后开的约会房间走 play.py 里的房间逻辑。开放时段、数量上限在设置里的「心愿」。"""
import re

import nonebot  # noqa: F401
from nonebot.adapters.qq import Bot, GroupMessageCreateEvent
from nonebot.params import CommandArg  # noqa: F401

from changri.core import datepick, roles, rooms, season, storycal, wishes
from changri.core.buttons import Btn
from changri.core.qqsend import finish_usage, make_send, reply_buttons
from changri.core.textutil import join_time_range
from changri.plugins.play import NEED_ROLE, NO_GROUP_TEXT, _announce_in_room, _cmd, _group_line, _invite, _me, _own_clash, _push, _qq_hint, _slot, finish_with_gid, settle_wish_room
from changri.core.terms import tr

async def _broadcast(w) -> None:
    await wishes.broadcast(w, make_send())


USAGE = "用法：挂心愿 地点 时间 内容 | 昵称（昵称可以不写，不写就不用打竖线）\n例：挂心愿 花园 {t} 一起散步 | 神秘人A\n（昵称最多 10 个字；对外只显示性别和昵称，不显示真名）"


wish_post = _cmd("挂心愿")
wish_list = _cmd("看心愿")
wish_take = _cmd("摘心愿")
wish_back = _cmd("撤心愿")


@wish_post.handle()
async def _(bot: Bot, event: GroupMessageCreateEvent, args=CommandArg()):
    me = _me(bot, event)
    if not me:
        await wish_post.finish(NEED_ROLE)
    text, sign = args.extract_plain_text().strip(), ""
    if re.search(r"[|｜]", text):
        text, sign = (x.strip() for x in re.split(r"[|｜]", text, 1))
    if not text:                                   # 只发「挂心愿」：给地点按钮（有预设地点时），点了填好「挂心愿 花园 」
        await _place_card(me)
    when, place, content = _split(text, me["id"])
    word = f"挂{tr('心愿')}"
    if not (when and place and content):         # 写了的那几样留在输入框里，接着往后写
        miss = "、".join(x for x, has in (("地点", place), ("时间", when), ("内容", content)) if not has)
        await finish_usage(wish_post, f"还差{miss}没写。\n" + tr(USAGE).format(t=storycal.example_time()),
                           " ".join(x for x in (word, place, when if place else "") if x) + " ")
    ok, info = wishes.post(me["id"], when, place, content, sign)
    if not ok:
        shown = _own_clash(bot, event, me, info)          # 别人看得到的群里，不写自己那场是什么安排
        back = f"{word} {place} {when} {content}" + (f" | {sign}" if sign else "")
        if datepick.time_problem("心愿", [me["id"]], when) and len(back) <= 600:
            await reply_buttons(wish_post, f"❌ {shown}\n点下面的按钮，刚才写的会放回输入框，改一下时间再发。", [Btn("放回输入框", back, enter=False)],
                                per_row=1, plain=f"❌ {shown}")
            await wish_post.finish()
        await wish_post.finish(f"❌ {shown}")
    w = wishes.get(int(info))
    await _broadcast(w)
    from changri.core import letters
    paid = letters.paid_note(me["id"], "wish")
    await wish_post.finish(wishes.post_ok_text(w) + (f"\n{paid}" if paid else "") + season.prep_note(tr("心愿")))


def _split(text: str, me_id: int) -> tuple[str, str, str]:
    """「花园 1400-1500 一起散步」→ (时间, 地点, 内容)，没写的是空串。以前时间写在最前面的「1400-1500 花园 一起散步」也认。
    时间只在地点后面紧跟着的那个词里找：内容里也可能写着钟点。"""
    p = join_time_range(text).split(None, 2)
    if p[0] == datepick.TIME_HOLDER or datepick.timeish(p[0]):
        return (p + ["", ""])[0], (p + ["", ""])[1], (p + ["", ""])[2]
    place = next((x for x in sorted(datepick.places_for(me_id), key=len, reverse=True) if text == x or text.startswith(x + " ")), text.split()[0])
    rest = join_time_range(text[len(place):].strip()).split(None, 1)
    if not rest or not datepick.timeish(rest[0]):
        return "", place, " ".join(rest)
    return rest[0], place, rest[1] if len(rest) > 1 else ""


async def _place_card(me) -> None:
    """挂心愿第一步：选地点（core/datepick.places_for：「地点」扩展开着、录了地点；上锁的要有钥匙）。
    没有预设地点就给用法和一个「填入输入框」。按钮都只填不发：后面还要写内容。"""
    ps = datepick.places_for(me["id"])
    head = tr(USAGE).format(t=storycal.example_time())
    if not ps:
        await reply_buttons(wish_post, head, [Btn("填入输入框", f"挂{tr('心愿')} ", enter=False)], per_row=1)
        await wish_post.finish()
    btns = [Btn(x, f"挂{tr('心愿')} {x} ", enter=False) for x in ps[:datepick.capacity(0 if datepick.only_preset() else 1)]]
    if not datepick.only_preset():
        btns.append(Btn("别的地方", f"挂{tr('心愿')} ", enter=False, style="secondary"))
    await reply_buttons(wish_post, f"挂{tr('心愿')} · 选地点\n点地点会填进输入框，先别急着发，后面接着写时间和内容（想署名就再加「| 昵称」）\n\n" + head,
                        btns, per_row=4)
    await wish_post.finish()


def _wish_buttons(ws, me_id: int | None) -> list:
    """自己挂的给「撤」，别人的给「摘」；摘了会撞自己时间线的标「有约」。都只填进输入框：摘会马上开房间、通知对方，撤了就没了，让玩家自己按发送。"""
    out = []
    for w in ws:
        if me_id and w["poster_id"] == me_id:
            out.append(Btn(f"撤 #{w['id']}", f"撤{tr('心愿')} {w['id']}", enter=False, style="secondary"))
        elif me_id and wishes.taker_busy(w, me_id):
            out.append(Btn(f"#{w['id']} 有约", f"摘{tr('心愿')} {w['id']}", enter=False, style="secondary"))
        else:
            out.append(Btn(f"摘 #{w['id']}", f"摘{tr('心愿')} {w['id']}", enter=False))
    return out


@wish_list.handle()
async def _(bot: Bot, event: GroupMessageCreateEvent):
    ws = wishes.list_open()
    if not ws:
        await wish_list.finish(f"当前没有漂浮的{tr('心愿')}。")
    me = _me(bot, event)
    # 只有在自己的个人群里才标「你挂的」：在大家都在的群里标出来，谁挂的就露馅了
    me_id = me["id"] if me and roles.is_own_group(me["id"], bot.self_id, event.group_openid) else None
    btns = _wish_buttons(ws, me_id)
    tips = ["点「摘」会把指令填进输入框，确认后再发"]
    if any(b.label.endswith("有约") for b in btns):
        tips.append("标「有约」的：那个时段你已经有安排了，摘不了")
    if any(b.label.startswith("撤") for b in btns):
        tips.append("「撤」是你自己挂的")
    await reply_buttons(wish_list, f"📜 当前{tr('心愿')}\n\n" + "\n\n".join(wishes.block(w, mine=w["poster_id"] == me_id) for w in ws) + "\n\n" + "\n".join(tips),
                        btns, per_row=4)
    await wish_list.finish()


@wish_take.handle()
async def _(bot: Bot, event: GroupMessageCreateEvent, args=CommandArg()):
    me = _me(bot, event)
    if not me:
        await wish_take.finish(NEED_ROLE)
    n = wishes.parse_id(args.extract_plain_text())
    if not n:
        await finish_usage(wish_take, f"用法：摘{tr('心愿')} 编号，例：摘{tr('心愿')} 3（编号在「看{tr('心愿')}」里）\n发「看{tr('心愿')}」可以点着摘", f"摘{tr('心愿')} ")
    ok, info, room_id = wishes.take(n, me["id"])
    if not ok:
        await wish_take.finish(f"❌ {_own_clash(bot, event, me, info)}")
    if not await settle_wish_room(n, room_id):
        await wish_take.finish(f"❌ {NO_GROUP_TEXT.format(kind=tr('心愿'))}")
    w, room = wishes.get(n), rooms.get(room_id)
    await _push(w["poster_id"], f"🌠 你的{tr('心愿')} #{n} 被 {me['name']} 摘走了！")
    await _invite(w["poster_id"], room, fix=(f"💌 {tr('心愿')}", f"💌 {tr('心愿')}{tr('约会')}"))
    await _announce_in_room(room_id)
    where = "" if rooms.real_gid(room) else f"\n{_group_line(room)}"
    await finish_with_gid(wish_take, f"✅ 你摘了{tr('心愿')} #{n}，对方已收到通知。\n{_slot(room)}{where}\n房间号 R{room_id}" + _qq_hint(me["id"], room), room)


@wish_back.handle()
async def _(bot: Bot, event: GroupMessageCreateEvent, args=CommandArg()):
    me = _me(bot, event)
    if not me:
        await wish_back.finish(NEED_ROLE)
    n = wishes.parse_id(args.extract_plain_text())
    if not n:                                   # 不带编号：列出自己挂着的（照老系统）
        mine = wishes.list_open(me["id"])
        if not mine:
            await wish_back.finish(f"你现在没有挂着的{tr('心愿')}。")
        await reply_buttons(wish_back, f"📜 你挂着的{tr('心愿')}\n\n" + "\n\n".join(wishes.block(w, mine=True) for w in mine) + "\n\n点「撤」把指令填进输入框，确认后再发",
                            _wish_buttons(mine, me["id"]), per_row=4)
        await wish_back.finish()
    ok, why = wishes.withdraw(n, me["id"])
    await wish_back.finish(f"✅ {tr('心愿')} #{n} 已撤回。" if ok else f"❌ {why}")


