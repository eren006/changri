"""额外账号（小号）：同一个玩家用另一个 QQ 号玩，把它挂到自己角色名下，之后小号发的指令都算这个角色。

照老系统「额外账号」搬的，但官方机器人看不到 QQ 号，主号没法直接填小号，所以分两步：
1. 主号在自己的个人群里发「额外账号」，拿一个 10 分钟有效、用一次就作废的码；
2. 小号到有这个机器人的群里发「额外账号 码 小号的QQ号」，就挂上了。

记两样：小号在官方机器人这边的编号（member_openid，认人靠它），和小号的真实 QQ 号（玩家自己报的，作者 2026-12-01 定要记）。
真实 QQ 号同时认到主号名下（person_qq），这样用 QQ 小号管的群里，小号说话也算到场、提醒也 @ 得到。
小号不会跟着主号变成机器人管理员；已经有自己角色的号不能当小号挂。
"""
import json
import re
import secrets
import time

from .db import get_config, get_conn, set_config

CODE_TTL = 600
_CODE_CHARS = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"        # 去掉容易看错的 0O1I
_QQ_RE = re.compile(r"\d{5,12}")


def make_code(role_id: int) -> str:
    code = "".join(secrets.choice(_CODE_CHARS) for _ in range(6))
    set_config(f"extra_code:{code}", json.dumps({"rid": int(role_id), "exp": int(time.time()) + CODE_TTL}))
    return code


def looks_like_code(text: str) -> bool:
    return bool(re.fullmatch(r"[A-Za-z0-9]{6}", text or "")) and not text.isdigit()


def role_of(bot_id: str, member_openid: str):
    """这个号是谁的额外账号：返回角色那一行，不是返回 None。"""
    with get_conn() as c:
        return c.execute("SELECT r.* FROM role_extra_accounts e JOIN roles r ON r.id=e.role_id WHERE e.bot_id=? AND e.member_openid=?",
                         (bot_id, member_openid)).fetchone()


def is_main(bot_id: str, member_openid: str) -> bool:
    """这个号自己有角色（是主号）。"""
    with get_conn() as c:
        return c.execute("SELECT 1 FROM role_groups WHERE bot_id=? AND member_openid=?", (bot_id, member_openid)).fetchone() is not None


def list_for(role_id: int) -> list[dict]:
    with get_conn() as c:
        return [dict(r) for r in c.execute("SELECT * FROM role_extra_accounts WHERE role_id=? ORDER BY id", (role_id,))]


def use_code(code: str, qq: str, bot_id: str, member_openid: str) -> tuple[bool, str]:
    """小号用码把自己挂到码主人的角色名下。成功返回 (True, 回执)，不成功返回 (False, 原因)。"""
    from . import roles
    code, qq = code.strip().upper(), qq.strip()
    if not _QQ_RE.fullmatch(qq):
        return False, "QQ 号要是 5 到 12 位数字。格式：额外账号 码 小号的QQ号"
    raw = get_config(f"extra_code:{code}", "")
    try:
        d = json.loads(raw) if raw else None
    except ValueError:
        d = None
    if not d or d.get("exp", 0) < time.time():
        return False, "这个码不对或者过期了（10 分钟内有效，用一次就作废）。请用主号回自己的个人群再发「额外账号」拿一个新的。"
    role = roles.get_role(int(d["rid"]))
    if not role:
        return False, "这个码的角色已经不在了。"
    if is_main(bot_id, member_openid):
        return False, "你现在用的这个号自己就有角色，不能再挂给别的角色。请换成小号来发。"
    now_owner = role_of(bot_id, member_openid)
    if now_owner and now_owner["id"] != role["id"]:
        return False, f"这个号已经挂在「{now_owner['name']}」名下了。要换，请先让「{now_owner['name']}」用主号发「额外账号 删除 {qq}」。"
    with get_conn() as c:
        other = c.execute("SELECT member_openid FROM person_qq WHERE qq=?", (qq,)).fetchone()
        if other and other["member_openid"] != role["member_openid"]:
            return False, "这个 QQ 号已经认在别人名下了，挂不上。如果号确实是你的，请找管理员处理。"
        set_config(f"extra_code:{code}", "")                       # 码用一次就作废（前面的检查不通过时不作废，改了再发还能用）
        now = int(time.time())
        c.execute("INSERT INTO role_extra_accounts(role_id, bot_id, member_openid, qq, created_ts) VALUES(?,?,?,?,?) "
                  "ON CONFLICT(bot_id, member_openid) DO UPDATE SET qq=excluded.qq",
                  (role["id"], bot_id, member_openid, qq, now))
        if role["member_openid"]:                                  # 真实 QQ 号也认到主号名下：QQ 小号管的群里说话算到场、提醒 @ 得到
            c.execute("INSERT INTO person_qq(qq, member_openid, created_ts) VALUES(?,?,?) "
                      "ON CONFLICT(qq) DO UPDATE SET member_openid=excluded.member_openid", (qq, role["member_openid"], now))
    if now_owner:
        return True, f"✅ 这个号本来就是「{role['name']}」的额外账号，QQ 号记成 {qq} 了。"
    return True, f"✅ 挂好了：QQ {qq} 现在是「{role['name']}」的额外账号，用它发指令、发短信都算「{role['name']}」。"


def remove(role_id: int, qq: str) -> bool:
    """按 QQ 号把一个额外账号从角色名下拿掉（真实 QQ 号的认人也一起解除）。"""
    qq = qq.strip()
    role = None
    with get_conn() as c:
        n = c.execute("DELETE FROM role_extra_accounts WHERE role_id=? AND qq=?", (role_id, qq)).rowcount
        if n:
            role = c.execute("SELECT member_openid FROM roles WHERE id=?", (role_id,)).fetchone()
            if role and role["member_openid"]:
                c.execute("DELETE FROM person_qq WHERE qq=? AND member_openid=?", (qq, role["member_openid"]))
    return n > 0


def remove_by_id(extra_id: int) -> dict | None:
    """后台用：按行号拿掉。返回被拿掉的那一行。"""
    with get_conn() as c:
        row = c.execute("SELECT * FROM role_extra_accounts WHERE id=?", (extra_id,)).fetchone()
    if not row:
        return None
    if row["qq"]:
        remove(row["role_id"], row["qq"])
    with get_conn() as c:
        c.execute("DELETE FROM role_extra_accounts WHERE id=?", (extra_id,))
    return dict(row)
