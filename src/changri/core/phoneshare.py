"""亲友只读链接（照老系统）：/p/s/<令牌>。亲友点开后看到的是这个角色的小手机，只能看：不能发消息、送礼、点赞，看过也不算已读。
令牌存在各自机器人的库里；所有机器人共用一个端口，分发时按令牌找机器人（core/phoneserver.pick_bot）。"""
import secrets
import time

from .db import get_conn

CODE_LEN = 8                    # 亲友码 8 位，激活码 10 位：在同一个登录框里输，靠长度分开


def link_token(role_id: int) -> str:
    with get_conn() as c:
        r = c.execute("SELECT token FROM phone_share_links WHERE role_id=?", (role_id,)).fetchone()
    return r["token"] if r else ""


def reset(role_id: int) -> str:
    """生成或重置：旧链接马上失效。返回新令牌。"""
    tok = secrets.token_urlsafe(18)
    with get_conn() as c:
        c.execute("INSERT INTO phone_share_links(role_id, token, created_ts, code) VALUES(?,?,?,?) "
                  "ON CONFLICT(role_id) DO UPDATE SET token=excluded.token, created_ts=excluded.created_ts, code=excluded.code",
                  (role_id, tok, int(time.time()), _new_code(c)))
    return tok


def _new_code(c) -> str:
    from .phonecodes import ALPHABET
    while True:
        code = "".join(secrets.choice(ALPHABET) for _ in range(CODE_LEN))
        if not c.execute("SELECT 1 FROM phone_share_links WHERE code=?", (code,)).fetchone():
            return code


def code(role_id: int) -> str:
    """亲友码。没开亲友链接返回空串；老版本开的链接还没有码，第一次看的时候补一个。"""
    with get_conn() as c:
        r = c.execute("SELECT code FROM phone_share_links WHERE role_id=?", (role_id,)).fetchone()
        if not r or r["code"]:
            return r["code"] if r else ""
        new = _new_code(c)
        c.execute("UPDATE phone_share_links SET code=? WHERE role_id=?", (new, role_id))
        return new


def shared(role_id: int) -> bool:
    """这位玩家的亲友之间，互相看不看得到爱心、玫瑰和评论。"""
    with get_conn() as c:
        r = c.execute("SELECT shared FROM phone_share_links WHERE role_id=?", (role_id,)).fetchone()
    return bool(r and r["shared"])


def set_shared(role_id: int, on: bool) -> None:
    with get_conn() as c:
        c.execute("UPDATE phone_share_links SET shared=? WHERE role_id=?", (1 if on else 0, role_id))


def token_for_code(text: str) -> str:
    """亲友码或专属码 → 令牌（大小写、空格、横杠都不管）；不对返回空串。专属码要后 3 位也对得上。"""
    from . import phonefans
    s = "".join(x for x in (text or "").upper() if x.isascii() and x.isalnum())
    if len(s) == CODE_LEN + phonefans.SUFFIX_LEN:
        with get_conn() as c:
            r = c.execute("SELECT l.token, l.role_id FROM phone_share_links l WHERE l.code=?", (s[:CODE_LEN],)).fetchone()
        return r["token"] if r and phonefans.by_suffix(r["role_id"], s[CODE_LEN:]) else ""
    if len(s) != CODE_LEN:
        return ""
    with get_conn() as c:
        r = c.execute("SELECT l.token FROM phone_share_links l JOIN roles r ON r.id=l.role_id WHERE l.code=?", (s,)).fetchone()
    return r["token"] if r else ""


def close(role_id: int) -> None:
    with get_conn() as c:
        c.execute("DELETE FROM phone_share_links WHERE role_id=?", (role_id,))


def role_for_token(token: str):
    """令牌 → 角色（链接被关、重置、角色不在了都返回 None）。"""
    if not token or len(token) > 64:
        return None
    with get_conn() as c:
        return c.execute("SELECT r.* FROM phone_share_links l JOIN roles r ON r.id=l.role_id WHERE l.token=?", (token,)).fetchone()


def fan_for_code(role_id: int, text: str) -> dict | None:
    """专属码 → 这位亲友；只输了亲友码的返回 None（要先写称呼）。"""
    from . import phonefans
    s = "".join(x for x in (text or "").upper() if x.isascii() and x.isalnum())
    return phonefans.by_suffix(role_id, s[CODE_LEN:]) if len(s) == CODE_LEN + phonefans.SUFFIX_LEN else None
