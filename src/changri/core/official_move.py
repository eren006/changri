"""同一安装内整台更换官骰。旧库只读，待核对的新官骰只有收码入口。"""

from contextlib import closing, contextmanager, ExitStack
import hashlib
import json
import re
import secrets
import shutil
import sqlite3
import time

from . import db, botconf, repair, official_links, move_guard

SPECIAL = {
    "announce_group": "公告群",
    "stage_group": "戏群",
    "water_group": "水群",
    "backstage_group": "后台群",
}
COMMAND = re.compile(r"[/。.]?恢复(?:角色|身份|群)\s*([0-9]{12})")
_pending = set()


class Stop(ValueError):
    pass


def require(ok, why="资料有变化，请重新检查后再试。"):
    if not ok:
        raise Stop(why)


def read(c):
    if c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='official_move'").fetchone():
        row = c.execute("SELECT body FROM official_move WHERE id=1").fetchone()
        if row:
            return json.loads(row[0])
    return {}


def state():
    with db.get_global_conn() as c:
        return read(c)


@contextmanager
def edit(ticket=None):
    with db.get_global_conn() as c:
        c.execute("BEGIN IMMEDIATE")
        p = read(c)
        if ticket is not None:
            require(ticket and ticket == p.get("ticket"), "这次更换已结束或页面过期，请刷新。")
        yield c, p
        c.execute("CREATE TABLE IF NOT EXISTS official_move(id INTEGER PRIMARY KEY, body TEXT NOT NULL)")
        if p:
            c.execute("INSERT OR REPLACE INTO official_move VALUES(1,?)", (json.dumps(p),))
        else:
            c.execute("DELETE FROM official_move WHERE id=1")
    db.forget_bots()


def reserved(c, bid):
    p = read(c)
    return bid in (p.get("old"), p.get("new")) or (
        c.execute("SELECT 1 FROM sqlite_master WHERE name='official_retired'").fetchone()
        and c.execute("SELECT 1 FROM official_retired WHERE bot=?", (bid,)).fetchone()
    )


def pending(bid):
    return bid in _pending


def transport(active):
    # 已撤回的接入若按普通机器人重新添加，不沿用临时收码模式。
    _pending.difference_update(active)
    p = state()
    if p:
        _pending.add(p["new"])
        return [(p["new"], p["secret"])]
    return []


def files(old):
    root = db.workspace_path(old).parent
    require(re.fullmatch("[0-9]{6,20}", old))
    require(root.is_dir() and not root.is_symlink() and not (root / db.ERASE_MARK).exists())
    require(not any(x.is_symlink() for x in root.rglob("*")), "资料目录里有外部链接，请先检查原来的文件。")
    paths = {"": root / "changri.db"}
    for d in sorted((root / "seasons").glob("*")):
        if d.is_dir():
            require(re.fullmatch("[a-f0-9]{32}", d.name))
            paths[d.name] = d / "changri.db"
    require(all(f.is_file() for f in paths.values()), "有季度资料缺失，请先检查原来的备份。")
    return paths


def inventory(c, key, old):
    require(c.execute("PRAGMA quick_check").fetchone()[0] == "ok")
    row = c.execute("SELECT name FROM seasons ORDER BY status='running' DESC,id DESC LIMIT 1").fetchone()
    name = row[0] if row else "未开季"
    rows = []

    def add(label, group, member="", role=0, gid="", player=False):
        if not group or group.startswith("qq:"):
            return
        qq = c.execute("SELECT qq FROM person_qq WHERE member_openid=?", (member,)).fetchone()
        rows.append(
            dict(
                key=key,
                season=name,
                label=label,
                group=group,
                member=member,
                role=role,
                gid=gid,
                qq=qq[0] if qq else "",
                player=player,
            )
        )

    for r in c.execute(
        """SELECT r.name,r.is_npc,g.* FROM role_groups g JOIN roles r ON r.id=g.role_id
                           WHERE g.bot_id=? ORDER BY g.id""",
        (old,),
    ):
        add(
            r["name"] + (" · 备用" if r["kind"] != "main" else ""),
            r["group_openid"],
            r["member_openid"],
            r["role_id"],
            r["real_gid"],
            not r["is_npc"],
        )
    for field, label in SPECIAL.items():
        x = c.execute("SELECT value FROM config WHERE key=?", (field,)).fetchone()
        if x and x[0]:
            require("|" not in x[0] or x[0].startswith(old + "|"))
            group = x[0].removeprefix(old + "|")
            if not any(r["group"] == group for r in rows):
                add(label, group)
    for x in c.execute(
        "SELECT * FROM pool_groups WHERE bot_id=? AND moved=0 AND (in_pool=1 OR state='occupied') ORDER BY id",
        (old,),
    ):
        if not any(r["group"] == x["group_openid"] for r in rows):
            add(
                "备用群 " + (x["real_gid"] or x["label"] or str(x["id"])),
                x["group_openid"],
                gid=x["real_gid"],
            )
    official_links.collect(c, old, rows, add, require)
    return rows


def inspect(old):
    rows = []
    for key, path in files(old).items():
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as c:
            c.row_factory = sqlite3.Row
            rows.extend(inventory(c, key, old))
    seen = {}
    for r in rows:
        for tag in (r["group"], r["gid"]):
            if tag:
                require(
                    seen.setdefault(tag, r["key"]) == r["key"], "同一个群属于两个季度，请先核对原来的群。"
                )
    return rows


def start(old, new, secret):
    require(
        not db.LEGACY_SINGLE
        and re.fullmatch("[0-9]{6,20}", old)
        and not botconf._check_id(new, secret)
        and old != new,
        "请核对两个官骰的编号和新官骰的密钥。",
    )
    from . import official_check

    def validate(c, p):
        require(not recent(c), "请先确认上一次更换的结果。")
        require(
            not p
            and not reserved(c, new)
            and not db.workspace_path(new).parent.exists()
            and not c.execute("SELECT 1 FROM bot_accounts WHERE app_id=?", (new,)).fetchone(),
            "新官骰已有资料或正在更换，请选用尚未接入的新官骰。",
        )
        require(
            c.execute("SELECT 1 FROM bot_accounts WHERE app_id=? AND enabled=0", (old,)).fetchone(),
            "请先停用原官骰，保留它的资料。",
        )

    with db.get_global_conn() as c:
        validate(c, read(c))
    official_check.credentials(new, secret)
    with edit() as (c, p):
        validate(c, p)
        rows = inspect(old)
        require(rows, "没有找到需要接回的群，请核对原官骰。")
        p.update(old=old, new=new, secret=secret, ticket=secrets.token_hex(16), rows=rows)
        move_guard.create(c, p)
        for r in rows:
            r["id"] = secrets.token_hex(12)
    _pending.add(new)


def issue(ticket, rid):
    with edit(ticket) as (_, p):
        require(not p.get("review"))
        r = next((x for x in p["rows"] if x["id"] == rid), None)
        require(r)
        if r.get("match"):
            evidence = p.get("checks", {}).get(r["match"][0], {})
            require(evidence.get("until", 0) <= time.time(), "还在检查群发言，请稍后刷新进度。")
            p.get("checks", {}).pop(r["match"][0], None)
        for k in ("match", "small", "code", "receipt", "until", "echo", "blocked"):
            r.pop(k, None)
        code = f"{secrets.randbelow(10**12):012}"
        require(all(x.get("code") != code for x in p["rows"]))
        r.update(code=code, until=int(time.time()) + 900)
        return code


def check(rows):
    groups, members, people, nums = {}, {}, {}, {}
    for r in rows:
        if not r.get("match"):
            continue
        g, m, u = r["match"]
        for source, target in ((r["group"], g), (g, r["group"])):
            pair = (r["key"], target)
            require(groups.setdefault(source, pair) == pair, "群和原来的记录不一致，请核对后重新生成指令。")
        if r["member"]:
            for a, b in ((r["member"], m), (m, r["member"])):
                require(members.setdefault((r["key"], a), b) == b, "同一账号的两次核对不一致，请重新核对。")
        if r["player"]:
            for v in (m, u, r["qq"]):
                if v:
                    pair = (r["key"], r["role"])
                    require(people.setdefault(v, pair) == pair, "这个账号已对应其他角色，请先核对本人。")
        if r.get("small"):
            real = r["small"][0]
            require(nums.setdefault(real, g) == g, "同一个群不能接到两处，请重新核对。")


def receive(bid, text, group, member, union="", *, small=False):
    """小号只能否决，不能证明回执发言人。主账号必须亲自回原群核对。"""
    m = COMMAND.fullmatch(text.strip())
    if not m or not group or not member:
        return ""
    with edit() as (_, p):
        require(bid == p.get("old" if small else "new") and not p.get("review"))
        r = next((x for x in p["rows"] if x.get("code") == m[1]), None)
        require(r and time.time() < r["until"], "指令已失效，请向管理员领取新指令。")
        command = "恢复身份" if r.get("personal") else "恢复角色" if r["role"] else "恢复群"
        require(command in text, "指令不完整，请使用管理员给的整条指令。")
        if small:
            if not r["member"]:
                return ""
            if (
                (r["qq"] and r["qq"] != member)
                or (r["gid"] and r["gid"] != group)
                or (r.get("small") and r["small"] != [group, member])
            ):
                r["blocked"] = True
                return ""
            r["small"] = [group, member]
        else:
            require(not r.get("match"), "指令已使用，请联系管理员核对。")
            r["match"] = [group, member, union]
            r["receipt"] = f"{secrets.randbelow(10**8):08}"
        check(p["rows"])
        if not small:
            return "已收到，核对码为 " + r["receipt"] + "。请让管理员在本群核对，不要转发。"
    return ""


def confirm_row(r):
    for k in ("code", "receipt", "until"):
        r.pop(k, None)


def confirm(ticket, rid, receipt):
    with edit(ticket) as (_, p):
        r = next((x for x in p["rows"] if x["id"] == rid), None)
        require(r and not r.get("blocked"), "发言人或群与原记录不符，请核对后重新生成指令。")
        require(
            r and receipt and receipt == r.get("receipt") and time.time() < r["until"],
            "核对码不对或已过期，请在原群核对本人和回复。",
        )
        # 两路群消息不能仅凭文本绑定，不采集未登记的群号。
        r.pop("small", None)
        confirm_row(r)


def rewrite(c, p, key):
    old, new = p["old"], p["new"]
    expected = inventory(c, key, old)
    rows = [r for r in p["rows"] if r["key"] == key]
    require(
        expected == [{k: r[k] for k in e} for r, e in zip(rows, expected)] and len(rows) == len(expected)
    )
    groups = {r["group"]: r["match"][0] for r in rows}
    members = {r["member"]: r["match"][1] for r in rows if r["member"]}
    require(
        not set(groups).intersection(groups.values()) and not set(members).intersection(members.values()),
        "新旧编号有冲突，请检查两个官骰和原群。",
    )
    official_links.rewrite(c, old, new, groups, members, require)
    # 只改已知的投递、归属字段，不替换正文或历史记录中的数字。
    for a, b in groups.items():
        for table in ("role_groups", "pool_groups", "qq_groups"):
            c.execute(f"UPDATE {table} SET group_openid=? WHERE group_openid=?", (b, a))
        for k in SPECIAL:
            c.execute(
                "UPDATE config SET value=? WHERE key=? AND value IN (?,?)",
                (new + "|" + b, k, old + "|" + a, a),
            )
    for a, b in members.items():
        for table in ("roles", "role_groups", "person_qq"):
            c.execute(f"UPDATE {table} SET member_openid=? WHERE member_openid=?", (b, a))
    for r in rows:
        g, m, u = r["match"]
        if r["player"]:
            for kind, value in (("member", m), ("union", u), ("qq", r["qq"])):
                if value:
                    c.execute(
                        "INSERT OR IGNORE INTO config(key,value) VALUES(?, '1')",
                        ("season_reserved:" + kind + ":" + value,),
                    )
        if r["member"] and u:
            c.execute("INSERT OR REPLACE INTO config(key,value) VALUES(?,?)", ("season_identity:" + m, u))
    for table in ("role_groups", "pool_groups"):
        c.execute(f"UPDATE {table} SET bot_id=? WHERE bot_id=?", (new, old))
    ws = ":" + key if key else ""
    c.execute(
        "UPDATE delivery_origin SET bot_id=?,workspace=? WHERE bot_id=? AND workspace=?",
        (new, new + ws, old, old + ws),
    )
    # 管理权、附加账号和旧绑定码都不是本次核对的凭据。原件保留。
    for table in ("admins", "admin_codes", "bind_codes", "role_extra_accounts"):
        c.execute(f"DELETE FROM {table}")
    c.execute("DELETE FROM config WHERE key='group_perm'")
    require(not c.execute("PRAGMA foreign_key_check").fetchone(), "资料之间有缺失，请先检查原来的备份。")
    require(c.execute("PRAGMA integrity_check").fetchone()[0] == "ok")


def digest(root):
    h = hashlib.sha256()
    for f in sorted(root.rglob("*")):
        require(not f.is_symlink())
        if not f.is_file() or f.name in ("changri.db-wal", "changri.db-shm", "changri.db-journal"):
            continue
        h.update(str(f.relative_to(root)).encode() + b"\0")
        if f.name == "changri.db":
            with closing(sqlite3.connect(f.as_uri() + "?mode=ro", uri=True)) as c:
                for line in c.iterdump():
                    h.update(line.encode() + b"\0")
        else:
            with f.open("rb") as stream:
                for block in iter(lambda: stream.read(1048576), b""):
                    h.update(block)
    return h.hexdigest()


def stage(p):
    require(re.fullmatch("[0-9a-f]{32}", p["ticket"]))
    name = p.get("preview_id", p["ticket"])
    require(re.fullmatch("[0-9a-f]{32}", name))
    return db.DB_PATH.parent / "official-previews" / name


def check_settings(src, dst, p, key):
    """逐季核对。只展示房间时限、短信种类等可公开给主账号的内容。"""
    from . import rooms, smskinds

    groups = {r["group"]: r["match"][0] for r in p["rows"] if r["key"] == key}
    def settings(conn):
        raw = (official_links.settings(src, p["old"], p["new"], groups, require)
               if conn is src else dict(dst.execute("SELECT key,value FROM config")))
        if conn is src:
            for field in SPECIAL:
                value = raw.get(field)
                for previous, current in groups.items():
                    if value in (previous, p["old"] + "|" + previous):
                        raw[field] = p["new"] + "|" + current
                        break
            for r in p["rows"]:
                if r["key"] != key:
                    continue
                _, member, union = r["match"]
                if r["member"] and union:
                    raw["season_identity:" + member] = union
                if r["player"]:
                    for kind, value in (("member", member), ("union", union), ("qq", r["qq"])):
                        if value:
                            raw.setdefault("season_reserved:" + kind + ":" + value, "1")
        return raw

    mismatch = "有季度的设置和原资料不一致，已停止试迁移。请撤回后核对原资料。"
    values = settings(src)
    target = settings(dst)
    require(values == target, mismatch)
    def ordinary_count(items):
        return sum(k not in SPECIAL and not k.startswith(("season_reserved:", "season_identity:")) for k in items)

    counts = move_guard.compare(src, dst, p, key, (ordinary_count(values), ordinary_count(target)))
    row = src.execute("SELECT name FROM seasons ORDER BY status='running' DESC,id DESC LIMIT 1").fetchone()
    from . import seasonwork
    hours, _ = rooms._expiry_settings(dst)
    try:
        kinds = smskinds._clean(json.loads(values.get(smskinds.KEY) or "{}"))["items"]
    except ValueError:
        kinds = []
    return {
        "name": row[0] if row else "未开季",
        "tag": seasonwork.tag_in(src),
        "counts": counts,
        "key": key,
        "admins": src.execute("SELECT COUNT(*) FROM admins WHERE bot_id=?", (p["old"],)).fetchone()[0],
        "people": sum(bool(r["member"]) for r in p["rows"] if r["key"] == key),
        "groups": len(groups),
        "roles": src.execute("SELECT COUNT(*) FROM roles").fetchone()[0],
        "hours": hours,
        "kinds": [item["name"] for item in kinds if item["use"]],
    }


def review(ticket, *, accepted=False):
    with edit(ticket) as (c, p):
        require(
            not p.get("review") and all(r.get("match") and not r.get("blocked") and "code" not in r for r in p["rows"]),
            "还有群没有核对，请完成后再检查。",
        )
        check(p["rows"])
        from . import official_check
        official_check.ensure(p, accepted)
        p["accepted"] = accepted
        paths = files(p["old"])
        root = paths[""].parent
        # 未提交的半成品永远不作为本次试迁移的输入，也不删除来历不明的目录。
        p["preview_id"] = secrets.token_hex(16)
        dest = stage(p)
        move_guard.verify(c, p)
        before = digest(root)
        require(before == p["baseline"], "备份后原资料有变化。请撤回后重新开始，保留最新记录。")
        require(not dest.exists())
        try:
            shutil.copytree(root, dest, ignore=shutil.ignore_patterns("changri.db", "changri.db-*"))
            require(set(paths).issuperset(r["key"] for r in p["rows"]))
            reports = []
            for k, f in paths.items():
                with closing(sqlite3.connect(f.as_uri() + "?mode=ro", uri=True)) as src, closing(
                    sqlite3.connect(dest / f.relative_to(root))
                ) as dst, dst:
                    src.backup(dst)
                    dst.row_factory = sqlite3.Row
                    rewrite(dst, p, k)
                    reports.append(check_settings(src, dst, p, k))
            require(set(files(p["old"])) == set(paths))
            require(digest(root) == before)
            p.update(review=digest(dest), directory=directory_id(dest), source=before, count=len(paths), reports=reports)
            move_guard.record(c, p, "已核对")
        except BaseException:
            shutil.rmtree(dest, ignore_errors=True)
            raise


@contextmanager
def locked(bot):
    with ExitStack() as stack:
        for f in files(bot).values():
            con = stack.enter_context(closing(sqlite3.connect(f.as_uri() + "?mode=rw", uri=True)))
            con.execute("BEGIN IMMEDIATE")
        yield


def directory_id(path):
    require(path.is_dir() and not path.is_symlink(), "找不到本次试迁移的资料，请保留原件并检查备份。")
    stat = path.stat()
    return [stat.st_dev, stat.st_ino]


def recover_rename(p, dest):
    # 进程在目录改名后、全局事务提交前退出。只认同一个目录和同一份内容。
    target = db.workspace_path(p["new"]).parent
    if not p.get("review") or not (target.exists() or target.is_symlink()):
        return
    why = "新官骰的资料与本次试迁移不一致。已保留两份资料，请先核对备份。"
    require(not dest.exists() and not dest.is_symlink(), why)
    identity = directory_id(target)
    require(identity[1] and identity == p.get("directory") and digest(target) == p["review"], why)
    target.rename(dest)


def finish(ticket, activate):
    """核对完成前试迁移可撤回。正式切换只提交一次全局事务，保留旧工作区。"""
    from . import official_check
    if activate:
        plan = state()
        require(ticket and plan.get("ticket") == ticket and plan.get("review"))
        official_check.credentials(plan["new"], plan["secret"])
    repair.freeze()
    moved = False
    try:
        with ExitStack() as stack:
            with edit(ticket) as (c, p):
                old, new = p["old"], p["new"]
                dest = stage(p)
                require(not any(e.get("until", 0) > time.time() for e in p.get("checks", {}).values()),
                        "还在检查群发言，请稍后刷新进度。")
                recover_rename(p, dest)
                if activate:
                    require(p.get("review") and not db.workspace_path(new).parent.exists())
                    move_guard.verify(c, p)
                    stack.enter_context(locked(old))
                    require(
                        digest(db.workspace_path(old).parent) == p["source"]
                        and digest(dest) == p["review"],
                        "核对以后资料发生了变化。请撤回试迁移，再用最新资料核对。",
                    )
                    official_check.ensure(p, p.get("accepted"))
                    account = c.execute("SELECT secret FROM bot_accounts WHERE app_id=?", (old,)).fetchone()
                    require(account)
                    last = {k: p[k] for k in ("ticket", "old", "new", "source", "review")}
                    last.update(secret=account[0], baseline=p["baseline"], reports=p["reports"])
                    last["warnings"] = official_check.warnings(p)
                    last["registration"] = [{k: r[k] for k in ("tag", "key", "name", "admins")}
                                            for r in p["reports"] if r.get("tag")]
                    for entry in last["registration"]:
                        entry["warnings"] = [g for g in last["warnings"] if g["key"] == entry["key"]]
                        entry["verified"] = sorted({r["match"][0] for r in p["rows"] if r["key"] == entry["key"]})
                    c.execute(
                        "CREATE TABLE IF NOT EXISTS official_undo(id INTEGER PRIMARY KEY,body TEXT NOT NULL)"
                    )
                    c.execute("INSERT INTO official_undo VALUES(1,?)", (json.dumps(last),))
                    require(
                        c.execute(
                            "UPDATE bot_accounts SET app_id=?,secret=?,enabled=0 WHERE app_id=? AND enabled=0",
                            (new, p["secret"], old),
                        ).rowcount
                        == 1
                    )
                    c.execute("CREATE TABLE IF NOT EXISTS official_retired(bot TEXT PRIMARY KEY)")
                    c.execute("INSERT INTO official_retired VALUES(?)", (old,))
                    dest.rename(db.workspace_path(new).parent)
                    moved = True
                elif not p.get("review"):
                    dest = None
                else:
                    require(directory_id(dest) == p.get("directory") and digest(dest) == p["review"],
                            "试迁移资料有变化，已停止撤回，请先核对备份。")
                move_guard.record(c, p, "待确认" if activate else "已撤回")
                p.clear()
        if activate:
            _pending.add(new)
            _pending.add(old)
        elif dest is not None:
            shutil.rmtree(dest, ignore_errors=True)
    except BaseException:
        if moved and state().get("ticket") == ticket:
            db.workspace_path(new).parent.rename(dest)
        raise
    finally:
        repair.release()


def recent(c):
    if c.execute("SELECT 1 FROM sqlite_master WHERE name='official_undo'").fetchone():
        row = c.execute("SELECT body FROM official_undo WHERE id=1").fetchone()
        if row:
            return json.loads(row[0])
    return {}


def undo(ticket, keep=False):
    repair.freeze()
    try:
        with ExitStack() as stack, edit() as (c, p):
            last = recent(c)
            require(not p and ticket and last.get("ticket") == ticket)
            old, new = last["old"], last["new"]
            if not keep or last.get("baseline"):
                for bid, field in ((new, "review"), (old, "source")):
                    stack.enter_context(locked(bid))
                    require(
                        digest(db.workspace_path(bid).parent) == last[field],
                        "切换后资料有变化，已停止操作。请保留两份资料，先核对新增记录。",
                    )
            if not keep:
                require(
                    c.execute(
                        "UPDATE bot_accounts SET app_id=?,secret=?,enabled=0 WHERE app_id=?",
                        (old, last["secret"], new),
                    ).rowcount
                    == 1
                )
                c.execute("UPDATE official_retired SET bot=? WHERE bot=?", (new, old))
            elif last.get("registration"):
                c.execute("CREATE TABLE IF NOT EXISTS official_registration("
                          "bot TEXT PRIMARY KEY, ticket TEXT NOT NULL, quarters TEXT NOT NULL)")
                c.execute("INSERT OR REPLACE INTO official_registration VALUES(?,?,?)",
                          (new, ticket, json.dumps(last["registration"])))
            if keep:
                if last.get("baseline"):
                    move_guard.verify(c, last)
                require(c.execute("UPDATE bot_accounts SET enabled=1 WHERE app_id=?", (new,)).rowcount == 1)
            move_guard.record(c, last, "已保留" if keep else "已回退")
            c.execute("DELETE FROM official_undo")
        if keep:
            _pending.discard(new)
        else:
            _pending.add(new)
            _pending.discard(old)
            from . import qqmanager

            qqmanager.stop(new)
    finally:
        repair.release()


def observe(old, msg):
    text = (msg.plain or msg.text).strip()
    try:
        if COMMAND.fullmatch(text):
            receive(old, text, str(msg.group_id), str(msg.user_id), small=True)
    except Stop:
        pass


_watching = None


def sync_links():
    """验证期间只监听核对指令，不运行原来的群任务。切换以后恢复原有小号。"""
    global _watching
    from . import qqmanager

    with db.get_global_conn() as c:
        p = read(c)
        last = recent(c)
    current = (p["old"], p["new"], True) if p else (
        (last["old"], last["new"], False) if last.get("baseline") else None
    )
    if current == _watching:
        return
    if _watching:
        old, new, _ = _watching
        qqmanager.stop(old)
        if new in db.list_bot_ids():
            qqmanager.start(new)
        elif old in db.list_bot_ids():
            qqmanager.start(old)
    if current and current[2]:
        qqmanager.start(current[0], verify_only=True)
    _watching = current


def registration(bot, *, issue_tag=None, ticket=None):
    # 只有明确确认保留后才会出现这份记录。这里不保留任何旧账号凭据。
    from . import seasonwork, admins
    with db.get_global_conn() as gate:
        if issue_tag is not None:
            gate.execute("BEGIN IMMEDIATE")
        if not gate.execute("SELECT 1 FROM sqlite_master WHERE name='official_registration'").fetchone():
            return None
        record = gate.execute("SELECT ticket,quarters FROM official_registration WHERE bot=?", (bot,)).fetchone()
        if not record or bot not in db.list_bot_ids() or read(gate) or recent(gate):
            return None
        require(issue_tag is None or ticket == record[0], "这次更换已结束，请刷新后再试。")
        rows = []
        with seasonwork.scope(), db.use_bot(bot):
            keys = {"", *seasonwork.extra_keys()}
            for row in json.loads(record[1]):
                if row["key"] not in keys:
                    continue
                with seasonwork.scope(row["key"]), db.get_conn() as c:
                    if row["tag"] == issue_tag:
                        c.execute("BEGIN IMMEDIATE")
                    if seasonwork.tag_in(c) != row["tag"]:
                        continue
                    row["current"] = c.execute("SELECT COUNT(*) FROM admins WHERE bot_id=?", (bot,)).fetchone()[0]
                    row["backstage"] = bool(c.execute("SELECT 1 FROM config WHERE key='backstage_group' "
                                                      "AND value LIKE ?", (bot + "|%",)).fetchone())
                    row["name"] = c.execute("SELECT name FROM seasons JOIN quarter_identity ON seasons.id=season_id "
                                            "WHERE tag=?", (row["tag"],)).fetchone()[0]
                    pending = c.execute("SELECT code FROM admin_codes WHERE expires_ts>=? AND code="
                                        "(SELECT value FROM config WHERE key='replacement_admin_code')",
                                        (int(time.time()),)).fetchone()
                    row["code"] = pending[0] if pending else ""
                    if row["tag"] == issue_tag and not row["code"]:
                        row["code"] = admins.issue(c, "更换官骰后登记")
                        for k, v in (("replacement_admin_code", row["code"]), ("replacement_admin_tag", row["tag"]),
                                     ("replacement_admin_groups", json.dumps(row["verified"]))):
                            c.execute("INSERT OR REPLACE INTO config(key,value) VALUES(?,?)", (k, v))
                    rows.append(row)
        require(issue_tag is None or any(r["tag"] == issue_tag for r in rows), "该季度已变化，请刷新后核对。")
        return dict(new=bot, ticket=record[0], rows=rows,
                    warnings=[g for row in rows for g in row.get("warnings", [])]) if rows else None
