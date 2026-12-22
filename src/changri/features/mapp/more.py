"""手机 App 的页面（二）：换季收尾、一个人的时间和关系线。版面的写法和规矩见 pages.py，这里的 p_xxx 会并进它的 PAGES。
每页的操作写在这里的 do_xxx，并进 admin.py 的 ACTS：收表单，返回 (成没成, 给管理员看的一句)。"""
import time

from flask import url_for

from changri.core import terms
from changri.core.db import get_config, get_conn, set_config


def _hm(text: str) -> str:
    return text.replace(":", "")


# ---------- 换季收尾：先看有没有漏的 → 结束、存好 → 清空 ----------

def loose_rows() -> list[dict]:
    """收尾前还没了结的事，一件一行；ok = 这件没有要做的。"""
    from changri.core import season
    n = season.loose_ends()
    rows = [{"t": f"还有 {n['rooms']} 场没写完", "v": "去看", "tap": "rooms", "ck": 0} if n["rooms"] else {"t": "房间都结束了", "ck": 1}]
    if n["planned"]:
        rows.append({"t": f"{n['planned']} 场{terms.tr('官约')}还没到日子", "v": "去看", "go": "official", "ck": 0})
    rows.append({"t": f"{n['letters']} 封心动信没派送", "v": "现在送", "tap": "deliver", "ck": 0} if n["letters"] else {"t": "心动信都送出去了", "ck": 1})
    if n["rels"]:
        rows.append({"t": f"{n['rels']} 条关系线没确认", "v": "去看", "go": "relations", "ck": 0})
    return rows


def loose_text() -> str:
    from changri.core import season
    n = season.loose_ends()
    xs = [f"{n['rooms']} 场没写完的" if n["rooms"] else "", f"{n['planned']} 场没到日子的{terms.tr('官约')}" if n["planned"] else "", f"{n['letters']} 封没派送的心动信" if n["letters"] else ""]
    return "、".join(x for x in xs if x)


def p_wrap(arg: str) -> dict:
    from changri.core import season, seasonarchive, seasonreport, seasonview
    from .pages import field, row_of
    s, last = season.running(), season.latest_ended()
    if not s and not (last and season.phase() == "ended"):
        return {}
    gs, loose = [{"t": "1　先看有没有漏的", "rows": loose_rows()}], loose_text()
    report = get_config("season_report", "0") == "1"
    if s:
        gs.append({"t": "2　结束时要做的", "rows": [row_of(field("season_report")), row_of(field("season_save_reminder"))], "note": "复盘网页和每一场的戏录，结束时会自动存好。"})
        gs.append({"t": "3　清空，准备下一季", "rows": [{"t": "结束以后再来这里做", "dim": True}]})
        dock = {"t": f"结束「{s['name']}」", "hold": {"title": f"结束「{s['name']}」？", "note": (f"还有{loose}。" if loose else "") + "心动信和自动换天会关掉。" + ("会给每位玩家发一张海报。" if report else "") + "角色和记录都还在。",
                                                   "label": "按住结束", "act": "season_end", "arg": {}}}
        return {"title": f"收尾「{s['name']}」", "back": "season", "groups": gs, "dock": dock}
    sid = last["id"]
    rows = []
    if sid not in seasonarchive.archived_ids():
        rows.append({"t": "这一季还没存好", "s": "点一下再存一次", "ck": 0, "act": "season_archive", "arg": {}})
    else:
        link = seasonview.url(sid)
        rows.append({"t": "戏录存好了", "v": "看每一场", "href": url_for("season_view", season_id=sid), "ck": 1})
        rows.append({"t": "复盘网页", "v": "打开看看", "href": link, "ck": 1} if link else
                    {"t": "复盘网页还打不开", "v": "怎么办", "ck": 0, "info": {"title": "复盘网页还打不开", "text": seasonview.why_no_url() or "这一季的复盘网页关着，到「以前的季度」里点开它，再点「打开复盘网页」。"}})
        skins = [["", "原来的深色"]] + [[k, v[0]] for k, v in seasonview.SKINS.items()]
        cur = seasonview.skin(sid)
        rows.append({"t": "复盘网页的样式", "v": dict(skins).get(cur, ""), "edit": {"kind": "choice", "label": "复盘网页的样式", "value": cur, "options": skins, "key": str(sid), "act": "view_skin", "hint": ""}})
        n = len(seasonreport.live_players())
        if n:
            rows.append({"t": "季末海报", "v": f"{n} 张", "href": url_for("season_view", season_id=sid)})
    gs.append({"t": "2　把这一季存好", "rows": rows})
    pv = {k: v for k, v in season.wipe_preview().items() if v}
    gs.append({"t": "3　清空，准备下一季", "rows": [{"t": "会清掉哪些", "v": f"{pv.get('角色', 0)} 个角色、{len(pv) - ('角色' in pv)} 样记录",
                                              "info": {"title": "收尾会清掉", "text": "\n".join(f"{k}　{v}" for k, v in pv.items()) + terms.tr("\n\n论坛、信件、心愿不会存档，想留的先截图。")}}]})
    note = (f"还有{loose}，会一起清掉。\n" if loose else "") + "角色和这一季的互动记录全部清空，找不回来。存好的戏录和复盘网页不受影响。"
    return {"title": f"收尾「{last['name']}」", "back": "season", "groups": gs, "dock": {"t": "收尾", "type": {"title": "收尾", "note": note, "word": "收尾", "act": "season_wipe", "ok": "清空"}}}


def do_season_archive(f):
    from changri.core import season, seasonarchive
    last = season.latest_ended()
    if not last or season.phase() != "ended":
        return False, "没有等收尾的季度"
    season._archive(last["id"])
    return (True, "存好了") if last["id"] in seasonarchive.archived_ids() else (False, "没存成，过一会儿再点一次")


def do_view_skin(f):
    from changri.core import season, seasonview
    sid = int(f["key"])
    s = season.get_season(sid)
    if not s or s["status"] != "ended":
        return False, "没有这一季"
    return True, f"样式换成「{seasonview.set_skin(sid, f['v'])}」"


# ---------- 开季前清单 ----------

def do_tick(f):
    from changri.admin import checklist
    on = f["v"] == "1"
    return checklist.set_tick(f["key"], on), "勾上了" if on else "取消了"


# ---------- 官约：还没到日子的，在手机上取消 ----------

def do_cancel(f):
    from changri.core import loopbridge, rooms
    from changri.plugins import play
    r = rooms.get(int(f["room"]))
    if not r or r["status"] != "open":
        return False, "这一场已经不在了"
    if not rooms.is_deferred(r):
        return False, "这一场已经开了，到「房间」里点它结束"
    loopbridge.run(play._finish_room(r["id"], "cancelled", "（管理员取消）"), timeout=120)
    return True, "取消了，已经告诉参与的人"


# ---------- 一个人的时间：安排和锁定 ----------

def _role(arg):
    from changri.core import roles
    return roles.get_role(int(arg)) if str(arg).isdigit() else None


def p_locks(arg: str) -> dict:
    from changri.core import godmode, rooms, season
    from changri.core.overview import slot_text
    r = _role(arg)
    if not r:
        return {}
    mine = [x for x in godmode.locks() if x["role_id"] == r["id"]]
    slots = godmode.timeline_all(r["id"])
    today = season.current_day()
    soon = [x for x in slots if x["status"] == "open" or (today is not None and x["day"] >= today)]
    who = lambda x: "、".join(m["name"] for m in rooms.members(x["id"]) if m["role_id"] != r["id"])  # noqa: E731
    when = lambda x: f"{'每天' if x['day'] is None else 'D' + str(x['day'])} {x['start_hm']}–{x['end_hm']}"  # noqa: E731
    slot = lambda x: {"t": f"{terms.tr(x['sub'] or x['kind'])}　{who(x)}", "s": f"R{x['id']} · {slot_text(x)}" + (" · 已结束" if x["status"] != "open" else ""),  # noqa: E731
                      "hold": {"title": f"删掉 R{x['id']}？", "note": "这一场里所有人的时间线和戏文都会一起删掉，找不回来。" + ("还在进行，会告诉参与的人。" if x["status"] == "open" else ""), "label": "按住删掉", "act": "slot_del", "arg": {"role": r["id"], "room": x["id"]}}}
    old = [x for x in slots if x not in soon]
    gs = [{"t": "锁住的时间", "rows": [{"t": when(x), "s": x["note"] or "", "btn": {"t": "解锁", "act": "unlock", "arg": {"id": x["id"]}}} for x in mine],
           "note": "" if mine else "没有锁住的时间。锁住以后，TA 不能约，别人也不能约 TA。"},
          {"t": "接下来的安排", "rows": [slot(x) for x in soon]}, {"t": "以前的安排", "fold": True, "rows": [slot(x) for x in old]}]
    return {"title": f"{r['name']} 的时间", "back": f"person/{r['id']}", "groups": [g for g in gs if g["rows"] or g.get("note")],
            "dock": {"t": "锁一段时间", "form": {"title": "锁一段时间", "act": "lock", "ok": "锁住", "arg": {"role": r["id"]}, "fields": [
                {"n": "from", "t": "从", "type": "time"}, {"n": "to", "t": "到", "type": "time"},
                {"n": "day", "t": "哪一天", "options": [["", "每天"]] + [[str(d), f"D{d}" + ("（今天）" if d == today else "")] for d in range(today or 0, (today or 0) + 31)]},
                {"n": "note", "t": "备注（可以不写）"}]}}}


def do_lock(f):
    from changri.core import godmode
    if not f["from"] or not f["to"]:
        return False, "两个时间都要选"
    ok, why = godmode.add_lock(int(f["role"]), int(f["day"]) if f["day"].isdigit() else None, f"{_hm(f['from'])}-{_hm(f['to'])}", f["note"])
    return ok, why or "锁住了"


def do_unlock(f):
    from changri.core import godmode
    godmode.remove_lock(int(f["id"]))
    return True, "解锁了"


def do_slot_del(f):
    from changri.core import loopbridge
    from changri.plugins import play
    ok, msg = loopbridge.run(play.remove_room(int(f["role"]), int(f["room"])), timeout=120)
    return ok, "删掉了" if ok else msg


# ---------- 一个人的关系线 ----------

def p_lines(arg: str) -> dict:
    from changri.core import relations
    r = _role(arg)
    if not r:
        return {}
    rows = [{"av": x["other_name"], "t": x["other_name"], "s": f"{x['count']} 段 · {x['chars']} 字", "pill": "" if x["confirmed"] else "没确认", "go": f"rel/{x['rel_id']}"} for x in relations.list_for(r["id"])]
    return {"title": f"{r['name']} 的关系线", "back": f"person/{r['id']}", "groups": [{"t": "", "rows": rows}] if rows else [], "empty": "" if rows else "还没有关系线。"}


# ---------- 一个人：背包、删角色 ----------

def do_bag(f):
    """背包里某样东西改成几个。0 = 收回。"""
    from changri.core import rpg
    rid, _, code = f["key"].partition("/")
    r, v = _role(rid), f["v"].strip()
    if not r or not v.isdigit() or int(v) > 99999:
        return False, "TA 已经不在了" if not r else "数量写 0 到 99999"
    have = next((x["count"] for x in rpg.inventory(r["id"]) if x["item_code"] == code), 0)
    item = rpg.find_item(code)
    if not item:
        return False, "这样东西已经删掉了"
    if int(v) == have:
        return True, "没有变"
    ok, why = rpg.adjust(r["id"], code, int(v) - have, "手机后台")
    return ok, (f"{item['name']} 现在有 {v} 个" if int(v) else f"{item['name']} 收回来了") if ok else why


def do_erase(f):
    from changri.core import roles
    r = _role(f["role"])
    if not r:
        return True, "TA 已经不在了"
    if f["word"].strip() != r["name"]:
        return False, "名字没对上，没有删"
    roles.delete_role(r["id"])
    return True, f"「{r['name']}」删掉了"


ACTS = {k[3:]: v for k, v in list(globals().items()) if k.startswith("do_")}
