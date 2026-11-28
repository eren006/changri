"""亲友只读链接（照老系统）：/p/s/<令牌>。亲友点开后看到的是这个角色的小手机，只能看：不能发消息、送礼、点赞，看过也不算已读。
令牌存在各自机器人的库里；所有机器人共用一个端口，分发时按令牌找机器人（core/phoneserver.pick_bot）。"""
import secrets
import time

from .db import get_conn


def link_token(role_id: int) -> str:
    with get_conn() as c:
        r = c.execute("SELECT token FROM phone_share_links WHERE role_id=?", (role_id,)).fetchone()
    return r["token"] if r else ""


def reset(role_id: int) -> str:
    """生成或重置：旧链接马上失效。返回新令牌。"""
    tok = secrets.token_urlsafe(18)
    with get_conn() as c:
        c.execute("INSERT INTO phone_share_links(role_id, token, created_ts) VALUES(?,?,?) "
                  "ON CONFLICT(role_id) DO UPDATE SET token=excluded.token, created_ts=excluded.created_ts", (role_id, tok, int(time.time())))
    return tok


def close(role_id: int) -> None:
    with get_conn() as c:
        c.execute("DELETE FROM phone_share_links WHERE role_id=?", (role_id,))


def role_for_token(token: str):
    """令牌 → 角色（链接被关、重置、角色不在了都返回 None）。"""
    if not token or len(token) > 64:
        return None
    with get_conn() as c:
        return c.execute("SELECT r.* FROM phone_share_links l JOIN roles r ON r.id=l.role_id WHERE l.token=?", (token,)).fetchone()
