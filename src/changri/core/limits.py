"""限定条件：给一种约会、电话、短信加上「只有哪几天、几点到几点、最多几次……」。不加就是不限（作者 2026-12-22 定）。

存成一个字典，没有的键 = 不限：
  days「1-2、5」哪几天 · hours「22:00-02:00」几点到几点（可以跨午夜，说的是戏里的时间）· daily 每人每天最多几次 · total 每人整季最多几次
  · minutes 每次至少多少分钟 · people 最多几个人一起（算上发起的人）· roles [角色编号] 只有谁能发起（被约的人不限）
次数只算发起的人，而且是在原来的总次数之内再收紧，不会多给。这里只管规则，不管存在哪、数了几次：那些由用的地方传进来（core/datekinds.py）。
后台页面上点选的那一块是 admin/templates/_kind_rows.html。
"""
from __future__ import annotations

import re

KEYS = ("days", "hours", "daily", "total", "minutes", "people", "roles")
NUMS = {"daily": (1, 99), "total": (1, 999), "minutes": (1, 1440), "people": (2, 50)}        # 最少、最多
_HM = r"([01]\d|2[0-3]):[0-5]\d"
_DAY = re.compile(r"[Dd]?(\d{1,3})(?:[-~～—–至到][Dd]?(\d{1,3}))?")


def parse_days(text: str) -> tuple[str, str]:
    """「1-2」「D1、D3-5」→ (整理好的写法, 空串)；空 = 每天都能用；看不懂返回 ("", 原因)。"""
    s = re.sub(r"\s*([-~～—–至到])\s*", r"\1", str(text or "").strip())
    if s in ("每天", "全部", "都能用"):
        return "", ""
    parts = [p for p in re.split(r"[\s,，、;；]+", s.replace("第", "").replace("天", "")) if p]
    out = []
    for p in parts:
        m = _DAY.fullmatch(p)
        if not m:
            return "", f"「哪几天能用」里的「{p}」看不懂。写成「1-2」（D1 到 D2）或者「1、3、5」，每天都能用就空着。"
        a, b = int(m[1]), int(m[2] or m[1])
        if a > b:
            a, b = b, a
        out.append(f"{a}-{b}" if a != b else str(a))
    return "、".join(dict.fromkeys(out)), ""


def day_ok(days: str, day: int | None) -> bool:
    if not days or day is None:            # 没有进行中的季度：本来就约不了，由 rooms.create 说明，这里不抢着说「今天不开放」
        return True
    for p in days.split("、"):
        a, _, b = p.partition("-")
        if a.isdigit() and int(a) <= day <= int(b or a):
            return True
    return False


def days_text(days: str) -> str:
    return "、".join("-".join(f"D{x}" for x in p.split("-")) for p in days.split("、")) if days else "每天"


def _int(v) -> int | None:
    s = str(v).strip()
    return int(s) if s.isdigit() and len(s) < 6 else None


def clean(raw) -> dict:
    """整理存着的内容：认得的留下，坏的、空的当没有这一条。"""
    raw = raw if isinstance(raw, dict) else {}
    out = {}
    days = parse_days(raw.get("days", ""))[0]
    if days:
        out["days"] = days
    h = str(raw.get("hours") or "")
    if re.fullmatch(f"{_HM}-{_HM}", h) and h[:5] != h[6:]:
        out["hours"] = h
    for k, (lo, hi) in NUMS.items():
        n = _int(raw.get(k, ""))
        if n:
            out[k] = min(hi, max(lo, n))
    ids = raw.get("roles")
    if isinstance(ids, str):
        ids = ids.split(",")
    ids = sorted({n for n in map(_int, ids) if n}) if isinstance(ids, (list, tuple)) else []
    if ids:
        out["roles"] = ids
    return out


def from_form(f, pre: str = "", suf: str = "", can: tuple[str, ...] = KEYS) -> dict:
    """从页面上读：每一条的格子叫 前缀 + 键 + 后缀（_kind_rows.html 里就是这么起的）。can：这一页能加哪几条。"""
    return clean({k: f.get(f"{pre}{k}{suf}", "") for k in can})


def _mins(hm: str) -> int:
    return int(hm[:2]) * 60 + int(hm[3:5])


def length(a: str, b: str) -> int:
    """从 a 到 b 多少分钟，b 不比 a 晚就是跨到第二天。"""
    n = _mins(b) - _mins(a)
    return n if n > 0 else n + 1440


def minutes_text(n: int) -> str:
    h, m = divmod(n, 60)
    return (f"{h} 小时" if h and not m else f"{h} 小时 {m} 分钟" if h else f"{m} 分钟")


def hours_text(hours: str) -> str:
    a, b = hours[:5], hours[6:]
    return f"{a} 到{'次日 ' if b <= a else ' '}{b}"


def in_hours(hours: str, start: str, end: str = "") -> bool:
    """start 到 end 整段都在 hours 里面。end 不给 = 只看 start 这一刻。"""
    a, room = _mins(hours[:5]), length(hours[:5], hours[6:])
    off = (_mins(start) - a) % 1440
    return off + (length(start, end) if end else 0) <= room


def odd(lim: dict) -> str:
    """几条限定自己打架、怎么都用不了的，存之前告诉管理员。"""
    if "hours" in lim and lim.get("minutes", 0) > length(lim["hours"][:5], lim["hours"][6:]):
        return f"只能约 {hours_text(lim['hours'])}，却要每次至少 {minutes_text(lim['minutes'])}：时间不够长，谁都约不成。改一下其中一条。"
    return ""


def why(lim: dict, name: str, *, day: int | None = None, start: str = "", end: str = "", role_id: int | None = None,
        used_day: int | None = None, used_total: int | None = None, people: int | None = None, verb: str = "约") -> str:
    """不能用的原因（给玩家看的），能用返回空串。只查给了的那几样；name 是这一种的名字，verb 是「约」「发」这样的动词。"""
    if role_id is not None and lim.get("roles") and role_id not in lim["roles"]:
        return f"「{name}」不是每个人都能用，你现在用不了。"
    if day is not None and not day_ok(lim.get("days", ""), day):
        return f"「{name}」今天不开放（开放的日子：{days_text(lim['days'])}）。"
    if start and lim.get("hours") and not in_hours(lim["hours"], start, end):
        return f"「{name}」只能{verb} {hours_text(lim['hours'])} 之间的时间。"
    if start and end and lim.get("minutes") and length(start, end) < lim["minutes"] - 1:          # 1400-1459 也算一小时
        return f"「{name}」每次至少要 {minutes_text(lim['minutes'])}，把结束时间写晚一点。"
    if people is not None and people > lim.get("people", people):
        return f"「{name}」最多 {lim['people']} 个人一起（算上你自己）。"
    if used_day is not None and used_day >= lim.get("daily", used_day + 1):
        return f"「{name}」每人每天最多 {lim['daily']} 次，你今天的用完了。"
    if used_total is not None and used_total >= lim.get("total", used_total + 1):
        return f"「{name}」每人一季最多 {lim['total']} 次，你的用完了。"
    return ""


# ---------- 后台页面点选用 ----------

def season_days() -> int:
    """当季一共有几天可以点（D0 也算一天）；没有进行中的季度先给 10 天。"""
    from datetime import date
    from . import season
    s = season.running()
    try:
        return max(1, (date.fromisoformat(season.last_end(s)) - date.fromisoformat(s["start_date"])).days + 1) if s else 10
    except (TypeError, ValueError):
        return 10


def picked(days: str) -> list[int]:
    """「1-2、5」→ [1, 2, 5]。"""
    out = set()
    for p in parse_days(days)[0].split("、"):
        a, _, b = p.partition("-")
        if a:
            out.update(range(int(a), int(b or a) + 1))
    return sorted(out)
