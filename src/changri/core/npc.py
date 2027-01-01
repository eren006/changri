"""NPC：角色表上的一个标记。NPC 不参与出场抽签、漂流瓶、混乱短信的随机对象、群体闹钟、季末报告；
其余功能和玩家一样。「创建NPC」建出来时还没有个人群（不占群池），回执里带一个认群码：
在给 NPC 用的群里发「认群 码」，之后 NPC 就在那个群里发短信、约会，跟玩家一样。"""
import time
from changri.core.terms import tr

from . import seasonplayer, seasonstaff
from .db import get_conn
from .roles import name_problem


def is_npc(role_id: int) -> bool:
    with get_conn() as c:
        r = c.execute("SELECT is_npc FROM roles WHERE id=?", (role_id,)).fetchone()
    return bool(r and r["is_npc"])


def set_universal(role_id: int, on: bool) -> tuple[bool, str]:
    """万能 NPC 开关：开了以后不用被邀请，在哪个房间群里说话都进复盘（规则在 core/roomlog.py 的 parse_free）。"""
    with get_conn() as c:
        r = c.execute("SELECT name, is_npc FROM roles WHERE id=?", (role_id,)).fetchone()
        if not r or not r["is_npc"]:
            return False, "没有这个 NPC。"
        c.execute("UPDATE roles SET universal=? WHERE id=?", (1 if on else 0, role_id))
    return True, f"「{r['name']}」{'现在是万能 NPC，不用邀请就能出场' if on else '不再是万能 NPC，要被邀请说的话才进复盘'}。"


def universal_by_qq(qq: str) -> bool:
    """这个 QQ 号扮的 NPC 里有没有万能 NPC。"""
    with get_conn() as c:
        return c.execute("SELECT 1 FROM person_qq q JOIN roles r ON r.member_openid=q.member_openid "
                         "WHERE q.qq=? AND r.is_npc=1 AND r.universal=1 LIMIT 1", (str(qq),)).fetchone() is not None


def universal_by_openid(bot_id: str, member_openid: str) -> bool:
    """同上，按官方机器人这边的编号认：一个号可能扮着好几个 NPC，有一个是就算；NPC 的额外账号也算。"""
    if not member_openid:
        return False
    with get_conn() as c:
        return c.execute("SELECT 1 FROM roles r WHERE r.is_npc=1 AND r.universal=1 AND ("
                         "EXISTS(SELECT 1 FROM role_groups g WHERE g.role_id=r.id AND g.bot_id=? AND g.member_openid=?) OR "
                         "EXISTS(SELECT 1 FROM role_extra_accounts e WHERE e.role_id=r.id AND e.bot_id=? AND e.member_openid=?)) LIMIT 1",
                         (bot_id, member_openid) * 2).fetchone() is not None


def names() -> list[str]:
    with get_conn() as c:
        return [r["name"] for r in c.execute("SELECT name FROM roles WHERE is_npc=1 ORDER BY id")]


def name_set() -> set[str]:
    """所有 NPC 的名字（列名单时用来标「NPC」）。"""
    return set(names())


def jinja_filter(css: str):
    """页面模板用的 `{{ 名字|npc }}`：NPC 后面加一个小标签。一个页面只查一次库（存在 flask.g 里）。"""
    from flask import g
    from markupsafe import Markup, escape

    def f(name):
        from .seasonwork import key
        scope = key()
        if getattr(g, "_npc_scope", None) != scope or not hasattr(g, "_npc_names"):
            g._npc_scope = scope
            try:
                g._npc_names = name_set()
            except Exception:  # noqa: BLE001  —— 还没建库的页面（首次设置）照常显示名字
                g._npc_names = set()
        tag = Markup(f' <span class="{css}">NPC</span>') if name in g._npc_names else ""
        return escape(name) + tag
    return f


def listing() -> list[dict]:
    """NPC 一览：名字、有没有个人群。"""
    with get_conn() as c:
        rows = c.execute("SELECT r.id, r.name, r.universal, (SELECT COUNT(*) FROM role_groups g WHERE g.role_id=r.id AND COALESCE(g.group_openid,'')!='') AS groups "
                         "FROM roles r WHERE r.is_npc=1 ORDER BY r.id").fetchall()
    from . import charprofile, formats
    from .roles import qqs_of_role
    out = []
    for r in rows:
        d = dict(r)
        d["need_qq"] = formats.qq_needed() and not qqs_of_role(r["id"])
        d["profile"] = "　".join(charprofile.summary_lines(r))
        out.append(d)
    return out


@seasonplayer.serialized
def set_flag(name: str, on: bool) -> tuple[bool, str]:
    with get_conn() as c:
        r = c.execute("SELECT id, is_npc FROM roles WHERE name=?", (name,)).fetchone()
        if not r:
            return False, f"找不到角色「{name}」。"
        if bool(r["is_npc"]) == on:
            return False, f"「{name}」本来就{'是' if on else '不是'} NPC。"
        if not on:                 # 改回普通角色：玩家要一人一个群，还跟别的 NPC 共用着群就先换绑
            shared = c.execute("SELECT r2.name FROM role_groups g JOIN role_groups g2 ON g2.bot_id=g.bot_id AND g2.group_openid=g.group_openid AND g2.role_id!=g.role_id "
                               "JOIN roles r2 ON r2.id=g2.role_id WHERE g.role_id=? AND COALESCE(g.group_openid,'')!='' LIMIT 1", (r["id"],)).fetchone()
            if shared:
                return False, f"「{name}」现在和「{shared['name']}」共用一个群。玩家要一人一个群：先给「{name}」换绑到自己的群，再改回普通角色。"
        if not on and seasonplayer.keys():
            people = c.execute("SELECT member_openid FROM roles WHERE id=? UNION SELECT member_openid "
                               "FROM role_groups WHERE role_id=? UNION SELECT member_openid FROM role_extra_accounts "
                               "WHERE role_id=?", (r["id"],)*3)
            if any(seasonplayer.taken(person[0]) for person in people if person[0]):
                return False, seasonplayer.BUSY
        c.execute("UPDATE roles SET is_npc=?, universal=0 WHERE id=?", (1 if on else 0, r["id"]))
    return True, f"「{name}」{'已设为 NPC' if on else '已改回普通角色'}。"


def create(name: str, universal: bool = False) -> tuple[bool, str]:
    """universal：万能 NPC，只有后台能这么建（作者 2026-12-24 定），群里「创建NPC」一律是普通 NPC。
    建一个不带群的 NPC（在后台、公告群这些地方建的），回执带认群码。"""
    name = (name or "").strip()
    why = name_problem(name)
    if why:
        return False, why
    with get_conn() as c:
        if c.execute("SELECT 1 FROM roles WHERE name=?", (name,)).fetchone() or c.execute("SELECT 1 FROM role_profiles WHERE short=?", (name,)).fetchone() \
                or c.execute("SELECT 1 FROM role_former_names WHERE name=?", (name,)).fetchone():
            return False, f"「{name}」已经有人用了（本名或简称），换一个名字。"
        rid = c.execute("INSERT INTO roles(name, member_openid, created_ts, is_npc, universal) VALUES(?,?,?,1,?)", (name, "", int(time.time()), int(universal))).lastrowid
    from .roles import npc_bind_code
    code = npc_bind_code(rid)
    return True, (f"第 1 步完成：已创建{'万能 ' if universal else ' '}NPC「{name}」。\n"
                  f"第 2 步：把机器人拉进给它用的群，扮它的人在那个群里发「认群 {code}」（24 小时内有效；过期了在后台「角色 → {name} → 换绑群号」再生成）。几个 NPC 可以共用一个群，各发各的码就行。\n"
                  f"之后机器人会带着绑 QQ、发回执，NPC 在那个群里发指令跟玩家一样。"
                  + (f"\n第 3 步：把扮它的 QQ 号拉进{tr('约会')}、{tr('电话')}要用的备用群，它在哪个群都能直接开口。" if universal else ""))


def delete(name: str, confirmed: bool) -> tuple[bool, str]:
    """「删除NPC 名字」：只删 NPC（玩家角色在后台删）。不带「确认」先说会删掉什么，带了才真删；删完可以重新「创建NPC」。"""
    from .roles import delete_role, get_role_by_name
    r = get_role_by_name((name or "").strip())
    if not r:
        return False, f"没有叫「{name}」的角色。"
    if not r["is_npc"]:
        return False, f"「{r['name']}」不是 NPC。玩家角色请在后台「角色」页删除。"
    if not confirmed:
        return False, (f"要彻底删除 NPC「{r['name']}」吗？会删掉它的个人群绑定、短信、关系线、背包、时间线，"
                       f"它发起的{tr('约会')}/{tr('电话')}整场删除。不能撤销。\n确认请发：删除NPC {r['name']} 确认{seasonstaff.suffix()}")
    res = delete_role(r["id"])
    if not res:
        return False, "这个 NPC 已经不在了。"
    return True, f"已彻底删除 NPC「{res['name']}」。要重来就再发「创建NPC {res['name']}{seasonstaff.suffix()}」，拿新的认群码去认群。"
