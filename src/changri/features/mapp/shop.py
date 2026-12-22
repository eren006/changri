"""手机 App 的页面（三）：物品与商城、地点、抽取池。一样东西一行，点开再改或删。规则都在 core/rpg.py、core/gacha.py。"""
import json

from flask import url_for

from changri.core import terms
from changri.core.db import get_conn

ITEM_IC = {"currency": "star", "item": "bag"}


def _name_of(code):
    from changri.core import rpg
    return next((x for x in rpg.items() if x["code"] == code), None)


def _eff(x) -> str:
    try:
        d = json.loads(x["attr_effects"] or "{}")
    except ValueError:
        return ""
    return " ".join(f"{k}{v:+d}" if isinstance(v, int) else f"{k}{v}" for k, v in d.items())


# ---------- 物品与商城 ----------

def p_items(arg: str) -> dict:
    from changri.core import rpg, unilib
    xs, price = rpg.items(), {x["item_code"]: x for x in rpg.listings()}
    pick = {"sale": lambda x: x["code"] in price, "money": lambda x: x["kind"] == "currency"}
    arg = arg if arg in pick else "all"
    n = {k: sum(1 for x in xs if f(x)) for k, f in pick.items()}
    val = lambda x: "货币" if x["kind"] == "currency" else f"{price[x['code']]['price']} {price[x['code']]['currency_name']}" if x["code"] in price else "没上架"  # noqa: E731
    rows = [{"ic": ITEM_IC.get(x["kind"], "bag"), "t": x["name"], "v": val(x), "go": f"item/{x['code']}"} for x in xs if arg == "all" or pick[arg](x)]
    web = url_for("rpg_page")
    gs = [{"t": "", "rows": rows}] if rows else []
    if arg == "all":
        gs.append({"t": "更多", "rows": [{"t": "一次加很多件", "form": {"title": "一次加很多件", "act": "items_bulk", "ok": "加进去", "arg": {}, "fields": [
            {"n": "text", "t": "一行一件，比如：金苹果【恢复体力】【5次】", "type": "lines"}]}},
            {"t": "合成配方", "v": f"{len(rpg.recipes())} 个", "href": web + "#recipes"}, {"t": "兑换", "v": f"{len(rpg.exchanges())} 条", "href": web + "#exchanges"},
            {"t": "常用物品库", "v": f"{len(unilib.items())} 件", "s": "换季、换机器人都还在", "href": web + "#universal"}]})
    return {"title": "物品与商城", "back": "all", "help": "普通物品能送人、能用掉；货币用来给商城里的东西标价。\n先建一个货币（比如金币），再建几件东西，点开它就能上架。\n用掉时要改数值的，先到「属性与货币」里建好那个数值。",
            "tabs": [["items/all", f"全部 {len(xs)}"], ["items/sale", f"在卖 {n['sale']}"], ["items/money", f"货币 {n['money']}"]], "tab": f"items/{arg}", "find": "找物品" if len(rows) > 8 else "",
            "groups": gs, "empty": "" if rows else "这里还没有东西。",
            "dock": {"t": "＋ 新建物品", "form": {"title": "新建物品", "act": "item_new", "ok": "建好", "arg": {}, "fields": [
                {"n": "name", "t": "名字"}, {"n": "description", "t": "描述（可以不写）"}, {"n": "kind", "t": "是什么", "options": [["item", "普通物品"], ["currency", "货币"]], "v": "currency" if arg == "money" else "item"},
                {"n": "uses", "t": "能用几次", "options": [["-1", "不限"]] + [[str(i), f"{i} 次"] for i in (1, 2, 3, 5, 10)], "v": "1"}, {"n": "give", "t": "玩家之间能互相送", "sw": True}]}}}


def p_item(arg: str) -> dict:
    from changri.core import rpg
    from changri.core.specials import CODES
    x = _name_of(arg)
    if not x:
        return {}
    price = next((p for p in rpg.listings() if p["item_code"] == arg), None)
    moneys = [m for m in rpg.items() if m["kind"] == "currency" and m["code"] != arg]
    ed = lambda k, t, v, show="", **m: {"t": t, "v": show or v or "没填", "edit": {"kind": "text", "label": t, "value": str(v), "key": f"{arg}/{k}", "act": "item_set", "hint": "", **m}}  # noqa: E731
    rows = [ed("name", "名字", x["name"]), ed("description", "描述", x["description"] or "", kind="long")]
    if x["kind"] != "currency":
        rows.append(ed("effects", "用掉时改什么数值", _eff(x), hint="比如：体力+2 理智-1。数值要先在「属性与货币」里建好。"))
        if arg not in CODES:                                 # 系统自带的特殊道具每件只能用一次，改不了
            rows.append(ed("uses", "能用几次", x["max_uses"], show="不限" if x["max_uses"] < 0 else f"{x['max_uses']} 次", kind="choice", options=[["-1", "不限"]] + [[str(i), f"{i} 次"] for i in sorted({1, 2, 3, 4, 5, 10, 20} | ({x["max_uses"]} if x["max_uses"] > 0 else set()))]))
    rows.append({"t": "玩家之间能互相送", "sw": bool(x["can_give"]), "act": "item_set", "arg": {"key": f"{arg}/give"}})
    gs = [{"t": "", "rows": rows}]
    if x["kind"] != "currency":
        if not moneys:
            gs.append({"t": "商城", "rows": [], "note": "要先建一个货币，才能标价上架。"})
        else:
            f = {"title": f"「{x['name']}」卖多少", "act": "item_price", "ok": "上架" if not price else "改好了", "arg": {"code": arg}, "fields": [
                {"n": "price", "t": "价格", "type": "number", "v": price["price"] if price else ""}, {"n": "currency", "t": "用什么买", "options": [[m["code"], m["name"]] for m in moneys], "v": price["currency_code"] if price else moneys[0]["code"]}]}
            gs.append({"t": "商城", "rows": [{"t": "价格", "v": f"{price['price']} {price['currency_name']}", "form": f}, {"t": "下架", "act": "item_off", "arg": {"code": arg}}] if price else [{"t": "上架卖", "v": "没上架", "form": f}]})
    gs.append({"t": "", "rows": [{"t": "删掉", "danger": True, "hold": {"title": f"删掉「{x['name']}」？", "note": "还在别人背包里、或者别的地方用着的删不掉，会告诉你是哪里。", "label": "按住删掉", "act": "item_del", "arg": {"code": arg}, "back": True}}]})
    return {"title": x["name"], "back": "items", "groups": gs}


def do_item_new(f):
    from changri.core import rpg
    ok, msg = rpg.save_item("", f["name"], f["kind"], f["description"], "", -1 if f["kind"] == "currency" else f["uses"], f["give"] == "1")
    return ok, f"「{f['name'].strip()}」建好了" if ok else msg


def do_item_set(f):
    from changri.core import rpg
    code, _, k = f["key"].partition("/")
    x, v = _name_of(code), f["v"].strip()
    if not x or k not in ("name", "description", "effects", "uses", "give"):
        return False, "这样东西已经不在了"
    new = {"name": x["name"], "description": x["description"] or "", "effects": _eff(x), "uses": x["max_uses"], "give": bool(x["can_give"]), k: v == "1" if k == "give" else v}
    ok, msg = rpg.save_item(code, new["name"], x["kind"], new["description"], new["effects"], new["uses"], new["give"])
    return ok, "改好了" if ok else msg


def do_item_price(f):
    from changri.core import rpg
    ok, msg = rpg.set_listing(f["code"], f["price"], f["currency"])
    return ok, "上架了" if ok else msg


def do_item_off(f):
    from changri.core import rpg
    rpg.unlist(f["code"])
    return True, "下架了"


def do_item_del(f):
    from changri.core import rpg
    return rpg.delete_item(f["code"])


def do_items_bulk(f):
    from changri.core import rpg
    done, *rest = rpg.bulk_items(f["text"])
    return bool(done), rpg.bulk_summary(done, *rest)


# ---------- 地点 ----------

def p_places(arg: str) -> dict:
    from changri.core import rpg
    ps = rpg.places()
    rows = [{"ic": "lock" if p["locked"] else "pin", "t": p["name"], "v": "要钥匙" if p["locked"] else "", "go": f"place/{p['id']}"} for p in ps]
    form = lambda title, act, ok, fields: {"title": title, "act": act, "ok": ok, "arg": {}, "fields": fields}  # noqa: E731
    return {"title": "地点", "back": "all", "help": terms.tr("约会能选的地点。要钥匙的地点，只有拿到钥匙的人能进，点开它就能发钥匙。\n想让大家只能选这里的地点：「功能与设置 → 地点」里打开「只能用预设地点」。"),
            "find": "找地点" if len(rows) > 8 else "", "empty": "" if rows else "还没有地点。",
            "groups": ([{"t": "", "rows": rows}] if rows else []) + [{"t": "更多", "rows": [{"t": "一次加很多处", "form": form("一次加很多处", "places_bulk", "加进去", [{"n": "text", "t": "一行一处，比如：图书馆：安静的阅读空间。要钥匙的在后面加【钥匙】", "type": "lines"}])}]}],
            "dock": {"t": "＋ 新建地点", "form": form("新建地点", "place_new", "建好", [{"n": "name", "t": "名字"}, {"n": "description", "t": "描述（可以不写）"}, {"n": "locked", "t": "要钥匙才能进", "sw": False}])}}


def _place(pid):
    from changri.core import rpg
    return next((p for p in rpg.places() if str(p["id"]) == str(pid)), None)


def p_place(arg: str) -> dict:
    p = _place(arg)
    if not p:
        return {}
    ed = lambda k, t, **m: {"t": t, "v": p[k] or "没填", "edit": {"kind": "text", "label": t, "value": p[k] or "", "key": f"{arg}/{k}", "act": "place_set", "hint": "", **m}}  # noqa: E731
    gs = [{"t": "", "rows": [ed("name", "名字"), ed("description", "描述", kind="long"), {"t": "要钥匙才能进", "sw": bool(p["locked"]), "act": "place_set", "arg": {"key": f"{arg}/locked"}}]}]
    if p["locked"]:
        with get_conn() as c:
            has = {r["role_id"] for r in c.execute("SELECT role_id FROM rpg_place_keys WHERE place_id=?", (p["id"],))}
            people = c.execute("SELECT id, name FROM roles ORDER BY name").fetchall()
        gs.append({"t": "谁有钥匙", "rows": [{"t": r["name"], "sw": r["id"] in has, "act": "place_key", "arg": {"place": p["id"], "role": r["id"]}} for r in people], "note": "" if people else "还没有角色。"})
    gs.append({"t": "", "rows": [{"t": "删掉", "danger": True, "hold": {"title": f"删掉「{p['name']}」？", "note": "发出去的这处钥匙一起收回。", "label": "按住删掉", "act": "place_del", "arg": {"id": p["id"]}, "back": True}}]})
    return {"title": p["name"], "back": "places", "groups": gs}


def do_place_new(f):
    from changri.core import rpg
    ok, msg = rpg.save_place(f["name"], f["description"], f["locked"] == "1")
    return ok, f"「{f['name'].strip()}」建好了" if ok else msg


def do_place_set(f):
    from changri.core import rpg
    pid, _, k = f["key"].partition("/")
    p = _place(pid)
    if not p or k not in ("name", "description", "locked"):
        return False, "这处地点已经不在了"
    new = {"name": p["name"], "description": p["description"] or "", "locked": bool(p["locked"]), k: f["v"] == "1" if k == "locked" else f["v"]}
    ok, msg = rpg.save_place(new["name"], new["description"], new["locked"], place_id=p["id"])
    return ok, msg or "改好了"


def do_place_key(f):
    from changri.core import rpg
    if not _place(f["place"]):
        return False, "这处地点已经不在了"
    rpg.set_key(int(f["role"]), int(f["place"]), f["v"] == "1")
    return True, "给了钥匙" if f["v"] == "1" else "收回钥匙了"


def do_place_del(f):
    from changri.core import rpg
    return rpg.delete_place(int(f["id"]))


def do_places_bulk(f):
    from changri.core import rpg
    done, *rest = rpg.bulk_places(f["text"])
    return bool(done), rpg.bulk_summary(done, *rest)


# ---------- 抽取池 ----------

GACHA_HELP = ("概率池：抽不完，每样东西写概率。加起来不是正好 100% 也行，会按比例算。\n数量池：按份数放，抽走一份少一份，抽完就没了。\n保底：连着没抽到稀有的，抽满几次一定出一个。\n"
              "玩家用「抽取次数」来抽，次数在这一页发。NPC 能不能抽，到「功能与设置 → 抽取池」里开。\n东西要先在「物品与商城」里建好。")


def _pools():
    from changri.core import gacha
    return gacha.pools()


def _mix(p) -> list:
    """横条上的几段：[[占多少, 是不是稀有], …]，稀有的排在后面。"""
    return [[round(z["real"], 1), int(bool(z["rare"]))] for z in sorted(p["prizes"], key=lambda z: (z["rare"], -z["real"])) if z["real"] > 0]


def _pool_form(title, ok, p=None):
    g = lambda k, d="": p[k] if p else d  # noqa: E731
    return {"title": title, "act": "gacha_save", "ok": ok, "arg": {"id": p["id"] if p else ""}, "fields": [
        {"n": "name", "t": "名字", "v": g("name")}, {"n": "mode", "t": "怎么抽", "options": [["weight", "概率池，抽不完"], ["stock", "数量池，抽完就没"]], "v": g("mode", "weight")},
        {"n": "pity", "t": "保底", "options": [["0", "没有"]] + [[str(i), f"{i} 抽必出稀有"] for i in sorted({5, 10, 20, 30, 50, 80, 100} | ({p["pity_n"]} if p and p["pity_n"] else set()))], "v": g("pity_n", 0)},
        {"n": "note", "t": "说明（可以不写）", "v": g("note") or ""}]}


def p_gacha(arg: str) -> dict:
    from changri.core import gacha
    ps = _pools()
    with get_conn() as c:
        people = gacha.people(c)
    what = lambda p: (f"还剩 {p['stock_left']} 份" if p["mode"] == "stock" else f"{len(p['prizes'])} 样东西") + (f" · {p['pity_n']} 抽保底" if p["pity_n"] else "")  # noqa: E731
    gs = [{"t": "", "rows": [{"t": p["name"], "s": what(p) if p["prizes"] else "还没放东西", "mix": _mix(p), "go": f"gpool/{p['id']}", "side": {"sw": bool(p["enabled"]), "act": "gacha_on", "arg": {"id": p["id"]}, "t": f"开放「{p['name']}」"}}]} for p in ps]
    if ps and people:
        gs.append({"t": "", "rows": [{"t": "发抽取次数", "form": {"title": "发抽取次数", "act": "gacha_grant", "ok": "发", "arg": {}, "fields": [
            {"n": "role", "t": "给谁", "options": [["all", "所有人" if gacha.npc_on() else "所有玩家"]] + [[str(r["id"]), r["name"]] for r in people]},
            {"n": "pool", "t": "抽哪个池子", "options": [["通用", "哪个都能抽"]] + [[str(p["id"]), p["name"]] for p in ps]}, {"n": "n", "t": "几次（写 -1 就是收回 1 次）", "type": "number", "v": 1}]}}]})
    log = gacha.recent_log()
    if log:
        gs.append({"t": "最近抽到的", "fold": True, "rows": [{"t": f"{x['role_name']} 抽到 {x['item_name']} ×{x['n']}", "s": x["pool_name"] + ("，保底" if x["pity"] else "")} for x in log]})
    return {"title": "抽取池", "back": "all", "help": GACHA_HELP, "groups": gs, "empty": "" if ps else "还没有池子。\n建一个，再往里放东西。", "dock": {"t": "＋ 新建池子", "form": _pool_form("新建池子", "建好")}}


def p_gpool(arg: str) -> dict:
    from changri.core import gacha, rpg
    p = next((x for x in _pools() if str(x["id"]) == arg), None)
    if not p:
        return {}
    stock = p["mode"] == "stock"
    star = lambda z: ("✨ " if z["rare"] else "") + z["name"] + (f" ×{z['n']}" if z["n"] > 1 else "")  # noqa: E731
    rows = [{"t": star(z), "v": (f"还剩 {z['stock']} 份" if z["stock"] else "抽完了") if stock else f"{gacha.pct_text(z['weight'])}%",
             "form": {"title": z["name"], "act": "gacha_prize", "ok": "改好了", "arg": {"id": z["id"], "stock": int(stock)}, "fields": [{"n": "v", "t": "还剩几份" if stock else "概率（%）", "type": "number", "v": z["stock"] if stock else gacha.pct_text(z["weight"])}],
                      "del": {"act": "gacha_out", "arg": {"id": z["id"]}, "label": "按住拿出来"}}} for z in p["prizes"]]
    off = not stock and p["prizes"] and abs(p["pct_sum"] - 100) >= 0.01
    items = [[x["code"], x["name"]] for x in rpg.items()]
    fields = [{"n": "item", "t": "放什么", "options": items}] + ([{"n": "copies", "t": "放几份", "type": "number", "v": 1}] if stock else [{"n": "weight", "t": "概率（%）", "type": "number", "v": 10}, {"n": "n", "t": "抽中一次给几个", "type": "number", "v": 1}]) + [{"n": "rare", "t": "稀有，保底从这些里出", "sw": False}]
    return {"title": p["name"], "back": "gacha", "help": GACHA_HELP, "groups": [g for g in [
        {"t": "里面的东西", "rows": rows, "note": f"概率加起来是 {gacha.pct_text(p['pct_sum'])}%，抽的时候按比例算。想要准，就改到正好 100%。" if off else ""},
        {"t": "", "rows": [{"t": "开放", "sw": bool(p["enabled"]), "act": "gacha_on", "arg": {"id": p["id"]}}, {"t": "名字、保底、说明", "form": _pool_form("改池子", "改好了", p)},
                           {"t": "删掉这个池子", "danger": True, "hold": {"title": f"删掉「{p['name']}」？", "note": "玩家在里面的次数和保底进度也会清掉。", "label": "按住删掉", "act": "gacha_del", "arg": {"id": p["id"]}, "back": True}}]}] if g["rows"]],
        "dock": {"t": "＋ 放一样东西", "form": {"title": "放一样东西", "act": "gacha_add", "ok": "放进去", "arg": {"id": p["id"]}, "fields": fields}} if items else {"t": "先去建几样物品", "go": "items"}}


def do_gacha_save(f):
    from changri.core import gacha
    old = next((x for x in _pools() if str(x["id"]) == f["id"]), None)
    if f["id"] and not old:
        return False, "这个池子已经不在了"
    ok, msg = gacha.save_pool(f["name"], f["note"], f["pity"], bool(old["enabled"]) if old else True, old["id"] if old else None, f["mode"])
    return ok, ("改好了" if old else "建好了，点开它放东西") if ok else msg


def do_gacha_on(f):
    from changri.core import gacha
    p = next((x for x in _pools() if str(x["id"]) == f["id"]), None)
    if not p:
        return False, "这个池子已经不在了"
    ok, msg = gacha.save_pool(p["name"], p["note"] or "", p["pity_n"], f["v"] == "1", p["id"], p["mode"])
    return ok, ("开放了" if f["v"] == "1" else "先关着，玩家抽不了") if ok else msg


def do_gacha_del(f):
    from changri.core import gacha
    gacha.delete_pool(int(f["id"]))
    return True, "删掉了"


def do_gacha_add(f):
    from changri.core import gacha
    return gacha.add_prize(int(f["id"]), f["item"], f.get("n", 1), f.get("weight", 1), f["rare"] == "1", f.get("copies", 1))


def do_gacha_prize(f):
    from changri.core import gacha
    return (gacha.set_stock if f["stock"] == "1" else gacha.set_weight)(int(f["id"]), f["v"])


def do_gacha_out(f):
    from changri.core import gacha
    gacha.remove_prize(int(f["id"]))
    return True, "拿出来了"


def do_gacha_grant(f):
    from changri.core import gacha
    with get_conn() as c:
        ids = [r["id"] for r in gacha.people(c)] if f["role"] == "all" else [int(f["role"])]
    res = [gacha.grant(i, f["pool"], f["n"]) for i in ids]
    done = sum(1 for ok, _ in res if ok)
    bad = next((m for ok, m in res if not ok), "")
    return done > 0, f"发给了 {done} 个人" + (f"，有人没成：{bad}" if bad else "") if done else bad or "没有人可以发"


ACTS = {k[3:]: v for k, v in list(globals().items()) if k.startswith("do_")}
