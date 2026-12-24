"""房间群的群名没改成时记一笔，QQ 小号恢复后自动补改（作者 2026-12-24）。
只记「哪个群欠着」，不记当时要改成什么：补的时候按这个群现在的样子重新算——房间还开着就是房间名，已经结束就是空闲名。
欠账存在各机器人自己的设置里，重启不丢；改群名都在主循环里做，后台网页通过 loopbridge 过来。"""
import json
import logging
import time

from .db import get_config, set_config, use_bot

log = logging.getLogger("changri.roomnames")
KEY = "qqlink_names_owed"
RETRY_FIRST, RETRY_MAX = 30, 600                    # 小号在线却改不成（多半不是管理员）：隔 30 秒、1 分、2 分……最多 10 分钟试一次
_retry: dict[tuple[str, str], tuple[float, float]] = {}     # (机器人, 群号) -> (下次什么时候试, 隔多久)


def owed() -> list[str]:
    """当前机器人还欠着没改的群号。"""
    try:
        v = json.loads(get_config(KEY, "") or "[]")
    except ValueError:
        return []
    return [str(x) for x in v] if isinstance(v, list) else []


def note(bot_id: str, gid: str, ok: bool) -> None:
    """记一次改群名的结果：没成就欠着，成了就销掉。"""
    with use_bot(bot_id):
        cur = owed()
        if ok and gid in cur:
            set_config(KEY, json.dumps([x for x in cur if x != gid]))
        elif not ok and gid not in cur:
            set_config(KEY, json.dumps([*cur, gid]))
    if ok:
        _retry.pop((bot_id, gid), None)


def _rows(bot_id: str) -> dict[str, dict]:
    """归小号管的房间群：{群号: 群}。"""
    from . import pool, qqpool
    return {str(g["real_gid"]): g for g in pool.all_groups() if g["bot_id"] == bot_id and pool.is_qq_only(g) and not g["moved"] and qqpool.in_pool(g["real_gid"])}


def wanted(g) -> str:
    """这个群现在应该叫什么。"""
    from . import qqpool, rooms
    room = rooms.get(g["room_id"]) if g["state"] == "occupied" and g["room_id"] else None
    if room:
        return qqpool.room_name(room, [m["name"] for m in rooms.members(room["id"])])
    return qqpool.free_name(g["set_name"])


async def _fix(bot_id: str, gid: str) -> str:
    """按现在的样子改一个群。改的这一会儿里房间刚好开始 / 结束了，就再改一次。返回空串表示成功。"""
    from . import qqmanager
    for _ in range(2):
        g = _rows(bot_id).get(gid)
        if not g:
            note(bot_id, gid, True)                 # 群已经移出或转给官方机器人：不归小号改了
            return ""
        name = wanted(g)
        err = await qqmanager.room_rename(bot_id, g, name)
        if err:
            return err
        now = _rows(bot_id).get(gid)
        if not now or wanted(now) == name:
            return ""
    return ""


async def retry_owed(bot_id: str, now: float | None = None) -> int:
    """定时调用：小号在线就把欠着的群名补上。返回补成了几个。"""
    from . import pool
    now = time.time() if now is None else now
    done = 0
    with use_bot(bot_id):
        for gid in owed():
            key, g = (bot_id, gid), _rows(bot_id).get(gid)
            if g and not pool.link_ready(g):
                _retry.pop(key, None)               # 还掉着线：不试；一恢复马上补，不用等间隔
                continue
            due, gap = _retry.get(key, (0, RETRY_FIRST))
            if now < due:
                continue
            _retry[key] = (now + gap, min(gap * 2, RETRY_MAX))
            if not await _fix(bot_id, gid):
                done += 1
    return done


async def redo_all(bot_id: str) -> tuple[int, list[str]]:
    """后台「重新改群名」：正在用的、等人退群的、欠着的群全部重改一遍。返回 (改成几个, 没改成的群号)。
    空闲又没欠着的群不碰：可能是管理员特意起的名字。"""
    from . import pool, qqmanager
    ok, bad = 0, []
    with use_bot(bot_id):
        due = set(owed())
        for gid, g in _rows(bot_id).items():
            if g["state"] == "free" and gid not in due:
                continue
            if not pool.link_ready(g):              # 小号不在线：不用一个个等它没回应，记下来等恢复了自动补
                note(bot_id, gid, False)
                bad.append(gid)
            elif await _fix(bot_id, gid):
                bad.append(gid)
            else:
                ok += 1
    for k in [k for k in qqmanager._group_cache if k[0] == bot_id]:
        qqmanager._group_cache.pop(k)                # 群列表缓存着旧群名，改完让页面重新取
    return ok, bad
