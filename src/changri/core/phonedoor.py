"""扫码认手机：「远程访问」只放行填过的 IP，手机流量的 IP 一直变。在服务器本机打开 /app，手机扫一下，这台手机以后换什么网络都放行。

门禁只等于「IP 在名单里」：仍要登录，危险操作照样不能从外面做（admin/remote.py 的 BLOCKED、手机接口的 REMOTE_OFF）。
码 5 分钟过期、只能用一次；门禁放在手机的 cookie 里，库里只存哈希。改密码、「退出其他手机」、收回、账号停用，门禁一起失效。
没有有效的码或门禁时，一切照旧回 404，看不出这里有后台。"""
import hashlib
import secrets
import time

from .db import get_global_conn

CODE_TTL = 300
KEEP_DAYS = 365
COOKIE = "changri_door_"           # 后面接端口：同一台服务器上两个后台的 cookie 不分端口，名字要分开
MAX_PER_USER = 10


def _hash(s: str) -> str:
    return hashlib.sha256(s.encode()).hexdigest()


def _ok(s: str) -> bool:
    return bool(s) and 20 <= len(s) <= 90 and s.isascii()


def new_code(user) -> str:
    code = secrets.token_urlsafe(24)
    with get_global_conn() as c:
        c.execute("DELETE FROM app_door_codes WHERE expires_ts<? OR user_id=?", (int(time.time()), user["id"]))     # 一个账号同时只有最新的一个码有效
        c.execute("INSERT INTO app_door_codes(code_hash, user_id, ver, expires_ts) VALUES(?,?,?,?)", (_hash(code), user["id"], user["session_ver"], int(time.time()) + CODE_TTL))
    return code


_LIVE = ("SELECT d.*, u.session_ver FROM app_door_codes d JOIN web_users u ON u.id=d.user_id AND u.session_ver=d.ver "
         "WHERE d.code_hash=? AND d.expires_ts>=? AND u.disabled=0")


def code_ok(code: str) -> bool:
    if not _ok(code):
        return False
    with get_global_conn() as c:
        return c.execute(_LIVE, (_hash(code), int(time.time()))).fetchone() is not None


def redeem(code: str, name: str, cookie: str = "") -> str:
    """用掉这个码，给这台手机一把门禁；它带着旧的来，旧的就收掉（同一台手机不留两条）。码不对、过期、用过了：空串。"""
    if not _ok(code):
        return ""
    now, key = int(time.time()), secrets.token_urlsafe(32)
    with get_global_conn() as c:
        r = c.execute(_LIVE, (_hash(code), now)).fetchone()
        if not r or not c.execute("DELETE FROM app_door_codes WHERE code_hash=?", (_hash(code),)).rowcount:      # 两台同时扫：只有删到的那台算
            return ""
        c.execute("INSERT INTO app_tokens(user_id, ver, token_hash, name, created_ts, kind) VALUES(?,?,?,?,?,'door')",
                  (r["user_id"], r["ver"], _hash(key), " ".join((name or "").split())[:30] or "手机", now))
        for v in _keys(cookie):
            c.execute("DELETE FROM app_tokens WHERE kind='door' AND user_id=? AND token_hash=?", (r["user_id"], _hash(v)))
        c.execute("DELETE FROM app_tokens WHERE kind='door' AND user_id=? AND (ver!=? OR id NOT IN (SELECT id FROM app_tokens WHERE kind='door' AND user_id=? AND ver=? "
                  "ORDER BY MAX(last_ts, created_ts) DESC, id DESC LIMIT ?))", (r["user_id"], r["ver"], r["user_id"], r["ver"], MAX_PER_USER))
    return key


def _keys(cookie: str) -> list[str]:
    kv = (part.strip().partition("=") for part in (cookie or "").split(";"))
    return [v for k, _, v in kv if k.startswith(COOKIE) and _ok(v)][:4]


def passes(cookie: str) -> bool:
    """请求带的 cookie 里有没有一把有效的门禁。"""
    now = int(time.time())
    for v in _keys(cookie):
        with get_global_conn() as c:
            r = c.execute("SELECT t.id, t.last_ts FROM app_tokens t JOIN web_users u ON u.id=t.user_id AND u.session_ver=t.ver "
                          "WHERE t.token_hash=? AND t.kind='door' AND t.created_ts>=? AND u.disabled=0", (_hash(v), now - KEEP_DAYS * 86400)).fetchone()
            if r:
                if now - r["last_ts"] >= 3600:
                    c.execute("UPDATE app_tokens SET last_ts=? WHERE id=?", (now, r["id"]))
                return True
    return False
