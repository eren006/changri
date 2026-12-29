"""一个官骰下的玩家占用检查。只读其他季度，名额只在本季收尾时释放。"""
from functools import wraps
from contextvars import ContextVar

from . import db

BUSY = "这个账号已经参加了另一个季度。请等那个季度收尾后再注册。"
identity = ContextVar("season_player", default=("", ""))
PREFIX = "season_identity:"


def keys():
    if db.LEGACY_SINGLE or not hasattr(db, "workspace_key"):
        return []
    from . import seasonstore
    return seasonstore.list_keys()


def serialized(fn):
    @wraps(fn)
    def call(*args, **kwargs):
        if not keys():
            return fn(*args, **kwargs)
        # 同时提交时，后一人一定等到前一次注册提交后才读。锁不写入全局数据。
        with db.get_global_conn() as gate:
            gate.execute("BEGIN IMMEDIATE")
            return fn(*args, **kwargs)
    return call


def reserve(c, member="", qq="", union=""):
    if not keys():
        return
    for kind, value in (("member", member), ("qq", qq), ("union", union)):
        if value:
            c.execute("INSERT OR IGNORE INTO config(key,value) VALUES(?, '1')",
                      ("season_reserved:" + kind + ":" + value,))


def remember(c, member, qq=""):
    if not keys():
        return
    sender, union = identity.get()
    reserve(c, member, qq, union if sender == member else "")
    if union and sender == member:
        c.execute("INSERT OR REPLACE INTO config(key,value) VALUES(?,?)", (PREFIX + member, union))


def taken(member="", qq=""):
    others = keys()
    if not others:
        return False
    from . import seasonstore
    current = db.workspace_key().partition(":")[2]
    sender, union = identity.get()
    numbers = {qq} if qq else set()
    with db.get_conn() as c:
        if member:
            numbers.update(r[0] for r in c.execute("SELECT qq FROM person_qq WHERE member_openid=?", (member,)))
        if not union or sender != member:
            row = c.execute("SELECT value FROM config WHERE key=?", (PREFIX + member,)).fetchone()
            union = row[0] if row and member else ""
    for key in ["", *others]:
        if key == current:
            continue
        with (seasonstore.use_store(key) if key else seasonstore.original()), db.get_conn() as c:
            c.execute("BEGIN")
            ids = ["member:" + member, "union:" + union] + ["qq:" + n for n in numbers]
            if any(c.execute("SELECT 1 FROM config WHERE key=?", ("season_reserved:" + token,)).fetchone()
                   for token in ids):
                return True
            members = {r[0] for r in c.execute(
                "SELECT member_openid FROM roles WHERE is_npc=0 "
                "UNION SELECT g.member_openid FROM role_groups g JOIN roles r ON r.id=g.role_id WHERE r.is_npc=0 "
                "UNION SELECT e.member_openid FROM role_extra_accounts e JOIN roles r ON r.id=e.role_id WHERE r.is_npc=0"
            ) if r[0]}
            if member and member in members:
                return True
            if union and any(r[0][len(PREFIX):] in members for r in c.execute(
                    "SELECT key FROM config WHERE key GLOB 'season_identity:*' AND value=?", (union,))):
                return True
            for number in numbers:
                if any(r[0] in members for r in c.execute("SELECT member_openid FROM person_qq WHERE qq=?", (number,))):
                    return True
                if c.execute("SELECT 1 FROM role_extra_accounts e JOIN roles r ON r.id=e.role_id "
                             "WHERE r.is_npc=0 AND e.qq=?", (number,)).fetchone():
                    return True
    return False
