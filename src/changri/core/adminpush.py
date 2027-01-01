"""管理员 iPhone 上的系统通知（网页推送，跟小手机同一套，core/webpush.py）：从主屏幕图标打开手机首页、点「打开」才有，默认没有人开 = 不发。

规则跟安卓「长日后台」App 一样（Status.java）：掉线满 30 分钟才算（appstatus），同一件事一小时最多说一次，报错半小时最多一次，默认不响，打开响铃的夜里 1–8 点也不响。
只发 appstatus 里那几句话，没有聊天内容、角色名、群号。只往浏览器自家的推送服务发（webpush.endpoint_allowed），内容是端到端加密的，推送服务看不到。
服务器自己关机、断网时发不出来：这一种只有安卓 App 能发现。"""
import json
import logging
import sqlite3
import time
import urllib.error
import urllib.request
from urllib.parse import urlparse

from . import webpush
from .db import get_global_conn

log = logging.getLogger("changri.adminpush")
VAPID = "https_admin_vapid"            # 全部机器人共用一把（https_ 开头的设置不跟机器人走）；换了所有人都要重新打开
MAX_PER_USER = 5
GAP, ERR_GAP = 3600, 1800
_unsaved: dict[int, str] = {}         # 发过了、但硬盘满了没存进去的 seen：先记在内存里，不然每 2 分钟重发一次


class Gone(Exception):
    """订阅没了：删了图标、关了通知权限。"""


def public_key() -> str:
    return webpush.b64u(webpush._vapid(VAPID)[1])


def post(sub, body: str, url: str = "/m", ring: bool = False) -> None:
    """发一条。订阅没了抛 Gone，没连上、被拒抛 OSError。在后台线程里调。"""
    data = {"title": "长日后台", "body": body[:300], "url": url, "tag": "admin-" + url, "ring": ring}
    blob = webpush.encrypt(json.dumps(data, ensure_ascii=False).encode(), sub["p256dh"], sub["auth"])
    req = urllib.request.Request(sub["endpoint"], data=blob, method="POST", headers={
        "Content-Encoding": "aes128gcm", "Content-Type": "application/octet-stream", "TTL": str(6 * 3600), "Urgency": "normal", "Authorization": webpush._vapid_header(sub["endpoint"], VAPID)})
    try:
        with urllib.request.build_opener(webpush._NoRedirect).open(req, timeout=10) as r:
            r.read(512)
    except urllib.error.HTTPError as e:
        with e:
            why = e.read(200).decode("utf-8", "replace")
        if e.code in (404, 410) or "BadDeviceToken" in why or "VapidPkHashMismatch" in why:      # 苹果：设备没了、换过密钥
            raise Gone from None
        raise OSError(f"{urlparse(sub['endpoint']).hostname} {e.code}") from None


def _good(endpoint, p256dh, auth) -> bool:
    if not (webpush.endpoint_allowed(endpoint) and isinstance(p256dh, str) and isinstance(auth, str) and len(p256dh) <= 200 and len(auth) <= 100):
        return False
    try:
        return len(webpush.b64u_dec(p256dh)) == 65 and len(webpush.b64u_dec(auth)) == 16
    except ValueError:
        return False


def add(user, endpoint: str, p256dh: str, auth: str, name: str) -> tuple[bool, str]:
    """先真发一条，通了才存。"""
    if not _good(endpoint, p256dh, auth):
        return False, "这台设备给的推送地址不对，关掉再从主屏幕重新打开试试"
    from . import appstatus
    try:
        post({"endpoint": endpoint, "p256dh": p256dh, "auth": auth}, "打开了。出问题会从这里告诉你。")
    except Gone:
        return False, "苹果那边说这台设备没有订阅，关掉再从主屏幕重新打开试试"
    except (OSError, ValueError) as e:
        log.warning("手机通知测试没发出去：%s", e)
        return False, "服务器连不上推送服务，过一会儿再试"
    seen: dict = {}
    notes(seen, appstatus.status(), time.time())           # 已经在的问题不翻旧账，从现在起算
    with get_global_conn() as c:
        c.execute("DELETE FROM app_push WHERE user_id=? AND ver!=?", (user["id"], user["session_ver"]))
        c.execute("INSERT INTO app_push(user_id, ver, endpoint, p256dh, auth, name, seen, created_ts) VALUES(?,?,?,?,?,?,?,?) ON CONFLICT(endpoint) DO UPDATE SET "
                  "user_id=excluded.user_id, ver=excluded.ver, p256dh=excluded.p256dh, auth=excluded.auth, name=excluded.name, seen=excluded.seen, created_ts=excluded.created_ts",
                  (user["id"], user["session_ver"], endpoint, p256dh, auth, " ".join((name or "").split())[:30] or "iPhone", json.dumps(seen, ensure_ascii=False), int(time.time())))
        c.execute("DELETE FROM app_push WHERE user_id=? AND id NOT IN (SELECT id FROM app_push WHERE user_id=? ORDER BY created_ts DESC, id DESC LIMIT ?)", (user["id"], user["id"], MAX_PER_USER))
    return True, "打开了，刚发了一条试试"


def listing(user) -> list[dict]:
    with get_global_conn() as c:
        return [dict(r) for r in c.execute("SELECT id, name, ring, created_ts FROM app_push WHERE user_id=? AND ver=? ORDER BY id", (user["id"], user["session_ver"]))]


def remove(user_id: int, pid: int = 0, endpoint: str = "") -> bool:
    with get_global_conn() as c:
        return c.execute("DELETE FROM app_push WHERE user_id=? AND (id=? OR endpoint=?)", (user_id, pid, endpoint or "-")).rowcount > 0


def set_ring(user_id: int, endpoint: str, on: bool) -> bool:
    with get_global_conn() as c:
        return c.execute("UPDATE app_push SET ring=? WHERE user_id=? AND endpoint=?", (int(on), user_id, endpoint)).rowcount > 0


def mine(user, endpoint: str) -> dict | None:
    """这台设备在服务器上开没开（浏览器那边有订阅，不等于服务器还认：改过密码就不认了）。"""
    with get_global_conn() as c:
        r = c.execute("SELECT id, ring FROM app_push WHERE endpoint=? AND user_id=? AND ver=?", (endpoint, user["id"], user["session_ver"])).fetchone()
    return dict(r) if r else None


def notes(seen: dict, st: dict, now: float) -> list[tuple[str, str]]:
    """跟上一次比，有什么要说：[(文字, 点开去哪)]。seen 就地更新。跟 Status.java 的 onStatus 一个意思。"""
    out: list[tuple[str, str]] = []
    first = not seen.get("started")
    seen["started"] = True
    told = {k: t for k, t in seen.get("told", {}).items() if now - t < GAP}
    opened = seen.get("open", {})
    cur, fresh, path = {}, [], "/m"
    for i in st["issues"]:
        k = i["key"]
        if k == "errors":
            continue
        if k not in opened and k in told:                  # 一小时内说过、又犯了：不再说，也不算「开着」，恢复时就不会报
            continue
        cur[k] = i["text"]
        if k not in opened:
            told[k] = now
            fresh.append(i["text"])
            if k.startswith("pool:") and k.count(":") == 2 and path == "/m":
                _, bot, key = k.split(":")
                path = f"/b/{bot}/" + ("m?selected=1" if key == "original" else f"q/{key}/m")
            if i["level"] == "bad":
                kind, _, bot = k.partition(":")
                path = (f"/b/{bot}" if bot.isdigit() else "") + "/m#fix"
    fixed = [t for k, t in opened.items() if k not in cur]
    if fresh and not first:
        out.append(("\n".join(fresh), path))
    elif fixed and not first:
        out.append(("恢复了：" + "；".join(fixed), "/m"))
    if st["err_ts"] > seen.get("err_ts", 0):
        e = next((i for i in st["issues"] if i["key"] == "errors"), None)
        if first:
            seen["err_ts"] = st["err_ts"]
        elif e and now - seen.get("err_said", 0) >= ERR_GAP:
            seen["err_ts"], seen["err_said"] = st["err_ts"], now
            out.append(("有新的报错，" + e["text"], "/m"))
    if st["latest"] != seen.get("latest", ""):
        if st["latest"] and not first:
            out.append((f"有新版本 {st['latest']}", "/update"))
        seen["latest"] = st["latest"]
    seen["open"], seen["told"] = cur, told
    return out


def tick(now: float | None = None) -> int:
    """每 2 分钟一次（plugins/adminpush.py）。没有人打开过就什么也不做。返回发出去几条。"""
    from . import appstatus
    now = time.time() if now is None else now
    with get_global_conn() as c:
        rows = [dict(r) for r in c.execute("SELECT p.*, u.role AS role FROM app_push p JOIN web_users u ON u.id=p.user_id AND u.session_ver=p.ver WHERE u.disabled=0")]
    if not rows:
        return 0
    st, n, hour = appstatus.status(), 0, time.localtime(now).tm_hour
    for r in rows:
        try:
            seen = json.loads(_unsaved.get(r["id"]) or r["seen"])
        except ValueError:
            seen = {}
        before = "" if r["id"] in _unsaved else json.dumps(seen, ensure_ascii=False)
        try:
            for text, path in notes(seen, appstatus.for_user(st, {"id": r["user_id"], "role": r["role"]}), now):
                post(r, text, path, bool(r["ring"]) and not 1 <= hour < 8)
                n += 1
        except Gone:
            with get_global_conn() as c:
                c.execute("DELETE FROM app_push WHERE id=?", (r["id"],))
            continue
        except (OSError, ValueError) as e:
            log.warning("手机通知没发出去，下一轮再试：%s", e)
            continue                                        # seen 不存：下一轮（2 分钟后）重新比、重新发
        after = json.dumps(seen, ensure_ascii=False)
        if after != before:
            try:
                with get_global_conn() as c:
                    c.execute("UPDATE app_push SET seen=? WHERE id=?", (after, r["id"]))
                _unsaved.pop(r["id"], None)
            except sqlite3.OperationalError:
                _unsaved[r["id"]] = after
    return n
