"""「设置状态」：管理员在后台群里随时看一眼现在的设置（作者 2026-12-27 要的，不要全部列，只挑常要确认的）。

只放四样：现在停着的（玩家这会儿用不了，放最前面）、开着的功能、几点会发生什么、次数上限和现在的数量。
冷却、概率、字数上限、播报这些细的不放，去后台「功能」看。还缺哪些群没设是「季度状态」管的，这里不重复。

「每晚小结」（作者 2026-12-27 要的）：每天到点（默认 23:00）自动往后台群发一条，今天所有的数量放最前面，后面跟着同一份状态。
只在季度进行中（筹备期也算）发；没设后台群就不发，不退回公告群。
"""
from __future__ import annotations

import re
import time

from . import arclen, collect, datekinds, deadlines, extensions, godmode, lovemail, messaging, milestone, overview, phonegate, pool, relations, rooms, season, sheets, smskinds, windows
from .db import get_config, get_conn, get_int, set_config
from .terms import tr

# 总开关以外，god_core 里的功能还要哪个扩展开着才算有
_EXT = {"lovemail": "lovemail", "wish": "wishes", "forum": "forum"}
_SEPARATE = {"base", "lovemail", "wishes", "forum", "wechat", "relations", "phone"}      # 另外单独判断的，别列两遍
_WINDOW_OF = {"sms": ("sms", "gift"), "date": ("约会", "电话", "微信"), "lovemail": ("lovemail",), "wish": ("wish",), "forum": ("forum",)}
_SHEETS = ("gongzhi", "erbiao", "rel")


def _usable() -> dict[str, str]:
    """这个机器人有的基本功能（不管现在停没停）：键 → 名字。"""
    return {k: tr(v) for k, v in godmode.shown_features().items() if k not in _EXT or extensions.is_enabled(_EXT[k])}


def _sheet_on(k: str) -> bool:
    return extensions.is_enabled("relations") and (relations.enabled() if k == "rel" else sheets.enabled(k))


def _stopped(k: str) -> bool:
    return godmode.global_off(k) or (k == "lovemail" and not lovemail.enabled())


def paused() -> list[str]:
    """现在停着的：功能明明有，玩家这会儿却用不了。"""
    out = []
    if phonegate.msg_paused():
        out.append("短信、礼物和论坛：暂停中，群里和小手机都发不出去")
    if extensions.phone_open() and phonegate.comm_paused():
        out.append("小手机：暂停中，能看不能发")
    have = _usable()
    for k, name in have.items():
        if godmode.global_off(k):
            out.append(f"{name}：对所有人关着")
        elif _stopped(k):
            out.append(f"{name}：信箱关着，投不了信")
    for feat, (_key, name) in windows.FEATURES.items():
        if any(k in have and not _stopped(k) for k in _WINDOW_OF[feat]) and not windows.is_open(feat)[0]:
            out.append(f"{tr(name)}：现在不在开放时间里")
    return out


def opened() -> list[str]:
    """开着的功能。停着的不算在里面。"""
    out = [name for k, name in _usable().items() if not _stopped(k)]
    out += [deadlines.NAMES[k] for k in _SHEETS if _sheet_on(k)]
    if extensions.phone_open():
        out.append("小手机")
    return out + [tr(e["name"]) for e in extensions.enabled_official() if e["id"] not in _SEPARATE]


def times() -> list[str]:
    out = []
    have = _usable()
    if "lovemail" in have and not _stopped("lovemail"):
        out.append(f"{tr('心动信')}：每天 {get_config('lovemail_delivery_time', '22:00')} 派送")
    for feat, (key, name) in windows.FEATURES.items():
        rng = windows.parse(get_config(key, ""))
        if rng and any(k in have for k in _WINDOW_OF[feat]):
            out.append(f"{tr(name)}：{windows._fmt(rng[0])}–{windows._fmt(rng[1])} 开放")
    for k in _SHEETS:
        if _sheet_on(k) and deadlines.get(k):
            state = "截止" if not deadlines.passed(k) else "已截止，又重新开放了" if deadlines.reopened(k) else "已截止，玩家不能再改"
            out.append(f"{deadlines.NAMES[k]}：{deadlines.label(k)} {state}")
    if _sheet_on("gongzhi"):
        out.append("展示公知：" + ("开着，玩家能看所有人的" if sheets.public() else "关着，玩家只能看自己的"))
    if rest := arclen.rest_text():
        out.append(f"睡觉时间：{rest}，不算弧长")
    if rooms.expire_enabled():
        out.append(f"房间开满 {get_int('room_expire_hours', 24)} 小时自动结束")
    return out


def limits() -> list[str]:
    """每人每天的上限：有限制的一项一项写，不限的合成一句。"""
    have = _usable()
    rows = [("短信", messaging.daily_limit("sms"), "条")] if "sms" in have else []
    rows += [(x["name"], x["n"], "条") for x in smskinds.items() if x["use"]]
    if "gift" in have:
        rows.append(("礼物", messaging.daily_limit("gift"), "次"))
    rows += [(have[k], rooms.daily_limit(k), "次") for k in godmode.ROOM_KINDS if k in have]
    if rooms.stakeout_enabled():
        rows.append((tr("踩点"), rooms.daily_limit("踩点"), "次"))
    if "wish" in have:
        rows += [(f"{v}{tr('心愿')}", get_int(f"limit_{v}心愿", 0), "条") for v in ("挂", "摘")]
    out = [f"{name}：{n} {unit}" for name, n, unit in rows if n > 0]
    if "lovemail" in have:                                  # 心动信的 0 是「今天不能投」，不是不限
        n = lovemail.today_limit()
        out.append(f"{tr('心动信')}：今天 {n} 封" if n > 0 else f"{tr('心动信')}：今天不能投")
    free = [name for name, n, _u in rows if n <= 0]
    if free:
        out.append("不限次数：" + "、".join(free))
    for key, default, what in (("date_open_cap", 0, f"{tr('约会')}（连{tr('心愿')}一起算）" if "wish" in have else tr("约会")), ("phone_open_cap", 5, tr("电话"))):
        if (n := get_int(key, default)) > 0:
            out.append(f"没结束的{what}：同时最多 {n} 个")
    return out


def today_all() -> list[str]:
    """今天（季度里按游戏天数）全员一共用了多少：开着的功能都列，没人用的写 0；关着的只在今天用过时才列。
    撤回的、取消的不算。约会、电话的小类和加的短信种类各写各的。"""
    t, have, since, key = overview.day_totals(), _usable(), milestone.day_start_ts(), season.day_key()
    on = lambda k: k in have and not godmode.global_off(k)
    rows: list[tuple[str, int, str, bool]] = []
    for k in datekinds.KEYS:
        subs = datekinds.today_counts(kind=k)
        rows.append((tr(k), t.get(k, 0) - sum(subs.values()), "场", on(k)))
        rows += [(x["name"], subs.get(x["id"], 0), "场", on(k) and bool(x["use"])) for x in datekinds.items(k)]
    rows.append((tr("官约"), t.get("官约", 0), "场", True))
    rows.append((godmode.feature_name("微信"), t.get("微信", 0), "场", on("微信")))
    rows.append((tr("踩点"), t.get("踩点", 0), "场", rooms.stakeout_enabled()))
    with get_conn() as c:
        one = lambda sql, *a: c.execute(sql, a).fetchone()[0]
        by_sub = {r[0]: r[1] for r in c.execute("SELECT sub_id, COUNT(*) FROM messages WHERE kind='sms' AND sub_id>0 AND day=? AND error!='已撤回' GROUP BY sub_id", (key,))}
        rows.append(("短信", t.get("短信", 0) - sum(by_sub.get(x["id"], 0) for x in smskinds.items()), "条", on("sms")))
        rows += [(x["name"], by_sub.get(x["id"], 0), "条", on("sms") and bool(x["use"])) for x in smskinds.items()]
        rows.append(("礼物", t.get("礼物", 0), "份", on("gift")))
        rows.append((f"{tr('心动信')}新投", one("SELECT COUNT(*) FROM lovemails WHERE created_ts>=?", since), "封", on("lovemail") and lovemail.enabled()))
        rows.append((f"{tr('心动信')}派送", one("SELECT COUNT(*) FROM lovemails WHERE status='sent' AND sent_ts>=?", since), "封", on("lovemail") and lovemail.enabled()))
        rows.append((tr("心愿"), t.get("心愿", 0), "条", on("wish")))
        rows.append(("关系线", one("SELECT COUNT(*) FROM rel_details WHERE created_ts>=?", since), "段", _sheet_on("rel")))
        rows.append(("论坛新帖", one("SELECT COUNT(*) FROM posts WHERE created_ts>=?", since), "个", on("forum")))
        rows.append(("论坛回帖", one("SELECT COUNT(*) FROM replies WHERE created_ts>=?", since), "条", on("forum")))
        rows.append(("点歌", one("SELECT COUNT(*) FROM song_requests WHERE day=?", key), "首", extensions.is_enabled("song")))
        rows.append(("漂流瓶", one("SELECT COUNT(*) FROM drift_msgs WHERE day=?", key), "次", extensions.is_enabled("bottle")))
        rows.append(("抽取", one("SELECT COUNT(*) FROM gacha_log WHERE ts>=?", since), "次", extensions.is_enabled("gacha")))
        rows.append(("写信", t.get("写信综", 0), "封", extensions.is_enabled("letters")))
    return [f"{name} {n} {unit}" for name, n, unit, show in rows if show or n > 0]


def now_counts(today: bool = True) -> list[str]:
    p = pool.counts()
    out = [f"备用群：空着 {p['free']} 个，用着 {p['occupied']} 个" + (f"，等人退群 {p['cleaning']} 个" if p["cleaning"] else "")]
    with get_conn() as c:
        going = c.execute("SELECT kind, COUNT(*) n FROM rooms WHERE status='open' AND " + rooms.NOT_DEFERRED + " GROUP BY kind ORDER BY n DESC").fetchall()
    out.append("正在进行：" + ("、".join(f"{godmode.feature_name(r['kind'])} {r['n']} 场" for r in going) or "没有"))
    if going := collect.open_now():
        out.append("正在收集：" + "、".join(f"「{r['title']}」" for r in going[:5]) + (f"等 {len(going)} 个" if len(going) > 5 else ""))
    if today:
        used = [x for x in today_all() if " 0 " not in x]
        out.append("今天一共：" + ("、".join(used) or "还没有人用过"))
    return out


def _head() -> str:
    s = season.running()
    if not s:
        return "现在没有进行中的季度"
    text = f"「{s['name']}」" + {"prep": f"筹备期，{s['start_date'][5:]} 正式开始", "over": f"档期已过，停在 {season.day_label()}"}.get(season.phase(), season.day_label())
    if season.phase() == "playing":
        text += "，今晚 23:59 自动加一天" if season.advances_tonight() else "，今晚不会自动加天数"
    return text


def text(report: bool = False) -> str:
    """report：每晚小结，开头多一段今天所有的数量。"""
    parts = [f"{'🌙 今晚小结' if report else '📋 设置状态'}（{time.strftime('%m-%d %H:%M')}）\n{_head()}"]
    if report:
        parts.append("📈 今天全员一共\n" + " · ".join(today_all()))
    stop = paused()
    parts.append("⚠️ 现在停着的\n" + "\n".join(f"· {x}" for x in stop) if stop else "✅ 没有停着的功能")
    parts.append("🟢 开着的（没写的就是没开）\n" + "、".join(opened()))
    for title, rows in (("⏰ 时间", times()), ("🔢 每人每天的次数", limits()), ("📊 现在的数量", now_counts(not report))):
        if rows:
            parts.append(title + "\n" + "\n".join(f"· {x}" for x in rows))
    parts.append("要改的话，去后台「功能」。")
    return "\n\n".join(parts)


# ---------- 每晚小结 ----------

DEFAULT_HM = "23:00"
GRACE = 59                  # 到点时机器人不在线，这么多分钟内连上了就补发；再晚就算了，也不跨过半夜（换了天，数的就是新一天的了）
_SENT = "nightly_report_last"


def report_minute() -> int:
    """每天几点发（当天的第几分钟）；写错了按 23:00。"""
    m = re.fullmatch(r"\s*(\d{1,2})[:：]?(\d{2})\s*", get_config("nightly_report_hm", DEFAULT_HM) or "")
    if not m or int(m[1]) > 23 or int(m[2]) > 59:
        return 23 * 60
    return int(m[1]) * 60 + int(m[2])


def report_due(now: time.struct_time | None = None) -> bool:
    now = now or time.localtime()
    if get_config("nightly_report", "1") != "1" or season.phase() not in ("prep", "playing"):
        return False
    late = now.tm_hour * 60 + now.tm_min - report_minute()
    return 0 <= late <= GRACE and get_config(_SENT, "") != time.strftime("%Y-%m-%d", now)


def mark_report(now: time.struct_time | None = None) -> None:
    set_config(_SENT, time.strftime("%Y-%m-%d", now or time.localtime()))
