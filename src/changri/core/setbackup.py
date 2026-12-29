"""备份设置（内容这一半）：把一个机器人的个性化设置收成一份普通的数据，也能对比、恢复。存到哪、怎么加密在 core/cloudbackup.py。

规矩（作者 2026-12-24 定）：只存设置，不存玩家的角色、聊天内容、背包和抽取次数。
- 两种恢复办法：swap = 整块换成备份里的（骰子台词、叫法、短信种类、功能设置）；
  merge = 按名字对：同名的换成备份里的，没有的加上，多出来的留着不删（道具、地点、奖励……玩家手里可能正拿着）。
- 道具、池子在这里都用名字认，不用编号：两台机器人的编号对不上。
- 「谁能用」里记的是角色编号，换了机器、换了季就不是那个人了：不敢照搬，先把那一种停用，让管理员重新选人。
- 文件可能是别人给的：只认得出名字的块、认得出名字的设置，一律走各处原来的保存函数再检查一遍。
"""
from __future__ import annotations

from contextlib import contextmanager, nullcontext
import hashlib
import json
import logging
import re
import time

from .db import current_bot, get_config, get_conn, list_bot_ids, set_config, use_bot

log = logging.getLogger(__name__)
APP = "changri-settings"
FORMAT = 1
MAX_BYTES = 4 * 1024 * 1024          # 解开以后最大多少
MAX_ROWS = 3000                      # 一块里最多多少样
MAX_BOTS = 30

# (代号, 给管理员看的名字, 恢复办法)。顺序就是恢复的顺序：后面的会用到前面的（池子里放的是道具）
SECTIONS = [
    ("settings", "功能设置", "swap"),
    ("dice", "个性化骰子的台词和表情", "swap"),
    ("words", "叫法、约会和电话的小类", "swap"),
    ("sms", "短信种类", "swap"),
    ("reply", "自定义回复", "merge"),
    ("decks", "牌堆", "merge"),
    ("items", "属性、道具、商城、兑换、合成", "merge"),
    ("places", "地点", "merge"),
    ("gifts", "礼品店", "merge"),
    ("gacha", "抽取池", "merge"),
    ("rewards", "结戏奖励", "merge"),
    ("groups", "公告群、后台群、戏群是哪个", "swap"),
]
LABELS = {k: v for k, v, _ in SECTIONS}
MODE = {k: m for k, _, m in SECTIONS}

# 不进备份的设置：跟人、跟这台机器有关的，跟着季度自己变的，还有会把消息发到别处去的
SKIP = {"contact_qq", "error_report_url", "usage_report", "season_share_qq", "runlog_share", "lovemail_enabled"}
SKIP_PREFIX = ("announce_on_",)
# 不在「功能」那张表里、但也是管理员自己调的：键 → (名字, 默认值, 认不认得)
_01 = re.compile(r"[01]")
EXTRA = {
    "trpg_log_skip_brackets": ("跑团日志：括号里的话不记", "1", _01), "trpg_log_skip_cmds": ("跑团日志：指令不记", "0", _01),
    "trpg_log_skip_prefixes": ("跑团日志：这些开头的不记", None, None),
    "qqdown_phone_fallback": ("小号掉线时自动切到小手机", None, _01), "qq_backfill_enabled": ("合并转发补录", "1", _01),
    "qqlink_alert_secs": ("小号掉线多久提醒", None, re.compile(r"\d{2,4}")), "qqlink_room_name": ("房间群名的样子", "auto", None),
    "qqlink_free_name": ("备用群平时的名字", None, None),
}
JSON_LISTS = {"blocklist_extra": "自己加的违禁词", "blocklist_off": "停用的违禁词"}
GROUP_KEYS = {"announce_group": "公告群", "backstage_group": "后台群", "stage_group": "戏群", "water_group": "水群"}


class BadPack(ValueError):
    """文件不对；文字直接给管理员看。"""


def _int(v, lo: int, hi: int, d: int) -> int:
    try:
        return min(hi, max(lo, int(v)))
    except (TypeError, ValueError):
        return d


def _s(v, n: int = 4000) -> str:
    return str(v if v is not None else "")[:n]


def _rows(v) -> list[dict]:
    return [x for x in v if isinstance(x, dict)][:MAX_ROWS] if isinstance(v, list) else []


def machine() -> str:
    """这台机器的记号（不是实例编号本身）：恢复「谁能用」时看是不是还在同一台上。"""
    from .usage import install_id
    return hashlib.sha256(("setbackup:" + install_id()).encode()).hexdigest()[:12]


# ---------- 功能 ----------

def _switches() -> dict[str, str]:
    from . import extensions as ext
    names = {"moments": "朋友圈", "masquerade": "舞会", "games": "小游戏", "chatroom": "聊天室", "groupchat": "群聊", "dailyquote": "每日一句"}
    return {**{e["id"]: e["name"] for e in ext.OFFICIAL}, **{k: "小手机的" + names.get(k, k) for k in ext.PHONE_FEATURES}}


def _fields() -> dict[str, tuple[str, str]]:
    from changri.admin.common import HIDDEN_FIELDS, SETTINGS
    return {k: v for k, v in SETTINGS.items() if k not in SKIP and k not in HIDDEN_FIELDS and not k.startswith(SKIP_PREFIX)}


def _get_settings() -> dict:
    from . import extensions as ext, storycal
    keys = {k: get_config(k, d) for k, (_l, d) in _fields().items()}
    for k, (_l, d, _p) in EXTRA.items():
        v = get_config(k, "\0")
        if v != "\0" or d is not None:
            keys[k] = d if v == "\0" else v
    for k in JSON_LISTS:
        keys[k] = get_config(k, "") or "[]"
    on = {k: int(ext.is_enabled(k)) for k in _switches() if not (k == "phone" and get_config("qqdown_phone_auto", "0") == "1")}
    try:
        theme = json.loads(get_config("phone_theme_config", "") or "{}")
    except ValueError:
        theme = {}
    return {"keys": keys, "on": on, "phone_theme": {k: _s(theme.get(k), 40) for k in ("visual", "copy") if isinstance(theme, dict) and theme.get(k)},
            "era": storycal.era(), "stages": {str(d): storycal.span_text(d) for d in sorted(storycal.stages())}}


def _flat_settings(d: dict) -> dict:
    f, sw = _fields(), _switches()
    keys = d.get("keys") if isinstance(d.get("keys"), dict) else {}
    out = {"k:" + k: (f[k][0].split("（")[0] if k in f else EXTRA[k][0] if k in EXTRA else JSON_LISTS[k], _s(v).strip())
           for k, v in keys.items() if k in f or k in EXTRA or k in JSON_LISTS}
    on = d.get("on") if isinstance(d.get("on"), dict) else {}
    out |= {"x:" + k: (f"「{sw[k]}」开没开", "1" if v else "0") for k, v in on.items() if k in sw}
    if d.get("phone_theme"):
        out["theme"] = ("小手机的外观", json.dumps(d["phone_theme"], sort_keys=True))
    if d.get("stages") or d.get("era"):
        out["story"] = ("故事里的日期", json.dumps([d.get("era"), d.get("stages")], ensure_ascii=False, sort_keys=True))
    return out


def _put_settings(d: dict, same: bool) -> list[str]:
    from changri.admin.common import field_view
    from . import extensions as ext, storycal
    bad = []
    keys = d.get("keys") if isinstance(d.get("keys"), dict) else {}
    from .seasonwork import current_key, extra_keys
    if current_key() or extra_keys():
        keys = keys.copy()
        keys.pop("room_notify_max", None)
    for k, (label, default) in _fields().items():
        if k not in keys:
            continue
        v = _s(keys[k]).strip()
        f = field_view(k, label, default, default)
        if f["kind"] == "bool":
            v = "0" if v in ("", "0") else "1"
        elif (f["kind"] == "number" and not re.fullmatch(r"-?\d{0,9}", v)) or (f["kind"] == "choice" and v not in dict(f["options"])):
            bad.append(f"「{f['label']}」在备份里的写法不对，没有改。")
            continue
        set_config(k, v)
    for k, (label, _d, pat) in EXTRA.items():
        if k in keys and (pat is None or pat.fullmatch(_s(keys[k]))):
            set_config(k, _s(keys[k]))
    for k in JSON_LISTS:
        try:
            v = json.loads(_s(keys.get(k, ""), 200_000) or "null")
        except ValueError:
            v = None
        if isinstance(v, list):
            set_config(k, json.dumps([x[:40] for x in v if isinstance(x, str) and len(x.strip()) > 1][:MAX_ROWS], ensure_ascii=False))
    sw, on = _switches(), d.get("on") if isinstance(d.get("on"), dict) else {}
    for k, v in on.items():
        if k in sw and ext.is_enabled(k) != bool(v):
            ext.set_enabled(k, bool(v))
            if k == "phone":                           # 和「小手机」页的开关是同一个；网页由 plugins/botsync 几秒内跟着开关
                from . import outage
                outage.phone_set_by_admin()
                set_config("phone_enabled", "1" if v else "0")
    th = d.get("phone_theme")
    if isinstance(th, dict) and th:
        set_config("phone_theme_config", json.dumps({k: _s(th.get(k) or "modern", 40) for k in ("visual", "copy")}, ensure_ascii=False))
    st = d.get("stages")
    if isinstance(st, dict):
        errs = storycal.save(_s(d.get("era"), 20), {int(k): _s(v, 60) for k, v in st.items() if str(k).isdigit() and len(str(k)) < 4})
        bad += [f"故事里的日期没有恢复：{e}" for e in errs[:1]]
    return bad


# ---------- 骰子 ----------

def _get_dice() -> dict:
    from . import dice, dicecard
    return {"lines": dice.custom_lines(), "marks": dicecard.custom_marks()}


def _dice_labels() -> dict[str, str]:
    from . import dice
    return {f"{pool}.{key}": f"{title} · {label}" for title, pool, keys in dice.LINE_GROUPS for key, label in keys}


def _flat_dice(d: dict) -> dict:
    lb = _dice_labels()
    lines, marks = d.get("lines"), d.get("marks")
    return {**{"l:" + k: (lb[k], json.dumps(v, ensure_ascii=False)) for k, v in (lines if isinstance(lines, dict) else {}).items() if k in lb},
            **{"m:" + k: (f"{k}的表情", _s(v, 40)) for k, v in (marks if isinstance(marks, dict) else {}).items()}}


def _put_dice(d: dict, same: bool) -> list[str]:
    from changri.features.dice.admin import LINE_MAX, LINES_MAX
    from . import dice, dicecard
    lines, marks = d.get("lines"), d.get("marks")
    dice.save_custom_lines({k: [t for t in (" ".join(_s(x, 400).split())[:LINE_MAX] for x in v) if t][:LINES_MAX]
                            for k, v in (lines if isinstance(lines, dict) else {}).items() if isinstance(v, list)})
    dicecard.save_custom_marks({k: _s(v, 40) for k, v in (marks if isinstance(marks, dict) else {}).items()})
    return []


# ---------- 叫法、小类、短信种类 ----------

def _get_words() -> dict:
    from . import datekinds, terms
    return {"words": terms.custom(), "kinds": {k: {x: datekinds.state(k)[x] for x in ("base", "items")} for k in datekinds.KEYS}}


def _flat_kind(kind: str, g: dict, base: str) -> dict:
    g = g if isinstance(g, dict) else {}
    show = lambda x: json.dumps({k: v for k, v in x.items() if k not in ("id", "name")}, ensure_ascii=False, sort_keys=True)
    out = {f"{kind}:": (base, show(g["base"]))} if isinstance(g.get("base"), dict) else {}
    return out | {f"{kind}:{x.get('name')}": (f"「{x.get('name')}」", show(x)) for x in _rows(g.get("items"))}


def _flat_words(d: dict) -> dict:
    words, kinds = d.get("words"), d.get("kinds")
    out = {"w:" + k: (f"「{k}」的叫法", _s(v, 20)) for k, v in (words if isinstance(words, dict) else {}).items()}
    for k, g in (kinds if isinstance(kinds, dict) else {}).items():
        out |= _flat_kind(k, g, f"默认的{k}")
    return out


def _safe_roles(g: dict, same: bool, notes: list[str], base: str, where: str) -> dict:
    """「谁能用」里的人不在了，或者根本是另一台机器的编号：去掉名单、先停用，不能悄悄变成谁都能用。"""
    with get_conn() as c:
        have = {r[0] for r in c.execute("SELECT id FROM roles")}
    out = {"base": dict(g["base"]) if isinstance(g.get("base"), dict) else {}, "items": [dict(x) for x in _rows(g.get("items"))]}
    for i, x in enumerate([out["base"], *out["items"]]):
        lim = x.get("lim") if isinstance(x.get("lim"), dict) else {}
        ids = lim.get("roles")
        if not ids or (same and isinstance(ids, list) and set(ids) <= have):
            continue
        x["lim"], x["use"] = {k: v for k, v in lim.items() if k != "roles"}, 0
        notes.append(f"「{_s(x.get('name'), 20) if i else base}」原来只有选中的几个人能用，那几个人现在对不上了，所以先停用。到「{where}」重新选人，再打开。")
    return out


def _put_words(d: dict, same: bool) -> list[str]:
    from . import datekinds, terms
    notes: list[str] = []
    kinds = d.get("kinds") if isinstance(d.get("kinds"), dict) else {}
    words = d.get("words") if isinstance(d.get("words"), dict) else {}
    new = {k: _safe_roles(kinds.get(k) if isinstance(kinds.get(k), dict) else {}, same, notes, f"默认的{k}", "叫法") for k in datekinds.KEYS}
    why = datekinds.replace_all(new, {k: _s(v, 20) for k, v in words.items() if k in terms.WORDS})
    return [f"叫法没有恢复：{why}"] if why else notes


def _get_sms() -> dict:
    from . import smskinds
    st = smskinds.state()
    return {"base": st["base"], "items": st["items"]}


def _flat_sms(d: dict) -> dict:
    return _flat_kind("短信", d, "默认的短信")


def _put_sms(d: dict, same: bool) -> list[str]:
    from . import smskinds
    notes: list[str] = []
    why = smskinds.replace_all(_safe_roles(d, same, notes, "短信", "短信种类"))
    return [f"短信种类没有恢复：{why}"] if why else notes


# ---------- 自定义回复、牌堆 ----------

_REPLY = ("name", "mode", "words", "who", "place", "cooldown", "send_mode", "enabled")


def _get_reply() -> list:
    from . import autoreply
    return [{**{k: r[k] for k in _REPLY}, "replies": r["reply_list"]} for r in autoreply.list_rules()]


def _reply_key(r: dict) -> str:
    return _s(r.get("name")).strip() or _s(r.get("words")).strip()


def _flat_reply(d: list) -> dict:
    return {_reply_key(r): (f"「{_reply_key(r).splitlines()[0][:20]}」", json.dumps({k: r.get(k) for k in (*_REPLY, "replies")}, ensure_ascii=False)) for r in _rows(d) if _reply_key(r)}


def _put_reply(d: list, same: bool) -> list[str]:
    from . import autoreply
    bad = []
    for r in _rows(d)[:autoreply.MAX_RULES]:
        key = _reply_key(r)
        old = next((x["id"] for x in autoreply.list_rules() if _reply_key(x) == key), None)
        data = {**{k: _s(r.get(k)) for k in ("name", "mode", "words", "who", "place", "send_mode")}, "cooldown": _int(r.get("cooldown"), 0, 86400, 0),
                "replies": [_s(x, 5000) for x in r["replies"]] if isinstance(r.get("replies"), list) else []}
        ok, why = autoreply.save_rule(data, old)
        if not ok:
            bad.append(f"自定义回复「{key[:20]}」没有恢复：{why}")
            continue
        rid = old or autoreply.list_rules()[-1]["id"]
        autoreply.set_enabled(rid, bool(r.get("enabled", 1)))
    return bad


def _get_decks() -> list:
    from . import decks
    return [{"title": f["title"], "raw": f["raw"]} for f in reversed(decks.files(None))]


def _flat_decks(d: list) -> dict:
    return {_s(x.get("title"), 30): (f"「{_s(x.get('title'), 30)}」", _s(x.get("raw"), MAX_BYTES)) for x in _rows(d)}


def _put_decks(d: list, same: bool) -> list[str]:
    from . import decks
    have, bad = {f["title"]: f for f in decks.files(None)}, []
    for x in _rows(d):
        t = _s(x.get("title"), 30)
        if t in have and have[t]["raw"] == x.get("raw"):
            continue
        ok, why, _ = decks.save(None, _s(x.get("raw"), MAX_BYTES), have[t]["id"] if t in have else 0, t)
        if not ok:
            bad.append(f"牌堆「{t}」没有恢复：{why}")
    return bad


# ---------- 道具、地点、礼品店、抽取池、奖励 ----------

def _get_items() -> dict:
    from . import rpg
    shop = {x["item_code"]: x for x in rpg.listings()}
    items = []
    for x in rpg.items():
        try:
            eff = json.loads(x["attr_effects"] or "{}")
        except ValueError:
            eff = {}
        s = shop.get(x["code"])
        items.append({"code": x["code"], "name": x["name"], "kind": x["kind"], "desc": x["description"], "effects": eff, "uses": x["max_uses"], "give": x["can_give"],
                      **({"price": s["price"], "cur": s["currency_name"]} if s else {})})
    return {"attrs": [{k: a[k] for k in ("name", "min_value", "max_value", "default_value", "description")} for a in rpg.attr_defs()], "items": items,
            "ex": [{"from": x["from_name"], "from_n": x["from_n"], "to": x["to_name"], "to_n": x["to_n"], "on": x["enabled"]} for x in rpg.exchanges()],
            "mix": [{"name": r["name"], "out": r["out_name"], "n": r["out_n"], "on": r["enabled"], "mats": [[m["name"], m["n"]] for m in r["mats"]]} for r in rpg.recipes()]}


def _flat_items(d: dict) -> dict:
    j = lambda x, *no: json.dumps({k: v for k, v in x.items() if k not in no}, ensure_ascii=False, sort_keys=True)
    return {**{"a:" + _s(a.get("name")): (f"属性「{_s(a.get('name'), 12)}」", j(a)) for a in _rows(d.get("attrs"))},
            **{"i:" + _s(x.get("name")): (f"「{_s(x.get('name'), 40)}」", j(x, "code")) for x in _rows(d.get("items"))},
            **{f"e:{x.get('from')}>{x.get('to')}": (f"「{_s(x.get('from'), 40)}」换「{_s(x.get('to'), 40)}」", j(x)) for x in _rows(d.get("ex"))},
            **{"m:" + _s(x.get("name")): (f"合成「{_s(x.get('name'), 20)}」", j(x)) for x in _rows(d.get("mix"))}}


def _put_items(d: dict, same: bool) -> list[str]:
    from . import rpg, specials
    bad = []
    for a in _rows(d.get("attrs")):
        ok, why = rpg.save_attr_def(_s(a.get("name"), 12), a.get("min_value"), a.get("max_value"), a.get("default_value") or 0, _s(a.get("description")))
        if not ok:
            bad.append(f"属性「{_s(a.get('name'), 12)}」没有恢复：{why}")
    items = _rows(d.get("items"))
    for x in sorted(items, key=lambda x: x.get("kind") != "currency"):
        name, code = _s(x.get("name"), 60).strip(), _s(x.get("code"), 32).strip().upper()
        by_code, by_name = rpg.find_item(code) if code else None, rpg.find_item(name) if name else None
        if code in specials.CODES:                              # 系统自带的特殊道具：名字能改，编号固定
            use = code
        else:
            use = by_name["code"] if by_name else "" if by_code else code
        eff = x.get("effects") if isinstance(x.get("effects"), dict) else {}
        ok, why = rpg.save_item(use, name, _s(x.get("kind") or "item", 10), _s(x.get("desc")), {_s(k, 12): _int(v, -10**6, 10**6, 0) for k, v in eff.items()}, _int(x.get("uses"), -1, 9999, -1), bool(x.get("give", 1)))
        if not ok:
            bad.append(f"道具「{name}」没有恢复：{why}")
    for x in items:
        if x.get("price"):
            ok, why = rpg.set_listing(_s(x.get("name"), 60), _int(x["price"], 1, 10**9, 1), _s(x.get("cur"), 60))
            if not ok:
                bad.append(f"「{_s(x.get('name'), 40)}」没有上架：{why}")
    for x in _rows(d.get("ex")):
        old = next((e["id"] for e in rpg.exchanges() if (e["from_name"], e["to_name"]) == (x.get("from"), x.get("to"))), None)
        ok, why = rpg.save_exchange(_s(x.get("from"), 60), x.get("from_n"), _s(x.get("to"), 60), x.get("to_n"), bool(x.get("on", 1)), old)
        if not ok:
            bad.append(f"「{_s(x.get('from'), 40)}」换「{_s(x.get('to'), 40)}」没有恢复：{why}")
    for x in _rows(d.get("mix")):
        name = _s(x.get("name"), 20).strip()
        old = [r["id"] for r in rpg.recipes() if r["name"] == name]
        mats = [(_s(m[0], 60), m[1]) for m in x.get("mats") or [] if isinstance(m, list) and len(m) == 2] if isinstance(x.get("mats"), list) else []
        miss = next((m for m, _n in mats if not rpg.find_item(m)), "")
        ok, why = (False, f"缺「{miss}」这样材料。") if miss else rpg.save_recipe(name, mats, _s(x.get("out"), 60), x.get("n"))      # 先存新的，成了才删旧的
        if not ok:
            bad.append(f"合成「{name}」没有恢复：{why}")
            continue
        for rid in old:
            rpg.delete_recipe(rid)
        with get_conn() as c:
            c.execute("UPDATE rpg_recipes SET enabled=? WHERE name=?", (int(bool(x.get("on", 1))), name))
    return bad


def _get_places() -> list:
    from . import rpg
    return [{"name": p["name"], "desc": p["description"], "lock": p["locked"]} for p in rpg.places()]


def _flat_named(d: list) -> dict:
    return {_s(x.get("name")): (f"「{_s(x.get('name'), 40)}」", json.dumps(x, ensure_ascii=False, sort_keys=True)) for x in _rows(d)}


def _put_places(d: list, same: bool) -> list[str]:
    from . import rpg
    bad = []
    have = {p["name"].lower(): p["id"] for p in rpg.places()}
    for x in _rows(d):
        name = " ".join(_s(x.get("name"), 60).split())
        ok, why = rpg.save_place(name, _s(x.get("desc")), bool(x.get("lock")), have.get(name.lower()))
        if not ok:
            bad.append(f"地点「{name}」没有恢复：{why}")
    return bad


def _get_gifts() -> list:
    from . import gifts
    return [{"name": x["name"], "note": x["note"]} for x in gifts.items()]


def _put_gifts(d: list, same: bool) -> list[str]:
    from . import gifts
    bad, have = [], {x["name"]: x["id"] for x in gifts.items()}
    for x in _rows(d):
        name = _s(x.get("name"), 60).strip()
        if name in have:
            with get_conn() as c:
                c.execute("UPDATE gift_shop SET note=? WHERE id=?", (_s(x.get("note"), 100).strip(), have[name]))
            continue
        ok, why = gifts.add(name, _s(x.get("note"), 100))
        if not ok:
            bad.append(f"礼物「{name}」没有恢复：{why}")
    return bad


def _get_gacha() -> list:
    from . import gacha
    return [{"name": p["name"], "note": p["note"], "pity": p["pity_n"], "on": p["enabled"], "mode": p["mode"],
             "prizes": [[z["name"], z["n"], z["weight"], z["rare"], z["stock"]] for z in p["prizes"]]} for p in gacha.pools()]


def _put_gacha(d: list, same: bool) -> list[str]:
    from . import gacha, rpg
    bad = []
    for p in _rows(d):
        name = _s(p.get("name"), 40).strip()
        mode = p.get("mode") if p.get("mode") in gacha.MODES else "weight"
        old = next((x["id"] for x in gacha.pools() if x["name"].lower() == name.lower()), None)
        rows = []
        for z in p.get("prizes") or [] if isinstance(p.get("prizes"), list) else []:
            it = rpg.find_item(_s(z[0], 60)) if isinstance(z, list) and len(z) == 5 else None
            w = gacha._pct(z[2]) if it else None
            if it and w is not None:
                rows.append((it["code"], _int(z[1], 1, 9999, 1), w, int(bool(z[3])), _int(z[4], 0, 10**6, 0)))
            else:
                bad.append(f"抽取池「{name}」少了一样奖品" + (f"「{_s(z[0], 40)}」" if isinstance(z, list) and z else "") + "：道具里没有它。先恢复道具，再恢复一次抽取池。")
        ok, why = gacha.save_pool(name, _s(p.get("note"), 200), _int(p.get("pity"), 0, 9999, 0), bool(p.get("on", 1)), old, mode)
        if not ok:
            bad.append(f"抽取池「{name}」没有恢复：{why}")
            continue
        with get_conn() as c:
            pid = c.execute("SELECT id FROM gacha_pools WHERE name=? COLLATE NOCASE", (name,)).fetchone()[0]
            c.execute("DELETE FROM gacha_prizes WHERE pool_id=?", (pid,))
            c.executemany("INSERT INTO gacha_prizes(pool_id, item_code, n, weight, rare, stock) VALUES(?,?,?,?,?,?)", [(pid, *r) for r in rows])
    return bad


def _ref_name(kind: str, ref: str) -> str:
    from . import gacha, rpg
    if kind == "gacha":
        p = None if gacha.is_common(ref) else gacha.find_pool(ref)[0]
        return p["name"] if p else ref
    it = rpg.find_item(ref) if kind == "item" else None
    return it["name"] if it else ref


def _get_rewards() -> list:
    from . import rewards
    return [{"name": r["name"], "on": r["enabled"], "kinds": r["kind_list"], "conds": r["conds"], "draws": r["pool_draws"],
             "fixed": [{**f, "ref": _ref_name(f.get("type", "item"), f["ref"])} for f in r["fixed"]],
             "pool": [{**f, "ref": _ref_name("item", f["ref"])} for f in r["pool"]]} for r in rewards.rules()]


def _put_rewards(d: list, same: bool) -> list[str]:
    from . import gacha, rewards, rooms, rpg
    bad = []
    for r in _rows(d):
        name, miss, fixed, pool = _s(r.get("name"), 60).strip(), "", [], []
        for f in _rows(r.get("fixed")):
            t, ref, n = f.get("type"), _s(f.get("ref"), 60), _int(f.get("n"), -10**6, 10**6, 1)
            if t == "attr":
                ok = any(a["name"] == ref for a in rpg.attr_defs())
            elif t == "gacha":
                p = None if gacha.is_common(ref) else gacha.find_pool(ref)[0]
                ok = gacha.is_common(ref) or p
                ref, n = str(p["id"]) if p else ref, max(1, n)
            else:
                t, it = "item", rpg.find_item(ref)
                ok, n = it, max(1, n)
                ref = it["code"] if it else ref
            if not ok:
                miss = ref
            fixed.append({"type": t, "ref": ref, "n": n, "p": _int(f.get("p"), 0, 100, 100)})
        for f in _rows(r.get("pool")):
            it = rpg.find_item(_s(f.get("ref"), 60))
            miss = miss if it else _s(f.get("ref"), 60)
            pool.append({"ref": it["code"] if it else "", "n": _int(f.get("n"), 1, 9999, 1), "stock": _int(f.get("stock"), 0, 10**6, 0), "p": _int(f.get("p"), 0, 100, 100)})
        if miss:
            bad.append(f"结戏奖励「{name}」没有恢复：里面的「{miss}」现在没有。先恢复道具和抽取池，再恢复一次。")
            continue
        conds = {}
        for k, v in (r.get("conds") if isinstance(r.get("conds"), dict) else {}).items():
            if k in {m[0] for m in rewards.METRICS} and isinstance(v, list) and len(v) == 2:
                conds[k] = [None if x is None else _int(x, 0, 10**7, 0) for x in v]
        kinds = [k for k in r.get("kinds") or [] if isinstance(k, str)] if isinstance(r.get("kinds"), list) else []
        old = next((x["id"] for x in rewards.rules() if x["name"] == name), None)
        ok, why = rewards.save_rule(old, name, kinds or list(rooms.KINDS), conds, fixed, pool, _int(r.get("draws"), 1, 99, 1), bool(r.get("on", 1)))
        if not ok:
            bad.append(f"结戏奖励「{name}」没有恢复：{why}")
    return bad


# ---------- 哪个群是公告群 ----------

def _get_groups() -> dict:
    return {k: v for k in GROUP_KEYS if (v := get_config(k, "")).startswith(current_bot() + "|")}


def _flat_groups(d: dict) -> dict:
    return {k: (GROUP_KEYS[k], _s(v)) for k, v in d.items() if k in GROUP_KEYS}


def _put_groups(d: dict, same: bool) -> list[str]:
    from . import db
    occupied = set()
    notes = []
    if hasattr(db, "workspace_key"):
        from . import seasonstore
        owner, active = current_bot(), db.workspace_key()
        for target in [owner] + [f"{owner}:{key}" for key in seasonstore.list_keys()]:
            if target != active:
                with _target(target):
                    occupied.update(_get_groups().values())
    for k in GROUP_KEYS:
        v = _s(d.get(k), 200)
        if v.startswith(current_bot() + "|"):                 # 群的记号跟着机器人走，换一个机器人就不认得了；现在另设了、备份里没有的不动
            if v in occupied:
                notes.append(f"{GROUP_KEYS[k]}已用于其他季度，保留了当前设置。请核对两个季度的群。")
                continue
            set_config(k, v)
    return notes


_GET = {"settings": _get_settings, "dice": _get_dice, "words": _get_words, "sms": _get_sms, "reply": _get_reply, "decks": _get_decks, "items": _get_items,
        "places": _get_places, "gifts": _get_gifts, "gacha": _get_gacha, "rewards": _get_rewards, "groups": _get_groups}
_FLAT = {"settings": _flat_settings, "dice": _flat_dice, "words": _flat_words, "sms": _flat_sms, "reply": _flat_reply, "decks": _flat_decks, "items": _flat_items,
         "places": _flat_named, "gifts": _flat_named, "gacha": _flat_named, "rewards": _flat_named, "groups": _flat_groups}
_PUT = {"settings": _put_settings, "dice": _put_dice, "words": _put_words, "sms": _put_sms, "reply": _put_reply, "decks": _put_decks, "items": _put_items,
        "places": _put_places, "gifts": _put_gifts, "gacha": _put_gacha, "rewards": _put_rewards, "groups": _put_groups}


# ---------- 打包 ----------

def collect(sections=None) -> dict:
    """现在这个机器人的设置。"""
    return {k: _GET[k]() for k, _l, _m in SECTIONS if sections is None or k in sections}


def original_scope():
    """单季版本也能读老备份。整机操作不能继承收尾时所选的新增季度。"""
    from . import db
    if not hasattr(db, "workspace_key"):
        return nullcontext()
    from . import seasonstore
    return seasonstore.original()


@contextmanager
def _target(target: str):
    owner, _, key = target.partition(":")
    with original_scope(), use_bot(owner):
        if key:
            from . import seasonstore
            with seasonstore.use_store(key):
                yield
        else:
            yield


def targets() -> list[dict]:
    """原库沿用旧编号。新增季度用官骰编号和稳定的目录编号定位，改名不影响恢复。"""
    from . import botconf, db
    names = {a["app_id"]: a["note"] for a in botconf.list_accounts()}
    out = []
    for b in list_bot_ids(False):
        if not b:
            continue
        name = names.get(b) or f"机器人 {b[-4:]}"
        keys = []
        if hasattr(db, "workspace_key"):
            from . import seasonstore
            with _target(b):
                keys = seasonstore.list_keys()
        for n, target in enumerate([b] + [f"{b}:{k}" for k in keys]):
            label = name
            if keys:
                with _target(target), get_conn() as c:
                    row = c.execute("SELECT name FROM seasons ORDER BY status='running' DESC, "
                                    "status='ended' DESC, ended_ts DESC, id DESC LIMIT 1").fetchone()
                label += " · " + (row[0] if row else f"季度 {n + 1}")
            out.append({"id": target, "name": label})
    return out


def pack(bots: dict[str, list[str] | None] | None = None, now: float | None = None) -> dict:
    """按季度收集；只开一季时保持原格式。"""
    from . import errlog
    out = []
    for item in targets():
        b = item["id"]
        if bots is None or b in bots:
            with _target(b):
                out.append({**item, "s": collect(None if bots is None else bots[b])})
    multi = any(":" in b["id"] for b in out)
    if multi and len(out) > MAX_BOTS:
        raise BadPack("季度太多，设置备份无法完整保存，请先做完整备份。")
    return {"app": APP, "v": 2 if multi else FORMAT, "made": int(now or time.time()), "version": errlog._version(), "machine": machine(), "bots": out}


def dump(p: dict) -> bytes:
    return json.dumps(p, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()


def content_hash(p: dict, extra: bytes = b"") -> str:
    """内容有没有变（不看什么时候存的、哪个版本存的）。"""
    return hashlib.sha256(dump({"bots": p["bots"]}) + b"\0" + extra).hexdigest()


def load(raw: bytes) -> dict:
    """读一份备份，认不出来抛 BadPack（文字直接给管理员看）。"""
    if len(raw) > MAX_BYTES:
        raise BadPack("这个文件太大了，不像是备份设置存出来的。换成「存到自己电脑」下载的那个文件。")
    try:
        p = json.loads(raw.decode("utf-8-sig"))
    except (ValueError, UnicodeDecodeError, RecursionError):
        p = None
    if not isinstance(p, dict) or p.get("app") != APP or not isinstance(p.get("bots"), list):
        raise BadPack("这不是备份设置的文件，或者文件坏了。请选「存到自己电脑」下载的那个文件。")
    version = _int(p.get("v"), 0, 10**6, 0)
    if version > 2:
        raise BadPack("这份备份是更新的长日bot 存的，现在这个版本读不了。先把长日bot 更新到最新，再来恢复。")
    pattern = r"\d{4,20}"
    if version == 2:
        pattern += r"(?::[a-f0-9]{32})?"
        if len(p["bots"]) > MAX_BOTS:
            raise BadPack("这份备份包含的季度太多，请改用完整备份。")
    bots = []
    for b in p["bots"][:MAX_BOTS]:
        if isinstance(b, dict) and re.fullmatch(pattern, _s(b.get("id"))) and isinstance(b.get("s"), dict) and b["id"] not in [x["id"] for x in bots]:
            s = {k: v for k, v in b["s"].items() if k in _GET and isinstance(v, dict if k in ("settings", "dice", "words", "sms", "items", "groups") else list)}
            bots.append({"id": _s(b["id"]), "name": _s(b.get("name"), 64 if version == 2 else 30) or f"机器人 {_s(b['id'])[-4:]}", "s": s})
    return {"app": APP, "v": 2 if version == 2 else FORMAT, "made": _int(p.get("made"), 0, 2**40, 0), "version": _s(p.get("version"), 20), "machine": _s(p.get("machine"), 20), "bots": bots}


# ---------- 对比、恢复 ----------

def diff(bot_id: str, bot: dict) -> list[dict]:
    """备份里的跟现在的机器人哪里不一样，一块一行：[{id, label, mode, new, changed, only}]，都是给管理员看的名字。一样的、没东西的不列。"""
    out = []
    with _target(bot_id):
        for k, label, mode in SECTIONS:
            if k not in bot["s"] or (k == "groups" and bot["id"] != bot_id):
                continue
            try:
                a, b = _FLAT[k](bot["s"][k]), _FLAT[k](_GET[k]())
            except Exception:  # noqa: BLE001  文件里这一块坏了：不给恢复，别的照常
                log.warning("[备份设置] 「%s」这一块读不出来", label)
                continue
            new = [v[0] for x, v in a.items() if x not in b]
            changed = [v[0] for x, v in a.items() if x in b and b[x][1] != v[1]]
            only = [v[0] for x, v in b.items() if x not in a] if k not in ("settings", "groups") else []
            if new or changed or (only and mode == "swap"):
                out.append({"id": k, "label": label, "mode": mode, "new": new, "changed": changed, "only": only})
    return out


def apply(bot_id: str, bot: dict, sections: list[str], from_machine: str = "") -> list[str]:
    """恢复选中的几块。返回没恢复成的、要管理员自己动手的，一条一句。"""
    notes = []
    same = bool(from_machine) and from_machine == machine() and bot["id"] == bot_id
    with _target(bot_id):
        for k, label, _m in SECTIONS:
            if k not in sections or k not in bot["s"] or (k == "groups" and bot["id"] != bot_id):
                continue
            try:
                notes += _PUT[k](bot["s"][k], same)
            except Exception:  # noqa: BLE001  一块坏了不能让后面的都恢复不了
                log.exception("[备份设置] 恢复「%s」时出错", label)
                notes.append(f"「{label}」没有全部恢复：备份里这一块有读不懂的地方。别的不受影响，这一块要到它自己的页面检查一下。")
    return notes
