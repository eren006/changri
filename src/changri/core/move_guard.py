"""更换前完整快照不进入日常轮换。历史只记操作结果和对账数字。"""
from contextlib import closing
from itertools import zip_longest
import json
import re
import shutil
import sqlite3
import time

from . import db, official_links, official_move as move
from ..platform import backup


def folder(ticket):
    move.require(re.fullmatch("[0-9a-f]{32}", ticket))
    root = db.DB_PATH.parent / "official-vault"
    move.require(not root.is_symlink())
    return root / ticket


def create(c, p):
    dest = folder(p["ticket"])
    dest.parent.mkdir(mode=0o700, exist_ok=True)
    dest.mkdir(mode=0o700)
    root = db.workspace_path(p["old"]).parent
    try:
        before = move.digest(root)
        # 标准整套备份之外，保存被更换官骰目录里的附件。不要复制在线数据库的日志。
        backup.snapshot(dest, db.DB_PATH.parent)
        shutil.copytree(root, dest / root.relative_to(db.DB_PATH.parent),
                        dirs_exist_ok=True, ignore=shutil.ignore_patterns("changri.db", "changri.db-*"))
        for path in backup.databases(dest):
            backup._check(path)
        move.require(move.digest(dest / root.relative_to(db.DB_PATH.parent)) == before == move.digest(root),
                     "备份时原资料发生变化，已停止更换。请暂停操作后重新开始。")
        c.execute("""CREATE TABLE IF NOT EXISTS official_history(
            ticket TEXT PRIMARY KEY, old TEXT, new TEXT, created INTEGER, result TEXT,
            reports TEXT, fingerprint TEXT, removed INTEGER DEFAULT 0)""")
        c.execute("INSERT INTO official_history VALUES(?,?,?,?,?,?,?,0)",
                  (p["ticket"], p["old"], p["new"], int(time.time()), "核对中", "[]", move.digest(dest)))
        p["baseline"] = before
    except BaseException as error:
        shutil.rmtree(dest, ignore_errors=True)
        if isinstance(error, (ValueError, RuntimeError)) and not isinstance(error, move.Stop):
            raise move.Stop("未能完整备份，已停止更换。请检查各季度资料和剩余空间。") from error
        raise


def verify(c, p):
    message = "找不到完整的更换前备份。请保留原资料，先检查备份。"
    move.require(p.get("baseline"), message)
    row = c.execute("SELECT fingerprint FROM official_history WHERE ticket=? AND removed=0",
                    (p["ticket"],)).fetchone()
    path = folder(p["ticket"])
    move.require(row and path.is_dir() and not path.is_symlink() and move.digest(path) == row[0], message)


def record(c, p, result):
    if not p.get("baseline"):  # 升级前的未完成操作仍可撤回
        return
    reports = [{"name": r["name"], "counts": r["counts"]} for r in p.get("reports", [])]
    c.execute("UPDATE official_history SET result=?,reports=coalesce(?,reports) WHERE ticket=?",
              (result, json.dumps(reports) if reports else None, p["ticket"]))


def history(c):
    if not c.execute("SELECT 1 FROM sqlite_master WHERE name='official_history'").fetchone():
        return []
    result = []
    for row in c.execute("SELECT * FROM official_history ORDER BY created DESC,rowid DESC"):
        path = folder(row["ticket"])
        result.append(dict(ticket=row["ticket"], old=row["old"], new=row["new"], result=row["result"],
                           date=time.strftime("%Y-%m-%d %H:%M", time.localtime(row["created"])),
                           removed=row["removed"], available=path.is_dir() and not path.is_symlink(),
                           reports=json.loads(row["reports"])))
    return result


def remove(ticket, confirmation):
    path = folder(ticket)
    with move.edit() as (c, p):
        move.require(not p and not move.recent(c), "还有更换未完成，请先核对结果。")
        item = next((r for r in history(c) if r["ticket"] == ticket), None)
        move.require(item and not item["removed"] and item["available"] and confirmation == item["old"],
                     "原官骰编号不一致或备份不存在。请刷新后再核对。")
        verify(c, {"ticket": ticket, "baseline": True})
        shutil.rmtree(path)
        c.execute("UPDATE official_history SET removed=1 WHERE ticket=?", (ticket,))


def compare(src, dst, plan, key, settings_counts):
    """逐行检查所有业务表。只允许已核对的身份、群和投递归属发生变化。"""
    rows = [r for r in plan["rows"] if r["key"] == key]
    groups = {r["group"]: r["match"][0] for r in rows}
    members = {r["member"]: r["match"][1] for r in rows if r["member"]}
    old, new = plan["old"], plan["new"]
    suffix = ":" + key if key else ""
    mismatch = "迁移前后的玩家资料不一致，已停止切换。请保留原资料并检查备份。"

    def tables(c):
        return {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")}

    names = tables(src)
    move.require(names == tables(dst), mismatch)
    reset = {"admins", "admin_codes", "bind_codes", "role_extra_accounts", "pd_bind_codes"}
    counts = {}
    for table in sorted(names - {"config"}):
        name = '"' + table.replace('"', '""') + '"'
        if table in reset:
            move.require(not dst.execute(f"SELECT 1 FROM {name} LIMIT 1").fetchone(), mismatch)
            continue
        maps = {}
        if table in (*official_links.GROUP_TABLES, "role_groups", "pool_groups", "qq_groups"):
            maps["group_openid"] = groups
        if table in (*official_links.PEOPLE, "roles", "role_groups", "person_qq"):
            maps["member_openid"] = members
        if table in ("role_groups", "pool_groups"):
            maps["bot_id"] = {old: new}
        if table == "trpg_logs":
            maps.update(scope=groups, started_by=members)
        query = f"SELECT * FROM {name} ORDER BY rowid"
        a, b = src.execute(query), dst.execute(query)
        columns = [col[0] for col in a.description]
        move.require(columns == [col[0] for col in b.description], mismatch)
        count = 0
        for original, actual in zip_longest(a, b):
            move.require(original is not None and actual is not None, mismatch)
            count += 1
            if maps or table in ("pd_orders", "delivery_origin"):
                values = dict(zip(columns, original))
                for col, mapping in maps.items():
                    values[col] = mapping.get(values[col], values[col])
                if table == "pd_orders" and values["status"] == "open":
                    who = values["orderer_openid"]
                    values["orderer_openid"] = members.get(who, who)
                if table == "delivery_origin" and values["bot_id"] == old and values["workspace"] == old + suffix:
                    values.update(bot_id=new, workspace=new + suffix)
                original = tuple(values.values())
            move.require(tuple(original) == tuple(actual), mismatch)
        counts[table] = count

    def total(c):
        return c.execute("SELECT coalesce(sum(count),0) FROM rpg_inventory").fetchone()[0]
    result = []
    for label, table in (("玩家角色", "roles"), ("背包物品", "rpg_inventory"), ("消息记录", "messages"),
                         ("房间记录", "rooms"), ("季度设置", "config")):
        if table == "config":
            pair = settings_counts  # 已在 check_settings 逐项比对
        elif table == "rpg_inventory":
            pair = (total(src), total(dst))
        else:
            pair = (counts[table], dst.execute(f"SELECT count(*) FROM {table}").fetchone()[0])
        move.require(pair[0] == pair[1], mismatch)
        result.append([label, *pair])
    return result
