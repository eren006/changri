"""扩展：关系线（拉线、确认、撤回、查看、统计）。"""
import nonebot
from nonebot import logger, on_command
from nonebot.adapters.qq import Bot, GroupMessageCreateEvent
from nonebot.matcher import current_bot
from nonebot.params import CommandArg

from changri.core import outbound
from changri.core.qqsend import IMG, finish_usage, make_send, reply_buttons, reply_long, reply_parts, send_card  # noqa: E402
from changri.core.buttons import Btn
from changri.core import admins, charprofile, messaging, relations, roles, season, sendmsg
from changri.core.db import get_config, get_int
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


# ================= 关系线 =================

async def _notify(bot: Bot, role_id: int, text: str, buttons=None) -> bool:
    ok, _ = await messaging.push_to_role(role_id, text, _send_fn(), buttons=buttons)
    return ok


add_rel = _cmd("拉线")


@add_rel.handle()
async def _(bot: Bot, event: GroupMessageCreateEvent, args=CommandArg()):
    me = _me(event)
    if not me:
        await add_rel.finish("你还没有角色。在你的个人群里发「创建新角色 名字」就能创建。")
    raw = args.extract_plain_text().strip()
    parts = raw.split(None, 1)
    if not raw and relations.enabled() and not relations.closed_note():   # 只发「拉线」：选人卡片，点名字填好「拉线 名字 」
        from changri.core import datepick
        await send_card(add_rel, *datepick.cmd_card("拉线 · 选一个人", "点名字会填进输入框，后面接着写这一段", me["id"], "拉线",
                                                        "拉线 对方名 内容\n例：拉线 张三 那天在花园里，你递给我一把伞……"))
    if len(parts) != 2:
        await finish_usage(add_rel, "格式：拉线 对方名 内容\n例：拉线 张三 那天在花园里，你递给我一把伞……", f"拉线 {parts[0]} " if parts else "拉线 ")
    target = roles.get_role_by_name(parts[0])
    if not target:
        await finish_unknown(add_rel, event, [parts[0]], f"❌ 找不到叫「{parts[0]}」的角色。")
    ok, hint = relations.add_detail(me["id"], target["id"], target["name"], parts[1].strip())
    if not ok:
        await add_rel.finish(hint)
    new_line, _, stat = hint.partition("\n") if hint.startswith("✨") else ("", "", hint)
    plain, md, btns = relations.notice(me["id"], target["id"], me["name"], parts[1].strip())
    delivered, gid, bid, mid = await messaging.push_to_role_ex(target["id"], plain, _send_fn(), buttons=btns, md=md)
    head = (new_line + "\n") if new_line else ""
    if delivered:
        relations.mark_told(me["id"], target["id"], parts[1].strip(), bid, gid, mid)
        await add_rel.finish(f"{head}✅ 已经发给「{target['name']}」了。\n{stat}")
    await add_rel.finish(f"{head}✅ 记下了。不过「{target['name']}」还没有能收消息的个人群，TA 暂时收不到提醒。\n{stat}")


def _tally(rel, role) -> str:
    """确认时附上的盘点（一共几段几字、收消息的这个人写了几段几字），带结尾换行；没写过内容是空串。"""
    got = relations.tally(rel["id"], role["id"])
    return got + "\n" if got else ""


confirm_rel = _cmd("确认关系线")


@confirm_rel.handle()
async def _(bot: Bot, event: GroupMessageCreateEvent, args=CommandArg()):
    me = _me(event)
    if why := relations.closed_note():
        await confirm_rel.finish("🔒 " + why)
    parts = _name_args(args)
    target = roles.get_role_by_name(parts[0]) if parts else None
    rel = relations.get_rel(me["id"], target["id"]) if me and target else None
    if not rel or not relations.confirm(me["id"], target["id"]):
        await confirm_rel.finish(f"你和「{parts[0]}」之间还没有关系线。" if parts else "用法：确认关系线 对方名")
    if not rel["confirmed"]:                       # 第一次标完成才告诉对方，重复确认不再打扰
        await _notify(bot, target["id"], f"✅ 「{me['name']}」把你们的关系线标成完成了。\n{_tally(rel, target)}（发「查看关系线 {me['name']}」看全部）",
                      buttons=[Btn("看全部", f"查看关系线 {me['name']}", style="secondary")])
    from changri.core import kickoff
    if more := kickoff.next_batch(me["id"]):       # 开始前的提醒：这一批都确认了，出下一批
        await confirm_rel.send(f"✅ 你和「{target['name']}」的关系线标成完成了，已经告诉「{target['name']}」。\n{_tally(rel, me)}".rstrip())
        plain, md, btns = more
        await reply_buttons(confirm_rel, plain, btns, per_row=2, plain=plain, md=md)
        await confirm_rel.finish()
    await confirm_rel.finish(((f"✅ 你和「{target['name']}」的关系线标成完成了，已经告诉「{target['name']}」。" if not rel["confirmed"]
                               else f"✅ 你和「{target['name']}」的关系线已经是完成的了。") + f"\n{_tally(rel, me)}").rstrip())


withdraw_rel = _cmd("撤回关系")


@withdraw_rel.handle()
async def _(bot: Bot, event: GroupMessageCreateEvent, args=CommandArg()):
    me = _me(event)
    if why := relations.closed_note():
        await withdraw_rel.finish("🔒 " + why)
    parts = args.extract_plain_text().strip().split(None, 1)
    if not me or len(parts) != 2:
        await withdraw_rel.finish("格式：撤回关系 对方名 编号\n例：撤回关系 张三 2（编号在「查看关系线 张三」里，你写的每段前面有）\n也可以把要撤回的那段原文整段贴上。")
    target = roles.get_role_by_name(parts[0])
    if not target:
        await finish_unknown(withdraw_rel, event, [parts[0]], f"❌ 找不到叫「{parts[0]}」的角色。")
    n = parse_id(parts[1])                     # 后面只有数字（全角也算）= 编号；按原文撤回的内容不会只是数字（拉线时就不收纯数字）
    if n is not None:
        res, total = relations.withdraw_nth(me["id"], target["id"], n)
        if res is None:
            await withdraw_rel.finish(f"你在和「{target['name']}」的关系线上写了 {total} 段，没有第 {n} 段。" if total
                                      else f"你还没在和「{target['name']}」的关系线上写过，没有能撤回的。")
    else:
        res = relations.withdraw(me["id"], target["id"], parts[1].strip())
    if res == "":
        await withdraw_rel.finish(f"你还没给「{target['name']}」写过关系线，没有能撤回的。")
    if res is None:
        await withdraw_rel.finish(f"没找到你写过的这段：「{parts[1].strip()}」\n也可以按编号撤回：撤回关系 {target['name']} 2（编号在「查看关系线 {target['name']}」里）。")
    await _notify(bot, target["id"], f"🗑️ 「{me['name']}」撤回了关系线上的一段。")   # 不带原文：撤回多半是写错了，不该再给对方看一遍
    note = await sendmsg.recall_rel(res, target["id"], target["name"])          # 当时发到对方群里的那条也撤掉
    await withdraw_rel.finish(f"✅ 关系线里撤回了这段：\n\"{res['text']}\"" + (f"\n\n{note}" if note else ""))


view_rel = _cmd("查看关系线", {"看关系线"})


@view_rel.handle()
async def _(bot: Bot, event: GroupMessageCreateEvent, args=CommandArg()):
    me = _me(event)
    if not me:
        await view_rel.finish("你还没有角色。在你的个人群里发「创建新角色 名字」就能创建。")
    parts = _name_args(args)
    if parts:
        target = roles.get_role_by_name(parts[0])
        rel = relations.get_rel(me["id"], target["id"]) if target else None
        if not rel:
            await view_rel.finish(f"你和「{parts[0]}」之间还没有关系线。")
        ds = relations.details(rel["id"])
        if not ds and not rel["opening"]:
            await view_rel.finish(f"你和「{target['name']}」的关系线还没写内容。")
        count = relations.tally(rel["id"], me["id"])
        mine_no, k = {}, 0                       # 自己写的段标上编号（只数自己的），撤回时用「撤回关系 名字 编号」
        for d in ds:
            if d["from_role_id"] == me["id"]:
                k += 1
                mine_no[d["id"]] = k
        opening = [("管理员写的开头", rel["opening"])] if rel["opening"] else []
        text = (f"📖 你和「{target['name']}」的关系线\n" + (count + "\n" if count else "")
                + "".join(f"\n【{who}】\n{t}\n" for who, t in opening)
                + "\n".join(f"\n【{d['from_name']}】" + (f" #{mine_no[d['id']]}" if d["id"] in mine_no else "") + f"\n{d['text']}" for d in ds))
        if mine_no:
            text += f"\n\n想撤回自己写的一段：撤回关系 {target['name']} 编号（# 后面的数字）"
        from changri.core import recapmd
        raw = args.extract_plain_text().replace(parts[0], "", 1)
        _, as_img, page = recapmd.parse_arg(raw)
        if as_img:
            await reply_long(view_rel, IMG + text)
            await view_rel.finish()
        from changri.core.dicecard import md_escape
        segs = [("", f"## 我和{md_escape(target['name'])}\n关系线  \n" + count.replace("\n", "  \n"))]
        segs += [(who, recapmd.body_md(t)) for who, t in opening]
        segs += [(d["from_name"] + (f" #{mine_no[d['id']]}" if d["id"] in mine_no else ""), recapmd.body_md(d["text"])) for d in ds]
        tail = f"长图：查看关系线 {target['name']} 图片"
        segs.append(("", "***\n" + md_escape(tail + (f"\n撤回自己写的一段：撤回关系 {target['name']} 编号（# 后面的数字）" if mine_no else "")).replace("\n", "  \n")))
        # 最后一条下面跟一条挂按钮：「接着写」把「拉线 名字 」填进输入框；截止锁上了就只给回列表
        btns = [] if relations.closed_note() else [Btn("接着写", f"拉线 {target['name']} ", enter=False)]
        btns.append(Btn("回列表", "查看关系线", style="secondary"))
        btns.append(Btn("图片", f"查看关系线 {target['name']} 图片", style="secondary"))
        packed = recapmd.pack(segs)
        start = min(max(1, page), len(packed)) - 1

        async def plain_text():                  # 机器人没有 Markdown 权限：照旧发文字 / 长图
            await reply_long(view_rel, text)
        await reply_parts(view_rel, bot, event.group_openid, packed[start:], btns, text, f"查看关系线 {target['name']} 图片",
                          lambda i: f"查看关系线 {target['name']} 第{start + i + 1}页", plain_text)
        await view_rel.finish()
    items = relations.list_for(me["id"])
    max_rel = get_int("max_relationships_per_user", 20)
    max_total = get_int("max_relationships_total", 0)
    reply = f"📚 「{me['name']}」的关系线列表：\n"
    if not items:
        await view_rel.finish(reply + "（暂无任何记录）")
    split = get_int("forward_split_threshold", 4000)
    pending = 0
    for it in items:
        tag = "【管理员加的】" if it["extra"] else "【发起】" if it["mine"] else "【收到】"
        chars = f"⚠️{it['chars']}字·将拆分" if it["chars"] > split else f"{it['chars']}字"
        pending += bool(it["pending"])
        reply += f"{'✅' if it['confirmed'] else '⏳'} {tag} 与「{it['other_name']}」({it['count']}条 | {chars}){' 🔴待回' if it['pending'] else ''}\n"
    if pending:
        reply += f"\n🔴 待回复：{pending} 条（对方发了新细节，轮到你回复）"
    started, total, free = relations.quota_used(items)
    reply += f"\n📊 额度占用：发起 {started}/{max_rel}"
    if max_total > 0:
        reply += f"　总数 {total}/{max_total}（发起+收到）"
    if free:
        reply += f"　另有 {free} 条不占名额"
    reply += "\n💡 输入「查看关系线 名字」查看细节"
    await reply_buttons(view_rel, reply, [Btn(charprofile.btn_name_of(it["other_name"]), f"查看关系线 {it['other_name']}") for it in items], per_row=3)
    await view_rel.finish()


rel_stats = _cmd("关系线统计")


@rel_stats.handle()
async def _(event: GroupMessageCreateEvent):
    if not admins.is_admin(_bid(), _sender(event)):
        await rel_stats.finish(_admin_only("关系线统计"))
    rows = relations.stats()
    if not rows:
        await rel_stats.finish("📭 现在还没有人拉过关系线")
    await rel_stats.finish("📊 关系线数量\n" + "\n".join(f"{r['name']}：{r['n']}" for r in rows[:50]))


# ---------- 往「我的待回」里登记 ----------
from changri.core import pending  # noqa: E402


def _pending_rels(role) -> list[str]:
    if not relations.enabled():
        return []
    from changri.core.overview import fmt_wait
    waits = {x["rel_id"]: x for x in relations.waiting_lines()}
    out = []
    for r in relations.list_for(role["id"]):
        if r["pending"]:
            w = waits.get(r["rel_id"])
            since = f"，已经等了 {fmt_wait(w['hours'] * 3600)}" if w else ""
            out.append((f"rel:{r['rel_id']}:{r['count']}", f"🔗 关系线：「{r['other_name']}」回了你，轮到你回{since}（查看关系线 {r['other_name']}）",
                        {"title": f"和「{r['other_name']}」的关系线", "tag": "轮到你", "tone": "live", "goto": "rel", "other": r["other_name"], "face": r["other_name"],
                         "note": f"对方回了你 {fmt_wait(w['hours'] * 3600)}了" if w else "对方回了你"}))
    return out


pending.register("关系线", _pending_rels)


# ================= 公知 / 二表 =================

import io  # noqa: E402

from nonebot.adapters.qq import MessageSegment  # noqa: E402

from changri.core.qqsend import download_images  # noqa: E402
from changri.core import sheets  # noqa: E402


PAGE_STEP = 4200          # 一张图最高多少（再高 QQ 里看不清）
PAGE_SLACK = 600          # 最后一段只多出这么点就不再单切一张
MAX_SENDS = 5             # 被动回复同一条消息最多 5 次


def _render_one(sh: dict, kind: str) -> bytes:
    import time as _t
    from changri.core.render import sheet_image
    imgs = [b for b in (sheets.image_bytes(n) for n in sh["images"]) if b]
    label = sheets.KINDS[kind]
    return sheet_image.render(f"{_who(sh)} 的{label}", f"更新于 {_t.strftime('%m-%d %H:%M', _t.localtime(sh['updated_ts']))}",
                              sh["text"], [b[0] for b in imgs])


def _who(sh: dict) -> str:
    """表上写的名字：NPC 后面标「（NPC）」，列一串人时分得出谁是 NPC（作者 2026-12-08 要的）。"""
    return f"{sh['name']}（NPC）" if "is_npc" in sh.keys() and sh["is_npc"] else sh["name"]     # sh 可能是 dict，也可能是库里的一行


PER_PAGE = MAX_SENDS - 1   # 一页发 4 张图，第 5 次留给「发『查看公知 第2页』看下一页」


def _pages(many: list[dict], kind: str, skip: int = 0, count: int = PER_PAGE) -> tuple[list[bytes], bool]:
    """把一串人的表排成一张张图（每张不超过一屏高）：人短就几个人拼一张，一个人太长就切成几张。
    只返回第 skip+1 到 skip+count 张，和「后面还有没有」。前面的照样要画一遍才知道怎么排，但画完就丢，不留在内存里；
    要的这几张凑齐、确认后面还有，就停，不再往后画。
    以前是全员先拼成一整张再切、只发前几段：20 个人填满时内存涨 1.5 GB，后面的人画了也发不出去。
    很慢（每人约 0.2 秒），要在线程里调。"""
    from PIL import Image
    out: list[bytes] = []
    n = 0                                     # 已经排好的张数
    cur: list = []

    def emit(parts: list) -> None:
        nonlocal n
        if skip <= n < skip + count:          # 只有要发的这几张才真的拼、编码
            w = max(i.width for i in parts)
            img = Image.new("RGB", (w, sum(i.height for i in parts)), "white")
            y = 0
            for i in parts:
                img.paste(i, ((w - i.width) // 2, y))
                y += i.height
            buf = io.BytesIO()
            img.save(buf, "PNG")
            out.append(buf.getvalue())
        n += 1

    for x in many:
        if n >= skip + count:                 # 要的都齐了，后面还有人
            return out, True
        im = Image.open(io.BytesIO(_render_one(x, kind))).convert("RGB")
        if im.height > PAGE_STEP + PAGE_SLACK:                 # 一个人就超过一屏：当前这张先出，他单独切几张
            if cur:
                emit(cur)
                cur = []
            tops = list(range(0, im.height, PAGE_STEP))
            for k, top in enumerate(tops):
                if n >= skip + count:
                    return out, True
                emit([im.crop((0, top, im.width, min(im.height, top + PAGE_STEP)))])
            continue
        if cur and sum(i.height for i in cur) + im.height > PAGE_STEP + PAGE_SLACK:
            emit(cur)
            cur = []
            if n >= skip + count:
                return out, True
        cur.append(im)
    if cur:
        if n >= skip + count:
            return out, True
        emit(cur)
    return out, False


async def _show(matcher, sh: dict | list, kind: str, page: int = 1, again: str = "") -> None:
    """sh 是一个人的一份，或者一串（全员）。按页发：一页 4 张图，后面还有就提示发「{again} 第N页」，谁都不省略。
    画图放到线程里，不卡住机器人。"""
    import asyncio
    label = sheets.KINDS[kind]
    many = sh if isinstance(sh, list) else [sh]
    page = max(1, page)
    try:
        parts, more = await asyncio.to_thread(_pages, many, kind, (page - 1) * PER_PAGE, PER_PAGE)
        if not parts:
            await matcher.send(f"没有第 {page} 页了。" + (f"发「{again}」从头看。" if again else ""))
            return
        for part in parts:
            await matcher.send(MessageSegment.file_image(part))
        if more:
            await matcher.send(f"第 {page} 页。还有，发「{again} 第{page + 1}页」接着看。")
    except Exception as e:  # noqa: BLE001
        logger.warning(f"[{label}] 画图或发图失败，改发文字：{e}")
        await matcher.send("\n\n".join(f"【{_who(x)} 的{label}】\n{x['text'] or '（只有图片，图片没发出来）'}" for x in many))


def _segs(sh: dict, kind: str, others: bool = False) -> list[tuple[str, str]]:
    """一个人的公知 / 二表排成段。others：和别人的放在一起发，图不跟着发，写一句怎么看。"""
    from changri.core import recapmd
    from changri.core.dicecard import md_escape
    label = sheets.KINDS[kind]
    body = recapmd.body_md(sh["text"]) if sh["text"] else "（只有图片）"
    note = f"\n\n🖼 {len(sh['images'])} 张图：查看{label} {md_escape(sh['name'])}" if others and sh["images"] else ""
    title = md_escape(_who(sh)) + ("" if others else f" · {label}")
    return [("", f"## {title}\n\n{body}{note}")]       # 一个人的是一段，不拆开


def _pack_people(many: list, kind: str) -> list:
    """一串人的：开头写共几位，人和人之间一条横线（每条消息的第一个人前面不画）。作者 2026-11-30 选的排法。"""
    from changri.core import recapmd
    packed = recapmd.pack([s for x in many for s in _segs(x, kind, True)], recapmd.PART - 200)      # 留出横线和开头的字数
    out = [[(n, ("***\n\n" if i else "") + b) for i, (n, b) in enumerate(part)] for part in packed]
    out[0].insert(0, ("", f"📜 {sheets.KINDS[kind]} · 共 {len(many)} 位"))
    return out


IMG_LEFT = 3               # 文字占一两条，后面最多再发 3 张图，留一次说「还有」


async def _show_text(matcher, bot, event, sh: dict | list, kind: str, page: int, again: str) -> None:
    """文字版：一串人的按人装进几条；一个人的文字发完，他交的图另外拼成图跟在后面。
    只交了图的直接发图。机器人没有 Markdown 权限的，照旧发长图。page：一串人的，从第几条接着发。"""
    import asyncio
    from changri.core import recapmd
    many = sh if isinstance(sh, list) else [sh]
    single = not isinstance(sh, list)
    if single and not sh["text"]:
        await _show(matcher, sh, kind, 1, again + " 图片")
        return

    rejected = False

    async def as_image():
        nonlocal rejected
        rejected = True
        await _show(matcher, sh, kind, 1, again + " 图片")
    packed = recapmd.pack(_segs(sh, kind)) if single else _pack_people(many, kind)
    start = min(max(1, page), len(packed)) - 1
    done = await reply_parts(matcher, bot, event.group_openid, packed[start:], [Btn("图片", again + " 图片", style="secondary")], "", again + " 图片",
                             (lambda i: f"{again} 第{start + i + 1}页") if not single else None, as_image)
    if not (single and done and sh["images"]) or rejected:
        return
    try:
        imgs, more = await asyncio.to_thread(_pages, [{**sh, "text": ""}], kind, 0, IMG_LEFT)
        for png in imgs:
            await matcher.send(MessageSegment.file_image(png))
        if more:
            await matcher.send(f"图没发完，发「{again} 图片」看全部。")
    except Exception as e:  # noqa: BLE001
        logger.warning(f"[{sheets.KINDS[kind]}] 图没发出去：{e}")
        await matcher.send(f"图没发出来，发「{again} 图片」再试。")


async def _tell_group(which: str, text: str, images: list[str] | None = None, more: str = "") -> None:
    """往公告群（announce）或后台群（backstage，带内容给管理员备份）发一条普通消息。
    没设那个群就不发——后台群不能退回公告群，二表内容不能让大家看到。
    一律发文字、不画成图：先发 Markdown（一条能放很多字），发不了 Markdown 退回纯文字；
    玩家交的图（images 是 sheets 里的文件名）跟在后面一张张单独发（作者 2026-12-07 定）。
    more：太长没发完 / 图没发出去时告诉管理员去哪看全的。"""
    from changri.core import announce
    from changri.core.qqsend import send_images_to_group, send_md_to_group
    a = announce.get_announce() if which == "announce" else announce.get_backstage()
    bot = nonebot.get_bots().get(a[0]) if a else None
    if bot is None:
        return
    try:
        await send_md_to_group(bot, a[1], text, cut_note=more)
    except Exception as e:  # noqa: BLE001
        logger.warning(f"[公知/二表] {which} 群发不出去：{e}")
        return
    pics = [b[0] for b in (sheets.image_bytes(n) for n in images or []) if b]
    if not pics:
        return
    got = await send_images_to_group(bot, a[1], pics)
    if got < len(pics):
        try:
            await outbound.official(bot, group_openid=a[1], message=f"有 {len(pics) - got} 张图没发出来" + (f"，{more}" if more else "") + "。")
        except Exception as e:  # noqa: BLE001
            logger.warning(f"[公知/二表] {which} 群补一句没发出去：{e}")


def _make_submit(kind: str):
    label = sheets.KINDS[kind]
    cmd = _cmd("提交" + label)

    @cmd.handle()
    async def _(bot: Bot, event: GroupMessageCreateEvent, args=CommandArg()):
        me = _me(event)
        if not me:
            await cmd.finish(NEED_ROLE)
        if not sheets.enabled(kind):              # 后台把这一项关了
            await cmd.finish(f"🔒 {label}现在关着，暂时不能提交或修改。已经交的照样能看（发「查看{label}」）。")
        if sheets.closed(kind):                   # 过了公知截止时间：不收也不改（管理员在后台能改文字）
            from changri.core import deadlines
            await cmd.finish(f"🔒 {label}已于 {deadlines.label(kind)} 截止，不能再提交或修改了。要改请找管理员。")
        text = args.extract_plain_text().strip()
        text_only = kind == "gongzhi" and get_config("gongzhi_text_only", "0") == "1"
        images = [] if text_only else await download_images(args, limit=sheets.IMG_MAX)   # 只收文字：图连下都不下，不存服务器
        dropped = text_only and any(getattr(seg, "type", "") == "image" for seg in args)
        if text_only and not text:
            await finish_usage(cmd, f"❌ 没有内容：这里的{label}只收文字，图片不收。请在指令后面写文字。", f"提交{label} ")
        first = sheets.get(me["id"], kind) is None
        ok, info = sheets.submit(me["id"], kind, text, images)
        if not ok:
            await finish_usage(cmd, f"❌ {info}\n用法：提交{label} 你的内容" + ("（只收文字，图片不收）" if text_only else "（可以同时发图片）") + "。重复提交会覆盖上一次。", f"提交{label} ")
        if first or kind == "gongzhi":            # 第一次交「已经上交」，公知再交「修改了公知」；二表重交不发
            who = _who(me)
            head = f"📮 {who} 已经上交{label}" if first else f"✏️ {who} 修改了{label}"
            await _tell_group("announce", head)                       # 公告群：只发这一句
            saved = (sheets.get(me["id"], kind) or {}).get("images") or []
            await _tell_group("backstage", head + (f"\n\n{text}" if text else "") +
                                  (f"\n\n（附 {len(saved)} 张图，在下面）" if saved else ""),
                              images=saved, more=f"发「查看{label} {me['name']}」看全的")
        extra = ""
        if kind == "gongzhi" and not sheets.public():
            from changri.core import deadlines
            dl = deadlines.label("gongzhi")
            extra = (f"；公知 {dl} 截止，截止前可以重复提交修改，截止后自动对所有人展示" if dl
                     else "；别人要等管理员开启「展示公知」才能看")
        await cmd.finish(f"✅ 「{me['name']}」的{label}已提交（{info}）。发「查看{label}」可以看{extra}。"
                         + ("\n（这里的公知只收文字，带的图片没有收。）" if dropped else ""))
    return cmd


def _make_view(kind: str):
    label = sheets.KINDS[kind]
    cmd = _cmd("查看" + label, {"看公知"} if kind == "gongzhi" else None)      # 「帮助」里的按钮叫「看公知」，照着打也要认

    @cmd.handle()
    async def _(bot: Bot, event: GroupMessageCreateEvent, args=CommandArg()):
        import re
        me = _me(event)
        name = args.extract_plain_text().strip()
        page = 1
        as_img = False
        if not roles.get_role_by_name(name) and (m := re.fullmatch(r"(.*?)\s*(?:图片|长图)(\s*第\s*\d{1,3}\s*页)?", name)):      # 「查看公知 名字 图片」「… 图片 第2页」：发长图
            as_img, name = True, (m.group(1) + (m.group(2) or "")).strip()
        if m := re.fullmatch(r"(.*?)\s*第\s*(\d{1,3})\s*页", name):     # 「查看公知 第2页」「查看公知 名字 第2页」：翻页
            name, page = m.group(1).strip(), int(m.group(2))
        again = f"查看{label}" + (f" {name}" if name else "")
        whole = name in ("全部", "合集") and kind == "gongzhi"           # 「查看公知 全部」：所有人的文字一次发完
        if whole:
            name = ""
        is_admin = admins.is_admin(_bid(), _sender(event)) if hasattr(admins, "is_admin") else False
        if kind == "gongzhi" and not name and (is_admin or sheets.public()):
            everyone = sheets.all_of(kind)       # 不带名字：看所有人的；带名字：只看这一个人
            if not everyone:
                await cmd.finish("还没有人提交公知。发「提交公知 内容」就能提交。")
            players = [x for x in everyone if not x.get("is_npc")]
            npcs = [x for x in everyone if x.get("is_npc")]
            everyone = players + npcs            # 长图也是玩家在前、NPC 在后
            if len(everyone) > 1 and page == 1 and not whole and not as_img:  # 能发按钮：列名字，点谁看谁（带他自己的图），不再拼一整张长图；玩家、NPC 分两条发
                groups = [(t, g) for t, g in (("玩家", players), ("NPC", npcs)) if g]
                sent = False
                for title, group in groups:
                    ok = await reply_buttons(
                        cmd, f"📜 公知 · {title}\n{len(group)} 位，点下面的名字查看（或发「查看公知 名字」）\n一次看全部：查看公知 全部",
                        [Btn(charprofile.btn_name_of(x["name"]), f"查看公知 {x['name']}") for x in group], per_row=3, fallback=False)
                    if not ok:
                        break
                    sent = True
                if sent:
                    await cmd.finish()
            if whole and not as_img:
                await _show_text(cmd, bot, event, everyone, kind, page, again)
            elif len(everyone) == 1 and not as_img:
                await _show_text(cmd, bot, event, everyone[0], kind, 1, again)
            else:
                await _show(cmd, everyone, kind, page, again + " 图片" if as_img else again)
            await cmd.finish()
        if whole and not name:
            await cmd.finish("🔒 公知暂未开放展示，只能看自己的（发「查看公知」）。")
        target = roles.get_role_by_name(name) if name else me
        if name and not target:
            await finish_unknown(cmd, event, [name], f"❌ 找不到角色「{name}」。")
        if not target:
            await cmd.finish(NEED_ROLE)
        mine = bool(me) and target["id"] == me["id"]
        allowed = mine or is_admin or (kind == "gongzhi" and sheets.public())
        if not allowed:
            await cmd.finish("🔒 公知暂未开放展示，只能看自己的（发「查看公知」）。" if kind == "gongzhi" else "🔒 二表只有本人和管理员能看。")
        sh = sheets.get(target["id"], kind)
        if not sh:
            await cmd.finish(f"「{target['name']}」还没有提交{label}。" + (f"发「提交{label} 内容」就能提交。" if mine else ""))
        if as_img or page > 1:
            await _show(cmd, sh, kind, page, again + " 图片" if as_img else again)
        else:
            await _show_text(cmd, bot, event, sh, kind, 1, again)
        await cmd.finish()
    return cmd


for _k in sheets.KINDS:
    _make_submit(_k)
    _make_view(_k)
