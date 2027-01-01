"""每个群的两个开关开没开：「获取群内全部消息」和「机器人主动在群聊内发言」（只有群主能开）。

官方机器人读不到群设置，只能从发生过的事推出来：
- 收到过一条不 @ 机器人的消息 = 「全部消息」开着（没开的话 QQ 只把 @ 它的话转给机器人）
- 主动发出去过一条 = 「主动发言」开着；QQ 回「主动消息失败，无权限」= 没开。以最近的一次为准
都没发生过就是「还不知道」。后台「不用 @ 也能回」页列出每个群的情况，开季清单第 3 项也按它自动打勾。
「还不知道主动发言」的群，管理员可以点一下让机器人发一条测试消息，马上知道结果。

记在当前机器人的设置 group_perm 里：{群 openid: {"plain": 时间, "push": 时间, "nopush": 时间}}。
同一个群同样的结果 1 小时内只写一次，免得每条消息都写库。
"""
from __future__ import annotations

import json
import threading
import time

from .db import current_bot, get_config, get_conn, set_config

KEY = "group_perm"
THROTTLE = 3600
PROBE_TEXT = "（机器人测试：能看到这条，说明机器人可以在这个群主动发消息。不用回复。）"
_lock = threading.Lock()
_mem: dict[tuple, tuple] = {}            # (机器人, 群, 种类) → (结果, 写的时间)


def _load() -> dict:
    try:
        d = json.loads(get_config(KEY, "{}") or "{}")
        return d if isinstance(d, dict) else {}
    except ValueError:
        return {}


def _write(gid: str, field: str, value: str, now: float) -> bool:
    """记一次。field：plain / push；value：plain 用 "1"，push 用 "ok" / "no"。返回这次有没有真的写库。"""
    if not gid:
        return False
    k = (current_bot(), gid, field)
    with _lock:
        prev = _mem.get(k)
        if prev and prev[0] == value and now - prev[1] < THROTTLE:
            return False
        _mem[k] = (value, now)
        d = _load()
        row = d.get(gid) if isinstance(d.get(gid), dict) else {}
        if field == "plain":
            row["plain"] = int(now)
        else:
            row["push" if value == "ok" else "nopush"] = int(now)
        d[gid] = row
        set_config(KEY, json.dumps(d))
    return True


def note_plain(group_openid: str, now: float | None = None) -> bool:
    """收到了一条不 @ 机器人的群消息。"""
    return _write(group_openid, "plain", "1", now or time.time())


def note_push(group_openid: str, ok: bool, now: float | None = None) -> bool:
    """主动发消息的结果：ok=True 发出去了；False = QQ 说这个群没开主动发言。"""
    return _write(group_openid, "push", "ok" if ok else "no", now or time.time())


def status(group_openid: str, data: dict | None = None) -> dict:
    """{"all": True / None, "push": True / False / None}。None = 还不知道。"""
    row = (data if data is not None else _load()).get(group_openid) or {}
    push = None
    if row.get("push") or row.get("nopush"):
        push = row.get("push", 0) >= row.get("nopush", 0)
    return {"all": True if row.get("plain") else None, "push": push}


def forget() -> None:
    """清空记录（「重新检查」时用：下一季重新确认）。"""
    with _lock:
        bot = current_bot()
        for k in [k for k in _mem if k[0] == bot]:
            _mem.pop(k, None)
        set_config(KEY, "{}")


def groups() -> list[dict]:
    """要开两个开关的群：公告群、戏群、后台群、每个角色的个人群（已经认过群的）。
    戏群以前漏了（论坛、点歌、播报都发戏群，最该查），2026-12-02 补上。
    每行：{"gid", "label", "all", "push", "ok"}。ok = 两个都确定开着。"""
    from .announce import get_announce, get_backstage, get_stage
    bot = current_bot()
    data = _load()
    out: list[dict] = []
    seen: set[str] = set()

    def add(gid: str, label: str) -> None:
        if not gid:
            return
        if gid in seen:                       # 同一个群设了好几种（比如公告群和戏群是同一个）：名字并在一起，一眼看出来
            row = next(r for r in out if r["gid"] == gid)
            if label not in row["label"].split(" / "):
                row["label"] += f" / {label}"
            return
        seen.add(gid)
        s = status(gid, data)
        out.append({"gid": gid, "label": label, **s, "ok": s["all"] is True and s["push"] is True})

    for name, got in (("公告群", get_announce()), ("戏群", get_stage()), ("后台群", get_backstage())):
        if got and (not got[0] or not bot or got[0] == bot):
            add(got[1], name)
    with get_conn() as c:
        rows = c.execute("SELECT r.name, g.group_openid, g.real_gid FROM role_groups g JOIN roles r ON r.id = g.role_id "
                         "WHERE g.kind = 'main' AND g.group_openid IS NOT NULL AND g.group_openid != '' "
                         "ORDER BY r.is_npc, r.id").fetchall()
    for r in rows:
        add(r["group_openid"], f"{r['name']} 的个人群" + (f"（{r['real_gid']}）" if r["real_gid"] else ""))
    return out


def summary(rows: list[dict] | None = None) -> dict:
    """开季清单用：{"total", "ok", "bad"（确定没开主动发言的群名）, "unknown"（还不知道的群名）}。"""
    rows = groups() if rows is None else rows
    bad = [r["label"] for r in rows if r["push"] is False]
    unknown = [r["label"] for r in rows if not r["ok"] and r["push"] is not False]
    return {"total": len(rows), "ok": sum(1 for r in rows if r["ok"]), "bad": bad, "unknown": unknown}


async def probe(send, bot_id: str, gids: list[str], text: str = "") -> tuple[int, int]:
    """给这些群各发一条测试消息，结果记下来。send 是 qqsend.make_send() 那种 send(bot_id, gid, text)。
    返回 (发出去的, 没开主动发言的)。别的原因没发出去（掉线、限频）不记，算还不知道。"""
    from .errlog import is_no_push_error
    ok = no = 0
    for gid in gids:
        try:
            await send(bot_id, gid, text or PROBE_TEXT)
            note_push(gid, True)
            ok += 1
        except Exception as e:  # noqa: BLE001
            if is_no_push_error(str(e)):
                note_push(gid, False)
                no += 1
    return ok, no
