"""运行记录：程序在内存里留着最近的运行记录（黑窗口里打印的那些），作者在监控后台点「要运行记录」时传过去，帮装的人排查问题。

作者 2026-12-02 定：默认允许，后台「基础」设置里「允许作者调取运行记录」能关；关掉「匿名使用情况上报」也一起关（收不到作者的要求）。
什么时候传：作者点了以后，这台机器每 30 秒单独检查一次，也保留每小时上报使用情况时从回复里得知的旧方式，就传一份；装的人也可以在后台总览点「马上发给作者」。

传之前在本机先处理好，不是传上去再删：
  - 不带聊天内容：只留长日bot 自己写的记录（它自己不记玩家说的话）、定时任务，和所有程序的警告 / 报错；
    NoneBot 收到消息的那些行（里面有消息原文）整行不留。扩展写的普通记录也不留。
  - QQ 号、群号这类长数字只留后 4 位；openid、密钥样的长串只留后 4 位；小手机激活码整个抹掉；带 secret / token / 口令 的一行，值抹掉。
  - 电脑上的用户文件夹（C:\\Users\\某某、/home/某某）换成 ~。
  - 每行最多 300 字，报错的堆栈只留最后 8 行。
只存在内存里（最多 2000 行），不写文件；重启就清空。
"""
from __future__ import annotations

import collections
import json
import re
import threading
import time
import traceback
import urllib.request

KEEP = 2000
LINE_MAX = 300
TRACE_TAIL = 8
DEFAULT_URL = "https://system.changri.work/api/runlog"
SEND_GAP = 600                     # 10 分钟内最多传一次（作者那边每天也有上限）

_buf: collections.deque = collections.deque(maxlen=KEEP)
_lock = threading.Lock()
_last_send = [0.0]
_send_lock = threading.Lock()
_installed = [False]

_DIGITS = re.compile(r"(?<![\dA-Za-z])\d{6,}(?![\dA-Za-z])")
_LONG = re.compile(r"[A-Za-z0-9_\-]{24,}")
_CODE_NAME = re.compile(r"_*[a-z][a-z0-9]*(?:_+[a-z0-9]+)+_*")
_PHONE_CODE = re.compile(r"(?<![A-Za-z0-9])[A-HJ-NP-Z2-9]{10}(?![A-Za-z0-9])")
_KV_SECRET = re.compile(r"((?:secret|token|password|passwd|appsecret|口令|密码|激活码)\s*[=:：]\s*)\S+", re.I)
_HOME = re.compile(r"([A-Za-z]:\\Users\\|/home/|/Users/)[^\\/\s]+", re.I)
_TAG = re.compile(r"</?(?:[a-z]+|[a-z]+-[a-z]+|lc|le|lg|ly|lr|lm|lu|y|g|r|e|c|b|i|u|s)>", re.I)   # loguru 的颜色标记

# NoneBot 自己的普通记录里，只留这几种（不带消息原文）：哪个指令接手、跑完没有
_NB_KEEP = ("Event will be handled by", "running complete", "Running Matcher", "Succeeded to load", "Failed to load",
            "Bot ", "Application startup", "Uvicorn running", "Shutting down", "Waiting for")
_NB_DROP = ("Received", "message", "Message", "event", "Event")


def _last4(m) -> str:
    s = m.group(0)
    return s if _CODE_NAME.fullmatch(s) else "…" + s[-4:]


def clean(text: str) -> str:
    """一行文字：抹掉号码、密钥、激活码、用户文件夹，截到 300 字。"""
    t = _TAG.sub("", str(text or ""))
    t = _KV_SECRET.sub(lambda m: m.group(1) + "<抹掉了>", t)
    t = _HOME.sub(lambda m: "~", t)
    t = _PHONE_CODE.sub("<激活码>", t)
    t = _LONG.sub(_last4, t)
    t = _DIGITS.sub(_last4, t)
    t = t.replace("\r", "").replace("\n", " ⏎ ")
    return t[:LINE_MAX] + ("…" if len(t) > LINE_MAX else "")


def keep(name: str, level: int, text: str) -> bool:
    """这条记录要不要留。name 是写记录的模块（changri.plugins.xxx、nonebot、uvicorn…）。"""
    name = name or ""
    if level >= 30:                                     # 警告、报错：谁写的都留（已经抹掉号码）
        return True
    if name.startswith("changri"):
        return True
    if name.startswith("apscheduler") and "_runlog_check" in text:
        return False  # 不让每半分钟的普通轮询记录挤掉真正要看的故障。警告和错误仍保留。
    if name.startswith(("apscheduler", "uvicorn")):
        return True
    if name.startswith("nonebot"):
        if any(k in text for k in _NB_KEEP) and not text.startswith("Received"):
            return True
        return False                                    # 收到的消息、事件原文：不留
    return False                                        # 扩展、别的库的普通记录：不留


def add(ts: float, level: str, name: str, text: str, trace: str = "") -> None:
    line = f"{time.strftime('%m-%d %H:%M:%S', time.localtime(ts))} {level[:5]:<5} [{(name or '?').rsplit('.', 1)[-1][:24]}] {clean(text)}"
    rows = [line]
    if trace:
        rows += ["    " + clean(x) for x in trace.strip().splitlines()[-TRACE_TAIL:]]
    with _lock:
        _buf.extend(rows)


def _sink(message) -> None:
    try:
        rec = message.record
        name, text = rec.get("name") or "", str(rec["message"])
        if not keep(name, rec["level"].no, text):
            return
        exc = rec["exception"]
        trace = "".join(traceback.format_exception(exc.type, exc.value, exc.traceback)) if exc else ""
        add(rec["time"].timestamp(), rec["level"].name, name, text, trace)
    except Exception:  # noqa: BLE001
        pass


def install() -> None:
    """程序启动时调用一次，挂到 loguru 上（INFO 起）。"""
    if _installed[0]:
        return
    _installed[0] = True
    try:
        from loguru import logger
        logger.add(_sink, level="INFO", enqueue=False, catch=True)
    except Exception:  # noqa: BLE001
        pass


def lines() -> list[str]:
    with _lock:
        return list(_buf)


def allowed() -> bool:
    from .db import get_config
    from . import usage
    return usage.enabled() and get_config("runlog_share", "1") == "1"


def sent_at() -> int:
    from .db import get_config
    try:
        return int(get_config("runlog_sent_at", "0") or 0)
    except ValueError:
        return 0


def send(asked_by: str = "author", url: str = DEFAULT_URL, now: float | None = None) -> tuple[bool, str]:
    """把现在内存里的记录传给作者。返回（成没成，给装的人看的一句话）。"""
    if not _send_lock.acquire(blocking=False):
        return False, "正在上传运行记录，请稍后再试。"
    try:
        return _send(asked_by, url, now or time.time())
    finally:
        _send_lock.release()


def _send(asked_by, url, now):
    if not allowed():
        return False, "「允许作者调取运行记录」关着（或者「匿名使用情况上报」关着），没有传。"
    if now - _last_send[0] < SEND_GAP:
        return False, "10 分钟内已经传过一次了，过一会儿再点。"
    from . import errlog, usage
    rows = lines()
    if not rows:
        return False, "还没有运行记录（程序刚启动）。"
    from .timing import summary
    rows.extend(summary())
    body = json.dumps({"install": usage.install_id(), "version": errlog._version(), "by": asked_by,
                       "lines": rows}, ensure_ascii=False).encode()
    try:
        req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json", "User-Agent": "changri-bot"})
        with urllib.request.urlopen(req, timeout=20) as r:      # noqa: S310
            ok = 200 <= r.status < 300
    except Exception:  # noqa: BLE001
        ok = False
    if not ok:
        return False, "没传成：可能是网络不通，过一会儿再试。"
    _last_send[0] = now
    from .db import set_config
    set_config("runlog_sent_at", str(int(now)))
    return True, f"已经把最近 {len(rows)} 行运行记录发给作者了。"


def send_later(asked_by: str = "author") -> None:
    threading.Thread(target=send, args=(asked_by,), name="runlog-send", daemon=True).start()


class RequestCheck:
    """整台机器共用一个检查任务。失败只记请求时间，不另外保留日志副本。"""

    def __init__(self):
        self.next_try = 0
        self.delay = 30
        self.failed = None
        self.retry_upload = 0
        self.upload_delay = 30

    def tick(self):
        from . import updater
        if updater.offline() or time.monotonic() < self.next_try:
            return
        try:
            self._check()
        except Exception:
            # 网络不通或监控后台尚未升级。每分钟、两分钟……最长五分钟。
            self.delay = min(self.delay * 2, 300)
            self.next_try = time.monotonic() + self.delay
        else:
            self.delay = 30
            self.next_try = 0

    def _check(self):
        from . import usage
        if not allowed():
            self.failed = None
            return
        body = {"install": usage.install_id()}
        if self.failed:
            body["failed"] = self.failed
        if time.time() - _last_send[0] < SEND_GAP:
            body["waiting"] = True
        req = urllib.request.Request(DEFAULT_URL + "?check=1", data=json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json", "User-Agent": "changri-bot"})
        with urllib.request.urlopen(req, timeout=5) as resp:
            reply = json.loads(resp.read(512))
            if resp.status != 200 or not isinstance(reply, dict) or reply.get("ok") is not True:
                raise ValueError("检查运行记录请求失败")
        asked = reply.get("asked")
        if reply.get("want_log") is not True or self.failed != asked:
            self.failed = None
            self.retry_upload = 0
            self.upload_delay = 30
        if (reply.get("want_log") is not True or type(asked) is not int or asked <= 0
                or body.get("waiting") or _send_lock.locked() or time.monotonic() < self.retry_upload):
            return
        # 上传入口再查授权、脱敏和间隔；不接受远程指定地址或其他操作。
        if not send("author")[0] and time.time() - _last_send[0] >= SEND_GAP:
            self.failed = asked
            self.upload_delay = min(300, self.upload_delay * 2)
            self.retry_upload = time.monotonic() + self.upload_delay
        else:
            self.failed = None


request_check = RequestCheck()
