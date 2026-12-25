"""名字 13～20 个字的角色，以前说的话都被当成闲聊（认戏文时只认 12 个字以内的名字）：把这些改回戏文，补上字数。
只动首行写着这场参与者的长名字（现在的名字、简称、以前的名字）的闲聊；括号里的场外话、没写名字的不动。
补录时重复补进来的那几条（同一场里内容一样、冒号开头、没有 QQ 号也没挂角色的闲聊）一起删掉；
只有补录那一条的，靠同一个昵称的别的话认出是谁，也改回戏文。
微信里说的话都进复盘（作者 2026-12-25）：以前没写名字、算成闲聊的，也按现在的规则改过来。"""
import re

OLD_MAX = 12      # 以前认到几个字


def up(conn):
    from changri.core.roomlog import parse_rp, body_of, clean, with_name

    def key(text):
        return re.sub(r"[\s：:]+", "", text)

    owner = {}        # (房间, 名字) → 角色编号
    names = {}        # 房间 → 这场里能写的长名字
    for sql in ("SELECT m.room_id, r.name, r.id FROM room_members m JOIN roles r ON r.id=m.role_id",
                "SELECT m.room_id, f.name, f.role_id FROM room_members m JOIN role_former_names f ON f.role_id=m.role_id",
                "SELECT m.room_id, p.short, p.role_id FROM room_members m JOIN role_profiles p ON p.role_id=m.role_id"):
        for rid, name, role in conn.execute(sql).fetchall():
            owner.setdefault((rid, name), role)
            if name and len(name) > OLD_MAX:
                names.setdefault(rid, set()).add(name)
    short = {}        # 简称 → 本名（存下来的写本名）
    for rid, s, name in conn.execute("SELECT m.room_id, p.short, r.name FROM room_members m JOIN role_profiles p ON p.role_id=m.role_id "
                                     "JOIN roles r ON r.id=m.role_id WHERE p.short!=''").fetchall():
        short.setdefault(rid, {})[s] = name
    member = {}       # 微信房间 → {角色编号: 名字}
    for rid, role, name in conn.execute("SELECT m.room_id, r.id, r.name FROM room_members m JOIN roles r ON r.id=m.role_id "
                                        "JOIN rooms o ON o.id=m.room_id WHERE o.kind='微信'").fetchall():
        member.setdefault(rid, {})[role] = name
    for rid, mem in member.items():
        every = {n: n for n in mem.values()} | {s: n for s, n in short.get(rid, {}).items()}
        for lid, role, text in conn.execute("SELECT id, role_id, text FROM room_lines WHERE room_id=? AND is_rp=0 AND free=0 AND role_id IS NOT NULL", (rid,)).fetchall():
            if role not in mem:
                continue
            text, rp = clean(with_name({"kind": "微信"}, text, mem[role], every), every)
            if rp:
                conn.execute("UPDATE room_lines SET text=?, name=?, is_rp=1, chars=? WHERE id=?", (text, rp[0], len(rp[1]), lid))
    for rid, own in names.items():
        known = {n: short.get(rid, {}).get(n, n) for n in own}
        for lid, role, text in conn.execute("SELECT id, role_id, text FROM room_lines WHERE room_id=? AND is_rp=0 AND free=0", (rid,)).fetchall():
            hit = parse_rp(text, known)
            if not hit:
                continue
            head = next(n for n in known if text.lstrip().startswith(n) and known[n] == hit[0])
            if role != owner[rid, head] and text.lstrip()[len(head):].lstrip(" \t\u3000")[:1] not in ("：", ":", "\n"):
                continue                    # 别人写的「某某 在吗」多半是在叫 TA，不是戏文
            text, rp = clean(text, known)
            conn.execute("UPDATE room_lines SET text=?, is_rp=1, chars=? WHERE id=?", (text, len(rp[1]), lid))
            conn.execute("UPDATE room_lines SET role_id=?, name=? WHERE id=? AND role_id IS NULL", (owner[rid, rp[0]], rp[0], lid))      # 补录进来的没挂角色：字数要算到人头上
        kind = conn.execute("SELECT kind FROM rooms WHERE id=?", (rid,)).fetchone()
        said = {}         # 正文 → 哪几个角色说过
        for role, name, text in conn.execute("SELECT role_id, name, text FROM room_lines WHERE room_id=? AND is_rp=1 AND free=0", (rid,)).fetchall():
            said.setdefault(key(body_of(name, text)), set()).add((role, name))
        extra = [x for x in conn.execute("SELECT id, name, text FROM room_lines WHERE room_id=? AND is_rp=0 AND free=0 AND qq='' AND msg_id='' "
                                         "AND role_id IS NULL", (rid,)).fetchall() if x[2].lstrip()[:1] in ("：", ":")]
        nick = {}         # 补录时记下的 QQ 昵称 → 对上的角色
        for _, name, text in extra:
            who = said.get(key(text), ())
            if len(who) == 1:
                nick.setdefault(name, set()).update(who)
        for lid, name, text in extra:
            if key(text) in said:
                conn.execute("DELETE FROM room_lines WHERE id=?", (lid,))
                continue
            who = nick.get(name, ())
            if not kind or kind[0] not in ("电话", "前置电话", "微信") or len(who) != 1:
                continue
            role, real = next(iter(who))
            line, rp = clean(real + "：" + text.lstrip()[1:].lstrip(), {real: real})
            if role is not None and rp and re.search(r"[^\W_]", rp[1]):        # 原来那句漏记了、只有补录这一条：认出是谁说的，也改回戏文
                conn.execute("UPDATE room_lines SET role_id=?, name=?, text=?, is_rp=1, chars=? WHERE id=?", (role, real, line, len(rp[1]), lid))
