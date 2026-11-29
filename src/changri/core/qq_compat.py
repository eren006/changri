"""nonebot-adapter-qq 1.7.1 的兼容补丁（启动时调用 apply()）。

回复一条「合并转发的聊天记录」时，QQ 推过来的消息里 msg_elements 只有 content，没有 message_type 和 msg_idx；
适配器把这两个字段定成必填，整条消息解析失败直接丢掉（日志：2 validation errors for GroupMessageCreateEvent）。
这里把它们改成可以没有，再让所有用到这个模型的事件重新生成校验规则。
"""
from __future__ import annotations

import asyncio
import contextvars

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
    _applied = True


def wants_member_intent(bot_id: str) -> bool:
    from . import joinapprove
    from .db import use_bot
    if bot_id in intent_blocked:
        return False
    with use_bot(bot_id):
        return joinapprove.enabled()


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
