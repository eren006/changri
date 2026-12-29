"""共享小号房间群。原库登记群和占用者，其他季度只在使用期间保存房间群的副本。"""
from contextlib import contextmanager, nullcontext
import json

from . import db
from importlib.util import find_spec

_READY = find_spec("changri.core.seasonwork") is not None
if _READY:
    from . import seasonwork


def root():
    return seasonwork.scope() if _READY else nullcontext()


PINS = "season_pool_pins"
LEASES = "season_pool_leases"


def _read(c, field):
    row = c.execute("SELECT value FROM config WHERE key=?", (field,)).fetchone()
    return json.loads(row[0]) if row else {}


def _write(c, field, value):
    c.execute("INSERT OR REPLACE INTO config(key,value) VALUES(?,?)", (field, json.dumps(value, ensure_ascii=False)))


@contextmanager
def _locked():
    extra = seasonwork.current_key()
    with seasonwork.bot_connection() as c:
        if extra:
            from . import seasonstore
            path = seasonstore._path(extra)
            if not path.is_file():
                raise FileNotFoundError("季度数据缺失，请先检查备份。")
            c.execute("ATTACH DATABASE ? AS other", (str(path),))
        c.execute("BEGIN IMMEDIATE")
        yield c, "other" if extra else "main"


def assignments():
    with seasonwork.bot_connection() as c:
        return _read(c, PINS), _read(c, LEASES)


def pin(value, owner):
    """整组指定，空串是原季度，None 恢复共用。不能单独覆盖组内某个群。"""
    if not value or value == "（未分组）":
        return False, "请先给群号组起名字，再指定季度。"
    if owner is not None and owner not in ["", *seasonwork.extra_keys()]:
        return False, "找不到这个季度，请重新选择。"
    with _locked() as (c, _):
        rows = c.execute("SELECT * FROM pool_groups WHERE group_openid LIKE 'qq:%' AND moved=0 AND set_name=?",
                         (value,)).fetchall()
        if not rows:
            return False, "找不到这个群号组，请刷新后再选。"
        pins, leases = _read(c, PINS), _read(c, LEASES)
        if any(r["state"] != "free" or r["real_gid"] in leases for r in rows):
            return False, "有群正在使用或等待清场。请等清场完成后再调整。"
        if owner is None:
            pins.pop(value, None)
        else:
            pins[value] = owner
        _write(c, PINS, pins)
    return True, "已恢复共用。" if owner is None else "已指定季度，收尾后自动恢复共用。"


def exclusive(pins, row):
    return pins.get(row["set_name"])


def allocate(room_id, wset):
    from . import pool
    owner = seasonwork.current_key()
    with _locked() as (c, target):
        room = c.execute(f"SELECT * FROM {target}.rooms WHERE id=? AND status='open'", (room_id,)).fetchone()
        if not room or room["pool_id"] is not None:
            return None
        pins, leases = _read(c, PINS), _read(c, LEASES)
        rows = c.execute("SELECT * FROM pool_groups WHERE group_openid LIKE 'qq:%' AND moved=0 "
                         "AND in_pool=1 AND state='free' ORDER BY RANDOM()").fetchall()
        rows.sort(key=lambda r: exclusive(pins, r) != owner)
        for g in rows:
            gid = g["real_gid"]
            if not gid or gid in leases or exclusive(pins, g) not in (None, owner):
                continue
            if wset and (g["set_name"] == wset) != (room["kind"] == "微信"):
                continue
            q = c.execute("SELECT * FROM qq_groups WHERE gid=? AND kind='room'", (gid,)).fetchone()
            if not q or not pool.link_ready(g):
                continue
            if owner:
                if c.execute("SELECT 1 FROM other.qq_groups WHERE gid=?", (gid,)).fetchone():
                    continue
                pid = c.execute("INSERT INTO other.pool_groups(bot_id,group_openid,real_gid,label,set_name,in_pool,state,room_id,added_ts) "
                                "VALUES(?,?,?,?,?,1,'occupied',?,?)", (g["bot_id"],g["group_openid"],gid,g["label"],
                                                                      g["set_name"],room_id,g["added_ts"])).lastrowid
                c.execute("INSERT INTO other.qq_groups SELECT * FROM main.qq_groups WHERE gid=?", (gid,))
                leases[gid] = owner
                _write(c, LEASES, leases)
            else:
                pid = g["id"]
            c.execute("UPDATE main.pool_groups SET state='occupied',room_id=? WHERE id=?", (None if owner else room_id,g["id"]))
            c.execute(f"UPDATE {target}.rooms SET pool_id=? WHERE id=?", (pid,room_id))
            return c.execute(f"SELECT * FROM {target}.pool_groups WHERE id=?", (pid,)).fetchone()
    return None


def release(pid, to):
    owner = seasonwork.current_key()
    with _locked() as (c, target):
        row = c.execute(f"SELECT * FROM {target}.pool_groups WHERE id=?", (pid,)).fetchone()
        if not row or not row["group_openid"].startswith("qq:"):
            return False
        gid = row["real_gid"]
        leases = _read(c, LEASES)
        if leases.get(gid, "") != owner:
            return True
        if owner and to == "free":
            if row["state"] != "cleaning":
                return True
            c.execute("DELETE FROM other.pool_groups WHERE id=?", (pid,))
            c.execute("DELETE FROM other.qq_groups WHERE gid=?", (gid,))
            leases.pop(gid, None)
            _write(c, LEASES, leases)
        else:
            c.execute(f"UPDATE {target}.pool_groups SET state=?,room_id=NULL WHERE id=?", (to,pid))
        c.execute("UPDATE main.pool_groups SET state=?,room_id=NULL WHERE group_openid=?", (to,row["group_openid"]))
        return True


def finish():
    """只清本季指定。仍在使用中的群留下待清场，不能因为收尾就重新分配。"""
    owner = seasonwork.current_key()
    with _locked() as (c, target):
        pins = _read(c, PINS)
        if owner in pins.values():
            _write(c, PINS, {k:v for k,v in pins.items() if v != owner})
        for g in c.execute(f"SELECT * FROM {target}.pool_groups WHERE state='occupied'").fetchall():
            if _read(c, LEASES).get(g["real_gid"], "") not in ("", owner):
                continue
            c.execute(f"UPDATE {target}.pool_groups SET state='cleaning',room_id=NULL WHERE id=?", (g["id"],))
            if owner and g["group_openid"].startswith("qq:"):
                c.execute("UPDATE main.pool_groups SET state='cleaning',room_id=NULL WHERE group_openid=?", (g["group_openid"],))


def active():
    return _READY and bool(seasonwork.extra_keys())


def is_loan(gid):
    if not active():
        return False
    return gid in assignments()[1]
