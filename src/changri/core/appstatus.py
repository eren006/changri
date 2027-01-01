"""「长日后台」安卓 App 用的：只读凭证，和一份很短的状态（机器人在不在线、哪里出了问题、有没有新版本）。

凭证只能拿状态，不能登录、不能改任何东西；在后台「手机 App」页发给一台手机，可以单独收回。改密码、「退出所有设备」、账号停用时一起作废。
状态里不放聊天内容、角色名、群号、QQ 号，通知会显示在锁屏上。"""
import hashlib
import secrets
import threading
import time

from .db import get_config, get_global_conn, use_bot

MAX_PER_USER = 10
ONLINE_WITHIN = 90           # 跟总览一样：机器人心跳多少秒内算在线
DOWN_ALERT = 30 * 60         # 跟总览一样：掉线满这么久才算出问题，断一下又连上的不提醒
CACHE_S = 15
_cache: dict = {"ts": 0.0, "data": None}
_lock = threading.Lock()


# ---------- 凭证 ----------

def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def issue(user, name: str) -> str:
    """给这台手机发一个凭证（明文只在这一刻有）。一个账号最多 10 台，多了收回最久没用的。"""
    token = secrets.token_urlsafe(32)
    with get_global_conn() as c:
        c.execute("INSERT INTO app_tokens(user_id, ver, token_hash, name, created_ts) VALUES(?,?,?,?,?)",
                  (user["id"], user["session_ver"], _hash(token), (name or "").strip()[:30] or "安卓手机", int(time.time())))
        c.execute("DELETE FROM app_tokens WHERE kind='alert' AND user_id=? AND (ver!=? OR id NOT IN (SELECT id FROM app_tokens WHERE kind='alert' AND user_id=? AND ver=? "
                  "ORDER BY MAX(last_ts, created_ts) DESC, id DESC LIMIT ?))", (user["id"], user["session_ver"], user["id"], user["session_ver"], MAX_PER_USER))
    return token


def user_for(token: str):
    """凭证对应的账号；没有、收回了、账号停用了、改过密码了都返回 None。"""
    if not token or len(token) > 100:
        return None
    now = int(time.time())
    with get_global_conn() as c:
        r = c.execute("SELECT t.id AS tid, t.last_ts, u.* FROM app_tokens t JOIN web_users u ON u.id=t.user_id AND u.session_ver=t.ver "
                      "WHERE t.token_hash=? AND t.kind='alert' AND u.disabled=0", (_hash(token),)).fetchone()
        if r and now - r["last_ts"] >= 60:
            c.execute("UPDATE app_tokens SET last_ts=? WHERE id=?", (now, r["tid"]))
    return r


def devices(user) -> list[dict]:
    with get_global_conn() as c:
        return [dict(r) for r in c.execute("SELECT id, name, created_ts, last_ts, kind FROM app_tokens WHERE user_id=? AND ver=? ORDER BY id DESC", (user["id"], user["session_ver"]))]


def revoke(user_id: int, token_id: int) -> bool:
    with get_global_conn() as c:
        return c.execute("DELETE FROM app_tokens WHERE id=? AND user_id=?", (token_id, user_id)).rowcount > 0


# ---------- 状态 ----------

def _safe(fn, default):
    try:
        return fn()
    except Exception:  # noqa: BLE001  一项查不出来不能让整份状态没有
        return default


def _bots() -> list[dict]:
    from . import botconf
    notes = {a["app_id"]: a["note"] for a in botconf.list_accounts()}
    out = []
    for bid in botconf.configured_bot_ids():
        beat = _safe(lambda: float(get_config(f"heartbeat:{bid}", "0")), 0.0)
        out.append({"id": bid, "label": notes.get(bid) or f"机器人 {bid[-4:]}", "online": time.time() - beat <= ONLINE_WITHIN, "long": time.time() - beat >= DOWN_ALERT})
    return out


def _qq_down(bid: str) -> int:
    """掉线、而且已经过了提醒时间的 QQ 小号有几个。"""
    from . import qqmanager
    return sum(1 for app, link in qqmanager._keys(bid) if qqmanager.alerted(app, link))


def _pool_empty() -> bool:
    from . import pool, season
    if season.phase() != "playing":
        return False
    groups = pool.usable_groups()
    return bool(groups) and not any(g["state"] == "free" for g in groups)


def _season() -> dict | None:
    from . import season
    s = season.running()
    return {"name": s["name"], "day": season.day_label()} if s else None


def build(now: float | None = None) -> dict:
    """整份状态。issues 的 key 稳定：App 靠它认「这是不是新出的问题」，文字可以变。"""
    from . import diskwatch, errlog, updater
    now = time.time() if now is None else now
    bots, issues = _safe(_bots, []), []

    def add(key: str, level: str, text: str) -> None:
        issues.append({"key": key, "level": level, "text": text})
    many = len(bots) > 1
    if _safe(errlog.auth_issue, None):
        add("auth", "bad", "AppID / AppSecret 不对，机器人连不上 QQ")
    if _safe(errlog.whitelist_issue, None):
        add("whitelist", "bad", "IP 白名单没加对，机器人回不了话")
    if _safe(errlog.memory_tight, False):
        add("mem", "warn", "服务器内存不够了，机器人和小手机可能会出错、打不开")
    disk = _safe(diskwatch.state, "")
    if disk:                                       # 快满、真满是两个 key：从快满变成真满时手机再提醒一次
        add("diskfull" if disk == "full" else "disk", "bad" if disk == "full" else "warn",
            diskwatch.title(disk) + ("，长日bot 存不进东西了" if disk == "full" else ""))
    for b in bots:
        who = f"「{b['label']}」" if many else ""
        if b["long"]:
            add(f"bot:{b['id']}", "bad", f"机器人{who}掉线了")
        from . import seasonwork
        with seasonwork.scope(), use_bot(b["id"]):
            keys = seasonwork.extra_keys()
            b["season"] = None if keys else _safe(_season, None)
            n = _safe(lambda: _qq_down(b["id"]), 0)
            if n:
                add(f"qq:{b['id']}", "bad", f"{who}的 {n} 个 QQ 小号掉线了" if who else f"{n} 个 QQ 小号掉线了")
            for key in ["", *keys]:
                with seasonwork.scope(key):
                    if _safe(_pool_empty, False):
                        target = b["id"] + (":" + (key or "original") if keys else "")
                        add(f"pool:{target}", "warn", f"{who}没有空闲的房间群了，新的房间开不了")
    errs = [e for e in _safe(lambda: errlog.recent(errlog.KEEP), []) if e.get("kind") not in ("notice", "config") and now - (e.get("ts") or 0) < 86400]
    if errs:
        add("errors", "warn", f"最近一天有 {len(errs)} 条报错")
    return {"v": 1, "version": _safe(updater.current_version, ""), "latest": _safe(updater.update_badge, ""), "ts": int(now),
            "err_ts": int(max((e.get("ts") or 0 for e in errs), default=0)), "issues": issues,
            "bots": [{"id": b["id"], "label": b["label"], "online": b["online"], "long": b["long"], "season": b["season"]} for b in bots]}


def status() -> dict:
    """几台手机、几秒里一起来问，只算一次。"""
    with _lock:
        if _cache["data"] is None or time.monotonic() - _cache["ts"] > CACHE_S:
            _cache.update(data=build(), ts=time.monotonic())
        return _cache["data"]


def forget() -> None:
    with _lock:
        _cache["data"] = None


def for_user(st, user):
    """缓存只有一份。按接收人另取可见提醒，不回写共用缓存。"""
    from . import parallel, seasonwork, quarter_access, db
    owner = user["role"] == "owner"
    visible_ids = set() if owner else {b for b in db.list_bot_ids(False) if quarter_access.can_see(b, user["id"], False)}
    def visible(issue):
        parts = issue["key"].split(":")
        if not owner and len(parts) >= 2 and parts[0] in ("pool", "bot", "qq") and parts[1] not in visible_ids:
            return False
        if len(parts) != 3 or parts[0] != "pool":
            return True
        _, bot, key = parts
        key = "" if key == "original" else key
        with seasonwork.scope(), use_bot(bot):
            keys = seasonwork.extra_keys()
            return bool(keys and (not key or key in keys) and
                        parallel.allowed(key, user["id"], user["role"] == "owner"))
    result = {**st, "issues": [i for i in st["issues"] if visible(i)]}
    if "bots" in st:
        result["bots"] = [{k: v for k, v in b.items() if k != "id"} for b in st["bots"]
                          if owner or b.get("id") in visible_ids]
    return result
