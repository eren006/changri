"""手机 App 的页面（四）：小手机。上面看好不好用，中间是开关，不常动的收在最后。规则都在 core/phoneserver.py、core/netcheck.py。"""
import json
import time

from flask import url_for

from changri.core import terms
from changri.core.db import get_config, set_config

PLAY = [("moments", "朋友圈", "img"), ("games", "小游戏", "dice"), ("groupchat", "群聊", "ppl"), ("dailyquote", "每日一句", "book"), ("chatroom", "聊天室", "say"), ("masquerade", "匿名舞会", "eye")]


def _json(key) -> dict:
    try:
        d = json.loads(get_config(key, "") or "{}")
    except ValueError:
        return {}
    return d if isinstance(d, dict) else {}


def _state(port: int) -> tuple[str, str, bool]:
    """(大字, 下面一句, 是不是停住了要重新打开)。"""
    from changri.core import netcheck, phoneserver
    if phoneserver.phone_bots() and not phoneserver.running():
        return "玩家现在打不开", "小手机停住了。点下面重新打开，几秒就好，机器人不会掉线。", True
    if get_config("phone_paused", "0") == "1":
        return "小手机暂停着", "玩家能看不能发，群里照常。", False
    if get_config("msg_paused", "0") == "1":
        return "短信、礼物和论坛暂停着", "群里和小手机都发不出去，在首页点「恢复」。", False
    last = _json("phone_net_last")
    if last.get("port") != port or not last.get("ts"):
        return "正在运行", "玩家能不能打开还没检查过，点下面查一下。", False
    if last.get("state") == "ok":
        return "玩家能正常打开", time.strftime("%m-%d %H:%M 查过", time.localtime(last["ts"])), False
    return ("还说不准" if last.get("state") == "unreachable" else "玩家可能打不开"), last.get("msg") or "再检查一次看看。", False


def p_phone(arg: str) -> dict:
    from changri.core import extensions, phonebgm, phonecodes, phoneserver
    from changri.phone.themes import PHONE_COPY, PHONE_THEMES
    web = url_for("phone_page")
    if get_config("phone_enabled", "0") != "1":
        return {"title": "小手机", "back": "all", "groups": [], "empty": "小手机还没开。\n玩家打开网页、输入登录码就能玩：发短信、送礼、看地图。", "dock": {"t": "去开小手机", "href": web}}
    port, codes = phoneserver.port(), phonecodes.listing()
    big, sub, stuck = _state(port)
    theme, n = _json("phone_theme_config"), sum(1 for r in codes if r["last_seen"])
    pick = lambda t, key, v, opts: {"t": t, "v": dict(opts).get(v, ""), "edit": {"kind": "choice", "label": t, "value": v, "key": key, "act": "phone_set", "hint": "", "options": opts}}  # noqa: E731
    num = lambda t, key, d, unit, **m: {"t": t, "v": "不限" if m and get_config(key, d) == "0" else f"{get_config(key, d)} {unit}", "edit": {"kind": "number", "label": t, "value": get_config(key, d), "key": key, "act": "phone_set", "hint": "", "unit": unit, **m}}  # noqa: E731
    on = {k: extensions.is_enabled(k) for k, _n, _i in PLAY}
    play = [{"t": nm, "ic": i, "sw": on[k], "act": "phone_play", "arg": {"k": k}} for k, nm, i in PLAY]
    for x in play:
        if x["arg"]["k"] == "chatroom" and not x["sw"]:         # 这个会改掉约会在哪里聊，先说清楚再开
            x["hold"] = {"title": "打开聊天室？", "note": terms.tr("打开以后，约会、官约、电话都改在小手机里聊，不再拉 QQ 群。"), "label": "按住打开", "act": "phone_play", "arg": {"k": "chatroom", "v": "1"}}
    more = [pick("外观", "visual", theme.get("visual", "modern"), [[k, t["name"]] for k, t in PHONE_THEMES.items()]), pick("用语", "copy", theme.get("copy", "modern"), [[k, PHONE_THEMES[k]["name"]] for k in PHONE_COPY]),
            pick("背景音乐", "bgm", get_config("phone_bgm", phonebgm.DEFAULT), [list(x) for x in phonebgm.tracks()])]
    if on["moments"]:
        more.append(num("朋友圈每人每天最多发", "moment_daily_posts", "20", "条", zero="不限"))
    if on["games"]:
        more.append(num("小游戏每人每款每天", "game_daily_attempts", "3", "次"))
    left = sum(1 for r in codes if not r["code"])
    more += [{"t": "登录码", "v": f"{left} 人还没有" if left else f"{len(codes)} 人", "go": "codes"}, {"t": "网址、端口、管理员手机", "s": "装好以后一般不用动", "href": web}]
    bad = _json("phone_net_last").get("state") in ("closed", "timeout") and not stuck
    return {"title": "小手机", "back": "all", "help": "玩家在自己的个人群里发「手机码」，就能领到链接和登录码。\n「只暂停小手机」是玩家在小手机上能看不能发，群里照常；想连群里一起停，用首页「开关」里的「暂停短信、礼物和论坛」；关掉「开放小手机」是整个打不开。\n玩家可以在手机「我的」里换自己的外观，用语跟着这里走。",
            "head": {"t": f"{len(codes)} 个角色，{n} 个登录过", "big": big, "s": sub},
            "groups": [{"t": "", "rows": ([] if stuck else [{"t": "检查玩家能不能打开", "act": "phone_check"}]) + ([{"t": "怎么放行", "href": web}] if bad else [])
                        + [{"t": "开放小手机", "sw": True, "act": "phone_on", "arg": {}}, {"t": "只暂停小手机", "s": "能看不能发，群里照常", "sw": get_config("phone_paused", "0") == "1", "act": "phone_pause", "arg": {}}]},
                       {"t": "玩家能玩什么", "onoff": play, "rows": []}, {"t": "其他", "rows": more}], "dock": {"t": "重新打开小手机", "act": "phone_reopen"} if stuck else None}


def p_codes(arg: str) -> dict:
    from changri.core import phonecodes
    rows, left = [], 0
    for r in phonecodes.listing():
        left += not r["code"]
        rows.append({"av": r["name"], "t": r["name"], "s": time.strftime("%m-%d %H:%M 来过", time.localtime(r["last_seen"])) if r["last_seen"] else "还没登录过" if r["code"] else "", "v": r["code"] or "还没有",
                     **({"info": {"title": f"{r['name']} 的登录码", "text": "只发给本人。", "copy": r["code"], "btn": "复制", "del": {"label": "按住换一个新的", "act": "code_new", "arg": {"role": r["id"]}}}} if r["code"] else {})})
    return {"title": "登录码", "back": "phone", "help": "拿到登录码就能登录那个人的小手机，只发给本人。\n换了新的，旧的马上不能用，要把新的发给 TA。", "groups": [{"t": "", "rows": rows}] if rows else [], "find": "找人" if len(rows) > 8 else "",
            "empty": "" if rows else "还没有角色。", **({"dock": {"t": f"给还没有的 {left} 个人生成", "act": "codes_all", "arg": {}}} if left else {})}


def do_phone_on(f):
    from changri.core import extensions, outage, phoneserver
    on = f["v"] == "1"
    outage.phone_set_by_admin()
    set_config("phone_enabled", "1" if on else "0")
    if extensions.is_enabled("phone") != on:                  # 「功能」里的小手机是同一个开关
        extensions.set_enabled("phone", on)
    msg = phoneserver.start()
    if on and "没能" in msg:
        set_config("phone_enabled", "0")
        extensions.set_enabled("phone", False)
        return False, msg
    return True, "开放了" if on else "关了，玩家现在打不开"


def do_phone_pause(f):
    set_config("phone_paused", "1" if f["v"] == "1" else "0")
    return True, "小手机暂停了，群里照常" if f["v"] == "1" else "恢复了，可以发了"


def do_phone_reopen(f):
    from changri.core import phoneserver
    with phoneserver._start_lock:
        phoneserver._stop_server()
        res = phoneserver.start()
    return "没能" not in res, res if "没能" in res else "重新打开了，玩家现在可以进了"


def do_phone_check(f):
    from changri.core import netcheck, phoneserver
    port = phoneserver.port()
    res = netcheck.probe_outside(port)
    res.update(port=port, ts=time.time())                     # 发复盘链接前也看这个结果（netcheck.cached_probe）
    set_config("phone_net_last", json.dumps(res, ensure_ascii=False))
    return True, {"ok": "查过了，玩家能打开", "unreachable": "这次没查成，看上面怎么办"}.get(res["state"], "玩家可能打不开，看上面怎么办")


def do_phone_play(f):
    from changri.core import extensions
    if f["k"] not in extensions.PHONE_FEATURES:
        return False, "没有这个玩法"
    set_config(f"ext:{f['k']}", "1" if f["v"] == "1" else "0")
    return True, "打开了，马上生效" if f["v"] == "1" else "关了"


def do_phone_set(f):
    from changri.core import phonebgm
    from changri.phone.themes import PHONE_COPY, PHONE_THEMES
    k, v = f["key"], f["v"].strip()
    if k in ("visual", "copy") and v in (PHONE_THEMES if k == "visual" else PHONE_COPY):
        set_config("phone_theme_config", json.dumps({"visual": "modern", "copy": "modern", **_json("phone_theme_config"), k: v}, ensure_ascii=False))
    elif k == "bgm" and phonebgm.set_track(v):
        phonebgm.prefetch()
    elif k in ("moment_daily_posts", "game_daily_attempts"):
        lo = 1 if k == "game_daily_attempts" else 0
        if not v.isdigit() or int(v) < lo:
            return False, f"写 {lo} 或更大的整数"
        set_config(k, str(int(v)))
    else:
        return False, "没有这个选项"
    return True, "改好了"


def do_code_new(f):
    from changri.core import phonecodes, roles
    if not roles.get_role(int(f["role"])):
        return False, "没有这个人"
    phonecodes.reset(int(f["role"]))
    return True, "换好了，旧的不能用了，记得把新的发给 TA"


def do_codes_all(f):
    from changri.core import phonecodes
    return True, f"给 {phonecodes.generate_all()} 个人生成了"


ACTS = {k[3:]: v for k, v in list(globals().items()) if k.startswith("do_")}
