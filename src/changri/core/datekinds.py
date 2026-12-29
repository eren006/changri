"""约会、电话的小类：约会是大类，下面可以挂几个名字不同的小类（「秘密约会」「公开约会」），电话也一样（「深夜电话」「视频电话」），名字管理员自己起。
各个函数最后的 kind 说的是哪个大类，不写就是约会；两边各存各的，编号也各数各的。

规矩（作者 2026-12-22 定）：
- 大类管规则：rooms.kind 永远是「约会」/「电话」，时间线、次数上限、复盘、结束方式全部共用。小类只管叫什么、播不播报、能不能用。
- 默认的约会一直都在，不能删；可以停用、可以限定哪几天能用，跟小类一样。
- 每场约会把小类的编号和当时的名字记在自己身上（rooms.sub_id / sub），之后改名、停用、删掉都不影响已经约好的。
- 改掉、删掉的老名字留在 old 里：「结束秘密约会」照样认；再拿它发起会说清楚已经停用。
- 官电（管理员排的）、前置电话不是电话的小类，停用电话也拦不住它们。
- 电话每一种都有「能被窃听」（tap，平时开着）：关了，道具「窃听器」听不到这一种。删掉、停用以后还没结束的那几场照旧按关掉时的算。
- 限定条件（哪几天、几点到几点、几次……，core/limits.py）：小类和默认的都能加，存在 days 和 lim 里。官电不归它管。改时间线也要过一遍，不然约好再改就绕过去了。
- 播报各数各的（core/milestone.py 里的「约会#编号」「电话#编号」），开关存在这里，不跟着「进 D0 全部打开」走。
- 收尾换季全部清空（core/season.wipe）。
- 别人约不上的提示、申请加入的名单里只写「约会」，不写小类的名字，不然「秘密约会」就泄密了。显示给参与者自己看的用 terms.room_kind。
"""
from __future__ import annotations

import json
import threading
import time

from . import limits
from .db import workspace_key, get_config, get_conn, set_config
from .limits import day_ok, days_text, parse_days

KEYS = {"约会": "date_kinds", "电话": "call_kinds"}      # 大类 → 存在哪个设置里
SWITCH = {"约会": "date_sub_on_", "电话": "call_sub_on_"}    # 设置格子里小类播报开关的名字：前缀 + 编号
MAX = 8                          # 最多几个小类
KEEP_OLD = 40                    # 老名字最多记几个
_cache: dict[tuple[str, str], tuple[float, dict]] = {}
_lock = threading.RLock()


def _empty() -> dict:
    return {"next": 1, "base": {"use": 1, "days": "", "tap": 1, "lim": {}}, "items": [], "old": []}


def _lim(x: dict) -> dict:
    """days 以外的限定条件（days 单独存一格，是最早就有的）。"""
    return {k: v for k, v in limits.clean(x.get("lim")).items() if k != "days"}


def _clean(raw) -> dict:
    """存的内容坏了一部分也不能让约会整个用不了：认得的留下，认不得的当没有。"""
    out = _empty()
    if not isinstance(raw, dict):
        return out

    def rows(key):
        v = raw.get(key)
        return [x for x in v if isinstance(x, dict) and isinstance(x.get("id"), int) and x["id"] > 0 and str(x.get("name") or "").strip()] if isinstance(v, list) else []
    base = raw.get("base") if isinstance(raw.get("base"), dict) else {}
    out["base"] = {"use": 0 if base.get("use") == 0 else 1, "days": str(base.get("days") or ""), "tap": 0 if base.get("tap") == 0 else 1, "lim": _lim(base)}
    out["items"] = [{"id": x["id"], "name": str(x["name"]).strip(), "on": 0 if x.get("on") == 0 else 1, "use": 0 if x.get("use") == 0 else 1,
                     "days": str(x.get("days") or ""), "tap": 0 if x.get("tap") == 0 else 1, "lim": _lim(x)} for x in rows("items")]
    out["old"] = [{"id": x["id"], "name": str(x["name"]).strip(), "tap": 0 if x.get("tap") == 0 else 1} for x in rows("old")]
    top = max([x["id"] for x in out["items"] + out["old"]], default=0)
    out["next"] = max(top + 1, raw["next"] if isinstance(raw.get("next"), int) else 1)
    return out


def forget() -> None:
    with _lock:
        _cache.clear()


def state(kind: str = "约会") -> dict:
    """现在的设置（只读，要改用 save）。"""
    import sqlite3
    bot, now = (workspace_key(), kind), time.monotonic()
    hit = _cache.get(bot)
    if hit and now - hit[0] < 1:
        return hit[1]
    try:
        raw = json.loads(get_config(KEYS[kind], "") or "{}")
    except ValueError:
        raw = {}
    except sqlite3.OperationalError:                 # 库还没建好：当没有小类，不缓存
        return _empty()
    st = _clean(raw)
    with _lock:
        _cache[bot] = (now, st)
    return st


def _store(st: dict, kind: str = "约会") -> None:
    set_config(KEYS[kind], json.dumps(st, ensure_ascii=False))
    forget()


def items(kind: str = "约会") -> list[dict]:
    return state(kind)["items"]


def get(sub_id: int, kind: str = "约会") -> dict | None:
    return next((x for x in items(kind) if x["id"] == sub_id), None)


def names(old: bool = True, kind: str = "约会") -> list[str]:
    st = state(kind)
    return [x["name"] for x in st["items"] + (st["old"] if old else [])]


def kind_of(name: str, old: bool = True) -> str:
    """这个小类的名字是哪个大类的；不是小类返回空串。现在在用的优先，免得约会以前用过、现在给了电话的名字认错。"""
    return next((k for o in ([False, True] if old else [False]) for k in KEYS if name in names(o, k)), "")


def switches() -> list[tuple[str, str, dict]]:
    """所有小类的播报开关：[(设置格子里的名字, 大类, 小类)]。"""
    return [(f"{SWITCH[k]}{x['id']}", k, x) for k in KEYS for x in items(k)]


def tappable(sub_id: int, kind: str = "电话") -> bool:
    """「窃听器」听不听得到这一种电话（0 = 默认的）。删掉了的看它删掉时的开关，不能一删就能听了。"""
    st = state(kind)
    if not sub_id:
        return bool(st["base"]["tap"])
    x = next((x for x in st["items"] + st["old"][::-1] if x["id"] == sub_id), None)
    return bool(x["tap"]) if x else True


# ---------- 今天能不能用 ----------

def _today() -> int | None:
    from . import season
    return season.current_day()


def limits_of(sub_id: int = 0, kind: str = "约会") -> dict:
    """这一种现在的限定条件（core/limits.py 的写法）；删掉了的没有限定。"""
    x = get(sub_id, kind) if sub_id else state(kind)["base"]
    return limits.clean({**x["lim"], "days": x["days"]}) if x else {}


def is_open(x: dict, role_id: int | None = None) -> bool:
    """今天能不能用。给了 role_id 就连「只有谁能用」一起看。"""
    return bool(x["use"]) and day_ok(x["days"], _today()) and (role_id is None or not x["lim"].get("roles") or role_id in x["lim"]["roles"])


def open_names(kind: str = "约会", role_id: int | None = None) -> list[str]:
    """今天能用来发起的名字，默认的在最前面。"""
    from .terms import tr
    return ([tr(kind)] if is_open(state(kind)["base"], role_id) else []) + [x["name"] for x in items(kind) if is_open(x, role_id)]


def _instead(kind: str = "约会", role_id: int | None = None) -> str:
    left = open_names(kind, role_id)
    return f"现在可以用：{'、'.join(left)}。" if left else "现在没有可以用的，请等管理员开放。"


def closed(sub_id: int = 0, kind: str = "约会", role_id: int | None = None) -> str:
    """现在不能用这个小类（0 = 默认的）发起：返回给玩家看的原因；能用返回空串。"""
    from .terms import tr
    x = get(sub_id, kind) if sub_id else state(kind)["base"]
    if x is None:
        return f"这种{tr(kind)}已经停用了。{_instead(kind)}"
    if is_open(x, role_id):
        return ""
    name = x.get("name") or tr(kind)
    if not x["use"]:
        return f"「{name}」现在停用了。{_instead(kind)}"
    if not day_ok(x["days"], _today()):
        return f"「{name}」今天不开放（开放的日子：{days_text(x['days'])}）。{_instead(kind, role_id)}"
    return f"「{name}」不是每个人都能用，你现在用不了。{_instead(kind, role_id)}"


def used(role_id: int, sub_id: int, kind: str = "约会", today: bool = True) -> int:
    """这个人发起过几次这一种（取消的、官电不算）。today=False 是整季。"""
    from . import godmode, season
    with get_conn() as c:
        n = c.execute("SELECT COUNT(*) FROM rooms WHERE creator_id=? AND kind=? AND sub_id=? AND status!='cancelled' AND note!='官电'" + (" AND dkey=?" if today else ""),
                      (role_id, kind, sub_id, *([season.day_key()] if today else []))).fetchone()[0]
    return max(0, n - godmode.offset(role_id, f"{kind}#{sub_id}")) if today else n


def refuse(sub_id: int, kind: str, role_id: int, start: str, end: str, people: int) -> str:
    """发起时查限定条件（停用、哪几天、谁能用由 closed 查过了）。"""
    lim = limits_of(sub_id, kind)
    if not lim:
        return ""
    return limits.why(lim, (get(sub_id, kind) or {}).get("name") or _tr(kind), start=start, end=end, people=people,
                      used_day=used(role_id, sub_id, kind), used_total=used(role_id, sub_id, kind, today=False))


def refuse_change(room, day: int | None, start: str, end: str) -> str:
    """改时间线也要守限定：不然先约好再改，就绕过去了。"""
    if room["kind"] not in KEYS:
        return ""
    lim = limits_of(room["sub_id"], room["kind"])
    if day is not None and not day_ok(lim.get("days", ""), day):
        return f"「{room['sub'] or _tr(room['kind'])}」不能改到 D{day}（开放的日子：{days_text(lim['days'])}）。"
    return limits.why(lim, room["sub"] or _tr(room["kind"]), start=start, end=end)


def _tr(kind: str) -> str:
    from .terms import tr
    return tr(kind)


# ---------- 玩家发的是哪个 ----------

def match(text: str, kind: str = "约会") -> tuple[int, str]:
    """玩家发的「秘密约会 2000-2100 …」是哪个小类：(编号, 空串)。默认的是 (0, 空串)；已经删掉 / 改名的老名字是 (0, 给玩家看的原因)。"""
    from .terms import begins
    st = state(kind)
    for x in sorted(st["items"], key=lambda x: -len(x["name"])):
        if begins(text, x["name"]):
            return x["id"], ""
    for x in sorted(st["old"], key=lambda x: -len(x["name"])):
        if begins(text, x["name"]):
            return 0, f"「{x['name']}」已经停用了。{_instead(kind)}"
    return 0, ""


# ---------- 管理员改 ----------

def open_count(sub_id: int, kind: str = "约会") -> int:
    """这个小类还有几场没结束的。"""
    with get_conn() as c:
        return c.execute("SELECT COUNT(*) FROM rooms WHERE kind=? AND sub_id=? AND status='open'", (kind, sub_id)).fetchone()[0]


def today_counts(cancelled: bool = False, kind: str = "约会") -> dict[int, int]:
    """今天各小类发起了几场：{编号: 场数}，不含默认的。cancelled：取消了的也算（跟「第 N 次记录」一个口径）。"""
    from . import season
    with get_conn() as c:
        return {r[0]: r[1] for r in c.execute("SELECT sub_id, COUNT(*) FROM rooms WHERE kind=? AND sub_id>0 AND dkey=?"
                                              + ("" if cancelled else " AND status!='cancelled'") + " GROUP BY sub_id", (kind, season.day_key()))}


def _limits(r: dict, was: dict | None) -> tuple[str, dict, str]:
    """页面上一行的限定条件：(哪几天, 其余的, 不能保存的原因)。"""
    if "lim" in r:
        lim = limits.clean(r["lim"])
        return lim.pop("days", ""), lim, limits.odd(lim)
    days, why = parse_days(r.get("days", ""))
    return days, dict(was["lim"]) if was else {}, why


def plan(rows: list[dict], base: dict | None = None, delete: int = 0, seen: int = 0, kind: str = "约会") -> tuple[dict, str]:
    """算出改完是什么样，不保存。rows：页面上的每一行 {id（0 = 新加的）, name, on, use, days，lim（限定条件，给了就连 days 一起按它的）, 电话还有 tap}；
    base：默认的，同样几样。没给 lim、tap 的照旧。
    只有 delete 指定的那个会被删掉；页面上没列出来的原样留着（别人刚加的，不能被旧页面冲掉）。
    seen：管理员点「删掉」时页面上写的没结束场数，实际比这多就先不删，重新提醒。返回 (新的设置, 不能保存的原因)。"""
    now = state(kind)
    st = {"next": now["next"], "base": dict(now["base"]), "items": [dict(x) for x in now["items"]], "old": [dict(x) for x in now["old"]]}
    if base is not None:
        days, lim, why = _limits(base, st["base"])
        if why:
            return st, f"默认的「{_tr(kind)}」：{why}"
        st["base"] = {"use": 1 if base.get("use") else 0, "days": days, "lim": lim, "tap": 1 if base.get("tap", st["base"]["tap"]) else 0}
    if delete:
        gone = next((x for x in st["items"] if x["id"] == delete), None)
        if gone:
            n = open_count(delete, kind)
            if n > seen:
                return st, f"「{gone['name']}」还有 {n} 场没结束，先没有删。删掉不影响这 {n} 场，只是不能再发起新的；确定要删就再点一次「删掉」。"
            st["items"].remove(gone)
            st["old"].append({"id": gone["id"], "name": gone["name"], "tap": gone["tap"]})
    for r in rows:
        name = str(r.get("name") or "").strip()
        rid = r.get("id") or 0
        if rid and rid == delete:
            continue
        days, lim, why = _limits(r, next((x for x in st["items"] if x["id"] == rid), None) if rid else None)
        if why:
            return st, f"「{name}」：{why}" if name else why
        vals = {"on": 1 if r.get("on") else 0, "use": 1 if r.get("use") else 0, "days": days, "lim": lim}
        if "tap" in r:
            vals["tap"] = 1 if r["tap"] else 0
        if rid:
            x = next((x for x in st["items"] if x["id"] == rid), None)
            if not x:                                    # 别人刚删掉的：旧页面不能把它变回来
                continue
            if not name:
                return st, f"「{x['name']}」的名字不能空着。不想要了就点「删掉」。"
            if name != x["name"]:
                st["old"].append({"id": x["id"], "name": x["name"], "tap": x["tap"]})
                x["name"] = name
            x.update(vals)
        elif name:
            back = next((o for o in st["old"] if o["name"] == name and all(o["id"] != x["id"] for x in st["items"])), None)
            if back:                                     # 删掉又加回来：还是原来那个，接着数
                new_id = back["id"]
            else:
                new_id, st["next"] = st["next"], st["next"] + 1
            st["items"].append({"id": new_id, "name": name, "tap": 1, **vals})
    if len(st["items"]) > max(MAX, len(now["items"])):
        return st, f"最多加 {MAX} 个小类。"
    live = [x["name"] for x in st["items"]]
    st["old"] = [x for i, x in enumerate(st["old"]) if x["name"] not in live and x["name"] not in [y["name"] for y in st["old"][i + 1:]]][-KEEP_OLD:]
    return st, ""


def save(rows: list[dict] = (), base: dict | None = None, delete: int = 0, seen: int = 0, words: dict[str, str] | None = None, kind: str = "约会") -> str:
    """只改一个大类的小类，参数看 plan。返回空串表示成功，不能存返回原因、什么都不改。"""
    return save_all({kind: {"rows": list(rows), "base": base, "delete": delete, "seen": seen}}, words)


def save_all(edits: dict[str, dict], words: dict[str, str] | None = None) -> str:
    """一起检查并保存。edits：{大类: plan 的参数}；words：同一页上一起改的叫法（terms.save 的参数）。全都能用才存。返回空串表示成功，不能存返回原因、什么都不改。"""
    from . import terms
    with _lock:
        forget()
        had = {n for k in KEYS for n in names(False, k)}
        new = {}
        for k, e in edits.items():
            new[k], why = plan(kind=k, **e)
            if why:
                return why
        final = {**terms.custom(), **(words or {})}
        live = {k: [x["name"] for x in (new.get(k) or state(k))["items"]] for k in KEYS}
        why = terms.validate(final, live, had)
        if why:
            return why
        for k, st in new.items():
            _store(st, k)
        for k in KEYS:                                       # 约会不用了、给了电话的名字：不再算约会的老名字
            drop_old({n for o, ns in live.items() if o != k for n in ns}, k)
        if words:
            terms.store(words)
    return ""


def replace_all(new: dict[str, dict], words: dict[str, str]) -> str:
    """整套换成 new = {大类: {base, items}} 和 words（全部叫法），给「备份设置」的恢复用。名字一样的还是原来那个（编号不变，接着数）；
    多出来的收进老名字，已经约好的不受影响。返回空串表示成功，不能存返回原因、什么都不改。"""
    from . import terms
    with _lock:
        forget()
        had, out = {n for k in KEYS for n in names(False, k)}, {}
        for k in KEYS:
            now, want = state(k), _clean(new.get(k))
            st = {"next": now["next"], "base": want["base"], "items": [], "old": [dict(x) for x in now["old"]]}
            for x in want["items"]:
                if any(x["name"] == y["name"] for y in st["items"]):
                    continue
                same = next((y["id"] for y in now["items"] + now["old"][::-1] if y["name"] == x["name"] and all(y["id"] != z["id"] for z in st["items"])), 0)
                if not same:
                    same, st["next"] = st["next"], st["next"] + 1
                st["items"].append({**x, "id": same})
            if len(st["items"]) > MAX:
                return f"{k}的小类最多 {MAX} 个。"
            live = {x["name"] for x in st["items"]}
            st["old"] = [x for x in st["old"] if x["name"] not in live]
            st["old"] += [{"id": x["id"], "name": x["name"], "tap": x["tap"]} for x in now["items"] if x["name"] not in live]
            st["old"] = st["old"][-KEEP_OLD:]
            out[k] = st
        full = {w: str(words.get(w) or "") for w in terms.WORDS}
        why = terms.validate(full, {k: [x["name"] for x in st["items"]] for k, st in out.items()}, had)
        if why:
            return why
        for k, st in out.items():
            _store(st, k)
        for k in KEYS:
            drop_old({x["name"] for o, st in out.items() if o != k for x in st["items"]}, k)
        terms.store(full)
    return ""


def set_on(sub_id: int, on: bool, kind: str = "约会") -> bool:
    """只改播报开关（设置里的格子）。小类已经不在了返回 False。"""
    with _lock:
        forget()
        st = state(kind)
        x = next((x for x in st["items"] if x["id"] == sub_id), None)
        if not x:
            return False
        x["on"] = 1 if on else 0
        _store(st, kind)
    return True


def drop_old(names_: set[str], kind: str = "") -> None:
    """这些名字被拿去当别的叫法了：不再当小类的老名字。kind 不写就是每个大类都查。"""
    with _lock:
        forget()
        for k in [kind] if kind else KEYS:
            st = state(k)
            left = [x for x in st["old"] if x["name"] not in names_]
            if len(left) != len(st["old"]):
                _store({**st, "old": left}, k)


def reset(keep_old: bool = False) -> None:
    """只留默认的约会、电话。换季收尾全部清空；季中「恢复默认设置」要 keep_old：还没结束的那几场，「结束秘密约会」照样认。"""
    with _lock:
        forget()
        for k in KEYS:
            st = _empty()
            if keep_old:
                now = state(k)
                st["next"] = now["next"]
                st["old"] = (now["old"] + [{"id": x["id"], "name": x["name"], "tap": x["tap"]} for x in now["items"]])[-KEEP_OLD:]
            _store(st, k)
