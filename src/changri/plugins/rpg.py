"""QQ 端物品与商城指令（官方扩展「物品与商城」；地点在 plugins/places.py，属性定义是常规功能）。部分规则改编自「长日将尽」CC BY-NC-SA 作品（联系 3052553938）。"""
from nonebot import logger, on_command
from nonebot.adapters.qq import Bot, GroupMessageCreateEvent, MessageSegment
from nonebot.params import CommandArg

from changri.core import specials
from changri.core import blocks, messaging, roles, rpg, rpgcard
from changri.core.buttons import Btn
from changri.core.qqsend import make_send, reply_buttons, reply_long
from changri.core.textutil import parse_id
from changri.core.namehint import finish_unknown

NEED_ROLE = "你还没有角色。在你的个人群里发「创建新角色 名字」就能创建。"


def _cmd(name: str, aliases=None):
    return on_command(name, aliases=aliases or set(), priority=10, block=True)


def _me(bot: Bot, event: GroupMessageCreateEvent):
    return roles.find_role_for_sender(bot.self_id, event.group_openid, event.author.member_openid)


bag = _cmd("背包", {"我的背包"})
shop = _cmd("商城", {"道具商城"})
buy = _cmd("购买")
use = _cmd("使用")
give = _cmd("赠送道具", {"赠送物品", "转账", "赠送货币"})
exchange = _cmd("兑换", {"兑换表"})
craft_cmd = _cmd("合成", {"合成表"})


async def _send_png(matcher, render, role_id: int) -> bool:
    """画一张图发出去；画不出来（比如服务器没装中文字体）返回 False，调用方退回文字。"""
    try:
        png = render(role_id)
        if png:
            await matcher.send(MessageSegment.file_image(png))
            return True
    except Exception as e:  # noqa: BLE001
        logger.warning(f"[背包] 画图失败，改发文字：{e}")
    return False


@bag.handle()
async def _(bot: Bot, event: GroupMessageCreateEvent, args=CommandArg()):
    me = _me(bot, event)
    if not me:
        await bag.finish(NEED_ROLE)
    raw = args.extract_plain_text().strip()
    if raw.startswith("详情 "):
        item = rpg.find_item(raw[3:].strip())
        if not item:
            await bag.finish("找不到这个物品。")
        effects = item["attr_effects"] or "{}"
        await bag.finish(f"📦 {item['code']} · {item['name']}\n类型：{'货币' if item['kind']=='currency' else '物品'}\n{specials.shown_desc(item['description']) or '（无描述）'}\n属性效果：{effects}")
    inv = rpg.inventory(me["id"])
    if not inv:
        await bag.finish(f"📦 {me['name']}的背包是空的。")
    if await _send_png(bag, rpgcard.render_bag, me["id"]):
        return
    lines = [f"📦 {me['name']}的背包"]
    for x in inv:
        use_text = f"（每件 {x['remaining_uses']} 次）" if x["remaining_uses"] >= 0 else ""
        lines.append(f"{x['item_code']} · {x['name']}×{x['count']}{use_text}")
        if x["kind"] != "currency" and (d := " ".join(specials.shown_desc(x["description"]).split())):
            lines.append(f"　　{d[:39] + '…' if len(d) > 40 else d}")
    await reply_long(bag, "\n".join(lines))


@shop.handle()
async def _():
    rows = rpg.listings()
    if not rows:
        await shop.finish("🏪 商城暂无上架物品。")
    # 购买按钮只填进输入框（后面可以补数量），玩家自己按发送
    await reply_buttons(shop, "🏪 商城\n" + "\n".join(
        f"{x['item_code']} · {x['name']} — {x['price']}{x['currency_name']}\n  {specials.shown_desc(x['description'])}" for x in rows) + "\n买东西发「购买 名字 数量」（数量可以不写）",
        [Btn(f"{x['name']}", f"购买 {x['name']} ", enter=False) for x in rows], per_row=3)
    await shop.finish()


@buy.handle()
async def _(bot: Bot, event: GroupMessageCreateEvent, args=CommandArg()):
    me = _me(bot, event)
    if not me:
        await buy.finish(NEED_ROLE)
    parts = args.extract_plain_text().strip().rsplit(maxsplit=1)
    has_count = len(parts) == 2 and parts[1].isdigit()
    count = int(parts[1]) if has_count else 1
    name = parts[0] if has_count else " ".join(parts)
    ok, text = rpg.buy(me["id"], name, count)
    await buy.finish(("✅ " if ok else "❌ ") + text)


@use.handle()
async def _(bot: Bot, event: GroupMessageCreateEvent, args=CommandArg()):
    me = _me(bot, event)
    if not me:
        await use.finish(NEED_ROLE)
    raw = args.extract_plain_text().strip()
    words = raw.split()
    if words:                                            # 特殊道具：使用 道具名 目标 [参数]（以前误放在「购买」里：使用用不了、购买反而用掉）
        from changri.core import specials
        it = rpg.find_item(words[0])
        if specials.is_special(it):
            ok, text = specials.use(me, it, words[1:])
            await use.finish(text if ok else "❌ " + text)
    parts = raw.rsplit(maxsplit=1)
    has_count = len(parts) == 2 and parts[1].isdigit()
    count = int(parts[1]) if has_count else 1
    name = parts[0] if has_count else " ".join(parts)
    ok, text = rpg.use_item(me["id"], name, count)
    await use.finish(("✅ " if ok else "❌ ") + text)


@give.handle()
async def _(bot: Bot, event: GroupMessageCreateEvent, args=CommandArg()):
    me = _me(bot, event)
    if not me:
        await give.finish(NEED_ROLE)
    parts = args.extract_plain_text().strip().split()
    if len(parts) < 2:
        await give.finish("用法：赠送道具 角色名 物品名或物品码 数量（数量可以不写）\n货币也一样，例：转账 小明 金币 50")
    target = roles.get_role_by_name(parts[0])
    if not target:
        await give.finish("找不到这个角色。")
    count = int(parts[-1]) if parts[-1].isdigit() else 1
    item = " ".join(parts[1:-1] if parts[-1].isdigit() else parts[1:])
    b = blocks.get_block(target["id"], me["id"])
    if b:                                                   # 对方拉黑了你：不转，非静默的告诉你
        await give.finish("❌ 赠送失败，请稍后再试。" if b["silent"] else f"❌ 「{target['name']}」已拒绝你的联系。")
    ok, text = rpg.give(me["id"], target["id"], item, count)
    if ok:
        await messaging.push_to_role(target["id"], f"📦 「{me['name']}」给你赠送了{item}×{count}，已放入背包。", make_send())
    await give.finish(("✅ " if ok else "❌ ") + text)


@exchange.handle()
async def _(bot: Bot, event: GroupMessageCreateEvent, args=CommandArg()):
    me = _me(bot, event)
    if not me:
        await exchange.finish(NEED_ROLE)
    parts = args.extract_plain_text().strip().split()
    rows = rpg.exchanges(True)
    if not parts:
        if not rows:
            await exchange.finish("🔁 现在没有可以兑换的东西。")
        await exchange.finish("🔁 兑换表\n" + "\n".join(f"{x['id']}. {x['from_name']}×{x['from_n']} → {x['to_name']}×{x['to_n']}" for x in rows)
                              + "\n用法：兑换 编号 次数（次数可以不写）")
    n = parse_id(parts[0])
    if not n:
        await exchange.finish("用法：兑换 编号 次数（次数可以不写），例：兑换 2（发「兑换」看编号）")
    times = int(parts[1]) if len(parts) > 1 and parts[1].isdigit() else 1
    ok, text = rpg.exchange(me["id"], n, times)
    await exchange.finish(("✅ " if ok else "❌ ") + text)


@craft_cmd.handle()
async def _(bot: Bot, event: GroupMessageCreateEvent, args=CommandArg()):
    me = _me(bot, event)
    if not me:
        await craft_cmd.finish(NEED_ROLE)
    parts = args.extract_plain_text().strip().split()
    if not parts:
        rows = rpg.recipes(True)
        if not rows:
            await craft_cmd.finish("⚗️ 现在没有可以合成的东西。")
        await craft_cmd.finish("⚗️ 合成表\n" + "\n".join(f"{x['id']}. {x['name']}：" + "＋".join(f"{m['name']}×{m['n']}" for m in x["mats"]) + f" → {x['out_name']}×{x['out_n']}" for x in rows)
                               + "\n用法：合成 编号或名字 次数（次数可以不写）")
    times = int(parts[1]) if len(parts) > 1 and parts[1].isdigit() else 1
    ok, text = rpg.craft(me["id"], parts[0], times)
    await craft_cmd.finish(("✅ " if ok else "❌ ") + text)


# ---------- 管理员在群里加减（作者 2026-12-10 要：恋综模式也跟长期群一样能 /调整 /发放；没注册过的道具直接建） ----------

import re  # noqa: E402

adj_cmd = _cmd("调整", {"加减", "管理调整"})
grant_cmd = _cmd("发放", {"批量发放"})
NOT_ADMIN = "❌ 这条指令只有管理员能用。"
EVERYONE = ("全员", "全体", "全部", "所有人", "大家")


def _is_admin(bot: Bot, event: GroupMessageCreateEvent) -> bool:
    from changri.core import admins
    return admins.is_admin(bot.self_id, event.author.member_openid)


def _currency() -> str:
    cur = [i["name"] for i in rpg.items() if i["kind"] == "currency"]
    return cur[0] if cur else "金币"


def _mentioned_roles(bot: Bot, event: GroupMessageCreateEvent) -> list:
    out = []
    for m in getattr(event, "mentions", None) or []:
        openid = getattr(m, "member_openid", "")
        if getattr(m, "bot", False) or getattr(m, "is_you", False) or not openid:
            continue
        r = roles.find_role_for_sender(bot.self_id, event.group_openid, openid)
        if r and r["id"] not in {x["id"] for x in out}:
            out.append(r)
    return out


def _created_note(created: list[str]) -> str:
    return (f"\n🆕 物品库里原来没有「{'」「'.join(created)}」，已经新建好了（没有属性效果，可以赠送）。"
            "想加说明或属性效果，去后台「物品与商城」改。") if created else ""


async def _tell(role_id: int, ops, out: list[str]) -> None:
    """告诉玩家本人（发到个人群）：管理员给了 / 扣了什么。"""
    gain = [f"{n}{'+' if o == '+' else ('-' if o == '-' else '=')}{v}" for n, o, v in ops]
    await messaging.push_to_role(role_id, "🎁 管理员调整了你的：" + "、".join(gain) + "\n现在：" + "；".join(out), make_send())


@adj_cmd.handle()
async def _(bot: Bot, event: GroupMessageCreateEvent, args=CommandArg()):
    from changri.core import longterm
    if not _is_admin(bot, event):
        await adj_cmd.finish(NOT_ADMIN)
    cur = _currency()
    text = args.extract_plain_text().strip()
    usage = (f"用法：/调整 角色名 {cur}+50 苹果+2 HP-10（也可以 @ 玩家）\n"
             f"写「=」是直接改成这个数：/调整 名字 {cur}=100\n"
             "物品库里的东西（货币也算）改背包，后台建过的属性改属性；"
             "都不是的当新道具，自动建好再发，不用先去后台注册（不带属性效果）。")
    picked = _mentioned_roles(bot, event)
    if picked:
        r, rest = picked[0], text
    else:
        name, _, rest = text.partition(" ")
        r = roles.get_role_by_name(name) if name else None
        if name and not r and longterm.parse_adjust(rest):
            await finish_unknown(adj_cmd, event, [name], f"❌ 找不到角色「{name}」。")
    ops = longterm.parse_adjust(rest)
    if not r or not ops:
        await adj_cmd.finish(usage)
    out, created = rpg.admin_adjust(r["id"], ops)
    await _tell(r["id"], ops, out)
    await reply_long(adj_cmd, f"✏️ 已调整「{r['name']}」：\n" + "\n".join(out) + _created_note(created))


@grant_cmd.handle()
async def _(bot: Bot, event: GroupMessageCreateEvent, args=CommandArg()):
    from changri.core import longterm, npc
    if not _is_admin(bot, event):
        await grant_cmd.finish(NOT_ADMIN)
    cur = _currency()
    text = args.extract_plain_text().strip()
    usage = (f"用法：/发放 全员 {cur}+50\n　　　/发放 阿青、小白 苹果+1 HP+5\n"
             "（也可以 @ 好几个人再写内容；跟 /调整 一样认货币、属性、物品，没注册过的道具自动新建）")
    ops = longterm.parse_adjust(text)
    targets = _mentioned_roles(bot, event)
    if not targets:
        first = longterm._ADJ.search(text.translate(longterm._FULL))
        who = (text[:first.start()] if first else text).strip()
        if who in EVERYONE:
            targets = [x for x in roles.list_all() if not npc.is_npc(x["id"])]
        else:
            names = [x for x in re.split(r"[、,，/\s]+", who) if x]
            found = [(n, roles.get_role_by_name(n)) for n in names]
            missing = [n for n, x in found if not x]
            if missing and ops:
                await finish_unknown(grant_cmd, event, missing, f"❌ 找不到角色：{'、'.join(missing)}。")
            targets = list({x["id"]: x for _, x in found if x}.values())
    if not targets or not ops:
        await grant_cmd.finish(usage)
    created_all, bad = [], []
    for t in targets:
        out, created = rpg.admin_adjust(t["id"], ops, "管理员在群里发放")
        created_all += created
        if not all("→" in x for x in out):
            bad.append(f"· {t['name']}：" + "；".join(out))
        await _tell(t["id"], ops, out)
    head = f"🎁 发放给 {len(targets)} 人：" + " ".join(f"{n}{o}{v}" for n, o, v in ops)
    await reply_long(grant_cmd, head + (f"\n有 {len(bad)} 人没全成：\n" + "\n".join(bad) if bad else "（全部成功）")
                     + _created_note(list(dict.fromkeys(created_all))))
