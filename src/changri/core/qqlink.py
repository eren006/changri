"""QQ 号连接层：连到 NapCat / LLBot（OneBot 11 正向 WebSocket），只做两件事——听群消息、改群名。

这一层不碰数据库、不发消息，只负责：保持连接（断了自动重连）、把群消息整理成 GroupMsg 交给回调、
提供 set_group_name / group_list / login_info。群号池、进 log 等逻辑在上层。设计见 docs/QQ号监听与改群名设计.md。
"""
import asyncio
import inspect
import itertools
import json
import logging
import re
import time
from dataclasses import dataclass, field

from . import repair

log = logging.getLogger("qqlink")

ALLOWED_ACTIONS = {"set_group_name", "get_group_list", "get_login_info", "get_group_member_list", "send_group_msg", "get_msg", "get_forward_msg", "set_group_add_request", "delete_msg"}     # 只放行这几个：不踢人、不禁言；delete_msg 只在有人回复一条消息发「撤回」时用（core/qqrecall.py）；set_group_add_request 只用来批准加群申请；send_group_msg 只给房间群提示用；get_msg / get_forward_msg 只读（补录合并转发）


class QQLinkError(Exception):
    pass


@dataclass
class GroupMsg:
    self_id: str
    group_id: str
    user_id: str
    nickname: str
    text: str
    time: int
    message_id: str
    reply_id: str = ""                                      # 回复了哪条消息（补录：回复合并转发发「补录」）
    forward_ids: list = field(default_factory=list)         # 这条消息本身是合并转发：转发记录的 id
    plain: str = ""                                         # 去掉所有 @ 之后的文字（@ 的昵称里可能有空格，从 text 里切不干净）


_CQ = re.compile(r"\[CQ:([A-Za-z0-9_-]+)((?:,[^\[\]]*)?)\]")


def _uncq(s: str) -> str:
    return s.replace("&#91;", "[").replace("&#93;", "]").replace("&#44;", ",").replace("&amp;", "&")


def to_segments(message) -> list[dict]:
    """小号程序的「消息格式」有两种：Array（一段一段）和 String（一整串，引用写成 [CQ:reply,id=1]）。都变成一段一段的，后面只认这一种。"""
    if isinstance(message, list):
        return [s for s in message if isinstance(s, dict)]
    if not isinstance(message, str):
        return []
    out, pos = [], 0
    for m in _CQ.finditer(message):
        if m.start() > pos:
            out.append({"type": "text", "data": {"text": _uncq(message[pos:m.start()])}})
        data = dict(kv.split("=", 1) for kv in m[2].split(",") if "=" in kv)
        out.append({"type": m[1], "data": {k: _uncq(v) for k, v in data.items()}})
        pos = m.end()
    if pos < len(message):
        out.append({"type": "text", "data": {"text": _uncq(message[pos:])}})
    return out


def segments_to_text(message) -> str:
    """OneBot 消息（字符串或消息段数组）转成纯文字；图片、表情等写成 [图片] 这样的占位。"""
    out = []
    for seg in to_segments(message):
        kind, data = seg.get("type"), seg.get("data") if isinstance(seg.get("data"), dict) else {}
        if kind == "text":
            out.append(str(data.get("text", "")))
        elif kind == "at":
            out.append("@" + str(data.get("name") or data.get("qq") or ""))
        elif kind == "image":
            out.append("[图片]")
        elif kind == "face":
            out.append("[表情]")
        elif kind in ("reply", "json", "xml"):
            continue
        else:
            out.append(f"[{kind}]")
    return "".join(out).strip()


def parse_group_message(ev: dict) -> GroupMsg | None:
    """不是群消息返回 None。"""
    if ev.get("post_type") != "message" or ev.get("message_type") != "group":
        return None
    # 各家实现偶尔给出奇怪的字段（sender 不是对象、消息段里混着字符串、time 不是数字）：能认的认，认不出的当没有，不抛错
    sender = ev.get("sender") if isinstance(ev.get("sender"), dict) else {}
    nick = str(sender.get("card") or sender.get("nickname") or ev.get("user_id", ""))
    segs = to_segments(ev.get("message"))
    text = segments_to_text(segs) or str(ev.get("raw_message", "")).strip()

    def seg_data(s) -> dict:
        return s.get("data") if isinstance(s.get("data"), dict) else {}
    reply = next((str(seg_data(s).get("id", "")) for s in segs if s.get("type") == "reply"), "")
    fwd = [str(seg_data(s)["id"]) for s in segs if s.get("type") == "forward" and seg_data(s).get("id")]
    try:
        ts = int(float(ev.get("time") or 0)) or int(time.time())
    except (TypeError, ValueError):
        ts = int(time.time())
    return GroupMsg(self_id=str(ev.get("self_id", "")), group_id=str(ev.get("group_id", "")),
                    user_id=str(ev.get("user_id", "")), nickname=nick, text=text,
                    time=ts, message_id=str(ev.get("message_id", "")),
                    reply_id=reply, forward_ids=fwd, plain=segments_to_text([s for s in segs if s.get("type") != "at"]))


def _msg_id(x: str):
    """消息编号有的实现是数字（可能是负数），有的是一串字母。"""
    return int(x) if re.fullmatch(r"-?\d+", x) else x


def forward_nodes(data) -> list[dict]:
    """get_forward_msg 的结果 → [{ts, qq, nickname, text}]。兼容 NapCat / LLBot / SnowLuma 的几种写法（messages / message，content / message）。
    转发里再套的转发不展开，写成 [合并转发]。"""
    if isinstance(data, dict):
        data = data.get("messages") or data.get("message") or []
    out = []
    for n in data or []:
        if not isinstance(n, dict):
            continue
        if n.get("type") == "node":                         # 有的实现每条外面再包一层 {type: node, data: {...}}
            n = n.get("data") or {}
        sender = n.get("sender") or {}
        body = n.get("message", n.get("content"))
        if any(s.get("type") == "forward" for s in to_segments(body)):
            text = "[合并转发]"
        else:
            text = segments_to_text(body) if body is not None else ""
        out.append({"ts": int(n.get("time") or 0), "qq": str(sender.get("user_id") or n.get("user_id") or n.get("uin") or ""),
                    "nickname": str(sender.get("card") or sender.get("nickname") or n.get("nickname") or n.get("name") or ""),
                    "text": text})
    return out


# ---------- 连不上的原因：翻成管理员看得懂的话 ----------
# 装的人大多没有电脑基础（作者 2026-12-01 定）：页面上只给「出了什么事 → 怎么办」，报错原文另存一份，收在折叠的「给作者看的原文」里。

_LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1", "0.0.0.0"}
_NO_ROUTE = {101, 113, 10051, 10065}          # 网络不可达 / 没有路由（Linux、Windows 的编号）
_CONNECT_TIPS = "请检查：① 小号程序（LLBot / NapCat 等）开着，QQ 已经登录；② 小号程序里打开了「正向 WebSocket」（也叫 WebSocket 服务端）；③ 那里填的端口，和这里地址最后的数字一样。"


def _host_of(url: str) -> str:
    from urllib.parse import urlsplit
    try:
        return (urlsplit(url).hostname or "").lower()
    except ValueError:
        return ""


def explain_connect_error(e: BaseException, url: str = "") -> tuple[str, str]:
    """连小号程序失败时的原因，返回 (一句话说出了什么事, 怎么办)。认不出来的也给一句中文，不贴英文原文。"""
    names = {c.__name__ for c in type(e).__mro__}
    local = _host_of(url) in _LOCAL_HOSTS
    wss = url.strip().lower().startswith("wss://")
    if "InvalidURI" in names or (isinstance(e, ValueError) and "port" in str(e).lower()):
        return ("地址的格式不对",
                "地址要写成 ws://127.0.0.1:3001 这样：以 ws:// 开头，后面是 IP 地址、英文冒号和端口号（端口是 1 到 65535 之间的数字）。改好点「保存并重连」。")
    if isinstance(e, ConnectionRefusedError):
        where = ("如果小号程序装在另一台电脑上，地址不能写 127.0.0.1，要写那台电脑的 IP。" if local
                 else "如果小号程序就装在这台服务器上，地址改成 ws://127.0.0.1:端口；装在别的电脑上，那台电脑的防火墙或安全组要放行这个端口。")
        return ("这个地址上没有小号程序在等着连接", _CONNECT_TIPS + where)
    if isinstance(e, TimeoutError) or "TimeoutError" in names:
        return ("等了很久，对方一直没有回应",
                "多半是地址里的 IP 写错了，或者被防火墙拦住了。请核对地址；小号程序装在别的电脑上的话，到那台电脑（或云服务器的「安全组」）放行这个端口。")
    if "gaierror" in names:
        return ("地址里的电脑名找不到", "请检查地址有没有打错。小号程序和机器人装在同一台服务器上时，地址写成 ws://127.0.0.1:端口 就行。")
    if "SSLError" in names or "SSLCertVerificationError" in names:
        return ("地址开头写成了 wss://，但小号程序那边没开加密", "把地址开头的 wss:// 改成 ws://，再点「保存并重连」。")
    if "InvalidStatus" in names or "InvalidStatusCode" in names:
        resp = getattr(e, "response", None)
        code = getattr(resp, "status_code", None) or getattr(e, "status_code", None)
        if code in (401, 403):
            return ("口令不对，小号程序拒绝了连接",
                    "请把小号程序里设的 Token 原样填进这里的「口令」（那边没设 Token 就留空），点「保存并重连」。")
        if code == 404:
            return ("地址后面多了一段", "地址一般只写到端口为止，比如 ws://127.0.0.1:3001，后面不要再加斜杠或别的字。")
    if "InvalidHandshake" in names:
        return ("这个端口上开着的不是小号的 WebSocket 连接",
                "可能填成了网页或 HTTP 用的端口。请到小号程序里看「正向 WebSocket」用的是哪个端口，把地址最后的数字改成它。")
    if "ConnectionClosed" in names:
        return ("连上以后又被小号程序断开了",
                "小号程序可能正在重启，等一会儿会自动重连。一直这样的话，多半是口令不对：请核对这里的「口令」和小号程序里的 Token 是否一样。")
    if isinstance(e, (ConnectionResetError, ConnectionAbortedError, EOFError)):
        return ("刚连上就被对方断开了",
                ("地址开头一般要写 ws://，不要写 wss://。" if wss else "")
                + "小号程序可能正在重启，等一会儿会自动重连；一直这样的话，请核对口令，并确认这个端口确实是小号程序的「正向 WebSocket」端口。")
    if isinstance(e, OSError) and getattr(e, "errno", None) in _NO_ROUTE:
        return ("这台服务器到不了那个地址",
                "请检查地址里的 IP 有没有写错；小号程序装在别的电脑上的话，确认两台电脑之间网络是通的。")
    return ("没连上，原因这里认不出来",
            "请先检查：小号程序开着、QQ 已经登录，这里的地址和口令跟小号程序里的一致。一直不行，就把下面「给作者看的原文」截图发给作者。")
def call_in_loop(loop: asyncio.AbstractEventLoop, fn) -> None:
    """在 loop 里执行 fn()：当前就在这个循环里就直接做，在别的线程（比如后台网页）就排进那个循环。循环已经停了就不做。"""
    try:
        running = asyncio.get_running_loop()
    except RuntimeError:
        running = None
    if running is loop:
        fn()
    elif loop.is_running():
        loop.call_soon_threadsafe(fn)


class QQLinkTimeout(QQLinkError):
    """等了很久，QQ 号没有回应。"""


class QQLink:
    def __init__(self, url: str, token: str = "", on_group_message=None, on_group_join=None, on_group_recall=None, on_group_request=None):
        self.url, self.token = url, token
        self.on_group_message = on_group_message
        self.on_group_request = on_group_request    # fn(group_id, user_id, flag)：有人申请加群（OneBot 的 request/group/add；邀请机器人进群的 invite 不管）
        self.on_group_recall = on_group_recall      # fn(group_id, message_id)：有人撤回了群消息（OneBot 的 group_recall 通知）
        self.on_group_join = on_group_join          # fn(group_id, user_id)：有人进群（OneBot 的 group_increase 通知）
        self.self_id = ""                  # 连上后从事件里得到
        self.connected = False
        self.last_event = 0.0              # 最近一次收到任何事件的时间
        self.last_error = ""               # 连不上的原因（一句中文，给页面看）；连上了是空串
        self.last_error_how = ""           # 怎么办
        self.last_error_raw = ""           # 报错原文：只放进折叠的「给作者看的原文」和日志
        self.online: bool | None = None    # 心跳里带的「QQ 号是否在线」；没带就是 None（当作正常）
        self._ws = None
        self._loop: asyncio.AbstractEventLoop | None = None   # run() 跑在哪个事件循环里；别的线程要停这条连接时，把关连接的事交回这个循环
        self._pending: dict[str, asyncio.Future] = {}
        self._seq = itertools.count(1)
        self._stop = False

    # ---------- 连接 ----------

    async def run(self) -> None:
        """收消息的循环只做两件事：API 的返回当场交给等它的 call()，事件排进队列交给 _work 按顺序处理。
        不能在这里直接 await 回调：回调里常常要再调这个号的接口（房间群里回话、改群名、查群成员），
        那个返回也要靠这个循环来收，循环被回调占着就收不到，每次都白等到超时（「QQ 号没有回应」）。"""
        import websockets
        events: asyncio.Queue = asyncio.Queue()
        self._loop = asyncio.get_running_loop()
        worker = self._loop.create_task(self._work(events))
        delay = 1.0
        try:
            while not self._stop:
                try:
                    headers = {"Authorization": f"Bearer {self.token}"} if self.token else None
                    async with websockets.connect(self.url, additional_headers=headers, open_timeout=10, max_size=8 * 1024 * 1024) as ws:
                        self._ws, self.connected, delay = ws, True, 1.0
                        self.last_error = self.last_error_how = self.last_error_raw = ""
                        async for raw in ws:
                            data = self._parse(raw)
                            if data is not None and not self._take_reply(data):
                                if repair.enter():
                                    events.put_nowait(data)
                except asyncio.CancelledError:
                    raise
                except Exception as e:                      # 断线、连不上、口令错：记下原因，退避后重连
                    raw = f"{type(e).__name__}: {e}"[:200]
                    if raw != self.last_error_raw:      # 同一个原因反复重连只记一次
                        log.info("连 QQ 号（%s）失败：%s", self.url, raw)
                    self.last_error, self.last_error_how = explain_connect_error(e, self.url)
                    self.last_error_raw = raw
                finally:
                    self.connected, self._ws = False, None
                    self._fail_pending()
                if self._stop:
                    break
                await asyncio.sleep(delay)
                delay = min(delay * 2, 30.0)
        finally:
            worker.cancel()
            while not events.empty():
                events.get_nowait()
                repair.leave()

    async def _work(self, events: asyncio.Queue) -> None:
        """按收到的顺序一条一条处理事件（同一个群里发言、到场的先后不会乱）。一条出错（包括格式不对）不影响后面的，也不会断线。"""
        while True:
            data = await events.get()
            try:
                await self._dispatch(data)
            except Exception:
                log.exception("处理 QQ 号事件出错")
            finally:
                repair.leave()

    def stop(self) -> None:
        """停掉这条连接。哪个线程都能调：后台网页（Flask 的线程）里删 QQ 号连接时也会调到这里，
        那个线程没有事件循环，不能直接 ensure_future（以前这样写，后台删连接时报「no current event loop」）。
        所以关连接这件事交回 run() 所在的循环去做。"""
        self._stop = True
        ws, loop = self._ws, self._loop
        if ws is None or loop is None or loop.is_closed():
            return
        call_in_loop(loop, lambda: loop.create_task(ws.close()))

    def _fail_pending(self) -> None:
        for fut in self._pending.values():
            if not fut.done():
                fut.set_exception(QQLinkError("连接断开了"))
        self._pending.clear()

    @staticmethod
    def _parse(raw) -> dict | None:
        """不是 JSON 对象（坏数据、数组、数字）返回 None，直接丢掉。"""
        try:
            data = json.loads(raw)
        except ValueError:
            return None
        return data if isinstance(data, dict) else None

    def _take_reply(self, data: dict) -> bool:
        """是 API 的返回：交给等它的 call()，返回 True。"""
        echo = data.get("echo")
        if echo is None or str(echo) not in self._pending:
            return False
        fut = self._pending.pop(str(echo))
        if not fut.done():
            fut.set_result(data)
        return True

    @repair.operation
    async def _handle(self, raw) -> None:
        """一条消息当场处理完（测试直接调）。run() 里事件走队列，原因见 run 的说明。"""
        data = self._parse(raw)
        if data is not None and not self._take_reply(data):
            await self._dispatch(data)

    async def _dispatch(self, data: dict) -> None:
        self.last_event = time.time()
        if data.get("post_type") == "meta_event":
            status = data.get("status") if isinstance(data.get("status"), dict) else {}
            if "online" in status:
                self.online = bool(status["online"])
        if data.get("self_id"):
            self.self_id = str(data["self_id"])
        if data.get("post_type") == "notice" and data.get("notice_type") == "group_increase" and data.get("group_id") and self.on_group_join:
            try:
                res = self.on_group_join(str(data["group_id"]), str(data.get("user_id") or ""))
                if inspect.isawaitable(res):
                    await res
            except Exception:
                log.exception("处理进群通知出错")
            return
        if data.get("post_type") == "request":
            if data.get("request_type") == "group" and data.get("sub_type") == "add" and data.get("group_id") and data.get("flag") and self.on_group_request:
                try:
                    res = self.on_group_request(str(data["group_id"]), str(data.get("user_id") or ""), str(data["flag"]))
                    if inspect.isawaitable(res):
                        await res
                except Exception:
                    log.exception("处理加群申请出错")
            return
        if data.get("post_type") == "notice" and data.get("notice_type") == "group_recall" and data.get("message_id") and self.on_group_recall:
            try:
                res = self.on_group_recall(str(data.get("group_id") or ""), str(data["message_id"]))
                if inspect.isawaitable(res):
                    await res
            except Exception:
                log.exception("处理撤回通知出错")
            return
        msg = parse_group_message(data)
        if msg and self.on_group_message:
            try:
                res = self.on_group_message(msg)
                if inspect.isawaitable(res):
                    await res
            except Exception:
                log.exception("处理群消息出错")

    # ---------- 接口 ----------

    async def call(self, action: str, params: dict | None = None, timeout: float = 10.0):
        if action not in ALLOWED_ACTIONS:
            raise QQLinkError(f"不允许的操作：{action}")
        if not self.connected or self._ws is None:
            raise QQLinkError("QQ 号没有连上")
        echo = str(next(self._seq))
        fut = asyncio.get_running_loop().create_future()
        self._pending[echo] = fut
        await self._ws.send(json.dumps({"action": action, "params": params or {}, "echo": echo}))
        try:
            resp = await asyncio.wait_for(fut, timeout)
        except asyncio.TimeoutError:
            self._pending.pop(echo, None)
            raise QQLinkTimeout("QQ 号没有回应") from None
        if resp.get("status") == "failed" or resp.get("retcode", 0) not in (0, 1):     # OneBot：ok=0、async=1，其余都是失败
            log.info("QQ 号接口 %s 没办成：%s", action, {k: resp.get(k) for k in ("retcode", "wording", "message")})
            raise QQLinkError(str(resp.get("wording") or resp.get("message") or "QQ 号那边没办成（它没说原因）"))
        return resp.get("data")

    async def set_group_name(self, group_id: str, name: str) -> None:
        name = name.strip()
        if not name:
            raise QQLinkError("群名不能为空")
        await self.call("set_group_name", {"group_id": int(group_id), "group_name": name})

    async def approve_join(self, flag: str) -> None:
        """批准一条加群申请（只批准，没有拒绝）。"""
        await self.call("set_group_add_request", {"flag": flag, "sub_type": "add", "approve": True})

    async def send_group_text(self, group_id: str, text: str, at_qqs: list[str] | None = None) -> None:
        """在群里发一条文字，开头 @ 指定的人（QQ 号）。不可能存在的 QQ 号跳过不 @。"""
        from .qqnum import can_at
        segs = []
        for q in at_qqs or []:
            if not can_at(q):                   # 绑错的号：只跳过它，不让整条消息发不出去
                log.info("跳过一个不能 @ 的 QQ 号（绑错了）")
                continue
            segs += [{"type": "at", "data": {"qq": str(q)}}, {"type": "text", "data": {"text": " "}}]
        segs.append({"type": "text", "data": {"text": text}})
        await self.call("send_group_msg", {"group_id": int(group_id), "message": segs})

    async def forward_of(self, reply_id: str = "", forward_id: str = "") -> list[dict]:
        """读一条合并转发里的每条消息。给 forward_id 直接读；给 reply_id（被回复的那条）先取那条消息、找出里面的转发。"""
        if not forward_id and reply_id:
            msg = await self.call("get_msg", {"message_id": int(reply_id) if reply_id.isdigit() else reply_id})
            segs = to_segments((msg or {}).get("message"))
            forward_id = next((str((s.get("data") or {}).get("id", "")) for s in segs if isinstance(s, dict) and s.get("type") == "forward"), "")
            inline = next(((s.get("data") or {}).get("content") for s in segs if isinstance(s, dict) and s.get("type") == "forward"), None)
            if inline:                                       # 有的实现把转发内容直接放在消息段里
                return forward_nodes(inline)
        if not forward_id:
            raise QQLinkError("回复的那条不是合并转发")
        data = await self.call("get_forward_msg", {"id": forward_id, "message_id": forward_id}, timeout=20.0)
        return forward_nodes(data)

    async def message_of(self, message_id: str) -> dict:
        """一条消息是谁、在哪个群发的：{"qq", "group_id"}，没给的是空串。"""
        d = await self.call("get_msg", {"message_id": _msg_id(message_id)})
        d = d if isinstance(d, dict) else {}
        sender = d.get("sender") if isinstance(d.get("sender"), dict) else {}
        return {"qq": str(sender.get("user_id") or d.get("user_id") or ""), "group_id": str(d.get("group_id") or "")}

    async def delete_msg(self, message_id: str) -> None:
        """撤回一条消息。别人的消息要这个号是群主或管理员。"""
        await self.call("delete_msg", {"message_id": _msg_id(message_id)})

    async def group_list(self) -> list[dict]:
        return await self.call("get_group_list") or []

    async def member_rows(self, group_id: str) -> list[dict]:
        """群里所有成员：[{"qq": QQ 号, "role": owner / admin / member}]（要这个号自己在群里）。
        要强制刷新：不带 no_cache，SnowLuma 会给缓存的旧名单，刚进群的人看不到。"""
        rows = await self.call("get_group_member_list", {"group_id": int(group_id), "no_cache": True})
        if rows is None:
            raise QQLinkError("没拿到群成员名单")
        return [{"qq": str(r.get("user_id")), "role": str(r.get("role") or "member")} for r in rows if r.get("user_id")]

    async def member_list(self, group_id: str) -> list[str]:
        """群里所有成员的 QQ 号。"""
        return [r["qq"] for r in await self.member_rows(group_id)]

    async def login_info(self) -> dict:
        return await self.call("get_login_info") or {}
