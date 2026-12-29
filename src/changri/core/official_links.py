"""更换官骰时只接回有原群依据的身份。历史正文和真实 QQ 号不改。"""

GROUP_TABLES = ("trpg_identities", "trpg_active", "trpg_teams", "trpg_observers",
                "pd_businesses", "pd_clients")
PEOPLE = ("trpg_identities", "lt_members", "pd_clients")
PREFIXES = ("play_mode:", "lt_group:", "pd_bundle_last:")
RESET = ("gone_groups", "group_perm", "pd_owner_openid", "replacement_admin_code",
         "replacement_admin_tag", "replacement_admin_groups")


def collect(c, old, rows, add, require):
    cfg = dict(c.execute("SELECT key,value FROM config ORDER BY key"))
    groups = {}
    numbers = {g: n for g, n in c.execute("SELECT group_openid,gid FROM qq_groups WHERE group_openid!=''")}
    known = {r["member"] for r in rows if r["member"]}

    def group(g, label):
        if g and not g.startswith("qq:"):
            groups.setdefault(g, label)

    def person(g, m, label):
        if not m or m.startswith("qq:") or m in known:
            return
        require(g and not g.startswith("qq:"), label + " 缺少明确的原群。请先核对原群，资料已保留。")
        add(label, g, m, gid=numbers.get(g, ""))
        rows[-1]["personal"] = True
        rows[-1]["where"] = {"跑团": "原来的跑团群", "长期群": "原来的长期群",
                             "排单客户": "原来的客户群", "散单": "原来的散单群"}[label.split(" · ")[0]]
        known.add(m)

    for g, m, name, pid in c.execute(
        "SELECT i.group_openid,i.member_openid,p.name,p.id FROM trpg_identities i "
        "JOIN trpg_players p ON i.player_id=p.id ORDER BY i.rowid"
    ):
        group(g, "跑团群")
        person(g, m, "跑团 · " + (name or f"玩家 {pid}"))
    for table, field in (("trpg_active", "group_openid"), ("trpg_teams", "group_openid"),
                         ("trpg_observers", "group_openid"), ("trpg_logs", "scope")):
        for g, in c.execute(f"SELECT DISTINCT {field} FROM {table} ORDER BY 1"):
            group(g, "跑团群")
    for g, m, name in c.execute("SELECT scope,started_by,name FROM trpg_logs ORDER BY id"):
        person(g, m, "跑团 · 记录发起人 · " + name)
    for name, g in c.execute("SELECT name,group_openid FROM pd_businesses ORDER BY id"):
        group(g, "排单工作群 · " + name)
    for name, g, m, gid in c.execute("SELECT name,group_openid,member_openid,real_gid FROM pd_clients ORDER BY id"):
        if g and gid:
            require(numbers.setdefault(g, gid) == gid, "客户群号不一致，请先核对原群。")
        group(g, "排单客户群 · " + name)
        person(g, m, "排单客户 · " + name)
    sandan = cfg.get("pd_sandan_group")
    group(sandan, "散单群")
    for m, name, no in c.execute("SELECT orderer_openid,orderer_name,no FROM pd_orders WHERE status='open' ORDER BY id"):
        person(sandan, m, "散单 · " + (name or no))
    for m, name, gid, title in c.execute(
        "SELECT m.member_openid,m.name,m.group_id,g.name FROM lt_members m "
        "JOIN lt_groups g ON m.group_id=g.id ORDER BY m.id"
    ):
        choices = [k[9:] for k, v in cfg.items() if k.startswith("lt_group:") and v == str(gid)]
        for g in choices:
            group(g, "长期群 · " + title)
        person(choices[0] if len(choices) == 1 else "", m, "长期群 · " + title + " · " + name)
    for k in cfg:
        for prefix in (*PREFIXES, "dice_rule:" + old + "|"):
            if k.startswith(prefix):
                group(k[len(prefix):], "原功能群")
    for g in sorted(numbers):
        group(g, "小号关联群")
    used = {r["group"] for r in rows}
    for i, (g, label) in enumerate(groups.items(), 1):
        if g not in used:
            add(f"{label} · 第 {i} 个", g, gid=numbers.get(g, ""))


def config_key(k, old, new, groups):
    for prefix in PREFIXES:
        if k.startswith(prefix) and k[len(prefix):] in groups:
            return prefix + groups[k[len(prefix):]]
    prefix = "dice_rule:" + old + "|"
    if k.startswith(prefix) and k[len(prefix):] in groups:
        return "dice_rule:" + new + "|" + groups[k[len(prefix):]]
    return k


def settings(c, old, new, groups, require):
    result = {}
    for k, v in c.execute("SELECT key,value FROM config"):
        if k in RESET or k.startswith(("link_code:", "log_move:")):
            continue
        if k == "pd_sandan_group":
            v = groups.get(v, v)
        k = config_key(k, old, new, groups)
        require(k not in result, "两个群的设置有冲突，请先核对原群。")
        result[k] = v
    return result


def rewrite(c, old, new, groups, members, require):
    expected = settings(c, old, new, groups, require)
    for key, in c.execute("SELECT key FROM config").fetchall():
        if key not in expected:
            c.execute("DELETE FROM config WHERE key=?", (key,))
    for key, value in expected.items():
        if key.startswith(PREFIXES + ("dice_rule:",)) or key == "pd_sandan_group":
            c.execute("INSERT OR REPLACE INTO config(key,value) VALUES(?,?)", (key, value))
    c.execute("DELETE FROM pd_bind_codes")
    for a, b in groups.items():
        for table in GROUP_TABLES:
            c.execute(f"UPDATE {table} SET group_openid=? WHERE group_openid=?", (b, a))
        c.execute("UPDATE trpg_logs SET scope=? WHERE scope=?", (b, a))
    for a, b in members.items():
        for table in PEOPLE:
            c.execute(f"UPDATE {table} SET member_openid=? WHERE member_openid=?", (b, a))
        c.execute("UPDATE trpg_logs SET started_by=? WHERE started_by=?", (b, a))
        c.execute("UPDATE pd_orders SET orderer_openid=? WHERE orderer_openid=? AND status='open'", (b, a))
    require(dict(c.execute("SELECT key,value FROM config")) == expected,
            "更换后的群设置不一致，请先核对原资料。")
