"""自动批准入群（不依赖 NoneBot）：只批备用群池里、归这一方的群。
- 归 QQ 小号的群（pool_groups 里 qq:群号 那行）：小号收到 OneBot 的加群申请，调 set_group_add_request。
- 归官方机器人的群：收 GROUP_JOIN_REQUEST 事件，另外每分钟拉一遍申请列表补漏，调 approval_join_request。
哪个号批，哪个号就要是这个群的管理员。一个群归谁看 pool_groups.moved（见 handover.py）。
官方给了风险提示的申请、机器人账号的申请不自动批，留给管理员在 QQ 里处理。"""
import time

from . import pool, qqpool
from .db import get_config, set_config

KEY = "join_approve"
DONE_TTL = 600          # 同一条申请批过以后多久内不再批（事件和补漏会撞上）
BACKOFF = 600           # 拉不到申请列表的群（多半不是管理员）歇多久
PER_ROUND = 20          # 每轮最多拉几个群：官方接口每分钟 30 次

_done: dict[tuple, float] = {}
_skip: dict[tuple[str, str], float] = {}
_cursor: dict[str, int] = {}


def enabled() -> bool:
    """没手动设过的：连着 QQ 小号（双骰）就默认开，纯官方默认关。"""
    v = get_config(KEY, "")
    return v == "1" if v else any(r["enabled"] for r in qqpool.links())


def any_enabled() -> bool:
    """接收事件是官骰级的，真正审批前仍按群核对季度。"""
    from . import seasonwork
    for k in ["", *seasonwork.extra_keys()]:
        with seasonwork.scope(k):
            if enabled():
                return True
    return False


def save(on: bool) -> None:
    set_config(KEY, "1" if on else "0")


def allowed(bot_id: str, group_openid: str) -> bool:
    from . import seasonwork, seasonroute
    keys = seasonwork.extra_keys()
    if keys and not group_openid.startswith(pool.QQ_PREFIX):
        key = seasonroute.resolve(group_openid, "", keys)
        if key is None:
            return False
        with seasonwork.scope(key):
            return enabled() and pool.is_room_group(bot_id, group_openid)
    return enabled() and pool.is_room_group(bot_id, group_openid)


def allowed_qq(bot_id: str, gid: str) -> bool:
    return allowed(bot_id, pool.QQ_PREFIX + str(gid))


def claim(*key) -> bool:
    """占住这条申请；已经有人在批、或刚批过返回 False。没批成要 release，下一轮还能再试。"""
    now = time.time()
    for k in [k for k, t in _done.items() if now - t > DONE_TTL]:
        _done.pop(k, None)
    if key in _done:
        return False
    _done[key] = now
    return True


def release(*key) -> None:
    _done.pop(key, None)


def skip_reason(req: dict) -> str:
    """官方的一条申请为什么不用我们批；空串 = 该批。"""
    if not req.get("member_openid") or not req.get("join_request_id"):
        return "缺申请人或申请 ID"
    if req.get("auto_approved"):
        return "平台的自动审批已经放行"
    if req.get("bot"):
        return "申请人是机器人账号"
    if req.get("risk_tips"):
        return f"QQ 提示有风险：{req['risk_tips']}"
    return ""


def groups_to_poll(bot_id: str) -> list[str]:
    """这一轮要拉申请列表的官方备用群：轮着来，歇着的跳过。"""
    now = time.time()
    from . import seasonwork
    gs = []
    for k in ["", *seasonwork.extra_keys()]:
        with seasonwork.scope(k):
            if k and not enabled():
                continue
            gs.extend(g["group_openid"] for g in pool.all_groups()
                      if g["bot_id"] == bot_id and not pool.is_qq_only(g)
                      and pool.is_room_group(bot_id, g["group_openid"])
                      and _skip.get((bot_id, g["group_openid"]), 0) <= now)
    gs = list(dict.fromkeys(gs))
    if len(gs) <= PER_ROUND:
        return gs
    at = _cursor.get(bot_id, 0) % len(gs)
    _cursor[bot_id] = at + PER_ROUND
    return (gs + gs)[at:at + PER_ROUND]


def back_off(bot_id: str, group_openid: str) -> None:
    _skip[(bot_id, group_openid)] = time.time() + BACKOFF
