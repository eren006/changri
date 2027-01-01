"""报错日志：程序里出的错、整个程序崩溃（没正常退出）都记下来，自动发给「报错接收地址」（启动时一次，之后每小时一次）。
玩家/管理员什么都不用做；后台「总览」最下面有一个默认折叠的「报错日志」可以看。
种类：crash 崩溃 / error 出错 / config 要装的人去改的配置 / notice 提醒（出了岔子但程序自己兜住了：发图失败改发文字、定时任务这一轮没做成、
和 QQ 的连接断了一下……，长日bot 自己代码里的 warning 都算，同一个问题 30 分钟只记一条）。
Python 自带 logging 记的也收（接到 loguru 上，见 _StdBridge），不只是 nonebot 的 logger。
记在本机 data/errors.jsonl：超过一天的自动清掉（要发的已经发出去了才清），最多留 200 条，满了先挤掉提醒。发出去的内容只有：时间、种类、版本、实例编号（本机随机生成的，见 core/usage.py）、出错位置和报错文字，
并且把长得像密钥/口令的字符串抹掉；不带聊天内容、群号、QQ 号。
唯一的例外是装的人自己在后台「基础」里填的「联系 QQ」（选填）：填了才随报错一起发，方便作者看到报错后联系他。
config（装的人自己要去改的：IP 白名单、AppSecret、群没开主动发言……）只留在本机后台给装的人看，不发给作者（作者 2026-12-01 定：
这些是操作问题，不是程序的错，发上来作者也帮不上；文字也写成没有电脑基础的人看得懂的样子）。"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import sys
import threading
import time
import traceback
import urllib.request

from . import db

KEEP = 200
LOCAL_ONLY = ("config",)       # 这些种类只存本机、不发给作者（标成已发，到时间照样清）
RETAIN = 24 * 3600             # 超过一天的清掉（已经发出去的、或者没填接收地址的）
MAINTAIN_EVERY = 3600          # 每小时：把没发的发出去，再清一次旧的
DEFAULT_URL = "https://system.changri.work/api/errors"       # 主站（和更新服务同一个域名）；后台「基础」设置里可以改，清空 = 只存本机
_lock = threading.Lock()
_SECRET = re.compile(r"[A-Za-z0-9_\-]{24,}")
_CODE_NAME = re.compile(r"_*[a-z][a-z0-9]*(?:_+[a-z0-9]+)+_*")   # 代码里的函数名（_get_authorization_header 这种 snake_case）不是密钥，不遮
_DIGITS = re.compile(r"(?<!\d)\d{6,}(?!\d)")          # 群号、QQ 号、AppID 之类的长数字


def _path():
    return db.DB_PATH.parent / "errors.jsonl"


def _marker():
    return db.DB_PATH.parent / ".running"


def _mask(m) -> str:
    return m.group(0) if _CODE_NAME.fullmatch(m.group(0)) else "<…>"


def scrub(text: str) -> str:
    """遮掉密钥样的长串和长数字。不截长度——报错的真正原因在 trace 最后几行，由调用方决定留头还是留尾。"""
    return _DIGITS.sub("#", _SECRET.sub(_mask, text or ""))


def _version() -> str:
    try:
        from . import updater
        return updater.current_version()
    except Exception:  # noqa: BLE001
        return ""


def _trim(rows: list[dict]) -> list[dict]:
    """超过 KEEP 条：先挤掉最旧的提醒，还不够再挤最旧的其他。"""
    extra = len(rows) - KEEP
    if extra <= 0:
        return rows
    drop = set()
    for i, r in enumerate(rows):
        if len(drop) >= extra:
            break
        if r.get("kind") == "notice":
            drop.add(i)
    rows = [r for i, r in enumerate(rows) if i not in drop]
    return rows[-KEEP:]


def _write(rows: list[dict]) -> None:
    p = _path()
    p.parent.mkdir(parents=True, exist_ok=True)
    text = "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows)
    tmp = p.with_name(p.name + ".tmp")             # 先写到旁边再换上去：硬盘满了写到一半，原来的日志还在
    try:
        tmp.write_text(text, encoding="utf-8")
        try:
            os.replace(tmp, p)
        except PermissionError:                    # Windows 上正好有人在读，换不了：写得下，直接写
            p.write_text(text, encoding="utf-8")
    finally:
        tmp.unlink(missing_ok=True)


def record(kind: str, source: str, message: str, trace: str = "", now: float | None = None) -> None:
    """记一条。kind: error（程序里出的错）/ crash（上次没正常退出）/ config（装的人要去改的配置问题，比如 IP 白名单）/ notice（提醒）。"""
    row = {"ts": int(now or time.time()), "kind": kind, "source": source[:120], "message": scrub(message)[:600],
           "trace": scrub(trace)[-1500:], "version": _version(), "reported": 1 if kind in LOCAL_ONLY else 0}
    with _lock:
        try:
            _write(_trim(read_all() + [row]))
        except OSError:
            pass


def prune(now: float | None = None) -> int:
    """清掉超过一天的。填了接收地址的，只清已经发出去的（没发出去的留着下次接着发）。返回清了几条。"""
    now = now or time.time()
    sending = report_url().lower().startswith(("http://", "https://"))
    with _lock:
        rows = read_all()
        keep = [r for r in rows if now - r.get("ts", 0) <= RETAIN or (sending and not r.get("reported"))]
        if len(keep) == len(rows):
            return 0
        try:
            _write(keep)
        except OSError:
            return 0
        return len(rows) - len(keep)


def read_all() -> list[dict]:
    try:
        out = []
        for line in _path().read_text(encoding="utf-8").splitlines():
            try:
                r = json.loads(line)
            except ValueError:
                continue
            if r.get("source") not in TRANSIENT_SOURCES or is_auth_error(r.get("message", ""), r.get("trace", "")):   # 旧版本记下的断线：不再显示、不再上报（其实是密钥不对的留着）
                out.append(r)
        return out
    except OSError:
        return []


def recent(n: int = 30) -> list[dict]:
    return list(reversed(read_all()[-n:]))


def clear() -> None:
    with _lock:
        try:
            _path().unlink()
        except OSError:
            pass


# ---------- 配置问题：IP 白名单 ----------
# QQ 开放平台要求把服务器的公网 IP 加进白名单。没加（或 IP 变了）时机器人收得到指令，但回话被 QQ 拒绝（401，code 11298），
# 群里的人看到的就是「机器人没反应」。这不是程序出错：单独记成一条「配置」，写清去哪里改；后台总览顶上也会提醒。

WHITELIST_SOURCE = "IP 白名单"
WHITELIST_MARKS = ("code=11298", "接口访问源IP不在白名单")
WHITELIST_TEXT = ("机器人现在回不了话：QQ 还不认识这台服务器的网络地址（IP）。没加过，或者服务器的 IP 变了，都会这样。"
                  "怎么办：打开设置平台「机器人接入」页，点「检查连接」，页面会告诉你这台服务器的 IP，"
                  "再照页面上的步骤把它加进 QQ 开放平台（q.qq.com）的「IP 白名单」。加好以后机器人马上就能回话，这条提醒半小时内自己消失。")
WHITELIST_QUIET = 600          # 同一个问题 10 分钟内只记一条（每条指令都会撞一次，不刷屏）
WHITELIST_SHOW = 1800          # 最近 30 分钟内撞过，后台总览才提醒；改好以后不再撞，提醒自己消失


def is_whitelist_error(text: str) -> bool:
    return any(m in (text or "") for m in WHITELIST_MARKS)


def whitelist_issue(now: float | None = None, within: int = WHITELIST_SHOW) -> dict | None:
    """最近有没有因为 IP 白名单发不出消息：有就返回那条记录，没有返回 None。"""
    now = now or time.time()
    for r in reversed(read_all()):
        if r.get("kind") == "config" and r.get("source") == WHITELIST_SOURCE:
            return r if now - r.get("ts", 0) <= within and not _all_sent_since(r.get("ts", 0)) else None
    return None


_sent_ok: dict[str, float] = {}          # 机器人 → 最近一次消息发成功的时间（只在内存里，重启后从头记）


def note_sent(bot_id: str, now: float | None = None) -> None:
    """机器人发出去一条消息（plugins/botsync.py 在每次调 QQ 接口成功后调）。白名单改好以后靠它马上撤提醒。"""
    _sent_ok[str(bot_id)] = now or time.time()


def _all_sent_since(ts: float) -> bool:
    """记下「IP 白名单没加对」之后，每个启用的机器人都又成功发出过消息：白名单加好了，提醒马上撤，不用再等半小时。
    有一个还没发成功过就照旧提醒（白名单是每个机器人各自加的）。"""
    try:
        from .botconf import configured_bot_ids
        ids = configured_bot_ids()
        return bool(ids) and all(_sent_ok.get(b, 0) > ts for b in ids)
    except Exception:  # noqa: BLE001
        return False


def note_whitelist() -> bool:
    """记一条「IP 白名单没加对」。10 分钟内记过就不再记。返回这次有没有记。"""
    if whitelist_issue(within=WHITELIST_QUIET):
        return False
    record("config", WHITELIST_SOURCE, WHITELIST_TEXT)
    try:
        print("\n[长日bot] ⚠️ " + WHITELIST_TEXT + "\n", file=sys.stderr, flush=True)     # 看着窗口 / 日志的人也能直接看到
    except Exception:  # noqa: BLE001
        pass
    return True


# ---------- 配置问题：AppID / AppSecret 不对 ----------
# QQ 不认这个机器人的 AppID 和 AppSecret（填错了，或者在 QQ 开放平台重置过 AppSecret、旧的就作废了）：
# 机器人每隔几秒连一次、每次都被拒，日志里看起来和「断线重连」一模一样（Error while process data from websocket），
# 真正的原因在堆栈最后一行 invalid appid or secret。这不是短暂的毛病，必须让装的人看到：单独记成「配置」，10 分钟内只记一条。
# 以前它被当成「QQ 连接」断线，#569b42 那台 30 分钟重连 540 次就是这个（2026-11-20 查到）。

AUTH_SOURCE = "AppID / AppSecret"
AUTH_MARKS = ("invalid appid or secret", "Get authorization failed")
AUTH_QUIET = 600
AUTH_SHOW = 1800
AUTH_TEXT = ("机器人登录不上 QQ，群里发什么都不会回：AppSecret（相当于机器人的密码）不对。"
             "多半是填的时候少复制了几个字，或者在 QQ 开放平台点过「重置 AppSecret」，旧的就作废了。"
             "怎么办：打开 QQ 开放平台（q.qq.com）→ 你的机器人 → 开发设置，重新生成一个 AppSecret 复制下来，"
             "填到设置平台「机器人接入」页这个机器人的 AppSecret 里保存。顺便核对一下 AppID 是不是这个机器人的。")


def is_auth_error(text: str, trace: str = "") -> bool:
    t = f"{text or ''}\n{trace or ''}"
    return any(m in t for m in AUTH_MARKS)


def auth_issue(now: float | None = None, within: int = AUTH_SHOW) -> dict | None:
    """最近有没有因为 AppID / AppSecret 不对连不上：有就返回那条记录。改好以后不再撞，过半小时自己消失。"""
    now = now or time.time()
    for r in reversed(read_all()):
        if r.get("kind") == "config" and r.get("source") == AUTH_SOURCE:
            return r if now - r.get("ts", 0) <= within and not _all_back_since(r.get("ts", 0)) else None
    return None


def _all_back_since(ts: float) -> bool:
    """记下「密钥不对」之后，每个启用的机器人都又有了心跳（改好密钥、连上了）：这条提醒马上撤，不用再等半小时。
    手机 App 每 2 分钟来问一次，以前改好以后还会接着说「连不上」半小时（2026-12 盖比那次）。"""
    try:
        from .botconf import configured_bot_ids
        from .db import get_config
        ids = configured_bot_ids()
        return bool(ids) and all(float(get_config(f"heartbeat:{b}", "0") or 0) > ts for b in ids)
    except Exception:  # noqa: BLE001  查不了就照旧等半小时
        return False


def note_auth(now: float | None = None) -> bool:
    """记一条「AppID / AppSecret 不对」。10 分钟内记过就不再记。返回这次有没有记。"""
    now = now or time.time()
    if auth_issue(now=now, within=AUTH_QUIET):
        return False
    record("config", AUTH_SOURCE, AUTH_TEXT, now=now)
    try:
        print("\n[长日bot] ⚠️ " + AUTH_TEXT + "\n", file=sys.stderr, flush=True)
    except Exception:  # noqa: BLE001
        pass
    return True


# ---------- 配置问题：群里没打开机器人主动发言 ----------
# 机器人自己发的消息（播报、通知、@人、点歌……，不是回复指令的那种）QQ 默认不让发，要群主在群里打开「机器人主动在群聊内发言」。
# 没打开时 QQ 返回「主动消息失败, 无权限」，不管带不带按钮、是不是 Markdown 都一样被拦，所以别说成按钮或 Markdown 的问题。
# 和 IP 白名单一样单独记成一条「配置」，写清去哪里打开；10 分钟内只记一条。

NO_PUSH_SOURCE = "主动发言"
NO_PUSH_QUIET = 600


def is_no_push_error(text: str) -> bool:
    t = text or ""
    return "主动消息失败" in t and "无权限" in t


def no_push_text(what: str = "") -> str:
    head = f"{what.strip()[:150]}——" if what.strip() else ""
    return (f"{head}机器人自己发的消息被 QQ 拦下了：这个群还没打开「机器人主动发言」。"
            "机器人回复指令不受影响，但播报、通知、@人、点歌这些它自己发的消息都发不出去。"
            "怎么办：请群主在 QQ 里打开 群设置 → 群机器人 → 管理 → 点这个机器人 →「机器人主动在群聊内发言」。")


def note_no_push(what: str = "", now: float | None = None) -> bool:
    """记一条「群里没打开机器人主动发言」。what：哪条消息没发出去（日志原文的开头）。10 分钟内记过就不再记。返回这次有没有记。"""
    now = now or time.time()
    for r in reversed(read_all()):
        if r.get("kind") == "config" and r.get("source") == NO_PUSH_SOURCE:
            if now - r.get("ts", 0) < NO_PUSH_QUIET:
                return False
            break
    record("config", NO_PUSH_SOURCE, no_push_text(_TAG.sub("", what)), now=now)
    return True


# ---------- 配置问题：机器人已经不在这个群里 ----------
# QQ 回「消息发送失败，机器人非群成员」（code 11293）或「请求的资源不存在(用户/群已注销)」（code 11255）：机器人被移出了群，或者群解散了。是装的人那边的事，不是程序出错：
# 只在本机后台提醒（说清怎么办），不发给作者（作者 2026-12-02）。10 分钟内只记一条。

NOT_MEMBER_SOURCE = "机器人不在群里"
NOT_MEMBER_QUIET = 600


_NOT_MEMBER_MARKS = ("非群成员", "code=11293", ascii("非群成员")[1:-1],                  # 机器人被移出了群
                     "已注销", "code=11255", ascii("已注销")[1:-1])                      # 群解散了 / 玩家 QQ 注销了（日志里有时是 \uXXXX）


def is_not_member_error(text: str) -> bool:
    t = text or ""
    return any(m in t for m in _NOT_MEMBER_MARKS)


def not_member_text(what: str = "") -> str:
    head = f"{what.strip()[:150]}——" if what.strip() else ""
    return (f"{head}机器人已经不在这个群里了（被移出了群，或者群解散了），发到这个群的消息都送不到。"
            "怎么办：这个群还要用的话（比如是某个角色的个人群、房间群、公告群），请群主把机器人重新拉进群；"
            "不用了，就到后台把它换掉：个人群在「角色」页改，房间群在「备用群池」里移除，公告群 / 戏群在新群里重新发「设为公告群」「设为戏群」。")


def note_not_member(what: str = "", now: float | None = None, quiet: int = NOT_MEMBER_QUIET) -> bool:
    """记一条「机器人不在群里」。quiet 秒内记过就不再记（调用方自己按群去重的传 0，换个群也能记）。返回这次有没有记。"""
    now = now or time.time()
    for r in reversed(read_all()) if quiet else ():
        if r.get("kind") == "config" and r.get("source") == NOT_MEMBER_SOURCE:
            if now - r.get("ts", 0) < quiet:
                return False
            break
    record("config", NOT_MEMBER_SOURCE, not_member_text(_TAG.sub("", what)), now=now)
    return True


# ---------- QQ 说「消息内容违规」：是这条消息里的字（多半是玩家写的），不是按钮、也不是程序出错 ----------
CONTENT_SOURCE = "消息内容被 QQ 拦下"
_CONTENT_MARKS = ("消息内容违规", ascii("消息内容违规")[1:-1])


def is_content_error(text: str) -> bool:
    return any(m in (text or "") for m in _CONTENT_MARKS)


def note_content(what: str = "", now: float | None = None) -> bool:
    """记一条「QQ 认为内容违规」（只在本机，10 分钟内一条）。"""
    now = now or time.time()
    for r in reversed(read_all()):
        if r.get("kind") == "config" and r.get("source") == CONTENT_SOURCE:
            if now - r.get("ts", 0) < NOT_MEMBER_QUIET:
                return False
            break
    head = f"{what.strip()[:150]}——" if what.strip() else ""
    record("config", CONTENT_SOURCE, f"{head}QQ 认为这条消息的内容违规，没让发（多半是玩家写的字里有 QQ 不让发的词）。"
           "机器人已经改发了纯文字；纯文字也被拦的话，这一条就没送到。怎么办：请写的人换个说法再发一次。", now=now)
    return True


def note_long_blocked(what: str, names: list[str], imaged: bool = False, stopped: bool = False, fix: str = "", now: float | None = None) -> bool:
    """长文（复盘、关系线、公知）里有几段 QQ 不让发：说清是哪一份、谁写的。只在本机，同一份 6 小时内一条（自动复盘每人发一份，内容一样）。"""
    who = "、".join(dict.fromkeys(n for n in names if n))
    if imaged:
        text = f"「{what}」的文字版里有 QQ 不让发的字，已经改发长图。"
    else:
        text = f"「{what}」里有 {len(names)} 段 QQ 没让发" + (f"（{who}写的）" if who else "") + "，多半是有 QQ 不让发的字。" + (
            "没让发的太多，后面的没有接着发。" if stopped else "前后的都照常发了，被拦的那里留了一行说明。")
    return note_setup(CONTENT_SOURCE, text + (fix or "不用处理，内容还存着，没有丢。"), now=now)


# ---------- 配置问题：同一个机器人可能在两处运行 ----------
# 回复指令时带「消息 id + 序号」，序号由每个程序各自从 1 数起。两台服务器填了同一个 AppID 就会用同样的序号回同一条消息，
# 后到的那条 QQ 拒收：「消息被去重，请检查请求msgseq」。以前记成一串「出错」，或者被当成按钮 / Markdown 没权限。
# QQ 把同一条消息推两次的，0.23.17 起在收消息时就丢掉了（core/qq_compat._dedupe_messages），回复序号本身也核过没有重的。
# 所以再碰到「被去重」，说明这条消息已经有人回过了（多半是另一处的同一个机器人）：不算程序出错、不发给作者，
# 一天里满 DUP_MIN 条就在本机后台提醒一次「可能开了两份」，之后一天内不再记。两份各收一部分消息时报得很稀（一晚一两条），所以按天数。

DUP_SOURCE = "同一个机器人在两处运行"
DUP_MIN = 2
DUP_WINDOW = 86400
_DUP_MARKS = ("消息被去重", ascii("消息被去重")[1:-1], "40054005")     # 有的日志用 ascii() 写，中文成了 \uXXXX
DUP_TEXT = ("这个机器人好像同时开了两份：比如换了服务器以后旧的没关，或者同一台电脑上开了两次。"
            "两份会各回一次，数据也各记各的，玩家会收到互相对不上的回复，QQ 也会把后到的那条拦下。"
            "怎么办：只留一处，把另一处的长日bot 和开机自启都关掉。找不到另一处在哪，就到 QQ 开放平台重置 AppSecret，只填进要留的这一处。"
            "确定只开了一份还一直出现这条，联系作者。")
_dup_times: list[float] = []
_dup_noted = 0.0


def is_dup_error(text: str) -> bool:
    return any(m in (text or "") for m in _DUP_MARKS)


def note_dup(now: float | None = None) -> bool:
    """数一条「消息被去重」。返回 True = 已经（或刚刚）在本机提醒过；False = 还不够多。"""
    global _dup_noted
    now = now or time.time()
    with _lock:
        if _dup_noted and now - _dup_noted < DUP_WINDOW:
            return True
        _dup_times[:] = [t for t in _dup_times if now - t < DUP_WINDOW] + [now]
        if len(_dup_times) < DUP_MIN:
            return False
        _dup_times.clear()
        _dup_noted = now
    record("config", DUP_SOURCE, DUP_TEXT, now=now)      # record 自己要拿锁，放在外面
    return True


# ---------- 配置问题：按钮被 QQ 拒绝 ----------
# 带按钮的消息被拒时机器人自动退回纯文字、连续被拒才暂停按钮一会儿（core/qqsend.py），功能不受影响，所以以前只在窗口里打一行警告。
# 开机自启（没有窗口）的 Windows 用户就看不到为什么没按钮了：记成一条「配置」，带上 QQ 返回的原文，后台「报错日志」里能直接看。

BUTTON_SOURCE = "QQ 按钮"
BUTTON_QUIET = 600             # 10 分钟内只记一条


def note_button_rejected(where: str, err: str, now: float | None = None) -> bool:
    """记一条「带按钮的消息被 QQ 拒绝」。where：哪种消息（回复指令 / 主动推送……）。
    IP 白名单的问题不归这里（纯文字也会被拒，由 note_whitelist 管）。10 分钟内记过就不再记。返回这次有没有记。"""
    if is_whitelist_error(err):
        return False
    if is_no_push_error(err):                      # 群里没开主动发言：不是按钮的问题
        return note_no_push(f"{where}带按钮的消息没发出去", now=now)
    if is_dup_error(err):                          # 消息被去重：不是按钮的问题，由 _loguru_sink 数
        return False
    if is_not_member_error(err):                   # 群没了 / 机器人被移出了群（比如玩家退了个人群）：不是按钮的问题
        return note_not_member(f"{where}的消息没发出去", now=now)
    if is_content_error(err):                      # QQ 说内容违规：是这条消息里的字，不是按钮的问题
        return note_content(f"{where}的消息", now=now)
    now = now or time.time()
    for r in reversed(read_all()):
        if r.get("kind") == "config" and r.get("source") == BUTTON_SOURCE:
            if now - r.get("ts", 0) < BUTTON_QUIET:
                return False
            break
    record("config", BUTTON_SOURCE,
           f"{where}带按钮的消息被 QQ 拒绝了，已经自动改发纯文字，玩家照着文字提示手打指令就行，功能不受影响。"
           "常见原因：这个机器人在 QQ 开放平台还没开通「Markdown」或「自定义按钮」的权限，去申请开通就好。",
           f"QQ 的原话：{(err or '').strip()[:300] or '没有说明'}")         # 原话放「给作者看的原文」里，不塞进给装的人看的那句
    return True


# ---------- 提醒：出了岔子但程序自己兜住了 ----------
# 长日bot 自己代码里的 warning（发图失败改发文字、定时任务这一轮出错、发到某个群失败……）记成「提醒」。
# 同一个问题（来源 + 去掉数字后的开头一段一样）30 分钟内只记一条，下一条带上中间又出现了几次，定时任务每分钟出错也不刷屏。

NOTICE_QUIET = 1800
NOTICE_SKIP = (                                   # 本来就是给装的人看的正常提示，或者已经由别处记过的
    "已用 .env 里的 ADMIN_PASSWORD", "首次设置：", "表单校验码对不上",
    "30 秒后再试",                                 # 掉线备案：自己会重试
    "[按钮] 被 QQ 拒绝", "[按钮] 主动消息带按钮被 QQ 拒绝",   # note_button_rejected 已记成「配置」
)
_notice_seen: dict[str, list[float]] = {}         # key → [上次记的时间, 之后又出现但没记的次数]
_NUM = re.compile(r"\d+")


def _notice_key(source: str, message: str) -> str:
    return source.split(":")[0] + "|" + _NUM.sub("#", _TAG.sub("", message))[:60]


# ---------- 要装的人自己设置的：只在本机提醒，写成大白话 ----------
# 作者 2026-12-01：QQ 号掉线、私聊管理员发不出去（没加好友、机器人还在测试状态）这类是装的人自己的设置问题，
# 以前记成「提醒」发给作者，原话里还带着 ActionFailed、code=… 这种看不懂的字。现在记成「配置」（不上报），原话收进给作者看的原文。

SETUP_QUIET = 6 * 3600         # 同一件事 6 小时内只记一条
DM_SOURCE = "私聊发不出去"
DM_FRIEND = ("私聊发不出去：对方还没加机器人为好友，QQ 不让机器人先私聊别人。"
             "怎么办：请对方在 QQ 里搜这个机器人，加好友后给它发一句话，以后就能收到私聊了。")
DM_SANDBOX = ("私聊发不出去：这个机器人在 QQ 开放平台还是「测试中」（沙箱），只能私聊测试名单里的人。"
              "怎么办：到 QQ 开放平台（q.qq.com）→ 你的机器人 → 沙箱配置，把对方加进测试成员；或者把机器人提交审核、正式上线。")
_SETUP_RULES = (("无好友关系", DM_SOURCE, DM_FRIEND), ("沙箱环境不能访问", DM_SOURCE, DM_SANDBOX))


def setup_rule(text: str) -> tuple[str, str] | None:
    """这段原话是不是装的人自己设置的问题：是就返回（来源, 给装的人看的大白话）。"""
    for mark, src, plain in _SETUP_RULES:
        if mark in (text or ""):
            return src, plain
    return None


def note_setup(source: str, message: str, trace: str = "", now: float | None = None, quiet: int = SETUP_QUIET) -> bool:
    """记一条「要你设置」（只存本机，不发给作者）。同来源同内容 quiet 秒内记过就不再记。返回这次有没有记。"""
    now = now or time.time()
    for r in reversed(read_all()):
        if r.get("kind") == "config" and r.get("source") == source and r.get("message") == scrub(message)[:600]:
            if now - r.get("ts", 0) < quiet:
                return False
            break
    record("config", source, message, trace, now=now)
    return True


def note_notice(source: str, message: str, trace: str = "", now: float | None = None) -> bool:
    """记一条提醒。30 分钟内同样的记过就只数次数。返回这次有没有记。"""
    if any(m in (message or "") for m in NOTICE_SKIP):
        return False
    rule = setup_rule(message)
    if rule:                                       # 其实是装的人自己设置的问题：改记「要你设置」，原话放进原文
        return note_setup(rule[0], rule[1], (_TAG.sub("", message) + "\n" + (trace or "")).strip(), now=now)
    now = now or time.time()
    key = _notice_key(source, message)
    with _lock:
        seen = _notice_seen.get(key)
        if seen and now - seen[0] < NOTICE_QUIET:
            seen[1] += 1
            return False
        more = seen[1] if seen else 0
        _notice_seen[key] = [now, 0]
        if len(_notice_seen) > 500:                # 不让它无限长
            for k in sorted(_notice_seen, key=lambda k: _notice_seen[k][0])[:250]:
                _notice_seen.pop(k, None)
    text = _TAG.sub("", message).strip()
    if more:
        text += f"（之前 30 分钟里同样的还出现了 {more} 次）"
    record("notice", source, text, trace, now=now)
    return True


# ---------- 装的人自己装的扩展写错了：只在本机提醒，不发给作者 ----------
# 作者 2026-12-09：用户扩展（data/extensions/ 里的，多半是装的人自己或让 AI 写的）指令里抛了异常，
# 以前记成「出错」发给作者，可那是扩展自己的代码写错了（例：把 matcher.got 当成能 await 的函数），作者改不了。
# 现在看堆栈：离出错最近的一层（只算扩展和长日bot 自己的代码，NoneBot、httpx 这些库不算）在用户扩展里，
# 就记成「要你设置」：只在本机后台用大白话说是哪个扩展、怎么办，原话收进「给作者看的原文」。
# 扩展调了 changri_api、错在长日bot 自己的代码里的，照常算「出错」发给作者。

EXT_SOURCE_PREFIX = "扩展"
_FRAME_PATH = re.compile(r'File "([^"]+)"')
_USER_EXT_PATH = re.compile(r"[\\/]extensions[\\/]([a-z][a-z0-9_]{1,30})[\\/]")


def user_ext_of(trace: str) -> str:
    """堆栈里离出错最近的一层（扩展或长日bot 自己的代码）是用户扩展：返回扩展 id；不是返回空字符串。
    随包带的现成插件没被改过的，是作者写的，不算（照常发给作者）。"""
    last = ""
    for m in _FRAME_PATH.finditer(trace or ""):
        path = m.group(1)
        ext = _USER_EXT_PATH.search(path)
        if ext:
            last = ext.group(1)
        elif _own_code(path) or path.endswith("changri_api.py"):
            last = ""
    return "" if last and _stock_ready_made(last) else last


def _stock_ready_made(ext_id: str) -> bool:
    """装的是随包带的现成插件、而且没改过。"""
    try:
        from .extensions import READY_DIR, USER_DIR
        mine = USER_DIR / ext_id / "__init__.py"
        stock = READY_DIR / ext_id / "__init__.py"
        return stock.is_file() and mine.read_bytes() == stock.read_bytes()
    except Exception:  # noqa: BLE001
        return False


def _ext_name(ext_id: str) -> str:
    try:
        from .extensions import USER_DIR
        m = json.loads((USER_DIR / ext_id / "manifest.json").read_text(encoding="utf-8"))
        return str(m.get("name") or ext_id).strip()[:30] or ext_id
    except Exception:  # noqa: BLE001  读不到就用文件夹名
        return ext_id


def user_ext_text(name: str) -> str:
    return (f"你装的扩展「{name}」出错了：玩家用它的指令时这一次没办成。长日bot 本身没事，别的功能照常能用。"
            "这是这个扩展自己写错了，不是你设置错了，也不用找长日bot 的作者。"
            "怎么办：点开下面的「给作者看的原文」，整段复制发给写这个扩展的人请他改；扩展是让 AI 写的，就把这段原文贴给 AI，让它改好后到「扩展」页重新上传。"
            "改好之前不想让玩家碰到，可以先在「扩展」页把它关掉。")


def note_user_ext(ext_id: str, text: str = "", trace: str = "", now: float | None = None) -> bool:
    """记一条「你装的扩展出错了」（只存本机，不发给作者）。同一个扩展 6 小时内只记一条。"""
    name = _ext_name(ext_id)
    raw = (_TAG.sub("", text or "").strip() + "\n" + (trace or "")).strip()
    return note_setup(f"{EXT_SOURCE_PREFIX}「{name}」", user_ext_text(name), raw, now=now)


# ---------- 服务器内存用光了：只在本机提醒 ----------
# Python 要不到内存时抛 MemoryError。出在哪一行都是碰巧（12-19 一台 Windows 装机在小手机打电话页打开数据库时撞上），
# 同一份堆栈里还拼着网络收数据那几层（内存极紧时 Python 反复抛同一个备用的 MemoryError，堆栈越叠越长），说明是整台机器 / 整个程序没内存了，
# 不是哪一页写错了。这是装的人的服务器问题：记成「配置」，只在本机后台用大白话提醒，不发给作者；6 小时内只记一条。
# 内存快用光（还没出错）时 core/memwatch.py 也用同一个来源提前提醒。
MEM_SOURCE = "服务器内存不够"
MEM_QUIET = 6 * 3600
MEM_STEPS = ("服务器上还开着别的程序（别的机器人、挂着 QQ 的程序、网站、游戏服之类）的话，把用不到的关掉；"
             "用 LLBot 挂着 QQ 小号的，在 LLBot 的设置里打开「无头模式」（不弹 QQ 窗口，只在后台跑），能省下不少内存",
             "把长日bot 关掉再重新打开，内存会腾出来一些",
             "这条提醒经常出现的话，到你买服务器的地方（比如腾讯云、阿里云的控制台）把服务器的内存升级大一点，Windows 服务器建议 4G 起")
MEM_HOW = "怎么办：" + "；".join(f"{i}. {x}" for i, x in enumerate(MEM_STEPS, 1)) + "。"
_MEM_LAST = re.compile(r"^(?:builtins\.)?MemoryError\b")


def is_memory_error(trace: str = "", exc: BaseException | None = None) -> bool:
    if exc is not None:
        return isinstance(exc, MemoryError)
    last = next((ln.strip() for ln in reversed((trace or "").strip().splitlines()) if ln.strip()), "")
    return bool(_MEM_LAST.match(last))


def mem_status_text() -> str:
    """「现在只剩约 300MB（一共 2048MB）。占得最多的是：QQ 900MB、长日bot 200MB。」拿不到的部分不写。"""
    try:
        from ..platform import meminfo
        m = meminfo.machine() or {}
        top = meminfo.top_processes(5)
    except Exception:  # noqa: BLE001
        m, top = {}, []
    out = f"现在只剩约 {m['avail']}MB（一共 {m['total']}MB）。" if m.get("total") else ""
    if top:
        out += "占得最多的是：" + "、".join(f"{n} {mb}MB" for n, mb in top) + "。"
    return out


def _mem_noted_since(ts: float) -> bool:
    return any(r.get("kind") == "config" and r.get("source") == MEM_SOURCE and r.get("ts", 0) > ts for r in read_all())


def memory_tight(now: float | None = None) -> bool:
    """内存不够的提醒现在还算不算数（手机后台用，core/appstatus.py）：刚记过半小时内一直算；之后看这台机器，明显松了就不算，
    没松或者看不出来的，算到下一次该记的时候（多留 10 分钟，免得一直紧着却在两条之间说「恢复了」）。"""
    now = now or time.time()
    if not _mem_noted_since(now - MEM_QUIET - 600):
        return False
    if _mem_noted_since(now - 1800):
        return True
    from ..platform import meminfo
    from . import memwatch
    return not memwatch.is_fine(meminfo.machine())


def note_memory(text: str = "", trace: str = "", now: float | None = None) -> bool:
    """已经因为内存不够出错了：记一条（只存本机）。6 小时内记过就不再记。"""
    now = now or time.time()
    if _mem_noted_since(now - MEM_QUIET):
        return False
    msg = ("这台服务器的内存用光了：刚才有个操作（比如玩家打开小手机的某一页、或者群里的某条指令）因为内存不够没办成，"
           "内存一直这么紧的话，别的功能也可能跟着卡住或出错。这不是你设置错了，也不是程序写错了，是服务器内存太小，或者上面同时开的东西太多。"
           + mem_status_text() + MEM_HOW)
    raw = (_TAG.sub("", text or "").strip() + "\n" + (trace or "")).strip()
    record("config", MEM_SOURCE, msg, raw, now=now)
    return True


def note_low_memory(now: float | None = None) -> bool:
    """还没出错、但内存快用光了（core/memwatch.py 发现的）：提前提醒一条。6 小时内记过（包括已经出错那条）就不再记。"""
    now = now or time.time()
    if _mem_noted_since(now - MEM_QUIET):
        return False
    record("config", MEM_SOURCE, "这台服务器的内存快用光了，再这样下去，机器人和小手机可能时不时出错、打不开。" + mem_status_text() + MEM_HOW, now=now)
    return True


# ---------- 硬盘满了：只在本机提醒 ----------
# 数据库、文件写不进去。跟内存一样是装的人的机器问题，不是哪一行写错了：记成「配置」，不发给作者。
# 快满和真满各记各的，6 小时内各一条；还没出错时 core/diskwatch.py 提前提醒。
DISK_SOURCES = {"low": "硬盘快满了", "full": "硬盘满了"}
_DISK_FULL = re.compile(r"database or disk is full|No space left on device|\[Errno 28\]|\[WinError 112\]")


def is_disk_full(text: str = "", trace: str = "") -> bool:
    last = next((ln.strip() for ln in reversed((trace or "").strip().splitlines()) if ln.strip()), "")
    if _DISK_FULL.search(last or text or ""):
        return True
    if "disk I/O error" in (last or text or ""):   # 硬盘满了数据库也常报这个；空间够的话是硬盘本身有毛病，照常记
        from . import diskwatch
        return bool(diskwatch.state())
    return False


def note_disk(st: str = "full", text: str = "", trace: str = "", now: float | None = None) -> bool:
    """记一条「硬盘快满了 / 满了」（只存本机）。同一档 6 小时内记过就不再记。"""
    from . import diskwatch
    now, source = now or time.time(), DISK_SOURCES[st]
    if any(r.get("source") == source and r.get("ts", 0) > now - MEM_QUIET for r in read_all()):
        return False
    head = diskwatch.title(st) if diskwatch.state() == st else f"{diskwatch.where()}刚才满过，有东西没存进去，请再清理出一些空间"
    msg = f"{head}。{diskwatch.status_text()}{diskwatch.what(st)}{diskwatch.how()}"
    if st == "full":
        msg += "腾好以后看一下复盘，那段时间的话缺了就补录。"
    record("config", source, msg, (_TAG.sub("", text or "").strip() + "\n" + (trace or "")).strip(), now=now)
    return True


# ---------- 短暂的毛病：一律不记 ----------
# 和 QQ 服务器的连接偶尔会断（网络抖一下、QQ 那边重启连接），QQ 适配器会自己重连，但它把这些都记成 ERROR；
# 发消息、调接口时偶尔超时、对方断开，也是一样：过一会儿自己就好了，装的人和作者看到都做不了什么。
# 以前偶尔一条记成提醒、30 分钟内 5 次以上合成一条「出错」，结果真正的报错被它们淹没（作者 2026-11-20：这类不用报）。
# 现在本机不记、后台不显示、也不上报；以前已经记下的，读的时候也滤掉（见 read_all）。
# 真正要装的人去改的配置问题（IP 白名单、主动发言、按钮权限）不在这里，照常记成「配置」。

FLAP_MARKS = ("WebSocket Closed", "Failed to get gateway info", "Received invalid session event",
              "Error while setup websocket", "Error while process data from websocket", "Failed to establish connection to QQ",
              "<NetWorkError message=API request failed>")    # QQ 适配器调接口时网络不通（超时、连不上），里面包着上面那些网络库的错
# 网络库的超时 / 连接被断：看堆栈最后一行（真正抛出来的异常）是不是这些
_TRANSIENT_EXC = re.compile(
    r"^(?:httpx\.|httpcore\.|aiohttp\.(?:client_exceptions\.)?|websockets\.(?:exceptions\.)?|asyncio\.(?:exceptions\.)?|builtins\.)?"
    r"(?:ReadTimeout|WriteTimeout|ConnectTimeout|PoolTimeout|TimeoutException|ReadError|WriteError|ConnectError|RemoteProtocolError|"
    r"ServerDisconnectedError|ClientConnectorError|ClientOSError|ServerTimeoutError|ConnectionClosed\w*|InvalidStatus\w*|"
    r"ConnectionResetError|ConnectionAbortedError|ConnectionRefusedError|IncompleteReadError)\b")
TRANSIENT_SOURCES = {"QQ 连接"}                   # 旧版本按断线记下的来源名：读出来时滤掉
_TAG = re.compile(r"</?[a-z#][^>]*>")


def is_flap(text: str) -> bool:
    return any(m in (text or "") for m in FLAP_MARKS)


def is_transient(text: str, trace: str = "") -> bool:
    """短暂的毛病（断线重连、网络超时、对方断开）：不记。AppID / AppSecret 不对不算（见 is_auth_error）。"""
    if is_auth_error(text, trace):
        return False
    if is_flap(text) or is_flap(trace):
        return True
    last = next((ln.strip() for ln in reversed((trace or "").strip().splitlines()) if ln.strip()), "")
    return bool(_TRANSIENT_EXC.match(last))


# ---------- Windows 上关连接时的噪音：不算出错 ----------
# Windows 版 Python 的 Proactor 事件循环有个老毛病：对方（QQ 服务器、浏览器、手机网页）已经把连接断了，
# 我们这边再去关 socket 时 shutdown() 会抛 WinError 10054 / 10053，asyncio 就记一条
# "Exception in callback ..._call_connection_lost(None)"。连接本来就要关，什么都没坏，只是吵：窗口里降成调试信息，也不进报错日志。
# 同一个位置还有一种：websockets 库（连 QQ 客户端、QQ）收到两次「连接断了」，第二次去设已经设过的结果，抛 InvalidStateError: invalid state。
# 也是断开时多通知了一次，asyncio 接住了，程序照常跑；只在 _call_connection_lost 里才这么认，别处的 InvalidStateError 照记。

_PROACTOR_NOISE = (ConnectionResetError, ConnectionAbortedError, asyncio.InvalidStateError)


def is_proactor_noise(text: str, trace: str = "", exc: BaseException | None = None) -> bool:
    if "_call_connection_lost" not in (text or "") and "_call_connection_lost" not in (trace or ""):
        return False
    if exc is not None:
        return isinstance(exc, _PROACTOR_NOISE)
    return any(f"{c.__name__}:" in (trace or "") for c in _PROACTOR_NOISE)


# 另一种：接连接时对方已经走了（WinError 64「指定的网络名不再可用」，有时写成 OSError(22, ..., None, 64)），
# 上面那个只认 _call_connection_lost，这个按错误号认（也兜 10054 / 10053 的其他报法）。
# 只认 asyncio 自己报的（来源是 asyncio:…），长日bot 自己代码里的连接错误照常记。
_WIN_SOCK_NOISE = re.compile(r"WinError\s*(?:64|10053|10054)\]|OSError\(22,[^)]*None,\s*64\s*[,)]")


# 例外：「Accept failed on a socket」不是噪音。这条是 Proactor 接连接失败后把**监听的 socket 关了**，端口从此不接人
# （作者 2026-12-18 在一台 Windows 装机上查到：小手机开着却打不开）。现在小手机和设置平台在 Windows 上都改用 Selector 循环，
# 正常不会再有这条；万一有，照常记下来，作者才看得到。
def is_win_socket_noise(src: str, text: str, trace: str = "") -> bool:
    if "Accept failed on a socket" in (text or ""):
        return False
    return (src or "").startswith("asyncio") and bool(_WIN_SOCK_NOISE.search(f"{text}\n{trace}"))


# 关机时被取消的定时任务：不算出错。
# 机器人关掉（关黑窗口、Ctrl+C、服务器关机重启）时，定时任务调度器会把正在跑的任务取消掉，
# 调度器就记一条「Error running job xxx」+ CancelledError。任务本来就该停，什么都没坏（12-08 目击 sighting_tick 报过一次）。
# 只认调度器（apscheduler）报的、最后一行是 CancelledError 的；长日bot 自己代码里的取消照常处理。
_CANCELLED = re.compile(r"^(?:asyncio\.(?:exceptions\.)?|concurrent\.futures\.(?:_base\.)?)?CancelledError\b")


def is_shutdown_cancel(src: str, trace: str = "", exc: BaseException | None = None) -> bool:
    if not (src or "").startswith("apscheduler"):
        return False
    if exc is not None:
        import concurrent.futures
        return isinstance(exc, (asyncio.CancelledError, concurrent.futures.CancelledError))
    last = next((ln.strip() for ln in reversed((trace or "").strip().splitlines()) if ln.strip()), "")
    return bool(_CANCELLED.match(last))


_PKG_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))    # .../changri


def _own_code(path: str) -> bool:
    """是不是长日bot 自己的代码（第三方库的 warning 不收，太吵）。"""
    try:
        return os.path.abspath(path or "").startswith(_PKG_DIR + os.sep)
    except Exception:  # noqa: BLE001
        return False


def _loguru_sink(message) -> None:
    rec = message.record
    level = rec["level"].no
    if level < 30:
        return
    extra = rec.get("extra") or {}
    src = extra.get("std_src") or f"{rec['name']}:{rec['function']}:{rec['line']}"    # 从 Python logging 转过来的，用原来的位置
    path = extra.get("std_path") or getattr(rec.get("file"), "path", "")
    exc = rec["exception"]
    trace = "".join(traceback.format_exception(exc.type, exc.value, exc.traceback)) if exc else ""
    text = str(rec["message"])
    if is_proactor_noise(text, trace, exc.value if exc else None):
        return                                     # Windows 关连接时的噪音，见 is_proactor_noise
    if is_win_socket_noise(src, text, trace):
        return                                     # Windows asyncio 的连接噪音：对方断开而已，程序没事
    if is_shutdown_cancel(src, trace, exc.value if exc else None):
        return                                     # 关机时调度器取消了正在跑的定时任务，见 is_shutdown_cancel
    if is_whitelist_error(text) or is_whitelist_error(trace):
        note_whitelist()                           # 配置问题：不记成「出错」，也不带一大段堆栈
        return
    if is_no_push_error(text) or is_no_push_error(trace):
        note_no_push(text.split("：<")[0])          # 配置问题：说清是群里没开主动发言，不记成「出错」
        return
    if is_not_member_error(text) or is_not_member_error(trace):
        note_not_member(text.split("：<")[0])       # 配置问题：机器人被移出了群，只在本机后台提醒，不发给作者
        return
    if is_dup_error(text) or is_dup_error(trace):
        note_dup()                                 # 这条消息已经回过了（多半是另一处在跑）：不算出错，攒够了在本机提醒
        return
    if is_auth_error(text, trace):
        note_auth()                                # 配置问题：密钥不对，看着像断线重连，其实一直连不上（先于 is_transient 判断）
        return
    if is_memory_error(trace, exc.value if exc else None):
        note_memory(text, trace)                   # 服务器内存用光了：装的人的机器问题，只在本机提醒（见 is_memory_error）
        return
    if is_disk_full(text, trace):
        note_disk("full", text, trace)             # 硬盘满了：装的人的机器问题，只在本机提醒（见 is_disk_full）
        return
    if is_transient(text, trace):
        return                                     # 短暂的毛病：一会儿自己就好，不记（见 is_transient）
    if level >= 40:
        ext = user_ext_of(trace)
        if ext:
            note_user_ext(ext, text, trace)         # 装的人自己装的扩展写错了：只在本机提醒，不发给作者（见 user_ext_of）
            return
        record("error", src, text, trace)
    elif _own_code(path):
        note_notice(src, text, trace)


class _StdBridge(logging.Handler):
    """把 Python 自带 logging 的日志转给 loguru：窗口里照样能看到，报错日志也能收到（以前 logging 记的错一条都收不到）。
    uvicorn 的日志 nonebot 已经自己转过了，跳过免得记两遍。"""

    def emit(self, record: logging.LogRecord) -> None:
        if record.name.startswith("uvicorn"):
            return
        try:
            from loguru import logger
            try:
                level = logger.level(record.levelname).name
            except ValueError:
                level = record.levelno
            exc = record.exc_info[1] if record.exc_info else None
            if record.name == "asyncio" and is_proactor_noise(record.getMessage(), "", exc):
                level = "DEBUG"                    # 窗口里不再刷一大段红字（见 is_proactor_noise）
            elif record.name.startswith("apscheduler") and is_shutdown_cancel(record.name, "", exc):
                level = "DEBUG"                    # 关机时取消定时任务，不在窗口里打红字（见 is_shutdown_cancel）
            logger.bind(std_src=f"{record.name}:{record.funcName}:{record.lineno}", std_path=record.pathname) \
                .opt(exception=record.exc_info).log(level, record.getMessage())
        except Exception:  # noqa: BLE001
            self.handleError(record)


def _bridge_std_logging() -> None:
    root = logging.getLogger()
    if not any(isinstance(h, _StdBridge) for h in root.handlers):
        root.addHandler(_StdBridge())


def _maintain_loop() -> None:
    """启动时发一次，之后每小时：把没发的报错发出去，再清掉超过一天的。"""
    while True:
        try:
            report_pending()
            prune()
        except Exception:  # noqa: BLE001
            pass
        time.sleep(MAINTAIN_EVERY)


def install() -> None:
    """程序启动时调用一次：挂上错误收集，检查上次是不是崩溃退出的，然后（有地址的话）把没发的发出去，之后每小时一次。"""
    try:
        from loguru import logger
        logger.add(_loguru_sink, level="WARNING", enqueue=False, catch=True)
        _bridge_std_logging()
    except Exception:  # noqa: BLE001
        pass
    old_hook = sys.excepthook

    def hook(t, v, tb):
        trace = "".join(traceback.format_exception(t, v, tb))
        if isinstance(v, MemoryError):
            note_memory(f"{t.__name__}: {v}", trace)        # 服务器内存用光了：只在本机提醒（见 note_memory）
        elif is_disk_full("", trace):
            note_disk("full", "", trace)
        else:
            record("error", "未捕获的异常", f"{t.__name__}: {v}", trace)
        old_hook(t, v, tb)
    sys.excepthook = hook

    def thread_hook(a):
        trace = "".join(traceback.format_exception(a.exc_type, a.exc_value, a.exc_traceback))
        if isinstance(a.exc_value, MemoryError):
            note_memory(f"{a.exc_type.__name__}: {a.exc_value}", trace)
        elif is_disk_full("", trace):
            note_disk("full", "", trace)
        else:
            record("error", f"线程 {a.thread.name if a.thread else ''}", f"{a.exc_type.__name__}: {a.exc_value}", trace)
    threading.excepthook = thread_hook
    m = _marker()
    try:
        if m.exists():                              # 上次启动后没有正常退出标记：崩溃了，或被强行结束
            record("crash", "进程", "上次运行没有正常退出（程序崩溃、被强行结束或机器断电）。")
        m.parent.mkdir(parents=True, exist_ok=True)
        m.write_text(str(int(time.time())), encoding="utf-8")
    except OSError:
        pass
    import atexit
    atexit.register(mark_clean_exit)
    threading.Thread(target=_maintain_loop, name="errlog-maintain", daemon=True).start()
    try:
        from . import memwatch
        memwatch.start()                            # 内存快用光时提前在本机后台提醒（见 core/memwatch.py）
    except Exception:  # noqa: BLE001
        pass


def mark_clean_exit() -> None:
    try:
        _marker().unlink()
    except OSError:
        pass


def report_url() -> str:
    from .db import get_config
    return (get_config("error_report_url", DEFAULT_URL) or "").strip()


_QQ = re.compile(r"\d{5,12}")


def contact_qq() -> str:
    """装的人自己在后台「基础」里填的联系 QQ（选填）。没填、填得不像 QQ 号都返回空串 = 不带。
    设置是按机器人存的，这里没有「当前机器人」（启动时在后台线程里发），所以每个机器人的库都看一眼，取第一个填了的。"""
    from .db import get_config, list_bot_ids, use_bot
    vals = []
    try:
        vals.append(get_config("contact_qq", ""))
        for bid in list_bot_ids():
            with use_bot(bid):
                vals.append(get_config("contact_qq", ""))
    except Exception:  # noqa: BLE001 读不到就当没填，不能耽误发报错
        pass
    for v in vals:
        v = (v or "").strip()
        if _QQ.fullmatch(v):
            return v
    return ""


def report_pending() -> int:
    """把还没发的报错发给报错接收地址（后台「基础」设置里填；留空 = 只存本机）。返回发了几条。"""
    url = report_url()
    if not url.lower().startswith(("http://", "https://")):
        return 0
    with _lock:
        rows = read_all()
    todo = [r for r in rows if not r.get("reported") and r.get("kind") not in LOCAL_ONLY]      # 旧版本记下的配置问题也不发
    if not todo:
        return 0
    try:
        from .usage import install_id
        inst = install_id()
    except Exception:  # noqa: BLE001
        inst = ""
    base = {"app": "changri_bot", "version": _version(), "install": inst}
    contact = contact_qq()
    if contact:                                   # 只有自己填了才带
        base["contact"] = contact
    sent = 0
    for batch in _batches(base, todo):            # 分批发：接收端一次最多收 50 条、64KB；以前超了整批被拒、或者没发的也被标成已发
        body = json.dumps({**base, "errors": batch}, ensure_ascii=False).encode("utf-8")
        try:
            req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json", "User-Agent": "changri-bot"})
            with urllib.request.urlopen(req, timeout=8) as resp:        # noqa: S310
                ok = 200 <= resp.status < 300
        except Exception:  # noqa: BLE001
            ok = False
        if not ok:
            break
        done = {(r["ts"], r["source"], r["message"]) for r in batch}
        with _lock:
            rows = read_all()
            for r in rows:
                if (r.get("ts"), r.get("source"), r.get("message")) in done:
                    r["reported"] = 1
            _write(rows)
        sent += len(batch)
    return sent


BATCH_ITEMS = 50
BATCH_BYTES = 48 * 1024                           # 接收端上限 64KB，留点余量


def _batches(base: dict, todo: list[dict]):
    """按条数和大小切批，旧的先发。单条太大的把堆栈截短再发。"""
    head = len(json.dumps({**base, "errors": []}, ensure_ascii=False).encode("utf-8"))
    batch, size = [], head
    for r in todo:
        n = len(json.dumps(r, ensure_ascii=False).encode("utf-8")) + 1
        if head + n > BATCH_BYTES:
            r = {**r, "trace": r.get("trace", "")[-500:]}
            n = len(json.dumps(r, ensure_ascii=False).encode("utf-8")) + 1
        if batch and (len(batch) >= BATCH_ITEMS or size + n > BATCH_BYTES):
            yield batch
            batch, size = [], head
        batch.append(r)
        size += n
    if batch:
        yield batch
