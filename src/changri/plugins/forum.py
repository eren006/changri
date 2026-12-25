"""论坛（官方扩展，可在「功能与设置」里开关，改了要重启）：发帖、回复、点赞点踩、查看、删帖删楼层。
规则和数据在 core/forum.py；主帖带图（core/forumimages.py，平时关着）先发文字再单独发图；后台管理页是 /forum。开放时段用设置里的 window_forum。"""
import asyncio
import re

import nonebot
from nonebot import on_command
from nonebot.adapters.qq import Bot, GroupMessageCreateEvent
from nonebot.matcher import Matcher
from nonebot.params import CommandArg

from changri.core import admins, announce, forum, forumimages, forumnotice, godmode, roles, windows
from changri.core.db import per_bot
from changri.core.buttons import Btn
from changri.core.dicecard import md_escape
from changri.core.qqsend import MessageSegment, _send_with_buttons, download_images, finish_usage, reply_buttons, send_images_to_group, send_to_group
from changri.core.textutil import parse_id

nonebot.require("nonebot_plugin_apscheduler")
from nonebot_plugin_apscheduler import scheduler  # noqa: E402

NEED_ROLE = "你还没有角色。在你的个人群里发「创建新角色 名字」就能创建。"
NOT_ADMIN = "❌ 这条指令只有管理员能用。"


def _cmd(name: str, aliases: set[str] | None = None):
    return on_command(name, aliases=aliases or set(), priority=10, block=True)


def _me(bot: Bot, event: GroupMessageCreateEvent):
    return roles.find_role_for_sender(bot.self_id, event.group_openid, event.author.member_openid)


def _is_admin(bot: Bot, event: GroupMessageCreateEvent) -> bool:
    return admins.is_admin(bot.self_id, event.author.member_openid)


def _blocked(me, *texts: str) -> str:
    """跟小手机论坛同一道闸：暂停短信礼物论坛、违禁词（以前群里发帖、回帖不查，小手机查，2026-12-02 补上）。"""
    from changri.core import phonegate
    if phonegate.msg_paused():
        return phonegate.PAUSE_MSG
    return "内容里有不能发送的词，请改一改再发。" if phonegate.blocked_hit(me["name"], "论坛", *texts) else ""


def _image_count(event) -> int:
    return sum(seg.type == "image" for seg in event.get_message())


async def _tell_announce(text: str, btns=None, md: str = "", images=()) -> int:
    """播新帖：只发戏群（作者 2026-12-02 定；没设戏群就不播）。
    btns：下面挂的按钮，有就整条发成 Markdown（几百字也一条发完）；发不了 Markdown 才退回图 / 文字。md：排好版的 Markdown。
    images：主帖的图，文字发出去以后再一张张单独发（作者 2026-12-22 定）。返回有几张没发出来。"""
    missed = 0
    for bot_id, gid in announce.broadcast_targets("forum"):
        bot = nonebot.get_bots().get(bot_id)
        if bot is None:
            continue
        try:
            if not (btns and await _send_with_buttons(bot, gid, text, btns, long_md=True, md=md) is not None):   # 一条 Markdown 装下全文 + 按钮
                await send_to_group(bot, gid, text)      # 没有按钮权限：长的画成图，短的发文字
        except Exception:  # noqa: BLE001 播报发不出去不影响发帖
            missed += len(images)                        # 文字都没发出去，光发图没头没尾
            continue
        if images:
            missed += len(images) - await send_images_to_group(bot, gid, list(images))
    return missed


SEP = "\n\n***\n\n"          # Markdown 分隔线


def _md(text: str) -> str:
    """玩家写的字放进 Markdown：去掉格式效果、保留换行。"""
    return "  \n".join(md_escape(x) for x in str(text).split("\n"))


def new_post_text(pid: int, sign: str, content: str) -> tuple[str, list, str]:
    """新帖播报：全文都放出来（以前只放前 40 个字，玩家得再发「查看帖子」才看得全，作者 2026-12-02 改），发成一条 Markdown，发不了 Markdown 才画成图。
    下面挂「点赞」「回复」「看评论」。群里发帖和小手机发帖共用。返回 (纯文字, 按钮, 排好版的 Markdown)。"""
    n3 = forum.pid(pid)
    return (f"📰 论坛新帖 #{n3}\n✍️ {sign}\n\n{content}",
            [Btn("点赞", f"点赞 {n3}"), Btn("回复", f"回帖 {n3} ", enter=False, style="secondary"),
             Btn("看评论", f"看帖 {n3}", style="secondary")],
            f"**📰 论坛新帖 #{n3}**  \n✍️ {_md(sign)}{SEP}{_md(content)}")


post_cmd = _cmd("发帖")
reply_cmd = _cmd("回复帖子", {"回帖"})                 # 短叫法（作者 2026-12-03 要）
up_cmd = _cmd("点赞")
down_cmd = _cmd("点踩")
up_floor = _cmd("点赞楼层")
down_floor = _cmd("点踩楼层")
view_cmd = _cmd("查看帖子", {"看帖", "看帖子"})
forum_cmd = on_command("论坛", priority=10, block=True, force_whitespace=True)   # 「论坛」「论坛 001」；「论坛好热闹」这种聊天不算指令


@post_cmd.handle()
async def _(bot: Bot, event: GroupMessageCreateEvent, args=CommandArg()):
    me = _me(bot, event)
    if not me:
        await post_cmd.finish(NEED_ROLE)
    t = args.extract_plain_text().strip()
    n_img = _image_count(event)
    if n_img and not forumimages.enabled():
        await post_cmd.finish(forumimages.OFF_MSG)
    if n_img > forumimages.MAX:
        await post_cmd.finish(forumimages.MANY_MSG)
    if not t and not n_img:
        await finish_usage(post_cmd, "用法：发帖 内容（用角色名署名）\n想换个署名：发帖 署名：路人甲 内容\n想让谁看到：内容里写「@角色名」，对方的个人群会收到提醒\n例：发帖 今天天气真好！\n　　发帖 署名：路人甲 今天天气真好！", "发帖 ")
    sign, content = forum.split_sign(t, me["name"])
    if not content and n_img:
        content = forumimages.ONLY_PIC
    if not content:
        await post_cmd.finish("帖子内容不能为空。")
    if len(content) > 1000:
        await post_cmd.finish("帖子太长了（最多 1000 字）。")
    closed = windows.check("forum") or godmode.check(me["id"], "forum") or forum.sign_problem(sign, me["id"]) or _blocked(me, sign, content)
    if closed:
        await post_cmd.finish(closed)
    pics = []
    if n_img:                                            # 当场下载（QQ 的图片链接会过期）；少一张都不发，免得玩家以为图带上了
        raw = await download_images(event.get_message(), limit=forumimages.MAX, max_bytes=forumimages.MAX_FILE)
        if len(raw) < n_img:
            await post_cmd.finish("⚠️ 有图片没收到，或者图片太大了，这个帖子没有发出去。过一会儿再发一次，还不行就换一张图。")
        pics, why = await asyncio.to_thread(forumimages.prepare, raw)      # 压图要一会儿，别卡住别人的消息
        if why:
            await post_cmd.finish(why)
    pid = forum.new_post(me["id"], sign, content, pics)
    missed = await _tell_announce(*new_post_text(pid, sign, content), images=[full for full, _ in pics])
    await post_cmd.finish(f"✅ 已发帖，贴号 {forum.pid(pid)}" + (f"，带了 {len(pics)} 张图" if pics else "") + "。"
                          + (f"\n有 {missed} 张图没能发到戏群里，发「看帖 {forum.pid(pid)}」可以再看一次。" if missed else ""))


@reply_cmd.handle()
async def _(bot: Bot, event: GroupMessageCreateEvent, args=CommandArg()):
    me = _me(bot, event)
    if not me:
        await reply_cmd.finish(NEED_ROLE)
    if _image_count(event):                              # 只有主帖能带图（作者 2026-12-22 定）；以前图悄悄丢掉、不告诉玩家
        await reply_cmd.finish(forumimages.REPLY_MSG)
    p = args.extract_plain_text().split(None, 1)
    n = forum.parse_post_ref(p[0]) if p else None
    if not n or len(p) < 2:
        await reply_cmd.finish("用法：回复帖子 贴号 内容\n例：回复帖子 001 你说得对！\n　　回复帖子 001 引用2 同意（引用1 = 引用主帖）\n　　回复帖子 001 署名：路人乙 我也觉得\n　　回复帖子 001 引用2 署名：路人乙 同意")
    rest = p[1].strip()
    quote = 0
    m = re.match(r"^引用(\d+)\s*(.*)$", rest, re.S)
    if m:
        quote, rest = int(m[1]), m[2].strip()
    sign, content = forum.split_sign(rest, me["name"])       # 引用时也能写署名（以前引用就只能用角色名，等于露了真名）
    if not content:
        await reply_cmd.finish("回复内容不能为空。")
    closed = windows.check("forum") or forum.sign_problem(sign, me["id"]) or _blocked(me, sign, content)      # 开放时段以前只管发帖、不管回帖（小手机两样都管）
    if closed:
        await reply_cmd.finish(closed)
    cut = len(content) > forum.MAX_LEN                    # 太长照发前 1000 字，但要说一声（作者 2026-12-03 定，以前悄悄剪掉）
    ok, why, floor = forum.new_reply(n, me["id"], sign, content[:forum.MAX_LEN], quote)
    if not ok:
        await reply_cmd.finish(f"❌ {why}")
    await reply_cmd.finish(f"✅ 已回复 {forum.pid(n)}，你在 {floor} 楼。" + (forum.CUT_NOTE if cut else ""))


async def _vote_post(matcher, bot, event, args, val: int):
    p = args.extract_plain_text().split()
    if len(p) >= 2 and parse_id(p[1]) and parse_id(p[1]) != 1:
        return await _vote_floor(matcher, bot, event, args, val)      # 「点赞 001 3」= 赞 3 楼（作者 2026-12-03，「点赞楼层」照样能用）
    me = _me(bot, event)
    if not me:
        await matcher.finish(NEED_ROLE)
    n = forum.parse_post_ref(p[0]) if p else None
    if not n or not forum.get_post(n):
        await matcher.finish("用法：点赞 贴号；赞某一楼：点赞 贴号 楼层，例：点赞 001 3（点踩同理）。")
    ok, why = forum.vote(f"p{n}", me["id"], val)
    up, down = forum.tally(f"p{n}")
    await matcher.finish(f"{'👍' if val > 0 else '👎'} 已记下。{forum.pid(n)}：👍{up} 👎{down}" if ok else why)


async def _vote_floor(matcher, bot, event, args, val: int):
    me = _me(bot, event)
    if not me:
        await matcher.finish(NEED_ROLE)
    p = args.extract_plain_text().split()
    n = forum.parse_post_ref(p[0]) if p else None
    floor = parse_id(p[1]) if len(p) >= 2 else None
    if not n or not floor:
        await matcher.finish("用法：点赞 贴号 楼层，例：点赞 001 3（点踩同理）。")
    if floor == 1:
        await matcher.finish("1 楼就是主帖，直接用「点赞 贴号」。")
    rid = forum.reply_id(n, floor)
    if not rid:
        await matcher.finish(f"{forum.pid(n)} 没有第 {floor} 楼。")
    ok, why = forum.vote(f"r{rid}", me["id"], val)
    up, down = forum.tally(f"r{rid}")
    await matcher.finish(f"{'👍' if val > 0 else '👎'} 已记下。{forum.pid(n)} {floor} 楼：👍{up} 👎{down}" if ok else why)


@up_cmd.handle()
async def _(bot: Bot, event: GroupMessageCreateEvent, args=CommandArg()):
    await _vote_post(up_cmd, bot, event, args, 1)


@down_cmd.handle()
async def _(bot: Bot, event: GroupMessageCreateEvent, args=CommandArg()):
    await _vote_post(down_cmd, bot, event, args, -1)


@up_floor.handle()
async def _(bot: Bot, event: GroupMessageCreateEvent, args=CommandArg()):
    await _vote_floor(up_floor, bot, event, args, 1)


@down_floor.handle()
async def _(bot: Bot, event: GroupMessageCreateEvent, args=CommandArg()):
    await _vote_floor(down_floor, bot, event, args, -1)


del_post = _cmd("删帖")
del_floor = _cmd("删楼层")


@del_post.handle()
async def _(bot: Bot, event: GroupMessageCreateEvent, args=CommandArg()):
    if not _is_admin(bot, event):
        await del_post.finish(NOT_ADMIN)
    n = forum.parse_post_ref(args.extract_plain_text())
    await del_post.finish(f"✅ 已删除帖子 {forum.pid(n)}（连同图、回复和点赞）。" if n and forum.delete_post(n) else "用法：删帖 贴号（没有这个帖子也会提示这条）。")


@del_floor.handle()
async def _(bot: Bot, event: GroupMessageCreateEvent, args=CommandArg()):
    if not _is_admin(bot, event):
        await del_floor.finish(NOT_ADMIN)
    p = args.extract_plain_text().split()
    n = forum.parse_post_ref(p[0]) if p else None
    if not n or len(p) < 2 or not parse_id(p[1]) or not forum.delete_floor(n, parse_id(p[1])):
        await del_floor.finish("用法：删楼层 贴号 楼层（1 楼是主帖，要删整帖用「删帖」）。")
    await del_floor.finish(f"✅ 已删除 {forum.pid(n)} 的 {p[1]} 楼（楼号保留，内容改成「该楼层已被删除」）。")


PAGE_CHARS = 1000         # 看帖一页最多这么多字：装得进一条 Markdown（qqsend.BTN_MD_MAX），不用画成图（作者 2026-12-03 要）
PAGE_FLOORS = 10
PAGE_RE = re.compile(r"第?\s*(\d+)\s*页")


def _floor(no: int, sign: str, ts: int, ref: str, quote: str, content: str) -> dict:
    up, down = forum.tally(ref)
    return {"no": no, "sign": sign, "when": forum.when(ts), "up": up, "down": down, "quote": quote, "content": content}


def _floor_text(f: dict) -> str:
    return (f"{f['no']}楼  {f['sign']}  {f['when']}  👍{f['up']} 👎{f['down']}"
            + (f"\n　　↳ 引用 {f['quote']}" if f["quote"] else "") + f"\n{f['content']}")


def _floor_md(f: dict) -> str:
    """一楼：楼号和署名加粗，时间和赞踩跟在后面；引用用引用块，跟正文分开。"""
    return (f"**{f['no']}楼 · {_md(f['sign'])}**　{f['when']}　👍{f['up']} 👎{f['down']}"
            + (f"\n\n> {md_escape(f['quote'])}\n\n" if f["quote"] else "  \n") + _md(f["content"]))


def thread_pages(p, rs) -> list[list[dict]]:
    """把一个帖子切成几页：第 1 页是主帖 + 后面的楼，每页不超过 PAGE_CHARS 字、PAGE_FLOORS 楼；一楼再长也至少放一楼。"""
    cur = [_floor(1, p["sign"], p["created_ts"], f"p{p['id']}", "", p["content"])]
    pages, size = [], len(_floor_text(cur[0]))
    for r in rs:
        f = _floor(r["floor"], r["sign"], r["created_ts"], f"r{r['id']}", r["quote"], r["content"])
        n = len(_floor_text(f))
        if cur and (size + n > PAGE_CHARS or len(cur) >= PAGE_FLOORS):
            pages.append(cur); cur, size = [], 0
        cur.append(f); size += n + 2
    pages.append(cur)
    return pages


@view_cmd.handle()
@forum_cmd.handle()
async def _(matcher: Matcher, args=CommandArg()):
    t = args.extract_plain_text().strip()
    m = PAGE_RE.search(t)
    page = int(m[1]) if m else 1
    t = (t[:m.start()] + t[m.end():]).strip() if m else t
    if not t:
        ps, pages = forum.list_page(page)
        if not ps:
            await matcher.finish("论坛还没有帖子。发「发帖 内容」来发第一帖吧。")
        page = min(max(1, page), pages)
        rows, pics = [], forumimages.ids_by_post([p["id"] for p in ps])
        for p in ps:
            snip = p["content"].replace("\n", " ")
            snip = snip[:30] + ("…" if len(snip) > 30 else "")
            last = f"最后回复 {forum.when(p['last_ts'])}" if p["n"] else f"发于 {forum.when(p['created_ts'])}"
            rows.append((forum.pid(p["id"]), p["sign"], snip, f"💬{p['n']}　👍{forum.tally('p%d' % p['id'])[0]}　" + (f"🖼{len(pics[p['id']])}　" if p["id"] in pics else "") + last))
        pg = f"（第 {page}/{pages} 页）" if pages > 1 else ""
        foot = "看某个帖子发「看帖 贴号」" + (f"，翻页发「看帖 第{page + 1}页」" if page < pages else "")
        text = f"📰 论坛{pg}\n" + "\n".join(f"#{a}  {b}：{c}\n　　{d}" for a, b, c, d in rows) + "\n" + foot
        md = (f"**📰 论坛**{pg}" + SEP + "\n\n".join(f"**#{a}　{_md(b)}**  \n{_md(c)}  \n{d}" for a, b, c, d in rows)
              + SEP + "点下面的贴号看全文")
        btns = [Btn(f"#{a}", f"看帖 {a}") for a, *_ in rows]
        if page > 1:
            btns.append(Btn("上一页", f"看帖 第{page - 1}页", style="secondary"))
        if page < pages:
            btns.append(Btn("下一页", f"看帖 第{page + 1}页", style="secondary"))
        await reply_buttons(matcher, text, btns, per_row=5, md=md)
        await matcher.finish()
    n = forum.parse_post_ref(t)
    th = forum.thread(n) if n else None
    if not th:
        await matcher.finish("没有这个帖子。发「看帖」看看现在有哪些帖子。")
    p, rs = th
    pages = thread_pages(p, rs)
    page = min(max(1, page), len(pages))
    n3 = forum.pid(p["id"])
    pg = f"（第 {page}/{len(pages)} 页）" if len(pages) > 1 else ""
    more = f"后面还有，发「看帖 {n3} 第{page + 1}页」" if page < len(pages) else ""
    text = (f"📰 #{n3}  {p['sign']}  共 {len(rs) + 1} 楼{pg}\n" + "\n\n".join(_floor_text(f) for f in pages[page - 1])
            + (f"\n\n{more}" if more else ""))
    md = (f"**📰 #{n3}　{_md(p['sign'])}**  \n共 {len(rs) + 1} 楼{pg}" + SEP + SEP.join(_floor_md(f) for f in pages[page - 1])
          + (SEP + "还有下一页，点「下一页」" if more else ""))
    btns = [Btn("点赞", f"点赞 {n3}"), Btn("点踩", f"点踩 {n3}", style="secondary"), Btn("回复", f"回帖 {n3} ", enter=False, style="secondary")]
    if page > 1:
        btns.append(Btn("上一页", f"看帖 {n3} 第{page - 1}页", style="secondary"))
    if page < len(pages):
        btns.append(Btn("下一页", f"看帖 {n3} 第{page + 1}页", style="secondary"))
    await reply_buttons(matcher, text, btns, per_row=3, md=md)
    missed = 0
    for data in (forumimages.blobs(p["id"]) if page == 1 else []):         # 主帖的图跟在第 1 页后面单独发
        try:
            await matcher.send(MessageSegment.file_image(data))
        except Exception as e:  # noqa: BLE001
            nonebot.logger.warning(f"[论坛] 帖子 {n3} 的图没发出来：{e}")
            missed += 1
    if missed:
        await matcher.finish(f"有 {missed} 张图没发出来，过一会儿再发一次「看帖 {n3}」试试。")
    await matcher.finish()


@scheduler.scheduled_job("interval", seconds=20, id="forum_notice_tick", max_instances=1, coalesce=True)
@per_bot
async def _forum_notice_tick():
    """论坛提醒（被 @、被回复、被引用、被赞）发到本人的个人群；规则在 core/forumnotice.py。"""
    if not nonebot.get_bots():
        return
    from changri.core.qqsend import make_send
    try:
        await forumnotice.push_pending(make_send())
    except Exception as e:  # noqa: BLE001
        nonebot.logger.warning(f"[论坛提醒] 定时任务出错：{e}")
