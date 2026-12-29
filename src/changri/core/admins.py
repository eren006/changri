"""管理员：后台登记。被指定的人用一次性管理员码在群里「认管理员」，不需要有角色。"""
import secrets
import time

from .db import get_conn

CODE_TTL = 24 * 3600


def make_code(note: str = "") -> str:
    with get_conn() as conn:
        conn.execute("BEGIN IMMEDIATE")
        return issue(conn, note)


def issue(conn, note):
    conn.execute("DELETE FROM admin_codes WHERE expires_ts<?", (int(time.time()),))
    code = f"{secrets.randbelow(10**6):06d}"
    while conn.execute("SELECT 1 FROM admin_codes WHERE code=?", (code,)).fetchone():
        code = f"{secrets.randbelow(10**6):06d}"
    conn.execute("INSERT INTO admin_codes(code, note, expires_ts) VALUES(?,?,?)", (code, note[:30], int(time.time()) + CODE_TTL))
    return code


def claim(code: str, bot_id: str, member_openid: str, group: str = "") -> tuple[bool, str]:
    with get_conn() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT * FROM admin_codes WHERE code=? AND expires_ts>=?", (code, int(time.time()))).fetchone()
        if not row:
            return False, "管理员码不对或已过期。"
        if conn.execute("SELECT 1 FROM config WHERE key='replacement_admin_code' AND value=?", (code,)).fetchone():
            from . import seasonwork, db
            tag = conn.execute("SELECT value FROM config WHERE key='replacement_admin_tag'").fetchone()
            backstage = conn.execute("SELECT value FROM config WHERE key='backstage_group'").fetchone()
            if not tag or tag[0] != seasonwork.tag_in(conn) or bot_id != db.current_bot():
                return False, "季度已变化，请让主账号重新生成管理员码。"
            if backstage and backstage[0] and backstage[0] != bot_id + "|" + group:
                return False, "群不对，请回本季度后台群登记。"
            if not backstage or not backstage[0]:
                import json
                allowed = conn.execute("SELECT value FROM config WHERE key='replacement_admin_groups'").fetchone()
                if not allowed or group not in json.loads(allowed[0]):
                    return False, "群不对，请回本季度已核对的原群登记。"
            conn.execute("DELETE FROM config WHERE key IN ('replacement_admin_code','replacement_admin_tag','replacement_admin_groups')")
        conn.execute("INSERT OR REPLACE INTO admins(bot_id, member_openid, note, created_ts) VALUES(?,?,?,?)",
                     (bot_id, member_openid, row["note"], int(time.time())))
        conn.execute("DELETE FROM admin_codes WHERE code=?", (code,))
    return True, "已登记为管理员。"


def is_admin(bot_id: str, member_openid: str) -> bool:
    """管理员身份也是「每个机器人各一套」：同一个人用两个机器人时，要分别认一次。"""
    with get_conn() as conn:
        return conn.execute("SELECT 1 FROM admins WHERE bot_id=? AND member_openid=?", (bot_id, member_openid)).fetchone() is not None


def qq_is_admin(bot_id: str, qq: str) -> bool:
    """这个真实 QQ 号是不是这个机器人的管理员：QQ 号绑到的那个人认过管理员就算（房间群里只有 QQ 号，没有 openid）。"""
    with get_conn() as conn:
        return conn.execute("SELECT 1 FROM person_qq q JOIN admins a ON a.member_openid=q.member_openid "
                            "WHERE q.qq=? AND a.bot_id=?", (str(qq), bot_id)).fetchone() is not None


def list_admins() -> list:
    with get_conn() as conn:
        return conn.execute("SELECT * FROM admins ORDER BY created_ts").fetchall()


def remove(bot_id: str, member_openid: str) -> None:
    with get_conn() as conn:
        conn.execute("DELETE FROM admins WHERE bot_id=? AND member_openid=?", (bot_id, member_openid))
