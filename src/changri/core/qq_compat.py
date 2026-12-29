"""nonebot-adapter-qq 1.7.1 的兼容补丁（启动时调用 apply()）。

回复一条「合并转发的聊天记录」时，QQ 推过来的消息里 msg_elements 只有 content，没有 message_type 和 msg_idx；
适配器把这两个字段定成必填，整条消息解析失败直接丢掉（日志：2 validation errors for GroupMessageCreateEvent）。
这里把它们改成可以没有，再让所有用到这个模型的事件重新生成校验规则。

另外：QQ 偶尔会把同一条群消息 / 私聊推两次（断线续传时补发等），见 _dedupe_messages。
"""
from __future__ import annotations

import asyncio
import contextvars
import time
from collections import OrderedDict

JOIN_EVENT = "GROUP_JOIN_REQUEST"
MEMBER_INTENT = 1 << 24                 # GROUP_MEMBER_EVENT：适配器没有这个开关
_applied = False
_extra_intent: contextvars.ContextVar[int] = contextvars.ContextVar("extra_intent", default=0)
intent_blocked: set[str] = set()        # 带上 1<<24 登录失败过的机器人：退回原来的订阅，申请改靠每分钟拉列表（plugins/joinapprove）


def apply() -> None:
    global _applied
    if _applied:
        return
    from pydantic import BaseModel

    from nonebot.adapters.qq import event as qq_event
    from nonebot.adapters.qq.models import qq as qq_models

    reply = qq_models.QQReplyMessage
    changed = False
    for name in ("message_type", "msg_idx"):
        f = reply.model_fields.get(name)
        if f is not None and f.is_required():
            f.default = None
            changed = True
    if changed:
        reply.model_rebuild(force=True)
        for mod in (qq_models, qq_event):                  # 用到它的模型（消息、各种事件）都要重建，不然还按旧规则校验
            for obj in vars(mod).values():
                if isinstance(obj, type) and issubclass(obj, BaseModel) and obj is not reply:
                    try:
                        obj.model_rebuild(force=True)
                    except Exception:  # noqa: BLE001  个别模型重建不了不影响别的
                        pass
    _join_request()
    _dedupe_messages()
    _applied = True


def wants_member_intent(bot_id: str) -> bool:
    from . import joinapprove
    from .db import use_bot
    from . import official_move
    if official_move.pending(bot_id) or bot_id in intent_blocked:
        return False
    with use_bot(bot_id):
        return joinapprove.any_enabled()


def _join_request() -> None:
    """加群申请事件：补事件类；登录时按开关多订阅 1<<24，登录不上就退回去，不能因为它让机器人连不上。"""
    from nonebot import logger
    from nonebot.adapters.qq import Adapter
    from nonebot.adapters.qq import event as qq_event
    from nonebot.adapters.qq.config import Intents

    class GroupJoinRequestEvent(qq_event.NoticeEvent):
        __type__ = JOIN_EVENT
        group_openid: str
        member_openid: str = ""
        join_request_id: str = ""
        username: str = ""
        risk_tips: str | None = None
        bot: bool | None = None
        auto_approved: dict | None = None

        def get_user_id(self) -> str:
            return self.member_openid

        def get_session_id(self) -> str:
            return f"group_{self.group_openid}_{self.member_openid}"

    qq_event.EVENT_CLASSES[JOIN_EVENT] = GroupJoinRequestEvent

    orig_to_int, orig_auth = Intents.to_int, Adapter._authenticate

    def to_int(self):
        return orig_to_int(self) | _extra_intent.get()

    async def _authenticate(self, bot, ws, shard):
        extra = MEMBER_INTENT if not bot.ready and wants_member_intent(bot.self_id) else 0
        if not extra:                       # 断线续传（Resume）不带订阅，照旧
            return await orig_auth(self, bot, ws, shard)
        token, ok = _extra_intent.set(extra), None
        try:
            ok = await orig_auth(self, bot, ws, shard)
            return ok
        except asyncio.CancelledError:      # 我们自己断开重连，不是登录被拒
            ok = True
            raise
        finally:
            _extra_intent.reset(token)
            if not ok:
                intent_blocked.add(bot.self_id)
                logger.warning(f"[自动入群] {bot.self_id} 带加群申请订阅没登录上，退回原来的订阅；申请改为每分钟拉一次列表")

    Intents.to_int = to_int
    Adapter._authenticate = _authenticate


# ---------- 同一条消息被推两次：只处理第一次 ----------
# 回复玩家的消息时带「消息 id + 第几条回复」，每次收到消息都从第 1 条数起。同一条消息被 QQ 再推一次，
# 机器人会把这条指令再跑一遍（骰子再掷一次、短信再发一次……），回复又从第 1 条数起，QQ 拒收：「消息被去重，请检查请求msgseq」，
# 监控里就多了一条「出错」（2026-12 v0.23.12 的骰子卡片、play.common 的指令都碰到过）。这里按消息 id 记住最近处理过的，重复的直接丢掉。

MSG_EVENTS = ("GROUP_AT_MESSAGE_CREATE", "GROUP_MESSAGE_CREATE", "C2C_MESSAGE_CREATE")
SEEN_TTL = 3600                 # 一小时内同一条消息只处理一次
SEEN_MAX = 5000
_seen_msgs: OrderedDict[tuple, float] = OrderedDict()


def seen_before(bot_id: str, msg_id: str, now: float | None = None, *, source=()) -> bool:
    """这条消息处理过没有；没处理过就记下来。没有 id 的一律当没见过。"""
    if not msg_id:
        return False
    now = time.time() if now is None else now
    while _seen_msgs:                                   # 先清掉过期的（按收到的先后排，最老的在前）
        k, t = next(iter(_seen_msgs.items()))
        if now - t < SEEN_TTL:
            break
        _seen_msgs.popitem(last=False)
    key = (bot_id, source, msg_id)
    if key in _seen_msgs:
        from . import timing
        timing.record("duplicate")
        return True
    if len(_seen_msgs) >= SEEN_MAX:
        _seen_msgs.popitem(last=False)
    _seen_msgs[key] = now
    return False


def _dedupe_messages() -> None:
    from nonebot import logger
    from nonebot.adapters.qq import Adapter

    orig = Adapter.dispatch_event

    def dispatch_event(self, bot, payload):
        if getattr(payload, "type", "") in MSG_EVENTS and isinstance(payload.data, dict):
            msg_id = str(payload.data.get("id") or "")
            data = payload.data
            author = data.get("author")
            peer = author.get("user_openid") or author.get("id") if isinstance(author, dict) else ""
            source = ("private", peer) if payload.type == "C2C_MESSAGE_CREATE" else ("group", data.get("group_openid") or data.get("group_id"))
            if seen_before(bot.self_id, msg_id, source=source):
                logger.info(f"[收消息] QQ 把同一条消息又推了一次，已跳过（{payload.type}）")
                return
        return orig(self, bot, payload)

    Adapter.dispatch_event = dispatch_event
