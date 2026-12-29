"""额外账号（小号）：同一个玩家用另一个 QQ 号玩，把它挂到自己角色名下，之后小号发的指令都算这个角色。

照老系统「额外账号」搬的，但官方机器人看不到 QQ 号，主号没法直接填小号，所以分两步：
1. 主号在自己的个人群里发「额外账号」，拿一个 10 分钟有效、用一次就作废的码；
2. 小号到有这个机器人的群里发「额外账号 码 小号的QQ号」，就挂上了。

记两样：小号在官方机器人这边的编号（member_openid，认人靠它），和小号的真实 QQ 号（玩家自己报的，作者 2026-12-01 定要记）。
真实 QQ 号同时认到主号名下（person_qq），这样用 QQ 小号管的群里，小号说话也算到场、提醒也 @ 得到。
小号不会跟着主号变成机器人管理员；已经有自己角色的号不能当小号挂。

主号用不了了（号丢了、被封了）走不了第 1 步时，管理员在后台「角色」页替玩家生成码（make_admin_code），
码 24 小时有效（管理员要转告玩家，10 分钟太紧），同一个角色只留最新一个，新号照第 2 步挂上。作者 2026-12-07 定。
"""
import json
import re
import secrets
import time

from . import seasonplayer
from .db import get_config, get_conn, set_config

CODE_TTL = 600
ADMIN_CODE_TTL = 24 * 3600
_CODE_CHARS = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"        # 去掉容易看错的 0O1I


def make_code(role_id: int, ttl: int = CODE_TTL) -> str:
    code = ""
    while not looks_like_code(code):                         # 全是数字的不要：会被当成 QQ 号，拿到的人用不了
        code = "".join(secrets.choice(_CODE_CHARS) for _ in range(6))
    set_config(f"extra_code:{code}", json.dumps({"rid": int(role_id), "exp": int(time.time()) + ttl}))
    return code


def _read(code: str) -> dict | None:
    raw = get_config(f"extra_code:{code}", "") if code else ""
    try:
        d = json.loads(raw) if raw else None
    except ValueError:
        return None
    return d if d and d.get("exp", 0) >= time.time() else None


def make_admin_code(role_id: int) -> dict:
    """后台替玩家生成码（主号用不了的时候）：24 小时有效，同一个角色上一个后台码作废。返回 {code, exp}。"""
    old = get_config(f"extra_admin_code:{int(role_id)}", "")
    if old:
        set_config(f"extra_code:{old}", "")
    code = make_code(role_id, ADMIN_CODE_TTL)
    set_config(f"extra_admin_code:{int(role_id)}", code)
    return {"code": code, "exp": _read(code)["exp"]}


def admin_code(role_id: int) -> dict | None:
    """后台生成的码还能用就返回 {code, exp}；用掉了、过期了返回 None。"""
    code = get_config(f"extra_admin_code:{int(role_id)}", "")
    d = _read(code)
    return {"code": code, "exp": d["exp"]} if d and int(d.get("rid", 0)) == int(role_id) else None


def cancel_admin_code(role_id: int) -> bool:
    code = get_config(f"extra_admin_code:{int(role_id)}", "")
    set_config(f"extra_admin_code:{int(role_id)}", "")
    if code and _read(code):
        set_config(f"extra_code:{code}", "")
        return True
    return False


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


@seasonplayer.serialized
def use_code(code: str, qq: str, bot_id: str, member_openid: str) -> tuple[bool, str]:
    """小号用码把自己挂到码主人的角色名下。成功返回 (True, 回执)，不成功返回 (False, 原因)。"""
    from . import qqnum, roles
    code, qq = code.strip().upper(), qq.strip()
    if bad := qqnum.problem(qq):
        return False, f"{bad}\n格式：额外账号 码 小号的QQ号"
    d = _read(code)
    if not d:
        return False, ("这个码不对、过期了，或者已经用过了（用一次就作废）。请用主号回自己的个人群再发「额外账号」拿一个新的；"
                       "主号已经用不了的，请找管理员在后台「角色」页帮你生成一个。")
    role = roles.get_role(int(d["rid"]))
    if not role:
        return False, "这个码的角色已经不在了。"
    if seasonplayer.taken(member_openid, qq):
        return False, seasonplayer.BUSY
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
        seasonplayer.remember(c, member_openid, qq)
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
        if seasonplayer.keys():
            for row in c.execute("SELECT member_openid FROM role_extra_accounts WHERE role_id=? AND qq=?", (role_id, qq)):
                seasonplayer.reserve(c, row[0], qq)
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


# ---------- 提醒 @ 哪个号 ----------
# 个人群里的通知、QQ 小号管的约会群里「人齐了」「快到时间」这些，开头 @ 谁：默认 @ 建角色的那个号（主号），
# 管理员可以在后台「角色」页改成某个额外账号（比如主号不怎么用了、人在新号上）。作者 2026-12-07 定。
# 只管 @ 谁，不管「认不认」：主号、额外账号发的指令照样都算这个角色。

def at_choice(role_id: int) -> dict | None:
    """管理员选了 @ 哪个额外账号：返回那一行；没选、或者选的那个号已经拿掉了，返回 None（= @ 主号）。"""
    raw = get_config(f"extra_at:{int(role_id)}", "")
    if not raw.isdigit():
        return None
    with get_conn() as c:
        row = c.execute("SELECT * FROM role_extra_accounts WHERE id=? AND role_id=?", (int(raw), int(role_id))).fetchone()
    return dict(row) if row else None


def set_at_choice(role_id: int, extra_id: int) -> bool:
    """extra_id 为 0 = 改回主号。选的号不在这个角色名下返回 False。"""
    if extra_id and not any(e["id"] == extra_id for e in list_for(role_id)):
        return False
    set_config(f"extra_at:{int(role_id)}", str(extra_id) if extra_id else "")
    return True


def at_openid(role_id: int, bot_id: str, default: str) -> str:
    """个人群里 @ 本人时用哪个号：选了同一个机器人下的额外账号就 @ 它，不然用原来的（主号）。"""
    e = at_choice(role_id)
    return e["member_openid"] if e and e["bot_id"] == bot_id and e["member_openid"] else default


def at_qqs(role_id: int) -> list[str]:
    """QQ 小号管的群里 @ 本人用的 QQ 号：选了额外账号就只 @ 它；默认 @ 主号绑的 QQ（不 @ 额外账号）。
    主号一个 QQ 都没绑、只有额外账号的，照旧 @ 额外账号，免得谁都 @ 不到。"""
    from . import roles
    e = at_choice(role_id)
    if e and e["qq"]:
        return [e["qq"]]
    allq = roles.qqs_of_role(role_id)
    extra = {x["qq"] for x in list_for(role_id)}
    return [q for q in allq if q not in extra] or allq
