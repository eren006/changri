"""发不进去的群：QQ 说「群已注销」「机器人非群成员」的群记下来，之后自动复盘直接跳过，后台只提醒一次（作者 2026-12-03）。
机器人在这个群里又收到消息（被重新拉进群、有人在群里说话）就自动去掉，恢复照常发。按机器人分开记，存在这个机器人的 config 里。"""
import json
import time

from .db import get_config, set_config, use_bot

KEY = "gone_groups"
KEEP = 90 * 86400          # 记了 90 天还没回来的就不记了（免得越攒越多）


def _load() -> dict[str, int]:
    try:
        d = json.loads(get_config(KEY, "") or "{}")
        return d if isinstance(d, dict) else {}
    except ValueError:
        return {}


def is_gone(bot_id: str, group_openid: str) -> bool:
    if not group_openid:
        return False
    with use_bot(bot_id):
        return group_openid in _load()


def mark(bot_id: str, group_openid: str, now: float | None = None) -> bool:
    """记下这个群发不进去了。返回是不是第一次记（第一次才提醒）。"""
    if not group_openid:
        return False
    now = int(now or time.time())
    with use_bot(bot_id):
        d = {k: v for k, v in _load().items() if now - int(v or 0) < KEEP}
        first = group_openid not in d
        d[group_openid] = d.get(group_openid, now)
        set_config(KEY, json.dumps(d))
    return first


def clear(bot_id: str, group_openid: str) -> bool:
    """这个群又有动静了：去掉记录。返回原来有没有记。"""
    if not group_openid:
        return False
    with use_bot(bot_id):
        d = _load()
        if group_openid not in d:
            return False
        d.pop(group_openid)
        set_config(KEY, json.dumps(d))
    return True
