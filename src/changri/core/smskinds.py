"""短信的种类：默认的「短信」之外，管理员可以再加几种（「小纸条」），名字自己起，每种有自己的每天条数，等于多给的加量包。

规矩（作者 2026-12-22 定）：
- messages.kind 永远是「sms」，冷却、字数、开放时段、复盘、「第 N 次短信」都跟短信合在一起；每天条数各算各的。
- 每种新短信有三个自己的开关：chaos 会混乱（错字、送错人……）、drop 会掉到群里、tap 能被道具偷看（截信器、回音壁）。
  默认都关，也就是完全安全。打开了也只是「跟短信一样」：混乱短信、公开掉落本身没开，照样不会发生。默认的短信照原来的设置走，没有这三个开关。
- 默认的短信一直都在，不能删；可以停用。
- 每一种（默认的也算）都能加限定条件（core/limits.py，不加就是不限）：哪几天、几点到几点（现实里的钟点）、每人整季几条、谁能发。只管发的人，收的人不限。
- 每条短信把种类的编号和当时的名字记在自己身上（messages.sub_id / sub），之后改名、停用、删掉都不影响已经发出去的。
- 改掉、删掉的老名字留在 old 里：再拿它发会说清楚已经停用。收尾换季全部清空（core/season.wipe）。
"""
from __future__ import annotations

import json
import re
import threading
import time

from . import limits
from .db import workspace_key, get_config, get_conn, set_config

KEY = "sms_kinds"
MAX = 6                          # 最多加几种
KEEP_OLD = 40
MAX_N = 999                      # 每天最多几条
FLAGS = ("chaos", "drop", "tap")
LIMITS = ("days", "hours", "total", "roles")      # 能加哪几条限定（每天几条本来就要填，不算）
_cache: dict[str, tuple[float, dict]] = {}
_lock = threading.RLock()


def _empty() -> dict:
    return {"next": 1, "base": {"use": 1, "lim": {}}, "items": [], "old": []}


def _num(v) -> int:
    try:
        return min(MAX_N, max(1, int(v)))
    except (TypeError, ValueError):
        return 1


def _lim(x: dict) -> dict:
    return {k: v for k, v in limits.clean(x.get("lim")).items() if k in LIMITS}


def _clean(raw) -> dict:
    """存的内容坏了一部分也不能让短信整个发不了：认得的留下，认不得的当没有。"""
    out = _empty()
    if not isinstance(raw, dict):
        return out

    def rows(key):
        v = raw.get(key)
        return [x for x in v if isinstance(x, dict) and isinstance(x.get("id"), int) and x["id"] > 0 and str(x.get("name") or "").strip()] if isinstance(v, list) else []
    base = raw.get("base") if isinstance(raw.get("base"), dict) else {}
    out["base"] = {"use": 0 if base.get("use") == 0 else 1, "lim": _lim(base)}
    out["items"] = [{"id": x["id"], "name": str(x["name"]).strip(), "n": _num(x.get("n")), "use": 0 if x.get("use") == 0 else 1,
                     "lim": _lim(x), **{k: 1 if x.get(k) == 1 else 0 for k in FLAGS}} for x in rows("items")]
    out["old"] = [{"id": x["id"], "name": str(x["name"]).strip()} for x in rows("old")]
    top = max([x["id"] for x in out["items"] + out["old"]], default=0)
    out["next"] = max(top + 1, raw["next"] if isinstance(raw.get("next"), int) else 1)
    return out


def forget() -> None:
    with _lock:
        _cache.clear()


def state() -> dict:
    """现在的设置（只读，要改用 save）。"""
    import sqlite3
    bot, now = workspace_key(), time.monotonic()
    hit = _cache.get(bot)
    if hit and now - hit[0] < 1:
        return hit[1]
    try:
        raw = json.loads(get_config(KEY, "") or "{}")
    except ValueError:
        raw = {}
    except sqlite3.OperationalError:                 # 库还没建好：当没有，不缓存
        return _empty()
    st = _clean(raw)
    with _lock:
        _cache[bot] = (now, st)
    return st


def _store(st: dict) -> None:
    set_config(KEY, json.dumps(st, ensure_ascii=False))
    forget()


def items() -> list[dict]:
    return state()["items"]


def get(sub_id: int) -> dict | None:
    return next((x for x in items() if x["id"] == sub_id), None)


def name(sub_id: int) -> str:
    """这一种叫什么；默认的（0）和找不到的叫「短信」。"""
    return (get(sub_id) or {}).get("name", "短信") if sub_id else "短信"


def names(old: bool = True) -> list[str]:
    """现在的名字；old：连删掉、改掉的老名字一起。老名字后来给了约会、电话的，就不算短信的了。"""
    from . import terms
    st = state()
    live = [x["name"] for x in st["items"]]
    if not old or not st["old"]:
        return live
    used = set(terms.used_names())
    return live + [x["name"] for x in st["old"] if x["name"] not in used]


def find(name: str) -> tuple[int, str]:
    """玩家写的名字是哪一种：(编号, 空串)；已经删掉 / 改名的是 (0, 给玩家看的原因)；默认的短信是 (0, 空串)。"""
    hit = next((x for x in items() if x["name"] == name), None)
    if hit:
        return hit["id"], ""
    if name in names():
        return 0, f"「{name}」已经停用了。{_instead()}"
    return 0, ""


def allows(sub_id: int, flag: str) -> bool:
    """这条短信会不会混乱 / 掉到群里 / 被道具偷看。默认的短信总是「会」（开没开由原来的设置决定）；已经删掉的种类当安全的，不能删了以后反而泄出去。"""
    if not sub_id:
        return True
    x = get(sub_id)
    return bool(x and x[flag])


# ---------- 能不能用、还剩几条 ----------

def total_used(role_id: int, sub_id: int) -> int:
    """这个人这一季发过几条这一种；撤回的、对方拒收的不算。"""
    from . import messaging
    with get_conn() as c:
        return c.execute(f"SELECT COUNT(*) FROM messages WHERE from_role_id=? AND kind='sms' AND sub_id=? AND error NOT IN ('已撤回', '{messaging.REFUSED}', '{messaging.NOT_ALLOWED}')",
                         (role_id, sub_id)).fetchone()[0]


def _refuse(x: dict, role_id: int | None = None) -> str:
    """这一种现在为什么不能发，能发返回空串。给了 role_id 就连「谁能用」「每人整季几条」一起看。"""
    from . import season
    name, lim = x.get("name") or "短信", x["lim"]
    if not x["use"]:
        return f"「{name}」现在停用了。"
    why = limits.why(lim, name, day=season.current_day(), role_id=role_id)
    if why:
        return why
    if lim.get("hours") and not limits.in_hours(lim["hours"], time.strftime("%H:%M")):
        return f"「{name}」只有 {limits.hours_text(lim['hours'])} 能发，现在还没到时间。"
    if role_id is not None and lim.get("total") and total_used(role_id, x.get("id", 0)) >= lim["total"]:
        return f"「{name}」每人一季最多发 {lim['total']} 条，你的用完了。"
    return ""


def is_open(x: dict, role_id: int | None = None) -> bool:
    return not _refuse(x, role_id)


def open_kinds(role_id: int | None = None) -> list[dict]:
    """现在能发的，默认的短信（id 0）在最前面。给了 role_id 就是这个人能发的。"""
    base = state()["base"]
    return ([{"id": 0, "name": "短信"}] if is_open(base, role_id) else []) + [x for x in items() if is_open(x, role_id)]


def _instead(role_id: int | None = None) -> str:
    left = [x["name"] for x in open_kinds(role_id)]
    return f"现在可以用：{'、'.join(left)}。" if left else "现在没有可以用的，请等管理员开放。"


def closed(sub_id: int = 0, role_id: int | None = None) -> str:
    """现在不能用这一种（0 = 默认的短信）：返回给玩家看的原因；能用返回空串。"""
    x = get(sub_id) if sub_id else state()["base"]
    if x is None:
        return f"这种短信已经停用了。{_instead(role_id)}"
    why = _refuse(x, role_id)
    return why + _instead(role_id) if why else ""


def left(role_id: int) -> list[dict]:
    """今天能发的每一种还剩几条：[{id, name, used, lim, left}]，不限的 lim = 0、left = None。"""
    from . import messaging
    out = []
    for x in open_kinds(role_id):
        lim, used = messaging.daily_limit("sms", x["id"]), messaging.day_count(role_id, "sms", x["id"])
        out.append({"id": x["id"], "name": x["name"], "used": used, "lim": lim, "left": max(0, lim - used) if lim > 0 else None})
    return out


def used_up(role_id: int, sub_id: int, used: int, lim: int) -> str:
    """这一种今天发完了：顺便说别的种类还剩几条。"""
    more = [f"{x['name']}" + (f" {x['left']} 条" if x["left"] is not None else "（不限条数）") for x in left(role_id)
            if x["id"] != sub_id and x["left"] != 0]
    return f"今天的{name(sub_id)}次数用完了（{used}/{lim}），天数更新后再发。" + (f"\n今天还能发：{'、'.join(more)}。" if more else "")


# ---------- 管理员改 ----------

def plan(rows: list[dict], base: dict | None = None, delete: int = 0) -> tuple[dict, str]:
    """算出改完是什么样，不保存。rows：页面上的每一行 {id（0 = 新加的）, name, n, use, lim（限定条件，不给 = 照旧）, chaos, drop, tap}；base：默认的短信 {use, lim}。
    只有 delete 指定的那个会被删掉；页面上没列出来的原样留着（别人刚加的，不能被旧页面冲掉）。返回 (新的设置, 不能保存的原因)。"""
    now = state()
    st = {"next": now["next"], "base": dict(now["base"]), "items": [dict(x) for x in now["items"]], "old": [dict(x) for x in now["old"]]}
    if base is not None:
        st["base"] = {"use": 1 if base.get("use") else 0, "lim": _lim(base) if "lim" in base else st["base"]["lim"]}
    gone = next((x for x in st["items"] if x["id"] == delete), None) if delete else None
    if gone:
        st["items"].remove(gone)
        st["old"].append({"id": gone["id"], "name": gone["name"]})
    for r in rows:
        name, rid = str(r.get("name") or "").strip(), r.get("id") or 0
        if rid and rid == delete:
            continue
        x = next((x for x in st["items"] if x["id"] == rid), None) if rid else None
        if rid and not x:                                # 别人刚删掉的：旧页面不能把它变回来
            continue
        if rid and not name:
            return st, f"「{x['name']}」的名字不能空着。不想要了就点「删掉」。"
        if not name:                                     # 新加了一行又没写名字：当没加
            continue
        n = str(r.get("n") or "").strip()
        if not re.fullmatch(r"[0-9]{1,3}", n) or int(n) < 1:
            return st, f"「{name}」每天能发几条，要填 1 到 {MAX_N} 的数字。"
        vals = {"n": int(n), "use": 1 if r.get("use") else 0, "lim": _lim(r if "lim" in r else x or {}), **{k: 1 if r.get(k) else 0 for k in FLAGS}}
        if x:
            if name != x["name"]:
                st["old"].append({"id": x["id"], "name": x["name"]})
            x.update(name=name, **vals)
        else:
            back = next((o for o in st["old"] if o["name"] == name and all(o["id"] != y["id"] for y in st["items"])), None)
            if back:                                     # 删掉又加回来：还是原来那种，今天发过的条数接着算
                new_id = back["id"]
            else:
                new_id, st["next"] = st["next"], st["next"] + 1
            st["items"].append({"id": new_id, "name": name, **vals})
    if len(st["items"]) > max(MAX, len(now["items"])):
        return st, f"最多加 {MAX} 种。"
    live = [x["name"] for x in st["items"]]
    st["old"] = [x for i, x in enumerate(st["old"]) if x["name"] not in live and x["name"] not in [y["name"] for y in st["old"][i + 1:]]][-KEEP_OLD:]
    return st, ""


def save(rows: list[dict] = (), base: dict | None = None, delete: int = 0) -> str:
    """检查并保存。返回空串表示成功，不能存返回原因、什么都不改。"""
    from . import datekinds, terms
    with _lock:
        forget()
        st, why = plan(list(rows), base, delete)
        why = why or terms.validate_sms([x["name"] for x in st["items"]], set(names(old=False)))
        if why:
            return why
        _store(st)
    datekinds.drop_old({x["name"] for x in st["items"]})         # 约会、电话用过又不用了的名字，现在是短信的了
    return ""


def replace_all(new: dict) -> str:
    """整套换成 new = {base, items}，给「备份设置」的恢复用。名字一样的还是原来那种（编号不变），多出来的收进老名字。返回空串表示成功，不能存返回原因、什么都不改。"""
    from . import datekinds, terms
    with _lock:
        forget()
        now, want = state(), _clean(new)
        st = {"next": now["next"], "base": want["base"], "items": [], "old": [dict(x) for x in now["old"]]}
        for x in want["items"]:
            if any(x["name"] == y["name"] for y in st["items"]):
                continue
            same = next((y["id"] for y in now["items"] + now["old"][::-1] if y["name"] == x["name"] and all(y["id"] != z["id"] for z in st["items"])), 0)
            if not same:
                same, st["next"] = st["next"], st["next"] + 1
            st["items"].append({**x, "id": same})
        if len(st["items"]) > MAX:
            return f"最多加 {MAX} 种。"
        live = [x["name"] for x in st["items"]]
        why = terms.validate_sms(live, set(names(old=False)))
        if why:
            return why
        st["old"] = ([x for x in st["old"] if x["name"] not in live] + [{"id": x["id"], "name": x["name"]} for x in now["items"] if x["name"] not in live])[-KEEP_OLD:]
        _store(st)
    datekinds.drop_old(set(live))
    return ""


def reset(keep_old: bool = False) -> None:
    """只留默认的短信。换季收尾全部清空；季中「恢复默认设置」要 keep_old：老名字还认得，编号也不重复用。"""
    with _lock:
        forget()
        st = _empty()
        if keep_old:
            now = state()
            st["next"] = now["next"]
            st["old"] = (now["old"] + [{"id": x["id"], "name": x["name"]} for x in now["items"]])[-KEEP_OLD:]
        _store(st)
