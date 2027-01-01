"""往 QQ 群里发消息的工具（原 plugins/_long.py）：长内容画成图片发（官方机器人没有合并转发），画不出来或发不出去就退回文字；
@人、撤回、下载消息里的图片。群指令、设置平台、小手机都从这里发。"""
import asyncio
import collections
import re
import threading
import time

from nonebot import logger
from nonebot.adapters.qq import MessageSegment

from changri.core import outbound
from changri.core.db import current_bot, get_config, get_int
from changri.core.errlog import is_dup_error
from changri.core.textutil import ReviewPageError, chunk_text, keep_review


IMG = "{{IMG}}"        # 文本开头带这个标记：不管多长都画成图发（复盘用）；画不出来就退回文字


def _image_wanted(text: str) -> bool:
    """一条消息发得完（≤ textutil.CHUNK 字）就发文字；要拆成好几条时才画成图（后台可以关掉，或再调高字数下限）。"""
    if text.startswith(IMG):
        return True
    return (get_config("long_as_image", "1") == "1" and len(chunk_text(text)) > 1
            and len(text) > get_int("image_min_chars", 200))


def _strip_img(text: str) -> str:
    if not text.startswith(IMG):
        return text
    plain = text[len(IMG):]
    return keep_review(text, plain)


def force_image(text: str) -> str:
    """加长图标记时保留复盘的发言人行号。标记本身不占一行。"""
    return keep_review(text, IMG + text)


_render_lock = threading.Lock()          # 署名是模块里的全局变量，几个线程同时画会串：一次只画一张
_render_cache: collections.OrderedDict = collections.OrderedDict()     # (署名, 文字) → 图；自动复盘给每个参与者发同一份，只画一次
_RENDER_CACHE_N = 4
_RENDER_CACHE_BYTES = 12 * 1024 * 1024


def _render(text: str) -> list[bytes]:
    """画图很慢（2 万字要 4 秒左右），只能在线程里调（见 _render_async），别在事件循环里直接调。"""
    from changri.core.render import forward_image as F
    with _render_lock:
        F._apply_brand()
        from .seasonwork import key as workspace_key
        key = (workspace_key(), F.BRAND_LABEL, text, getattr(text, "speakers", None),
               getattr(text, "room_id", 0), getattr(text, "page", 1))
        if key in _render_cache:
            _render_cache.move_to_end(key)
            return _render_cache[key]
        pngs, _cut = F.render_forward([{"name": F.BRAND, "text": text}])
        if not getattr(text, "room_id", 0):
            pngs = pngs[:5]       # 复盘按请求的起始页生成一批，页脚给出继续指令
        if sum(map(len, pngs)) > _RENDER_CACHE_BYTES:
            return pngs
        _render_cache[key] = pngs
        while (len(_render_cache) > _RENDER_CACHE_N or
               sum(len(png) for batch in _render_cache.values() for png in batch) > _RENDER_CACHE_BYTES):
            _render_cache.popitem(last=False)
        return pngs


async def _render_async(text: str) -> list[bytes]:
    """放到线程里画：画的时候机器人照样收消息、回指令。"""
    return await asyncio.to_thread(_render, text)


async def send_to_group(bot, group_openid: str, text: str) -> str:
    """主动发到某个群：够长就发图。图发了一半失败就不再补文字，免得重复。返回第一条消息的 id（撤回要用，拿不到就是空串）。"""
    first = ""
    wanted = _image_wanted(text)
    text = _strip_img(text)
    if wanted:
        sent = 0
        try:
            for png in await _render_async(text):
                r = await outbound.official(bot, group_openid=group_openid, message=MessageSegment.file_image(png))
                first = first or (getattr(r, "id", "") or "")
                sent += 1
            return first
        except Exception as e:  # noqa: BLE001
            from .errlog import is_not_member_error
            if is_not_member_error(str(e)):
                raise                                    # 机器人不在这个群里：改发文字也一样发不进，交给调用方（它会记成「机器人不在群里」）
            logger.warning(f"[长图] 画图或发图失败，改发文字：{e}")
            if sent:
                return first
    r = await outbound.official(bot, group_openid=group_openid, message=text)
    return getattr(r, "id", "") or ""


async def send_text_to_group(bot, group_openid: str, text: str, max_parts: int = 10, cut_note: str = "") -> int:
    """主动发到某个群，一律发文字、不画成图（后台群收的公知 / 二表要能直接看、能复制，作者 2026-12-07 定）。
    一条发不下就按段拆成几条，中间歇一下免得限频；超过 max_parts 条只发前面的，最后一条后面接 cut_note。
    返回发出去几条；第一条就发不出去照样抛错，后面的发不出去就停下。"""
    parts = chunk_text(text)
    if len(parts) > max_parts:
        parts = parts[:max_parts]
        parts[-1] += "\n……（太长了，后面的没发" + (f"，{cut_note}" if cut_note else "") + "）"
    sent = 0
    for i, part in enumerate(parts):
        if i:
            await asyncio.sleep(PART_PAUSE)
        try:
            await outbound.official(bot, group_openid=group_openid, message=part)
        except Exception:
            if not sent:
                raise
            logger.warning(f"[发文字] 第 {i + 1} 条发不出去，后面的不发了")
            break
        sent += 1
    return sent


async def send_md_to_group(bot, group_openid: str, text: str, cut_note: str = "") -> None:
    """主动发一段长文字到群：先发成 Markdown（一条能放几千字，条数少，作者 2026-12-07 定）；
    这个机器人发不了 Markdown（QQ 不收）就把没发出去的部分退回纯文字（send_text_to_group）。
    按空行分段，一段不拆开（见 recapmd.pack）。群没开主动发言、限频：一条都没发出去就抛错，发了一部分就停下记日志。"""
    from . import recapmd
    paras = [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]
    segs = [("", recapmd.body_md(p)) for p in paras]
    plain = {id(sg): p for sg, p in zip(segs, paras)}
    parts = recapmd.pack(segs)

    async def active(message):
        await outbound.official(bot, group_openid=group_openid, message=message)

    b = Blocked()
    sent, i, why = await _send_parts(None, active, parts, None, b)
    b.note(why == "reject")
    if not why:
        return
    if why == "reject":                                   # 发不了 Markdown：剩下的改发纯文字
        rest = "\n\n".join(plain.get(id(sg), sg[1]) for part in parts[i:] for sg in part)
        await send_text_to_group(bot, group_openid, rest, cut_note=cut_note)
        return
    if not sent:
        raise RuntimeError({"noauth": "群里没打开机器人主动在群聊内发言", "net": "网络不通，连不上 QQ"}.get(why, "限频或超时"))
    logger.warning(f"[长文] 发到第 {i + 1} 条停下了（{why}），后面的没发")


async def send_images_to_group(bot, group_openid: str, images: list[bytes]) -> int:
    """一张一张发图到群（玩家交的图，跟在文字后面单独发）。返回发出去几张；一张发不出去不影响下一张。"""
    sent = 0
    for i, data in enumerate(images):
        if i:
            await asyncio.sleep(PART_PAUSE)
        try:
            await outbound.official(bot, group_openid=group_openid, message=MessageSegment.file_image(data))
            sent += 1
        except Exception as e:  # noqa: BLE001
            logger.warning(f"[发图] 第 {i + 1} 张发不出去：{e}")
    return sent


async def reply_long(matcher, text: str, as_image: bool = True, tap: bool = True) -> None:
    """回复触发指令的人：够长就发图，否则按 5 条以内的文字发。as_image=False 时不管多长都发文字（制卡这类要能复制的）。
    tap=False：调用的地方自己记过跑团 log 了，这里不再记。"""
    try:
        from changri.plugins._logtap import tap_reply
        if tap:
            tap_reply(matcher, text)                  # 跑团 log 在记时，骰子回复也进 log
    except Exception as e:  # noqa: BLE001 记 log 出错不能影响回复
        logger.warning(f"[跑团log] 记录回复出错：{e}")
    wanted = as_image and _image_wanted(text)
    text = _strip_img(text)
    if wanted:
        sent = 0
        try:
            for png in await _render_async(text):
                await matcher.send(MessageSegment.file_image(png))
                sent += 1
            return
        except Exception as e:  # noqa: BLE001
            logger.warning(f"[长图] 画图或发图失败，改发文字：{e}")
            if sent:
                return
    for part in chunk_text(text)[:5]:
        await matcher.send(part)


BTN_MD_MAX = 1200      # 正文再长就按原来的方式发（长图 / 拆文字），按钮另发一条短的
# QQ 拒绝带按钮的消息：这一条改发纯文字。连续被拒 BTN_FAIL_LIMIT 次才暂停 BTN_COOLDOWN 秒，中间发成功一次就清零。
# 以前被拒一次就全体停一小时：一条偶然被拒（某种消息的按钮不合 QQ 要求、QQ 临时出错）就让所有按钮消失一小时，用户以为按钮坏了。
# 真没有权限时每条都被拒，照样很快进入暂停，不会一直刷。
BTN_FAIL_LIMIT = 3
BTN_COOLDOWN = 600


class PerBot(dict):
    """按机器人分开记的数（键 = AppID）。按钮、格式消息的权限是每个机器人在 QQ 开放平台各自申请的：
    一个机器人没权限被拒，不能连累另一个有权限的也停用。"""

    def now(self, default=0):
        return self.get(current_bot(), default)

    def put(self, value) -> None:
        self[current_bot()] = value


_btn_off_until = PerBot()      # 这个机器人暂停按钮到什么时候
_btn_fails = PerBot()          # 这个机器人连续被拒几次


def _btn_rejected() -> bool:
    """记一次被拒。连续到 BTN_FAIL_LIMIT 次就暂停按钮 BTN_COOLDOWN 秒并清零计数，返回这次是否进入了暂停。"""
    _btn_fails.put(_btn_fails.now() + 1)
    if _btn_fails.now() < BTN_FAIL_LIMIT:
        return False
    _btn_fails.put(0)
    _btn_off_until.put(time.time() + BTN_COOLDOWN)
    return True


def _btn_sent() -> None:
    _btn_fails.put(0)


def _btn_reject_note(paused: bool) -> str:
    return (f"连续 {BTN_FAIL_LIMIT} 次被拒，{BTN_COOLDOWN // 60} 分钟内改发纯文字" if paused
            else f"这一条改发纯文字（第 {_btn_fails.now()} 次连续被拒，到 {BTN_FAIL_LIMIT} 次暂停 {BTN_COOLDOWN // 60} 分钟）")


def _not_button_fault(err: str) -> bool:
    """被拒的原因跟按钮无关：消息被去重、机器人不在群里（玩家退了个人群、群解散）、QQ 说内容违规（作者 2026-12-02）。"""
    from .errlog import is_content_error, is_not_member_error
    return is_dup_error(err) or is_not_member_error(err) or is_content_error(err)


def _note_btn_rejected(where: str, e: Exception) -> None:
    """按钮被拒的原因记进后台「报错日志」（没有窗口的开机自启也能看到）。记不下来不影响发消息。"""
    try:
        from changri.core import errlog
        errlog.note_button_rejected(where, str(e))
    except Exception as err:  # noqa: BLE001
        logger.warning(f"[按钮] 记报错日志失败：{err}")


async def reply_buttons(matcher, text: str, btns, per_row: int = 3, tail: str = "👇 点下面的按钮", fallback: bool = True,
                        plain: str = "", md: str = "") -> bool:
    """回复一段文字并在下面挂按钮（见 core/buttons.py）。
    · 关了按钮、没有按钮、连续被拒正在暂停（见 BTN_FAIL_LIMIT）：原样走 reply_long，玩家照文字提示手打指令；
    · QQ 明确拒绝：消息一定没发出去，退回纯文字；其他异常（超时、回包出错）可能已经发出去了，不补发，免得重复；
    · 正文太长：先照原来的方式发正文，再另发一条短的「tail」挂按钮（这条失败了就算了，正文里有手打的提示）。
    返回按钮是否（可能）发出去了。fallback=False：发不了按钮时什么都不发，由调用方换别的办法（比如公知改发长图）。
    plain：发不了按钮时改发的纯文字（选人卡片的正文写着「点名字」，退回纯文字时要换成列名字 + 照抄的格式）；不给就发 text。
    md：自己排好版的 Markdown（标题加粗、引用块、分隔线，论坛用），发按钮时用它代替 text；text 照旧是发不了按钮时的文字 / 长图。"""
    from nonebot.adapters.qq import Message
    from nonebot.adapters.qq.exception import ActionFailed
    from nonebot.adapters.qq.models import MessageKeyboard

    from changri.core import buttons

    btns = [b for b in (btns or []) if b]
    if not btns or not buttons.enabled() or time.time() < _btn_off_until.now():
        if fallback:
            await reply_long(matcher, plain or text)
        return False
    too_long = len(_strip_img(text)) > BTN_MD_MAX or text.startswith(IMG)
    if too_long:
        await reply_long(matcher, text)
    md, kb = buttons.build(tail if too_long else _strip_img(text), btns, per_row, md="" if too_long else md)
    try:
        await matcher.send(Message([MessageSegment.markdown(md), MessageSegment.keyboard(MessageKeyboard.model_validate(kb))]))
    except ActionFailed as e:
        paused = not _not_button_fault(str(e)) and _btn_rejected()   # 不是按钮的问题（去重、群没了、内容违规）不计入连续被拒
        logger.warning("[按钮] 被 QQ 拒绝，" + _btn_reject_note(paused) + "：" + ascii(str(e))[:200])
        _note_btn_rejected("回复指令时", e)
        if fallback and not too_long:
            await reply_long(matcher, plain or text)
        return False
    except Exception as e:  # noqa: BLE001
        logger.warning("[按钮] 发送出现异常（可能已发出，不再补发纯文字）：" + type(e).__name__ + " " + ascii(str(e))[:200])
        return True
    _btn_sent()
    if not too_long:
        try:
            from changri.plugins._logtap import tap_reply
            tap_reply(matcher, text)
        except Exception as e:  # noqa: BLE001
            logger.warning(f"[跑团log] 记录回复出错：{e}")
    return True


BTN_TAIL = "👇 点下面的按钮"
AT_TAG = re.compile(r'<qqbot-at-user id="[^"]*" />\s*')
PASSIVE_MAX = 4            # 一条指令最多被动回 5 次：第 5 次留着说「没发完怎么办」，再往后的主动发
PART_PAUSE = 1.0           # 主动发好几条，中间歇一下，免得限频
RATE_WAITS = (5, 15)       # 限频了等几秒再试
NET_WAIT = 3               # 连不上 QQ（网络抖了一下）等几秒再试一次
_NOT_SENT = {"ConnectError", "ConnectTimeout", "PoolTimeout"}     # 这几种是还没连上 QQ 就断了：消息肯定没发出去，再发不会重复


def _never_sent(e: BaseException) -> bool:
    """QQ 适配器把网络库的错包成 NetworkError；看里面那层是不是「还没连上就失败了」。
    读回复时超时、对方中途断开的不算：那时 QQ 可能已经收到了，再发一遍群里会看到两条。"""
    seen = 0
    while e is not None and seen < 5:
        if type(e).__name__ in _NOT_SENT:
            return True
        e = e.__cause__ or e.__context__
        seen += 1
    return False
_md_max = 0                # 试出来的长度：这么长的 QQ 收，再长的先拆开（0 = 还没被拒过；重启后重新试）


BLOCKED_MAX = 8            # 一份长文里最多跳过几段 QQ 不让发的，再多就停下来说一声（一段段试要发很多次）


class Blocked:
    """这份长文里被 QQ 拦下的内容。
    where：告诉玩家去哪里看全文（空的就不提）；what：后台提醒里怎么称呼这份东西；fix：后台提醒里的「怎么办」。
    image：整份只有一条时先改发长图，返回发没发成；没有就直接跳过那一段。发完以后看 names（跳过了谁的）、imaged（改成长图了）。"""

    def __init__(self, what: str = "一条长消息", where: str = "", fix: str = "", image=None):
        self.what, self.where, self.fix, self.image = what, where, fix, image
        self.names: list[str] = []
        self.imaged = False

    def note(self, stopped: bool = False) -> None:
        """后台记一条（只在本机，不发给作者）。stopped：没让发的太多，发到一半停下了。"""
        if not self.names and not self.imaged:
            return
        try:
            from changri.core import errlog
            errlog.note_long_blocked(self.what, self.names, self.imaged, stopped, self.fix)
        except Exception as e:  # noqa: BLE001 记不下来不影响发消息
            logger.warning(f"[长文] 记报错日志失败：{e}")


async def send_images(send, text: str) -> bool:
    """把一段文字画成长图，一张张发。全发出去了返回 True；QQ 不收、画不出来返回 False。限频、断网照样抛出去。"""
    from nonebot.adapters.qq.exception import ActionFailed, NetworkError, RateLimitException
    try:
        for png in await _render_async(_strip_img(text)):
            await send(MessageSegment.file_image(png))
        return True
    except (RateLimitException, NetworkError, ReviewPageError):
        raise
    except ActionFailed as e:
        logger.info("[长图] QQ 没收：" + ascii(str(e))[:200])
        return False
    except Exception as e:  # noqa: BLE001
        logger.warning(f"[长图] 画图失败：{e}")
        return False


async def _send_parts(passive, active, parts, btns, blocked: Blocked | None = None) -> tuple[int, int, str]:
    """一条一条发到完，按钮挂在最后一条。passive 用完 PASSIVE_MAX 次后改用 active（主动发）；passive 可以是 None。
    某一条 QQ 不收就拆短（recapmd.split：先按段）再发。返回 (发出去几条, 停在原来第几条（发完了就是总数）, 停下的原因)。
    原因："" 发完了 / "reject" 不收 / "noauth" 没开主动发言 / "gone" 机器人不在这个群里（群解散了、被移出了群） / "busy" 限频、超时 / "net" 网络不通（连不上 QQ）。
    最后一条正文超过 BTN_MD_MAX 字，或者带按钮被拒：正文先发，按钮另发一条短的。
    QQ 说内容违规：对半分开找到那一段，只跳过它，原来的位置留一行字（recapmd.gap），前后照发（见 Blocked）。"""
    global _md_max
    from nonebot.adapters.qq import Message
    from nonebot.adapters.qq.exception import ActionFailed, NetworkError, RateLimitException
    from nonebot.adapters.qq.models import MessageKeyboard

    from changri.core import buttons, recapmd

    from .errlog import is_content_error, is_not_member_error

    used = sent = 0
    blocked = blocked or Blocked()
    gaps: list = []                 # 跳过的那几段留的字，接在下一条的开头一起发

    async def skip_blocked(part, last: bool, no_at: bool) -> bool:
        """这一条里有 QQ 不让发的字。True = 处理好了，接着发后面的。"""
        if blocked.image and len(parts) == 1 and not sent and not blocked.names:
            image, blocked.image = blocked.image, None
            if await image():
                blocked.imaged = True
                return True
        halves = recapmd.halve(part)
        if not halves:
            if len(blocked.names) >= BLOCKED_MAX:
                return False
            gaps.append(recapmd.gap(part[0], "" if blocked.names else blocked.where))      # 去哪里看只说一次
            blocked.names.append(part[0][0].removesuffix(recapmd.CONT))
            return await put([], True) if last else True
        for k, p in enumerate(halves):
            if not await put(p, last and k == len(halves) - 1, no_at and k == 0):
                return False
            if blocked.imaged:
                return True
        return True

    async def retry_net(send, message) -> None:
        """网络抖一下、连不上 QQ（消息肯定没发出去）：歇几秒再发一次（12-13 看到一次长文第 1 条就这样整份没发）。"""
        try:
            await send(message)
        except NetworkError as e:
            if not _never_sent(e):
                raise
            logger.info(f"[长文] 连不上 QQ，{NET_WAIT} 秒后再试一次")
            await asyncio.sleep(NET_WAIT)
            await send(message)

    async def one(message) -> None:
        nonlocal used
        if passive and used < PASSIVE_MAX:
            used += 1
            await retry_net(passive, message)
            return
        if sent:
            await asyncio.sleep(PART_PAUSE)
        for wait in (*RATE_WAITS, None):
            try:
                await retry_net(active, message)
                return
            except RateLimitException:
                if wait is None:
                    raise
                await asyncio.sleep(wait)

    async def btns_alone(kb) -> None:
        """正文已经发出去了，按钮另发一条短的。这条没发出去就算了（正文末尾有手打的指令）。"""
        nonlocal used
        try:
            await one(Message([MessageSegment.markdown(BTN_TAIL), *kb]))
            _btn_sent()
        except ActionFailed as e:
            used = max(0, used - 1)
            if not _not_button_fault(str(e)):
                _btn_rejected()
            _note_btn_rejected("长文下面的按钮", e)
        except Exception as e:  # noqa: BLE001 限频、超时：按钮不重要，不再试
            logger.info(f"[长文] 按钮那条没发出去：{type(e).__name__}")

    async def put(part, last: bool, no_at: bool = False) -> bool:
        """发一条；不收就拆。True = 全发出去了。no_at：去掉开头的 @ 再发（QQ 说「资源不存在」时试一次）。"""
        nonlocal sent, used
        global _md_max
        md = recapmd.render(gaps + part)
        if no_at:
            md = AT_TAG.sub("", md).lstrip()
        pieces = recapmd.split(part) if _md_max and len(md) > _md_max else []
        if not pieces:
            kb = [MessageSegment.keyboard(MessageKeyboard.model_validate(buttons.keyboard(buttons.fitted(btns, 5)[0])))] \
                if last and btns and buttons.enabled() and time.time() >= _btn_off_until.now() else []
            apart = bool(kb) and len(md) > BTN_MD_MAX           # 正文太长：正文和按钮分开发（作者 2026-12-03）
            for extra in ([kb, []] if kb and not apart else [[]]):
                try:
                    await one(Message([MessageSegment.markdown(md), *extra]))
                    sent += 1
                    gaps.clear()
                    if extra:
                        _btn_sent()
                    elif kb:                            # 带按钮的被拒了、或者本来就太长：按钮另发一条
                        await btns_alone(kb)
                    return True
                except RateLimitException:
                    raise
                except ActionFailed as e:
                    if "主动消息失败" in str(e) and "无权限" in str(e):
                        raise
                    used = max(0, used - 1)             # 被拒的没占回复次数
                    if is_not_member_error(str(e)):
                        if not no_at and AT_TAG.search(md):
                            # 「请求的资源不存在(用户/群已注销)」也可能是 @ 的那个人 QQ 注销了 / 换了号：去掉 @ 再试一次，
                            # 还不行才是群没了。
                            logger.info("[长文] QQ 说资源不存在，去掉开头的 @ 再试一次")
                            return await put(part, last, no_at=True)
                        logger.info("[长文] 这个群发不进去了（机器人不在群里或群解散了）")    # 调用方记成「机器人不在群里」，不发给作者
                        raise
                    if part and is_content_error(str(e)):
                        logger.info(f"[长文] {len(md)} 字里有 QQ 不让发的字，" + ("分开找是哪一段" if recapmd.halve(part) else "跳过这一段"))
                        return await skip_blocked(part, last, no_at)
                    _note_long_rejected(len(md), bool(extra), str(e))
            pieces = recapmd.split(part)
            if not pieces:
                return False
            learn = True
        else:
            learn = False
        for k, p in enumerate(pieces):
            if not await put(p, last and k == len(pieces) - 1, no_at and k == 0):
                return False
        if learn:                                       # 拆短以后每一条都收 = 确实是太长，后面的直接拆好再发
            _md_max = max(recapmd.PART_SMALL, *(len(recapmd.render(p)) for p in pieces))
        return True

    for i, part in enumerate(parts):
        try:
            if not await put(part, i == len(parts) - 1):
                return sent, i, "reject"
        except RateLimitException:
            return sent, i, "busy"
        except ActionFailed as e:
            return sent, i, "gone" if is_not_member_error(str(e)) else "noauth"
        except NetworkError as e:                       # 网络抖了一下（再试过了还是不行）：一会儿自己就好，不记成提醒
            logger.info(f"[长文] 发到第 {i + 1} 条时连不上 QQ：" + ascii(repr(e.__cause__ or e))[:200])
            return sent, i, "net"
        except Exception as e:  # noqa: BLE001 超时、断线
            logger.warning(f"[长文] 发到第 {i + 1} 条出错：{type(e).__name__} " + ascii(str(e))[:200])
            return sent, i, "busy"
    return sent, len(parts), ""


def _stopped(why: str, i: int, more_cmd, img_cmd: str) -> str:
    head = {"reject": "后面有一段 QQ 没让发。", "noauth": "后面的没发完：群主还没打开「机器人主动在群聊内发言」，一次只能回这么多条。",
            "net": "网络卡了一下，后面的没发完。"}.get(why, "发得太快被 QQ 拦了一下，后面的没发完。")
    return head + (f"接着看发「{more_cmd(i + (why == 'reject'))}」，" if more_cmd else "") + f"长图发「{img_cmd}」。"


def _blocked_for(send, plain: str, img_cmd: str, where: str, fix: str, n: int) -> Blocked:
    """有好几条的，长图还没试过，提示里带上怎么要长图；只有一条的会先试长图，轮到跳过时长图已经不行了，就不提。"""
    async def image() -> bool:
        return await send_images(send, plain)
    tips = ([f"发「{img_cmd}」"] if plain and n > 1 else []) + ([where] if where else [])
    return Blocked(img_cmd.removesuffix(" 图片"), "想看全文可以" + "，或者".join(tips) if tips else "", fix, image if plain else None)


async def reply_parts(matcher, bot, group_openid: str, parts, btns, plain: str, img_cmd: str, more_cmd=None, on_reject=None,
                      where: str = "", fix: str = "") -> bool:
    """回复一份长文（复盘、时间线），超字数就发多条。一条都发不出去（机器人没有 Markdown 权限）改发长图；没发完说一声怎么接着看。
    more_cmd(i)：从第 i 条（从 0 数）接着发的指令。on_reject()：一条都不收时改做什么（默认把 plain 画成长图）。返回是不是发到完了。
    有 QQ 不让发的字：只有一条的先改发长图（给了 plain 才行），长图也不收、或者本来就有好几条，就只跳过那一段。where / fix 见 Blocked。"""
    async def active(message):
        await outbound.official(bot, group_openid=group_openid, message=message)

    b = _blocked_for(matcher.send, plain, img_cmd, where, fix, len(parts))
    sent, i, why = await _send_parts(matcher.send, active, parts, btns, b)
    b.note(why == "reject")
    if why == "gone":                                  # 这个群发不进去了：回什么都送不到
        from .errlog import note_not_member
        note_not_member("长文回复")
        return False
    if why == "reject" and b.names and not sent and plain and await send_images(matcher.send, plain):
        return False                                   # 没让发的太多、一条都没发出去：长图发成了
    if not sent and why == "reject" and not b.names:
        await (on_reject() if on_reject else reply_long(matcher, force_image(plain)))
    elif why:
        more = more_cmd if more_cmd and i + (why == "reject") < len(parts) else None
        await matcher.send(_stopped(why, i, more, img_cmd))
    return not why


def _note_long_rejected(n: int, with_btns: bool, err: str) -> None:
    """一条长文 QQ 没收、程序接着去掉按钮 / 拆短再发：后台记一条大白话的「提醒」，QQ 的原话收进「给作者看的原文」。"""
    raw = re.sub(r"\\u([0-9a-fA-F]{4})", lambda m: chr(int(m.group(1), 16)), err)[:300]
    logger.info(f"[长文] {n} 字的 Markdown{'带按钮' if with_btns else ''}被 QQ 拒绝：{raw}")
    try:
        from changri.core import errlog
        errlog.note_notice("长文", f"一条 {n} 字的长消息{'（带按钮）' if with_btns else ''}QQ 没收，"
                           f"已经自动{'把按钮拿掉单独发' if with_btns else '拆成几条短的'}再试，不用你处理。", f"QQ 的原话：{raw}")
    except Exception as e:  # noqa: BLE001
        logger.warning(f"[长文] 记报错日志失败：{e}")


class GroupGone(Exception):
    """这个群发不进去了：群解散了，或者机器人被移出了群。first=True 是第一次发现，调用方记一条「机器人不在群里」（说清是哪个群）；
    之前就记过的（core/gonegroups.py）不再发、不再提醒。"""
    def __init__(self, first: bool = True):
        super().__init__("机器人已经不在这个群里了")
        self.first = first


async def push_parts(bot_id: str, group_openid: str, parts, btns, plain: str, img_cmd: str, more_cmd=None,
                     where: str = "", fix: str = "") -> None:
    """同 reply_parts，主动发到群里（自动复盘）。一条都没发出去、又不是被拒，抛错给调用方记日志；群没了抛 GroupGone。"""
    import nonebot
    bot = nonebot.get_bots().get(bot_id)
    if bot is None:
        raise RuntimeError(f"机器人 {bot_id} 当前不在线")

    from . import gonegroups
    if gonegroups.is_gone(bot_id, group_openid):        # 之前就发不进去了：不再试，也不再提醒
        raise GroupGone(False)

    async def active(message):
        await outbound.official(bot, group_openid=group_openid, message=message)

    b = _blocked_for(active, plain, img_cmd, where, fix, len(parts))
    sent, i, why = await _send_parts(None, active, parts, btns, b)
    b.note(why == "reject")
    if why == "gone":
        raise GroupGone(gonegroups.mark(bot_id, group_openid))
    if why == "reject" and b.names and not sent and await send_images(active, plain):
        return
    if not sent and why == "reject" and not b.names:
        await send_to_group(bot, group_openid, force_image(plain))
    elif not sent and why and why != "reject":
        raise RuntimeError({"noauth": "群里没打开机器人主动在群聊内发言", "net": "网络不通，连不上 QQ"}.get(why, "限频或超时"))
    elif why:
        more = more_cmd if more_cmd and i + (why == "reject") < len(parts) else None
        await active(_stopped(why, i, more, img_cmd))


async def reply_card(bot, event, card: dict) -> None:
    """回复一张图文卡片（msg_type 8，适配器还不认识，直接调原始接口）。发不出去抛错。"""
    from nonebot.drivers import Request
    event._reply_seq += 1                          # 跟适配器自己的回复共用序号，重了会被 QQ 去重
    body = {"msg_type": 8, "card": card, "msg_id": event.id, "msg_seq": event._reply_seq}
    await bot._request(Request("POST", bot.adapter.get_api_base().joinpath("v2", "groups", event.group_openid, "messages"), json=body))


async def finish_usage(matcher, text: str, fill: str) -> None:
    """「用法：……」下面挂一个「填入输入框」，把指令开头填好，玩家照着补完再发。发不了按钮就照旧只有文字。"""
    from .buttons import Btn
    await reply_buttons(matcher, text, [Btn("填入输入框", fill, enter=False)] if fill else [], per_row=1)
    await matcher.finish()


REFILL_MAX = 600           # 原文比这长就不挂按钮：没有真机试过更长的 QQ 收不收，被拒会连累别的按钮


async def finish_too_fast(matcher, event, text: str) -> None:
    """「发得太快了，N 秒后再试」下面挂「放回输入框」：点一下，刚才那条原样回到输入框，不用再去复制一遍。只填不发，到时间玩家自己按发送。
    QQ 填的时候会自动带上真的 @机器人（官方文档：指令按钮「自动在输入框插入 @bot data」）；玩家自己复制的 @ 只是文字，机器人收不到。
    图片放不回去，带图的说一声。拿不到原文、太长、发不了按钮：照旧只有文字。"""
    from . import qqface
    from .buttons import Btn
    try:
        raw = qqface.to_text(event.get_plaintext()).strip()
        has_image = any(seg.type == "image" for seg in event.get_message())
    except Exception:  # noqa: BLE001
        raw, has_image = "", False
    if not raw or len(raw) > REFILL_MAX:
        await matcher.finish(text)
    hint = "\n点下面的按钮，刚才写的会放回输入框，到时间再发出去就行。" + ("图片放不回去，要重新加上。" if has_image else "")
    await reply_buttons(matcher, text + hint, [Btn("放回输入框", raw, enter=False)], per_row=1, plain=text)
    await matcher.finish()


CARD_SECONDARY = ("自己写", "帮助", "别的地方", "换个人")


async def send_card(matcher, text: str, items, plain: str = "", per_row: int | None = None) -> None:
    """选人 / 选地点这类卡片：items = [(按钮上的字, 指令, 点了是不是直接发出)]，发完结束这条指令。底下那几个辅助按钮用灰色。
    plain：按钮发不出去时改发的纯文字（core/datepick 的卡片都给：列全部名字 + 照抄的格式，不说「点」）。"""
    from .buttons import CARD_PER_ROW, Btn
    await reply_buttons(matcher, text, [Btn(label, cmd, enter=send, style="secondary" if label in CARD_SECONDARY else "primary")
                                        for label, cmd, send in items], per_row=per_row or CARD_PER_ROW, plain=plain)
    await matcher.finish()


AT_RE = re.compile(r"\A\{\{AT:(\w+):([^}]*)\}\}")
_md_off_until = PerBot()        # 这个机器人的 markdown @ 被拒后，到什么时候之前不再试


async def send_at(bot, group_openid: str, member_openid: str, name: str, text: str) -> str:
    """开头 @ 一个人。官方机器人只有 markdown 消息里的 <qqbot-at-user> 才是真 @（要机器人有群 markdown 权限）；
    没权限或被拒，就退回纯文字「@名字」，并且一小时内不再试 markdown。群消息里的 <@openid> 不会渲染成 @，所以不用。
    返回发出去的那条消息的 id（撤回要用）。内容很长要发图时：先单发一条 @，图另发，返回图的 id。"""
    if _image_wanted(text):
        await send_at(bot, group_openid, member_openid, name, "")
        return await send_to_group(bot, group_openid, text)
    if time.time() >= _md_off_until.now():
        try:
            r = await outbound.official(bot, group_openid=group_openid,
                                        message=MessageSegment.markdown(f'<qqbot-at-user id="{member_openid}" />\n{text}'))
            return getattr(r, "id", "") or ""
        except Exception as e:  # noqa: BLE001
            if "主动消息失败" in str(e) and "无权限" in str(e):     # 群里没开主动发言：纯文字也一样被拦，不怪 markdown
                logger.warning(f"[@] 没发出去（群里没打开机器人主动在群聊内发言）：{e}")
                raise
            _md_off_until.put(time.time() + 3600)
            logger.warning(f"[@] markdown 发送失败（多半是机器人没有群 markdown 权限），一小时内改发纯文字 @：{e}")
    r = await outbound.official(bot, group_openid=group_openid, message=f"@{name} {text}")
    return getattr(r, "id", "") or ""


def at_markdown(text: str, at: list[tuple[str, str]]) -> str:
    """开头 @ 一串人 [(名字, openid)] 的 markdown：有 openid 的真 @，没有的写「@名字」。正文里玩家写的字去掉格式效果。"""
    from .dicecard import md_escape
    tags = " ".join([f'<qqbot-at-user id="{o}" />' for _, o in at if o] + [f"@{md_escape(n)}" for n, o in at if not o])
    return (tags + "\n" if tags else "") + md_escape(text)


async def send_at_many(bot, group_openid: str, at: list[tuple[str, str]], text: str) -> str:
    """主动发到群里，开头 @ 一串人（send_at 的多人版，退回纯文字的规矩一样）。
    只有 QQ 明确说不行才改发纯文字；没开主动发言、限频、超时照样抛出去，由调用方决定重发还是算了。"""
    from nonebot.adapters.qq.exception import ActionFailed, RateLimitException

    if any(o for _, o in at) and time.time() >= _md_off_until.now():
        try:
            r = await outbound.official(bot, group_openid=group_openid, message=MessageSegment.markdown(at_markdown(text, at)))
            return getattr(r, "id", "") or ""
        except RateLimitException:
            raise
        except ActionFailed as e:
            if is_dup_error(str(e)) or ("主动消息失败" in str(e) and "无权限" in str(e)):
                raise
            _md_off_until.put(time.time() + 3600)
            logger.warning(f"[@] markdown 发送失败（多半是机器人没有群 markdown 权限），一小时内改发纯文字 @：{e}")
    head = " ".join(f"@{n}" for n, _ in at)
    r = await outbound.official(bot, group_openid=group_openid, message=(head + "\n" if head else "") + text)
    return getattr(r, "id", "") or ""


async def _send_with_buttons(bot, group_openid: str, text: str, btns, long_md: bool = False, md: str = "") -> str | None:
    """主动发到群、下面挂按钮（短信、礼物、关系线通知的「回复」）。文本开头的 {{AT:…}} 变成 Markdown 里的真 @。
    发不了（没开按钮、QQ 拒绝过、内容太长）返回 None，调用方照原来的方式发；QQ 连续拒绝时暂停一会儿（和 reply_buttons 共用计数）。
    long_md：几百字的也发成一条 Markdown（不到 BTN_MD_MAX 字，QQ 一条装得下），不画图（论坛新帖播全文用）。"""
    from nonebot.adapters.qq import Message
    from nonebot.adapters.qq.exception import ActionFailed
    from nonebot.adapters.qq.models import MessageKeyboard

    from changri.core import buttons

    m = AT_RE.match(text)
    body = text[m.end():] if m else text
    if not (btns or md) or not buttons.enabled() or time.time() < _btn_off_until.now() or (_image_wanted(body) and not long_md) or len(body) > BTN_MD_MAX:
        return None
    md, kb = buttons.build(body, btns or [], per_row=getattr(btns, "per_row", 3), md=md)          # md：调用方排好版的 Markdown（论坛新帖、约会邀请用）；没有按钮时只发排好版的正文
    tail = [MessageSegment.keyboard(MessageKeyboard.model_validate(kb))] if btns else []
    if m:
        md = f'<qqbot-at-user id="{m.group(1)}" />  \n' + md
    try:
        r = await outbound.official(bot, group_openid=group_openid,
                                    message=Message([MessageSegment.markdown(md), *tail]))
    except ActionFailed as e:
        if "主动消息失败" in str(e) and "无权限" in str(e):    # 只是这个群没开主动发言，不算按钮被拒，不暂停别的群的按钮
            logger.warning(f"[主动发言] 没发出去（群里没打开机器人主动在群聊内发言）：{e}")
            return None
        if _not_button_fault(str(e)):                    # 玩家退了个人群、群解散了、内容违规：跟按钮无关，不计入连续被拒、不暂停按钮
            _note_btn_rejected("主动推送通知（短信、礼物、关系线等）时", e)
            return None
        paused = _btn_rejected()
        logger.warning("[按钮] 主动消息带按钮被 QQ 拒绝，" + _btn_reject_note(paused) + "：" + ascii(str(e))[:200])
        _note_btn_rejected("主动推送通知（短信、礼物、关系线等）时", e)
        return None
    _btn_sent()
    return getattr(r, "id", "") or ""


async def _send_once(bot, group_openid: str, text: str, buttons, md: str = "") -> str:
    if buttons or md:
        mid = await _send_with_buttons(bot, group_openid, text, buttons, md=md)
        if mid is not None:
            return mid
    m = AT_RE.match(text)
    if m:
        return await send_at(bot, group_openid, m.group(1), m.group(2), keep_review(text, text[m.end():]))
    return await send_to_group(bot, group_openid, text)


def _note_push(bot_id: str, group_openid: str, ok: bool) -> None:
    """记下这个群「主动发言」开没开（后台「不用 @ 也能回」页和开季清单看它）。记不了就算了，不影响发消息。"""
    try:
        from changri.core import grpperm
        from changri.core.db import use_bot
        with use_bot(bot_id):
            grpperm.note_push(group_openid, ok)
    except Exception as e:  # noqa: BLE001
        logger.warning(f"[群开关] 记录失败：{e}")


def make_send():
    """按群所属的机器人选发送者（定时任务、出场用）。文本开头写 {{AT:成员openid:名字}} 就会在开头 @ 这个人。
    buttons=[Btn…] 时在消息下面挂按钮，发不了就照常发文字（见 _send_with_buttons）。
    md：排好版的 Markdown，能发时代替 text；text 照旧是发不了时的文字，要写清怎么手打指令。"""
    import nonebot

    from .seasonroute import check_send, message_origin
    origin = message_origin()

    async def send(bot_id: str, group_openid: str, text: str, buttons=None, md: str = "") -> str:
        check_send(origin, bot_id, group_openid)
        bot = nonebot.get_bots().get(bot_id)
        if bot is None:
            raise RuntimeError(f"机器人 {bot_id} 当前不在线")
        try:
            mid = await _send_once(bot, group_openid, text, buttons, md)
        except Exception as e:
            if "主动消息失败" in str(e) and "无权限" in str(e):
                _note_push(bot_id, group_openid, False)
            raise
        _note_push(bot_id, group_openid, True)
        return mid

    send.buttons_ok = True          # messaging.push_to_role_ex 看这个决定传不传按钮（测试里的假 send 没有）
    return send


def make_reply_send(bot, event):
    """用「回复这条消息」的方式发到它所在的群：群里没打开主动发言也发得出去（补送用，见 core/undelivered.py）。
    用法和 make_send() 一样，只能发到这条消息所在的群。一条消息最多回 5 次，指令自己也要用，补送的条数由调用方限制。
    others：发给别的群（告诉发件人「送到了」）还是走主动发。"""
    from nonebot.adapters.qq import Message
    from nonebot.adapters.qq.exception import ActionFailed
    from nonebot.adapters.qq.models import MessageKeyboard

    from changri.core import buttons as btn_core

    from .seasonroute import check_send, message_origin
    origin = message_origin()

    def _here(bot_id: str, group_openid: str) -> None:
        check_send(origin, bot_id, group_openid)
        if bot_id != bot.self_id or group_openid != event.group_openid:
            raise RuntimeError("不是这条消息所在的群")

    async def send(bot_id: str, group_openid: str, text: str, buttons=None, md: str = "") -> str:
        _here(bot_id, group_openid)
        m = AT_RE.match(text)
        body = text[m.end():] if m else text              # TA 正在群里说话，不用再 @
        if (buttons or md) and btn_core.enabled() and time.time() >= _btn_off_until.now() and len(body) <= BTN_MD_MAX:
            shown, kb = btn_core.build(body, buttons or [], per_row=getattr(buttons, "per_row", 3), md=md)
            tail = [MessageSegment.keyboard(MessageKeyboard.model_validate(kb))] if buttons else []
            try:
                r = await bot.send(event, Message([MessageSegment.markdown(shown), *tail]))
                return getattr(r, "id", "") or ""
            except ActionFailed as e:
                logger.warning("[补送] 带按钮的没发出去，改发文字：" + ascii(str(e))[:200])
        r = await bot.send(event, body)
        return getattr(r, "id", "") or ""

    async def send_image(bot_id: str, group_openid: str, data: bytes) -> str:
        _here(bot_id, group_openid)
        r = await bot.send(event, MessageSegment.file_image(data))
        return getattr(r, "id", "") or ""

    send.buttons_ok = True
    send.send_image = send_image
    send.others = make_send()
    return send


def make_send_image():
    """发一张图（bytes）到群，按群所属的机器人选发送者。"""
    import nonebot

    from .seasonroute import check_send, message_origin
    origin = message_origin()

    async def send_image(bot_id: str, group_openid: str, data: bytes) -> str:
        """返回发出去的那条消息 id（撤回要用，拿不到是空串）。"""
        check_send(origin, bot_id, group_openid)
        bot = nonebot.get_bots().get(bot_id)
        if bot is None:
            raise RuntimeError(f"机器人 {bot_id} 当前不在线")
        r = await outbound.official(bot, group_openid=group_openid, message=MessageSegment.file_image(data))
        return getattr(r, "id", "") or ""

    return send_image


async def download_images(message, limit: int = 3, max_bytes: int = 8 * 1024 * 1024) -> list[bytes]:
    """把消息里带的图片下载下来（QQ 的图片链接会过期，所以收到就存）。下不下来的跳过。"""
    import httpx

    urls = []
    for seg in message:
        if seg.type == "image" and seg.data.get("url"):
            u = seg.data["url"]
            urls.append(u if u.startswith("http") else "https://" + u)
    out: list[bytes] = []
    if not urls:
        return out
    async with httpx.AsyncClient(timeout=15, follow_redirects=True) as client:
        for u in urls[:limit]:
            try:
                r = await client.get(u)
                if r.status_code == 200 and 0 < len(r.content) <= max_bytes:
                    out.append(r.content)
            except Exception as e:  # noqa: BLE001
                logger.warning(f"[图片] 下载失败：{e}")
    return out


RECALL_ALREADY_GONE = {40064009, 40064010}   # 已被群里其他成员撤回 / 已被本机器人撤回：消息已经不在了，算撤成功
RECALL_TOO_LATE = 40064004                     # 超过 2 分钟
RECALL_RETRY = 50065001                        # QQ 那边临时失败，稍后重试


class RecallTooLate(RuntimeError):
    def __init__(self):
        super().__init__("已经超过 2 分钟，撤不回来了。请联系管理员帮你撤回。")


async def recall_group_message(bot, group_openid: str, message_id: str) -> None:
    """撤回机器人发在群里的一条消息（官方接口只允许 2 分钟内）。适配器没封装群消息撤回，照 delete_c2c_message 的写法直接发 DELETE。
    消息已经被别人或自己撤掉了（40064009 / 40064010）算成功；超时抛 RecallTooLate；临时失败（50065001）隔一秒再试一次。"""
    import asyncio

    from nonebot.adapters.qq.exception import ActionFailed
    from nonebot.drivers import Request

    url = bot.adapter.get_api_base().joinpath("v2", "groups", group_openid, "messages", message_id)
    for attempt in range(2):
        try:
            await bot._request(Request("DELETE", url))
            return
        except ActionFailed as e:
            if e.code in RECALL_ALREADY_GONE:
                return
            if e.code == RECALL_TOO_LATE:
                raise RecallTooLate() from e
            if e.code == RECALL_RETRY and attempt == 0:
                await asyncio.sleep(1)
                continue
            raise
