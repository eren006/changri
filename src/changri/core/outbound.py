"""主动群发送在调用者自己的季度上下文执行。只排等待信号，不另存或重放消息。"""
import asyncio
from collections import OrderedDict, deque
from contextlib import asynccontextmanager

from . import db, timing

# 同一进程的连接都由机器人主循环持有，网页操作也经 loopbridge 回到这里。
_active = {}
MAX_WAITING = 128


class _Line:
    def __init__(self):
        self.groups = OrderedDict()
        self.waiting = 0

    def advance(self, key, previous):
        if not self.groups:
            del _active[key]
            return
        if next(iter(self.groups)) == previous:
            self.groups.move_to_end(previous)
        workspace, group = next(iter(self.groups.items()))
        event = group.popleft()
        self.waiting -= 1
        if not group:
            del self.groups[workspace]
        event.set()


@asynccontextmanager
async def turn(channel, account, workspace):
    """同一发送账号逐条发，各工作区轮流。等待取消和发送失败都交棒。"""
    key = (asyncio.get_running_loop(), channel, account)
    line = _active.get(key)
    if line is None:
        line = _active[key] = _Line()
    else:
        if line.waiting >= MAX_WAITING:
            raise RuntimeError("等待发送的消息太多，请稍后再试。")
        event = asyncio.Event()
        group = line.groups.setdefault(workspace, deque())
        group.append(event)
        line.waiting += 1
        try:
            with timing.measure("queue"):
                await event.wait()
        except BaseException:
            if event.is_set():
                line.advance(key, workspace)
            else:
                group.remove(event)
                line.waiting -= 1
                if not group:
                    del line.groups[workspace]
            raise
    try:
        yield
    finally:
        line.advance(key, workspace)


def routing():
    if hasattr(db, "workspace_key"):
        from . import seasonroute
        return seasonroute
    return None


async def official(bot, *, group_openid, **kwargs):
    route = routing()
    origin = route.message_origin() if route else None
    account = str(getattr(bot, "self_id", "") or db.current_bot())
    workspace = origin.workspace if origin else account
    async with turn("official", account, workspace):
        if route:
            route.check_send(origin, account, group_openid)
        with timing.measure("official"):
            return await bot.send_to_group(group_openid=group_openid, **kwargs)


async def small(link, gid, text, at_qqs, app_id):
    from . import qqpool
    with db.use_bot(app_id):
        route = routing()
        origin = route.message_origin() if route else None
        account = str(getattr(link, "self_id", "") or app_id)
        async with turn("small", account, origin.workspace if origin else app_id):
            if route and (origin != route.message_origin() or not route.matches_current(str(gid), small=True)):
                return "等待期间群的季度归属变了，请重新核对。"
            if not qqpool.in_pool(gid):
                return "这个群已移出备用群，请核对后再试。"
            with timing.measure("small"):
                await link.send_group_text(gid, text, at_qqs)
            return ""
