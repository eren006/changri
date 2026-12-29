"""后台登录账号的范围跟着季度编号，改名和更换官骰不改变授权。"""
import json
from . import db, seasonwork


def catalog():
    from . import botconf
    result = {}
    for account in botconf.list_accounts():
        bid = account["app_id"]
        with seasonwork.scope(), db.use_bot(bid):
            keys = seasonwork.extra_keys()
            for key in ["", *keys]:
                with seasonwork.scope(key):
                    tag = seasonwork.tag()
                    if not tag:
                        continue
                    if tag in result:
                        raise ValueError("有两个季度的记录重复，请先核对备份。")
                    with db.get_conn() as c:
                        name = c.execute("SELECT s.name FROM seasons s JOIN quarter_identity q ON q.season_id=s.id WHERE q.tag=?", (tag,)).fetchone()[0]
                    result[tag] = dict(tag=tag, name=name, bot=bid, key=key,
                                       label=account["note"] or "官骰 " + bid, multi=bool(keys),
                                       staff=db.get_config("season_staff", "").split(","))
    return result


def initial(uid, choices):
    return {tag for tag, q in choices.items() if not q["multi"] or str(uid) in q["staff"]}


def bootstrap():
    # 只在第一次升级时读取旧版当时已有的权限，重启不会把撤销的权限补回来。
    if db.LEGACY_SINGLE:
        return
    with db.get_global_conn() as c:
        if c.execute("SELECT 1 FROM sqlite_master WHERE name='quarter_access'").fetchone():
            return
        users = c.execute("SELECT id FROM web_users WHERE role='admin'").fetchall()
        choices = catalog() if users else {}
        c.execute("BEGIN IMMEDIATE")
        c.execute("CREATE TABLE IF NOT EXISTS quarter_access(user_id INTEGER PRIMARY KEY REFERENCES web_users(id) ON DELETE CASCADE, tags TEXT NOT NULL)")
        for uid, in users:
            if choices:
                c.execute("INSERT OR IGNORE INTO quarter_access VALUES(?,?)", (uid, json.dumps(sorted(initial(uid, choices)))))


def grants(uid, conn=None):
    if db.LEGACY_SINGLE:
        return None
    if conn is None:
        with db.get_global_conn() as c:
            return grants(uid, c)
    row = conn.execute("SELECT tags FROM quarter_access WHERE user_id=?", (uid,)).fetchone()
    return set(json.loads(row[0])) if row else None


def save(c, uid, tags):
    c.execute("INSERT OR REPLACE INTO quarter_access VALUES(?,?)", (uid, json.dumps(sorted(tags))))


def assign(tag, staff, *, existing_only=False):
    choices = catalog()
    if not tag or tag not in choices:
        raise ValueError("季度有变化，请刷新后再选择。")
    picked = set(map(str, staff))
    with db.get_global_conn() as c:
        c.execute("BEGIN IMMEDIATE")
        for uid, in c.execute("SELECT id FROM web_users WHERE role='admin' AND disabled=0"):
            current = grants(uid, c)
            if current is None:
                if existing_only:
                    continue
                current = initial(uid, choices)
            if str(uid) in picked:
                current.add(tag)
            else:
                current.discard(tag)
            save(c, uid, current)


def can_see(bot, uid, owner):
    if owner or db.LEGACY_SINGLE:
        return True
    from . import parallel
    with seasonwork.scope(), db.use_bot(bot):
        return any(parallel.allowed(key, uid, False) for key in ["", *seasonwork.extra_keys()])
