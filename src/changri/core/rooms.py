"""房间：约会、电话、官约、微信、心愿约会、踩点（一个人的群，默认关）。房间 = 一个时间线条目 + 一个群池里的群。
时间说的是游戏里的「几点到几点」（1400-1500），不是真实时钟；房间真实存活时间由 room_expire_hours 管。"""
import json
import random
import re
import time

from . import blocks, limits, pool, rpg, season, windows
from .seasonwork import key as workspace_key
from .db import get_conn, get_config, get_int
from .textutil import hm_text, norm_time
from changri.core.terms import room_kind, tr

ROOM_KINDS_GATED = ("约会", "电话", "微信")
KINDS = {"约会": True, "电话": False, "官约": True, "微信": False, "心愿": True, "前置电话": False, "踩点": True}   # 值：是否需要地点
NO_TIMELINE = {"微信", "前置电话"}                                                            # 微信不占时间线
SOLO_KINDS = {"踩点"}                                                                       # 只有发起人自己的房间


def stakeout_enabled() -> bool:
    """踩点开关：「扩展」页的「踩点」卡片（默认关）。"""
    from . import extensions
    return extensions.is_enabled("stakeout")


def joinreq_enabled() -> bool:
    """申请加入开关：「扩展」页的「申请加入」卡片（默认关）。"""
    from . import extensions
    return extensions.is_enabled("joinreq")


JOINABLE_DEFAULT = "约会,心愿"


def joinable_kinds() -> tuple[str, ...]:
    """「申请加入」设置里填的、可以被申请加入的房间类型（电话、微信、踩点这种填了也不算；官约由管理员排人，玩家不能申请加入，填了也不算）。"""
    raw = get_config("join_kinds", JOINABLE_DEFAULT)
    ks = tuple(k for k in re.split(r"[,，、\s]+", raw) if k in KINDS and k not in SOLO_KINDS and KINDS[k] and k != "官约")
    return ks


def parse_hm(text: str, day: int | None = None) -> tuple[str, str] | None:
    """「1400-1500」「14:00-15:00」→ ('14:00', '15:00')。结束早于开始 = 跨午夜（2300-0100 是当天 23 点到第二天 1 点），一样也不行。"""
    from . import storycal                  # 故事历打开（且这个 D 填了日期）时，约时间只认「3月5日」这种某一天，不认钟点
    text = norm_time(text)                  # 全角数字、「：」「～」「—」这类输入法打出来的符号都认
    if storycal.exclusive(day):
        return storycal.parse_when(text, day)[0]
    m = re.fullmatch(r"(\d{1,2}):?(\d{2})\s*[-到至]\s*(\d{1,2}):?(\d{2})", text)
    if not m:
        return None
    a, b = f"{int(m[1]):02d}:{m[2]}", f"{int(m[3]):02d}:{m[4]}"
    if not ("00:00" <= a <= "23:59" and "00:00" <= b <= "23:59") or int(m[2]) > 59 or int(m[4]) > 59 or a == b:
        return None
    return a, b


MIN_MINUTES = {"电话": 29, "约会": 59, "踩点": 59}          # 最短时长的默认值（分钟），设置里能改，0 = 不限


def _minutes(hm: str) -> int | None:
    m = re.fullmatch(r"(\d{2}):(\d{2})", hm or "")
    return int(m[1]) * 60 + int(m[2]) if m else None


def crosses_midnight(a: str, b: str) -> bool:
    """结束钟点早于开始 = 跨到第二天（2300-0100）。"""
    x, y = _minutes(a), _minutes(b)
    return x is not None and y is not None and y <= x


def span(day: int | None, a: str, b: str) -> tuple[int, int] | None:
    """把「第几天 + 开始/结束钟点」换成连续的分钟数（第 day 天 0 点 = day*1440），跨午夜的结束时间算进第二天。
    day 是 None（没有游戏天数）就按第 0 天算。写错返回 None。"""
    x, y = _minutes(a), _minutes(b)
    if x is None or y is None:
        return None
    if y <= x:
        y += 1440
    base = (day or 0) * 1440
    return base + x, base + y


def spans_overlap(d1: int | None, a1: str, b1: str, d2: int | None, a2: str, b2: str) -> bool:
    s, t = span(d1, a1, b1), span(d2, a2, b2)
    return bool(s and t and s[0] < t[1] and t[0] < s[1])


def too_short(kind: str, a: str, b: str) -> str:
    """约的时间够不够长（电话默认至少 29 分钟，约会和踩点 59 分钟；心愿跟约会用同一个设置，作者定的）。够了、或这种房间不限，返回空串。"""
    key = "约会" if kind == "心愿" else kind
    need = get_int(f"min_minutes_{key}", MIN_MINUTES[key]) if key in MIN_MINUTES else 0
    x, y = _minutes(a), _minutes(b)
    if x is not None and y is not None and y <= x:      # 跨午夜
        y += 1440
    if need <= 0 or x is None or y is None or y - x >= need:
        return ""
    eg = f"{a.replace(':', '')}-{(x + need) // 60 % 24:02d}{(x + need) % 60:02d}"
    return f"{tr(kind)}的时间至少要 {need} 分钟，请重新写（如 {eg}）。"


def blocked_hours() -> dict[int, list[int]]:
    """禁约时段：{游戏天数: [不能约的钟点, …]}，在后台「季度」页按天勾选。"""
    try:
        raw = json.loads(get_config("blocked_hours", "") or "{}")
        return {int(d): sorted({int(h) for h in hs if 0 <= int(h) <= 23}) for d, hs in raw.items() if hs}
    except (ValueError, TypeError, AttributeError):
        return {}


def save_blocked_hours(data: dict[int, list[int]]) -> None:
    from .db import set_config
    set_config("blocked_hours", json.dumps({str(d): sorted(set(hs)) for d, hs in data.items() if hs}))


def blocked_hit(day: int | None, a: str, b: str) -> str:
    """这段时间有没有碰到禁约的钟点：约会盖到的每一个小时都查，不只看开始那个小时。
    跨午夜的，过了 0 点的那部分按第二天（D+1）的禁约时段查。没碰到返回空串。"""
    sp = span(0, a, b)
    allb = blocked_hours() if day is not None else {}
    if not allb or not sp:
        return ""
    x, y = sp
    hit: list[tuple[int, int]] = []
    for h in range(x // 60, (y + 59) // 60):
        d, hh = day + h // 24, h % 24
        if hh in allb.get(d, ()) and x < (h + 1) * 60 and h * 60 < y:
            hit.append((d, hh))
    if not hit:
        return ""
    days = sorted({d for d, _ in hit})
    parts = [f"D{d} 的 {'、'.join(f'{hh}点' for dd, hh in hit if dd == d)}" for d in days]
    return f"{'，'.join(parts)} 不开放{tr('约会')}，请换个时间。"


_missed: dict[tuple[str, int], dict] = {}          # (机器人, 发起人)：角色编号每个机器人各自从 1 排，只用编号会串到别的机器人


def pop_missed(creator_id: int) -> dict | None:
    """刚才没约成、是因为对方那个时间有安排：取出这次的情况（谁、哪天、几点、什么类型），好给对方留一句。取一次就没了。"""
    return _missed.pop((workspace_key(), creator_id), None)


def _overlap(a1: str, a2: str, b1: str, b2: str) -> bool:
    return a1 < b2 and b1 < a2


def get(room_id: int):
    with get_conn() as c:
        return c.execute("SELECT * FROM rooms WHERE id=?", (room_id,)).fetchone()


def members(room_id: int) -> list:
    with get_conn() as c:
        return c.execute("SELECT m.*, r.name FROM room_members m JOIN roles r ON r.id=m.role_id WHERE m.room_id=? ORDER BY r.id", (room_id,)).fetchall()


def room_of_group(bot_id: str, group_openid: str):
    with get_conn() as c:
        return c.execute("SELECT r.* FROM rooms r JOIN pool_groups g ON g.id=r.pool_id WHERE g.bot_id=? AND g.group_openid=? AND r.status='open'",
                         (bot_id, group_openid)).fetchone()


def timeline(role_id: int, day: int | None = None) -> list:
    sql = ("SELECT r.* FROM rooms r JOIN room_members m ON m.room_id=r.id WHERE m.role_id=? AND r.status!='cancelled' "
           "AND r.kind NOT IN ('微信') AND r.day IS NOT NULL")
    args: list = [role_id]
    if day is not None:
        sql += " AND r.day=?"; args.append(day)
    with get_conn() as c:
        return c.execute(sql + " ORDER BY r.day, r.start_hm", args).fetchall()


def ended_wechats(role_id: int) -> list:
    """我参与过、已经结束的微信（「复盘」名单用；时间线里没有微信）。"""
    with get_conn() as c:
        return c.execute("SELECT r.* FROM rooms r JOIN room_members m ON m.room_id=r.id WHERE m.role_id=? "
                         "AND r.kind='微信' AND r.status='ended' ORDER BY r.id", (role_id,)).fetchall()


def my_open(role_id: int) -> list:
    """我参与的、还在进行的房间（含微信），新的在前。"""
    with get_conn() as c:
        return c.execute("SELECT r.* FROM rooms r JOIN room_members m ON m.room_id=r.id WHERE m.role_id=? AND r.status='open' ORDER BY r.id DESC", (role_id,)).fetchall()


def is_member(room_id: int, role_id: int) -> bool:
    with get_conn() as c:
        return c.execute("SELECT 1 FROM room_members WHERE room_id=? AND role_id=?", (room_id, role_id)).fetchone() is not None


def _near_days(day: int | None) -> tuple:
    """查撞时要看的天：跨午夜的约会会伸进第二天，所以前一天、当天、后一天都看。"""
    return (day,) if day is None else (day - 1, day, day + 1)


def wishes_count() -> bool:
    """挂着的心愿占不占时间、算不算名额：心愿功能关着时不算。那时玩家撤不了、后台也没有心愿页，算进去就只能干等它过期。"""
    from . import extensions
    return extensions.is_enabled("wishes")


def conflict(role_id: int, day: int, a: str, b: str, ignore_room: int = 0, locks: bool = True, ignore_wish: int = 0,
             wishes: bool = True):
    """一个时间段只能有一件事：进行中和已结束的房间都占时间线（只有取消的不占），自己挂着还没被摘、没过期的心愿也占。
    wishes=False：不算挂着的心愿。心愿是匿名的，凡是结果会让别人看到的（被约的人、改时间、加入）都要这样查：
    不然拿心愿的时间挨个去约，约不动的那个就是挂的人。心愿被摘时会再查挂的人有没有空，不会真撞上。
    跨午夜的（2300-0100）后半段算进第二天：D3 2300-0100 和 D4 0030-0130 算撞。"""
    for d in _near_days(day):
        for r in timeline(role_id, d):
            if r["id"] != ignore_room and spans_overlap(day, a, b, r["day"], r["start_hm"], r["end_hm"]):
                return r
    days = _near_days(day)
    wishes = wishes and wishes_count()
    with get_conn() as c:
        if not wishes:
            ws = []
        elif day is None:
            ws = c.execute("SELECT id, day, start_hm, end_hm FROM wishes WHERE poster_id=? AND day IS NULL AND status='open' AND id!=? AND created_ts>=?",
                           (role_id, ignore_wish, int(time.time()) - 24 * 3600)).fetchall()
        else:
            ws = c.execute("SELECT id, day, start_hm, end_hm FROM wishes WHERE poster_id=? AND day BETWEEN ? AND ? AND status='open' AND id!=? AND created_ts>=?",
                           (role_id, days[0], days[-1], ignore_wish, int(time.time()) - 24 * 3600)).fetchall()     # 心愿 24 小时过期，过期的不占
    for w in ws:
        if spans_overlap(day, a, b, w["day"], w["start_hm"], w["end_hm"]):
            return {"id": 0, "kind": f"{tr('心愿')} #{w['id']}，还没被摘", "day": w["day"], "start_hm": w["start_hm"], "end_hm": w["end_hm"], "status": "open"}
    if locks:                                              # 上帝模式的时间锁定
        from . import godmode
        return godmode.lock_hit(role_id, day, a, b)
    return None


def _busy_spans(role_id: int, day: int, locks: bool = True, wishes: bool = True) -> list[tuple[int, int]]:
    """这个人前一天到后一天占着的时间（连续分钟数，跟 span 一样以第 0 天 0 点为起点）。跟 conflict 查的是同一批：房间、没过期的心愿（wishes=False 不算）、管理员锁定。"""
    out: list[tuple[int, int]] = []
    wishes = wishes and wishes_count()
    for d in _near_days(day):
        for r in timeline(role_id, d):
            out.append(span(r["day"], r["start_hm"], r["end_hm"]))
    days = _near_days(day)
    with get_conn() as c:
        ws = c.execute("SELECT day, start_hm, end_hm FROM wishes WHERE poster_id=? AND day BETWEEN ? AND ? AND status='open' AND created_ts>=?",
                       (role_id, days[0], days[-1], int(time.time()) - 24 * 3600)).fetchall() if wishes else []
        lk = c.execute("SELECT day, start_hm, end_hm FROM time_locks WHERE role_id=? AND (day IS NULL OR day BETWEEN ? AND ?)",
                       (role_id, days[0], days[-1])).fetchall() if locks else []
    out += [span(w["day"], w["start_hm"], w["end_hm"]) for w in ws]
    if locks:
        from . import godmode
        for r in list(lk) + [x for x in godmode.global_locks() if x.get("day") is None or abs(x["day"] - day) <= 1]:
            for d in ([r["day"]] if r["day"] is not None else days):      # 只写钟点的锁每天都锁
                out.append(span(d, r["start_hm"], r["end_hm"]))
    return [x for x in out if x]


def free_windows(role_ids: list[int], day: int, kind: str) -> list[tuple[int, int]]:
    """D几 这一天里，这几个人都空着、也没碰到禁约钟点的时间段（当天 0 点起的分钟数，结束最多到 1440）。
    role_ids 第一个是来约的人，只有 TA 自己挂的心愿算占着；别人的不算（空档会露出心愿是谁挂的，见 conflict）。
    太短、约不下一场的（不到这种房间的最短时长）不算。只给 slot_pool 挑时间用，别整个拿给玩家看。"""
    base = day * 1440
    busy: list[tuple[int, int]] = []
    for i, rid in enumerate(role_ids):
        busy += [(max(a, base) - base, min(b, base + 1440) - base) for a, b in _busy_spans(rid, day, wishes=i == 0) if a < base + 1440 and b > base]
    busy += [(h * 60, h * 60 + 60) for h in blocked_hours().get(day, ())]
    key = "约会" if kind == "心愿" else kind
    need = max(1, get_int(f"min_minutes_{key}", MIN_MINUTES[key]) if key in MIN_MINUTES else 1)
    free, t = [], 0
    for a, b in sorted(busy):
        if a - t >= need:
            free.append((t, a))
        t = max(t, b)
    if 1440 - t >= need:
        free.append((t, 1440))
    return free


SLOT_MINUTES = {"电话": 30}                 # 时间按钮每段给多长（分钟），没写的 60；管理员设的最短时长更长就跟着变长
SLOTS = 6                                   # 一次给几个
SLOT_MARK = "\n💡 可以试试："
NO_SLOT = "今天凑不出时间了，换个人约，或者明天再来。"
NO_SLOT_SOLO = "今天凑不出时间了，明天再来。"


def slot_pool(role_ids: list[int], day: int, kind: str, sub: int = 0) -> tuple[list[tuple[int, int]], list[tuple[int, int]]]:
    """能直接点的时间段：整点开始的、整点和半点开始的（后者包含前者）。守着这种房间和这个小类自己的最短时长、几点到几点。
    按平常的长度凑不出来，才退到刚够最短时长的；空档里没有整点半点能用的，从空档开头算。"""
    from . import datekinds
    lim = datekinds.limits_of(sub, kind) if kind in datekinds.KEYS else {}
    kind = "约会" if kind == "心愿" else kind
    need = max(get_int(f"min_minutes_{kind}", MIN_MINUTES[kind]) if kind in MIN_MINUTES else 0, lim.get("minutes", 0))
    usual = SLOT_MINUTES.get(kind, 60)
    windows_ = free_windows(role_ids, day, kind)
    ok = lambda x: not lim.get("hours") or limits.in_hours(lim["hours"], *_slot_hm(x))
    for size in (max(usual, -(-need // 30) * 30), max(need, 30)):
        half = []
        for a, b in windows_:
            got = [x for t in range(-(-a // 30) * 30, b - size + 1, 30) if ok(x := (t, t + size))]
            if not got and b - a >= size and ok((a, a + size)):
                got = [(a, a + size)]
            half += got
        if half:
            return [x for x in half if x[0] % 60 == 0], half
    return [], []


def _slot_hm(x: tuple[int, int]) -> tuple[str, str]:
    """分钟数 → (「23:00」, 「00:00」)。"""
    return tuple(f"{m // 60 % 24:02d}:{m % 60:02d}" for m in x)


def suggest_slots(role_ids: list[int], day: int | None, kind: str, sub: int = 0, avoid=(), n: int = SLOTS) -> tuple[list[tuple[str, str]], bool] | None:
    """挑几个大家都空着的时间给玩家点。返回 ([(「14:00」, 「15:00」), …], 还有没有别的可以换)；这天不按钟点约（故事历）、没有游戏天数时返回 None。
    故意随机挑、从早到晚分散开，也不说一共有几个：全列出来，或者每次都挑一样的，会让人看出对方几点有约。
    先给早上 8 点以后的，不够才给凌晨的。avoid：上一批给过的，够换就不再给。"""
    from . import storycal
    if day is None or storycal.exclusive(day):
        return None
    full, half = slot_pool(role_ids, day, kind, sub)
    fresh = [x for x in half if _slot_hm(x) not in avoid]
    if len(fresh) < n:
        fresh = half
    day_ = [x for x in fresh if x[0] >= 480]
    whole = [x for x in day_ if x in full]
    base = whole if len(whole) >= n else day_
    if len(base) >= n:                                   # 从早到晚切成 n 份，每份里随便拿一个
        cut = [len(base) * i // n for i in range(n + 1)]
        got = [random.choice(base[a:b]) for a, b in zip(cut, cut[1:])]
    else:
        rest = [x for x in fresh if x not in base]
        got = sorted(base + random.sample(rest, min(n - len(base), len(rest))))
    return [_slot_hm(x) for x in got], len(half) > len(got)


def free_hint(role_ids: list[int], day: int | None, kind: str, sub: int = 0) -> str:
    """约不上（对方有安排 / 碰到禁约钟点）时附在后面的一句：给几个能约的时间，不把空档全列出来（全列等于告诉人家对方几点有约）。
    群里能挂按钮时由 plugins/play/launch.py 去掉这句、换成时间按钮（cut_hint）；小手机和发不了按钮时看这句。"""
    got = suggest_slots(role_ids, day, kind, sub)
    if got is None:
        return ""
    if not got[0]:
        return "\n" + (NO_SLOT if len(role_ids) > 1 else NO_SLOT_SOLO)
    return SLOT_MARK + "、".join(f"{a}-{b}" for a, b in got[0])


def cut_hint(text: str) -> str:
    """去掉 free_hint 附上的那句。"""
    for mark in (SLOT_MARK, "\n" + NO_SLOT, "\n" + NO_SLOT_SOLO):
        text = text.partition(mark)[0]
    return text


def clash_when(hit, day) -> str:
    """撞上的那场的「D几 几点-几点」。跨午夜时撞上的可能是前一天或后一天那场，要写那场自己的天，不是要约的那天。"""
    d = hit["day"] if "day" in hit.keys() and hit["day"] is not None else day
    return f"D{d} {hm_text(hit['start_hm'], hit['end_hm'])}"


OWN_CLASH_SHARED = "你这个时间已经有安排了，换个时间吧。想看是哪一场，回你的个人群再发一次这句。"


def own_clash(hit, day) -> str:
    """自己撞自己的安排：写清楚是哪一场。只能给本人看；在大家都看得到的群里回话要先过 hide_own_clash。"""
    return f"你在 {clash_when(hit, day)} 已经有安排（{room_kind(hit)}）"


def hide_own_clash(text: str) -> str:
    """群里还有别人时用：own_clash 开头的提示会露出是哪种安排（自己挂的心愿还带编号），换成不写细节的一句；别的提示原样返回。"""
    return OWN_CLASH_SHARED if re.match(r"你在 D-?\d+ .+? 已经有安排", text or "") else text


def open_phone_count(role_id: int) -> int:
    with get_conn() as c:
        return c.execute("SELECT COUNT(*) FROM rooms r JOIN room_members m ON m.room_id=r.id WHERE m.role_id=? AND r.kind='电话' AND r.status='open'", (role_id,)).fetchone()[0]


def open_date_count(role_id: int, wish: bool = True) -> int:
    """「约会群」占了几个：没结束的私约、心愿房间（参与者都算），加上自己挂着、没过期也没被摘走的心愿（wish=False 不算）。官约不算。"""
    from . import wishes
    with get_conn() as c:
        n = c.execute("SELECT COUNT(*) FROM rooms r JOIN room_members m ON m.room_id=r.id "
                      "WHERE m.role_id=? AND r.kind IN ('约会','心愿') AND r.status='open'", (role_id,)).fetchone()[0]
    return n + (len(wishes.list_open(role_id)) if wish and wishes_count() else 0)


def date_cap_hit(role_id: int, wish: bool = True) -> str:
    """私约 + 心愿合计到上限了就返回提示（发私约、挂心愿、摘心愿都查这个），没到返回空串。
    结果会让别人看到时（查被约的人、申请加入的人）用 wish=False：不算挂着的心愿，免得让人猜出 TA 挂了心愿。"""
    cap = get_int("date_open_cap", 0)
    if cap and open_date_count(role_id, wish) >= cap:
        return f"你已经有 {cap} 个没结束的{tr('约会')} / {tr('心愿')}了（挂着没人摘的{tr('心愿')}也算），先结束或撤掉几个再来。{tr('官约')}不受影响。"
    return ""


def day_count(role_id: int, kind: str) -> int:
    with get_conn() as c:
        n = c.execute("SELECT COUNT(*) FROM rooms WHERE creator_id=? AND kind=? AND dkey=? AND status!='cancelled'", (role_id, kind, season.day_key())).fetchone()[0]
    from . import godmode
    return max(0, n - godmode.offset(role_id, kind))


def daily_limit(kind: str) -> int:
    return get_int(f"limit_{kind}", 0)    # 0 = 不限


def web_mode() -> bool:
    """小手机开着 + 聊天室开关开着：新约会一律走网页聊天室，不分配 QQ 群。"""
    from . import extensions
    return extensions.is_enabled("phone") and extensions.is_enabled("chatroom")


def wechat_qq() -> bool:
    """「扩展」页的「微信（QQ 群）」卡片（默认关）：开着时微信跟电话、私约一样从备用群池领 QQ 群，不看聊天室开关；
    关着时微信只是小手机里的多人群聊（作者 2026-11-27 定：私约和微信可以分开选）。"""
    from . import extensions
    return extensions.is_enabled("wechat")


def wechat_groups_in_use() -> int:
    """现在有几个没结束的微信占着 QQ 群。"""
    with get_conn() as c:
        return c.execute("SELECT COUNT(*) FROM rooms WHERE kind='微信' AND status='open' AND pool_id IS NOT NULL").fetchone()[0]


def wechat_review() -> bool:
    """微信结束后也复盘（「微信」设置里的开关，默认关；作者 2026-12-14 要的）。只在「微信（QQ 群）」打开时才算：
    小手机里的多人群聊不复盘。"""
    from .db import get_config
    return wechat_qq() and get_config("wechat_review", "0") == "1"


def reviewed(room) -> bool:
    """这个房间结束后要不要复盘（发统计回执 / 自动复盘、进「复盘」名单）：微信看上面的开关，别的都要。"""
    return room["kind"] != "微信" or wechat_review()


def uses_qq_group(kind: str) -> bool:
    """新开的这种房间要不要领 QQ 群。"""
    return wechat_qq() if kind == "微信" else not web_mode()


def open_wechat_with(role_ids) -> int:
    """这几个人（正好是这几个，不多不少）有没有还没结束的微信，有就返回房间号。同一组人只能有一个微信（照老系统）。"""
    want = set(role_ids)
    with get_conn() as c:
        rows = c.execute("SELECT r.id, GROUP_CONCAT(m.role_id) ids FROM rooms r JOIN room_members m ON m.room_id=r.id "
                         "WHERE r.kind='微信' AND r.status='open' GROUP BY r.id").fetchall()
    for r in rows:
        if {int(x) for x in r["ids"].split(",")} == want:
            return r["id"]
    return 0


def create(kind: str, creator_id: int, target_ids: list[int], time_text: str, place: str = "", note: str = "",
           official: bool = False, day: int | None = None, wish_id: int = 0, defer: bool = False, sub: int = 0) -> tuple[bool, str, int]:
    """发起一个房间。返回 (成功, 提示或房间号, room_id)。
    sub：约会、电话的小类编号（core/datekinds.py），0 = 默认的；停用了、今天不开放的在这里拦。
    wish_id：摘心愿开的房间，传心愿编号——time_text 是挂心愿时已经换算好的「HH:MM-HH:MM」，直接用，不再按故事历重新解析；查时间撞时也不算这条心愿自己。
    成功时提示是「R房间号」；多人邀约里有人拉黑了发起人，会被悄悄剔掉，提示后面多一行「\n…」告诉发起人谁没加进来（对方设了静默的不提）。
    defer=True（提前排到以后几天的官约 / 官电）：先只占时间线，不领群、不计数，dkey 留空当「还没到那天」的记号；
    到那天由 activate_due 领群、发邀请，开房时间和「今天」的计数都从那时算（见 is_deferred）。"""
    if kind not in KINDS:
        return False, "不认识的类型", 0
    if kind in SOLO_KINDS:
        if not official and not stakeout_enabled():
            return False, f"{tr('踩点')}没有开放。", 0
        if target_ids:
            return False, f"{tr('踩点')}是一个人的群，不能带别人。", 0
        if not place.strip():
            return False, f"{tr('踩点')}要写地点。", 0
    closed = "" if official else windows.check("date")
    if closed:
        return False, closed, 0
    from . import datekinds
    has_subs = kind in datekinds.KEYS and not official          # 官电不归这里管：停用了电话，管理员照样能排
    if has_subs:
        closed = datekinds.closed(sub, kind, creator_id)
        if closed:
            return False, closed, 0
    sub_row = datekinds.get(sub, kind) if has_subs and sub else None
    sub_id, sub_name = (sub_row["id"], sub_row["name"]) if sub_row else (0, "")
    if time_text.strip() == "时间" or place.strip() == "地点":      # 选人卡片填进去的占位字（core/datepick.py）忘了换
        what = "、".join(x for x, bad in (("时间", time_text.strip() == "时间"), ("地点", place.strip() == "地点")) if bad)
        return False, f"「{what}」两个字还没换：把它换成真的{what}再发。", 0
    if kind != "微信":
        if season.phase() != "playing":
            return False, "现在不是进行中的季度（筹备期/没有季度时不能约）。", 0
        # 心愿传的是存好的「HH:MM-HH:MM」；以前误传过显示用的「23:00-次日01:00」，「次日」只是给人看的，存进库里撞时就查不出来了
        hm = tuple(x.replace("次日", "") for x in time_text.split("-", 1)) if wish_id else parse_hm(time_text, day)
        if not hm:
            from . import storycal
            return False, (storycal.parse_when(time_text, day)[1] or storycal.format_error(day)), 0
        if not official and not wish_id:
            short = too_short(kind, hm[0], hm[1])
            if short:
                return False, short, 0
    else:
        hm = ("", "")
    _missed.pop((workspace_key(), creator_id), None)
    ids = list(dict.fromkeys(target_ids))
    if creator_id in ids:
        return False, "不能约自己。", 0
    if kind in ROOM_KINDS_GATED and not official:                 # 上帝模式：功能权限（发起、被邀请都算）
        from . import godmode
        with get_conn() as c:
            nm = {r["id"]: r["name"] for r in c.execute(f"SELECT id, name FROM roles WHERE id IN ({','.join('?' * (len(ids) + 1))})", ids + [creator_id])}
        for rid_ in [creator_id] + ids:
            bad = godmode.check(rid_, kind, "你" if rid_ == creator_id else f"「{nm.get(rid_, '对方')}」")
            if bad:
                return False, bad.replace("🚫 ", "").replace("暂时关闭", "暂时关闭，不能参与"), 0
    if not ids and kind not in SOLO_KINDS:
        return False, "至少要有一位对象。", 0
    if has_subs:                                    # 这一种自己的限定条件（core/limits.py）
        closed = datekinds.refuse(sub_id, kind, creator_id, hm[0], hm[1], 1 + len(ids))
        if closed:
            return False, closed, 0
    if day is not None and day < 0:                 # D0 是档期第一天，合法（D0 挂的心愿、D0 发官约都会带 day=0）
        return False, "D几 不能是负数。", 0
    day = (day if day is not None else season.current_day()) if kind != "微信" else None      # 官约可以指定 D几（预排以后的天）
    with get_conn() as c:
        names = {r["id"]: r["name"] for r in c.execute(f"SELECT id, name FROM roles WHERE id IN ({','.join('?' * (len(ids) + 1))})", ids + [creator_id])}
    if KINDS[kind] and place:
        allowed, reason = rpg.check_place(creator_id, place)
        if not allowed:
            return False, reason, 0
    refused = []
    if not official:
        lim = daily_limit(kind)
        if lim and day_count(creator_id, kind) >= lim:
            return False, f"今天的{tr(kind)}次数用完了（每天 {lim} 次）。", 0
        single = len(ids) == 1
        for t in list(ids):
            b = blocks.get_block(t, creator_id)
            if b:
                if single:                # 单人邀约：直接失败，不建群（群是有限的资源，不能拿来演戏）
                    return False, ("发起失败，请稍后再试。" if b["silent"] else f"「{names.get(t, '对方')}」已拒绝你的联系。"), 0
                ids.remove(t)             # 多人邀约：把拉黑了你的人剔掉，其余人照常
                if not b["silent"]:
                    refused.append(names.get(t, "对方"))
        if not ids and kind not in SOLO_KINDS:
            return False, "邀约对象都不可用，请检查名单或稍后再试。", 0
        if kind == "约会":
            hit_cap = date_cap_hit(creator_id)
            if hit_cap:
                return False, hit_cap, 0
            full = [t for t in ids if date_cap_hit(t, wish=False)]                 # 被约的人到了上限也约不了（多人邀约里有一个满了，整场都不发）
            if full:
                who = "、".join(f"「{names.get(t, '对方')}」" for t in full)
                return False, f"{who}没结束的{tr('约会')} / {tr('心愿')}已经到上限了（{get_int('date_open_cap', 0)} 个），现在约不了。", 0
        if kind == "电话":
            cap = get_int("phone_open_cap", 5)
            if cap and open_phone_count(creator_id) >= cap:
                return False, f"你有 {cap} 个{tr('电话')}还没结束，先结束几个再打。", 0
    if kind == "微信":
        dup = open_wechat_with([creator_id] + ids)
        if dup:
            return False, f"你们这几个人已经有一个没结束的{tr('微信')}（R{dup}），直接在那里聊；想重开，先把它结束。", 0
        cap = get_int("wechat_max_groups", 0) if uses_qq_group(kind) else 0
        if cap and wechat_groups_in_use() >= cap:
            return False, f"微信群已经开满了（最多同时 {cap} 个），等别人结束一个再开，或联系管理员。", 0
    if kind not in NO_TIMELINE:
        if not official:
            closed_h = blocked_hit(day, hm[0], hm[1])
            if closed_h:
                return False, closed_h + free_hint([creator_id] + ids, day, kind, sub_id), 0
        for rid in [creator_id] + ids:
            own = rid == creator_id and not official
            hit = conflict(rid, day, hm[0], hm[1], locks=not official, ignore_wish=wish_id, wishes=own)
            if hit:
                if not own and not official and hit["id"]:       # 对方真的有一场安排（不是管理员锁的时间）：记下来，好给对方留一句
                    _missed[(workspace_key(), creator_id)] = {"role_id": rid, "kind": kind, "day": day, "start_hm": hm[0], "end_hm": hm[1], "sub": sub_name}
                if wish_id:                                                # 摘心愿：不能写出挂的人是谁（wishes.take 先查过，走到这里是正好同时撞上了）
                    from .wishes import stuck_text
                    return False, stuck_text(), 0
                # 别人的安排不说是谁、是约会电话还是心愿，也不写那场几点到几点（作者 2026-12-24、12-27 定的）
                if own:
                    return False, f"{own_clash(hit, day)}，时间撞了。{free_hint([creator_id] + ids, day, kind, sub_id)}", 0
                who = f"「{names.get(rid, '对方')}」"
                if official:                     # 官约由管理员发起，creator 只是名单上的第一个人：写名字，不写「你」；管理员要排时间，写上几点到几点
                    return False, f"{who}在 {clash_when(hit, day)} 已经有安排，时间撞了。", 0
                return False, f"这个时间约不了，换一个吧。{free_hint([creator_id] + ids, day, kind, sub_id)}", 0
    with get_conn() as c:
        cur = c.execute("INSERT INTO rooms(kind, creator_id, day, start_hm, end_hm, place, note, dkey, created_ts, sub, sub_id) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                        (kind, creator_id, day, hm[0], hm[1], place, note, "" if defer else season.day_key(), int(time.time()), sub_name, sub_id))
        rid_ = cur.lastrowid
        c.execute("INSERT INTO room_members(room_id, role_id, agree) VALUES(?,?,1)", (rid_, creator_id))
        for t in ids:
            c.execute("INSERT INTO room_members(room_id, role_id) VALUES(?,?)", (rid_, t))
    if uses_qq_group(kind) and not defer:                                            # 聊天室开着：约会在小手机网页里聊，不占 QQ 群；微信看自己的开关
        if not pool.allocate(rid_):                                                  # 备用群池没有空群：不排队，直接告诉玩家没开成
            with get_conn() as c:
                c.execute("DELETE FROM rooms WHERE id=?", (rid_,))                   # 成员、发言连带删除（外键级联）
            pool.note_exhausted(kind)                                                # 定时任务会提醒后台群
            return False, f"备用群池暂时没有空闲的群，这次{sub_name or tr(kind)}没能开成，请稍后再试，或联系管理员多准备几个备用群。", 0
    from . import milestone
    if not defer:                                                 # 提前排的到那天开房时再数
        milestone.bump(kind, sub=sub_id)                                      # 「第 N 次记录」公告（数电话、约会、官约、心愿、微信）
    try:                                                          # 目击系统（额外扩展）：关着就什么都不做
        from . import sighting
        sighting.detect(rid_)
    except Exception:  # noqa: BLE001 目击出错不能让约会建不成
        pass
    note_refused = f"\n⚠️ {'、'.join(refused)} 已拒绝你的联系，没有加入这次邀约。" if refused else ""
    return True, f"R{rid_}{note_refused}", rid_


def has_kind(kind: str) -> bool:
    """有没有这种房间（以前的「前置电话」房间：新玩法不再开房间，旧房间照常能进、能结束）。"""
    with get_conn() as c:
        return c.execute("SELECT 1 FROM rooms WHERE kind=? LIMIT 1", (kind,)).fetchone() is not None

JOIN_GOD_FEATURE = {"约会": "约会", "心愿": "wish"}       # 申请加入时看上帝模式的哪个开关


def join_problem(r, role_id: int, by_applicant: bool = True) -> str:
    """能不能把 role_id 加进房间 r：申请时查一次，同意时（join）再查一次——等对方同意的这段时间里可能被拉黑、被关了功能。没问题返回空串。
    by_applicant=False：同意的人看到的话（同意时才发现加不进来），不写「你」，也不说是谁拉黑的。"""
    if is_official(r):
        return f"{tr('官约')} / {tr('官电')}由管理员安排人选，不能申请加入。"
    if r["kind"] == "约会":
        from . import datekinds
        cap = datekinds.limits_of(r["sub_id"]).get("people")
        if cap and len(members(r["id"])) >= cap:
            return f"这场最多 {cap} 个人，已经满了，加不进来。"
    feat = JOIN_GOD_FEATURE.get(r["kind"])
    if feat:
        from . import godmode
        if godmode.check(role_id, feat):
            fn = godmode.feature_name(feat)
            return (f"你的「{fn}」功能被管理员暂时关闭了，不能加入别人的{tr(r['kind'])}。" if by_applicant
                    else f"申请人的「{fn}」功能被管理员暂时关闭了，加不进来。")
    for m in members(r["id"]):
        b = blocks.get_block(m["role_id"], role_id)
        if b:
            if not by_applicant:
                return "申请人现在加不进这个房间（房间里有人拒绝了 TA 的联系）。"
            return "申请失败，请稍后再试。" if b["silent"] else f"「{m['name']}」已拒绝你的联系。"
    return ""


def join(room_id: int, role_id: int) -> tuple[bool, str]:
    r = get(room_id)
    if not r or r["status"] != "open":
        return False, "这个房间已经结束了。"
    bad = join_problem(r, role_id, by_applicant=False)
    if bad:
        return False, bad
    if r["kind"] not in NO_TIMELINE and conflict(role_id, r["day"], r["start_hm"], r["end_hm"], wishes=False):
        return False, "申请人这个时间已经有安排了，加不进来。"            # 看到这句的是同意的人
    if r["kind"] in ("约会", "心愿") and date_cap_hit(role_id, wish=False):          # 申请加入私约 / 心愿也算进私约 + 心愿上限
        return False, f"申请人没结束的{tr('约会')} / {tr('心愿')}已经到上限了，现在加不进来。"
    with get_conn() as c:
        c.execute("INSERT OR IGNORE INTO room_members(room_id, role_id, agree) VALUES(?,?,1)", (room_id, role_id))
    return True, ""


def mark_entered(room_id: int, role_id: int) -> None:
    with get_conn() as c:
        c.execute("UPDATE room_members SET entered_ts=COALESCE(entered_ts, ?) WHERE room_id=? AND role_id=?", (int(time.time()), room_id, role_id))


def _mark_here(room, here: list[int]) -> dict | None:
    mem = members(room["id"])
    if not here:
        return None
    was_all = all(m["entered_ts"] for m in mem)
    for rid in here:
        mark_entered(room["id"], rid)
    return {"room_id": room["id"], "complete": not was_all and all(m["entered_ts"] or m["role_id"] in here for m in mem) and len(mem) > 1}


def note_qq_speech(bot_id: str, gid: str, qq: str) -> dict | None:
    """QQ 号听到房间群（只有群号的群）里有人说话：这个 QQ 号认过角色、又是房间的参与者，就算到场。
    没标记返回 None；标记了返回 {"room_id", "complete"}，complete 表示这一次正好让所有人都到齐了（只会有一次）。"""
    from . import roles
    room = room_of_group(bot_id, pool.QQ_PREFIX + gid)
    if not room:
        return None
    mine = {r["id"] for r in roles.roles_by_qq(qq)}                      # 这个人名下的所有角色
    return _mark_here(room, [m["role_id"] for m in members(room["id"]) if m["role_id"] in mine])


def note_official_speech(bot_id: str, group_openid: str, member_openid: str) -> dict | None:
    """官方机器人在它自己的房间群里收到有人说话（群主开了「获取群内全部消息」）：按官方编号认出角色，是参与者就算到场。
    返回值同 note_qq_speech。"""
    from . import roles
    room = room_of_group(bot_id, group_openid)
    if not room:
        return None
    r = roles.find_role_for_sender(bot_id, group_openid, member_openid)
    if not r:
        return None
    return _mark_here(room, [m["role_id"] for m in members(room["id"]) if m["role_id"] == r["id"]])


def presence_targets(only_gid: str = "") -> list:
    """一次筛出需要询问小号的房间。只取标识，不把连接带过网络等待。"""
    prefix = pool.QQ_PREFIX
    query = """
        SELECT r.id, r.pool_id, g.group_openid
        FROM rooms r JOIN pool_groups g ON g.id=r.pool_id
        WHERE r.status='open' AND r.pool_id<>0 AND substr(g.group_openid,1,?)=?
          AND EXISTS (
              SELECT 1 FROM room_members m JOIN roles a ON a.id=m.role_id
              WHERE m.room_id=r.id AND (m.entered_ts IS NULL OR m.entered_ts=0)
          )"""
    args = [len(prefix), prefix]
    if only_gid:
        query += " AND g.group_openid=?"
        args.append(prefix + only_gid)
    with get_conn() as c:
        return c.execute(query + " ORDER BY r.id", args).fetchall()


def note_presence(room, qqs: set[str]) -> dict | None:
    """只查这个房间参与者绑定的号码，名单再大也不用逐个查库。"""
    with get_conn() as c:
        # 等小号回复期间可能已经结群或换群，过期名单不能记到新房间。
        rows = c.execute("""
            SELECT m.role_id, q.qq, g.group_openid
            FROM rooms r JOIN pool_groups g ON g.id=r.pool_id
            JOIN room_members m ON m.room_id=r.id
            JOIN roles a ON a.id=m.role_id
            JOIN person_qq q ON q.member_openid=a.member_openid
            WHERE r.id=? AND r.status='open' AND r.pool_id=?
            ORDER BY m.role_id""", (room["id"], room["pool_id"]))
        expected = room["group_openid"] if "group_openid" in room.keys() else None
        here = {rid for rid, qq, gid in rows if qq in qqs and (expected is None or gid == expected)}
    return _mark_here(room, sorted(here)) if here else None


def real_gid(room) -> str:
    """房间分到的群的群号；没领到群、管理员还没填群号返回空串。"""
    g = pool.get(room["pool_id"]) if room["pool_id"] else None
    return str(g["real_gid"] or "").strip() if g else ""


def group_info(room) -> tuple[str, str, str] | None:
    """(bot_id, group_openid, 给玩家看的群描述)；没领到群返回 None。"""
    if not room["pool_id"]:
        return None
    g = pool.get(room["pool_id"])
    if not g:
        return None
    desc = (f"群号 {g['real_gid']}" if g["real_gid"] else "（管理员还没填群号，请联系管理员）") + (f"（{g['label']}）" if g["label"] else "")
    return g["bot_id"], g["group_openid"], desc


def end(room_id: int, status: str = "ended") -> dict | None:
    """结束房间。小号的群：按设置直接放回池里（下次分配时小号会查群里有没有玩家）；
    官方机器人的群：一律先「等人退群」，因为官方机器人查不了群成员，要管理员确认人退光了才放回。
    成功给占用的群返回信息，没群返回 None。"""
    r = get(room_id)
    if not r or r["status"] != "open":
        return None
    with get_conn() as c:                              # 只结束还开着的：两边同时结束（小手机 + 群里），只有一边真的结束、放群
        n = c.execute("UPDATE rooms SET status=?, ended_ts=?, pending_change='' WHERE id=? AND status='open'",
                      (status, int(time.time()), room_id)).rowcount
    if not n:
        return None
    if r["pool_id"]:
        g = pool.get(r["pool_id"])
        if g is None:                                  # 群已经从池里删掉了
            return None
        from . import seasonpool
        auto = not seasonpool.active() and pool.is_qq_only(g) and get_config("pool_auto_free", "1") == "1"
        pool.release(r["pool_id"], "free" if auto else "cleaning")
        g = pool.get(r["pool_id"])
        return dict(g) if g else None
    return None


# SQL 条件：不是「提前排、还没到那天的官约 / 官电」（见 is_deferred）。只看 dkey 会误伤老库里 dkey 为空的老房间。
NOT_DEFERRED = "NOT (dkey='' AND pool_id IS NULL AND (kind='官约' OR (kind='电话' AND note='官电')))"


def assign_waiting() -> list[int]:
    """有空群了：给还没分到群的房间按先后补群。返回拿到群的房间 id。
    新发起的房间领不到群会直接撤掉、告诉玩家，不会排到这里。
    微信（多人群聊）和聊天室模式开着时的房间只用小手机网页聊天室，不补 QQ 群；
    聊天室关掉以后，当时在聊天室里建、还没结束的房间才会补到 QQ 群。"""
    if web_mode():
        return []
    got = []
    with get_conn() as c:
        wait = [r["id"] for r in c.execute("SELECT id FROM rooms WHERE status='open' AND pool_id IS NULL AND kind != '微信' AND " + NOT_DEFERRED + " ORDER BY id")]
    for rid in wait:
        if pool.allocate(rid):
            got.append(rid)
        else:
            break
    return got


def open_rooms() -> list:
    with get_conn() as c:
        return c.execute("SELECT * FROM rooms WHERE status='open' AND pool_id IS NOT NULL").fetchall()


def expire_enabled() -> bool:
    """「到时间强制结群」：默认关。关着时房间不会因为开久了被自动结束。"""
    return get_config("room_expire_enabled", "0") == "1" and get_int("room_expire_hours", 24) > 0


def _expiry_settings(c) -> tuple[int, int]:
    """每次从当前季度现读，不在不同房间任务之间缓存设置。"""
    values = dict(c.execute("SELECT key,value FROM config WHERE key IN "
                            "('room_expire_enabled','room_expire_hours','room_expire_warn_hours')"))
    def number(key, default):
        try:
            return int(values.get(key, default))
        except ValueError:
            return default
    hours = number("room_expire_hours", 24) if values.get("room_expire_enabled") == "1" else 0
    return hours, number("room_expire_warn_hours", 4)


def expired(now: int | None = None) -> list:
    with get_conn() as c:
        hours, _ = _expiry_settings(c)
        if hours <= 0:
            return []
        now = int(now or time.time())
        return c.execute("SELECT * FROM rooms WHERE status='open' AND " + NOT_DEFERRED + " AND created_ts+extend_h*3600<?", (now - hours * 3600,)).fetchall()


def expiry_warnings(now: int | None = None) -> tuple[int, list]:
    """提醒文字与房间筛选使用同一次读取的提前小时数。"""
    with get_conn() as c:
        hours, warn = _expiry_settings(c)
        if hours <= 0 or warn <= 0:
            return warn, []
        now = int(now or time.time())
        lead = max(hours - warn, 0) * 3600
        return warn, c.execute("SELECT * FROM rooms WHERE status='open' AND " + NOT_DEFERRED + " AND expire_warned=0 AND created_ts+extend_h*3600<? AND created_ts+extend_h*3600>=?",
                               (now - lead, now - hours * 3600)).fetchall()


def expiring_soon(now: int | None = None) -> list:
    return expiry_warnings(now)[1]


def expire_left_text(r, now: int | None = None) -> str:
    """离结戏限时还有多久：「4 小时」「40 分钟」。提醒是排着队发的，按发出去那一刻算。"""
    left = r["created_ts"] + ((r["extend_h"] or 0) + get_int("room_expire_hours", 24)) * 3600 - int(now or time.time())
    return f"{max(1, round(left / 3600))} 小时" if left >= 3600 else f"{max(1, round(left / 60))} 分钟"


def mark_expire_warned(room_id: int) -> None:
    with get_conn() as c:
        c.execute("UPDATE rooms SET expire_warned=1 WHERE id=?", (room_id,))


# ---------- 提前排的官约：到那天再开房 ----------

DEFER_OPEN_HM = "08:00"          # 到了那天，几点开房发邀请（23:59 换天时不发，免得半夜把人叫醒）
DEFER_LEAD_MIN = 120             # 官约开始得比 8 点还早：提前这么多分钟开房（但不早于那天 0 点）


def is_deferred(r) -> bool:
    """提前排、还没到那天的官约 / 官电：只占时间线，没有群、没有邀请（create 时 dkey 留空）。"""
    return bool(r and r["status"] == "open" and not r["dkey"] and not r["pool_id"] and is_official(r))


def early_end_why(r) -> str:
    """还没到那天的官约 / 官电不能「结束」（参与者一个人发就整场没了，管理员也不知道）：返回给他看的话；能结束返回空。"""
    if not is_deferred(r):
        return ""
    from .terms import room_kind, tr
    return (f"R{r['id']} {room_kind(r)}还没到 D{r['day']}，现在不能结束。"
            f"来不了请联系管理员；管理员要取消，发「取消{tr('官约')} R{r['id']}」。")


def defer_open_hm(r) -> str:
    """这场在那天几点开房：8 点；官约本身开始得早，就提前 DEFER_LEAD_MIN 分钟（不早于 0 点）。时间不是钟点（故事历）的按 8 点。"""
    x = _minutes(r["start_hm"])
    if x is None:
        return DEFER_OPEN_HM
    y = max(0, x - DEFER_LEAD_MIN)
    return min(DEFER_OPEN_HM, f"{y // 60:02d}:{y % 60:02d}")


def deferred_due(now: time.struct_time | None = None) -> list:
    """到了该开房的提前排官约（游戏里已经到了那天、钟点也到了；天数已经过了的直接开）。"""
    d = season.current_day()
    if d is None or season.phase() != "playing":
        return []
    now = now or time.localtime()
    hm = f"{now.tm_hour:02d}:{now.tm_min:02d}"
    with get_conn() as c:
        rs = c.execute("SELECT * FROM rooms WHERE status='open' AND dkey='' AND day IS NOT NULL AND day<=? ORDER BY day, start_hm, id", (d,)).fetchall()
    return [r for r in rs if is_deferred(r) and (r["day"] < d or hm >= defer_open_hm(r))]


def activate(room_id: int) -> bool:
    """提前排的官约到那天了：领群（聊天室模式不领），开房时间和「今天」的计数从现在算。领不到群返回 False，房间照旧等着，下一轮再试。"""
    r = get(room_id)
    if not is_deferred(r):
        return False
    if not web_mode() and not pool.allocate(room_id):
        return False
    with get_conn() as c:
        c.execute("UPDATE rooms SET dkey=?, created_ts=? WHERE id=?", (season.day_key(), int(time.time()), room_id))
    from . import milestone
    milestone.bump(r["kind"])
    return True


# ---------- 修改时间线（需要房间里所有人同意）----------

def is_official(r) -> bool:
    """官约，或者管理员发起的官电（类型是电话、备注写着「官电」）。"""
    return r["kind"] == "官约" or (r["kind"] == "电话" and (r["note"] or "") == "官电")


def propose_change(room_id: int, by_id: int, day: int, a: str, b: str) -> tuple[bool, str]:
    r = get(room_id)
    if not r or r["status"] != "open" or r["kind"] in NO_TIMELINE:
        return False, "这个房间没有时间线可改。"
    if is_official(r):                                   # 作者定的：官约 / 官电的时间由管理员定，玩家不能改（也不能取消）
        return False, f"{tr('官电' if r['kind'] == '电话' else '官约')}的时间由管理员定，不能改。需要调整请联系管理员。"
    from . import datekinds
    bad = too_short(r["kind"], a, b) or datekinds.refuse_change(r, day, a, b) or blocked_hit(day, a, b)
    if bad:
        return False, bad
    for m in members(room_id):
        if conflict(m["role_id"], day, a, b, ignore_room=room_id, wishes=False):       # 多半在房间群里发，对方看得到：不写是哪种安排、几点
            return False, f"「{m['name']}」这个时间已经有安排了，改不了，换个时间再试吧。"
    with get_conn() as c:
        c.execute("UPDATE rooms SET pending_change=? WHERE id=?", (json.dumps({"day": day, "a": a, "b": b, "by": by_id}), room_id))
        c.execute("UPDATE room_members SET agree=CASE WHEN role_id=? THEN 1 ELSE 0 END WHERE room_id=?", (by_id, room_id))
    return True, ""


def vote_change(room_id: int, role_id: int, agree: bool) -> tuple[str, dict | None]:
    """返回 (状态, 申请内容)：none 没有申请 / rejected / waiting / applied /
    conflict（全员同意了，但等待期间有人在新时间又有了别的安排：申请作废，ch["clash"] 写清是谁）"""
    r = get(room_id)
    if not r or r["status"] != "open" or not r["pending_change"]:    # 结束的房间不再改时间线（rooms.end 会清申请，这里兜底）
        return "none", None
    ch = json.loads(r["pending_change"])
    if not agree:
        with get_conn() as c:
            c.execute("UPDATE rooms SET pending_change='' WHERE id=?", (room_id,))
        return "rejected", ch
    with get_conn() as c:
        c.execute("UPDATE room_members SET agree=1 WHERE room_id=? AND role_id=?", (room_id, role_id))
        left = c.execute("SELECT COUNT(*) FROM room_members WHERE room_id=? AND agree=0", (room_id,)).fetchone()[0]
        if left:
            return "waiting", ch
    for m in members(room_id):                     # 申请时查过一遍；等大家同意的这段时间里可能有人又约了别的，生效前再查
        if conflict(m["role_id"], ch["day"], ch["a"], ch["b"], ignore_room=room_id, wishes=False):
            with get_conn() as c:
                c.execute("UPDATE rooms SET pending_change='' WHERE id=?", (room_id,))
            return "conflict", {**ch, "clash": f"「{m['name']}」这个时间已经有别的安排了"}
    with get_conn() as c:
        c.execute("UPDATE rooms SET day=?, start_hm=?, end_hm=?, pending_change='' WHERE id=?", (ch["day"], ch["a"], ch["b"], room_id))
    return "applied", ch


# ---------- 不想参加：「拒绝约会」（老系统叫「拒绝时间线 群号」）----------

NO_DECLINE_KINDS = {"心愿"}             # 心愿是自己挂、别人摘的，官约 / 官电是节目组排的：都不能单方面拒（老系统一样）


def started(room_id: int) -> bool:
    """这场戏开始写了没有：房间里有一句算进复盘的戏文就算开始（万能 NPC 先说的不算，不然玩家就不能拒绝了）。"""
    with get_conn() as c:
        return c.execute("SELECT 1 FROM room_lines WHERE room_id=? AND is_rp=1 AND free=0 LIMIT 1", (room_id,)).fetchone() is not None


def decline_check(room, role_id: int) -> str:
    """能不能「拒绝约会」（不想参加 → 整场取消，作者定：多人房也整场解散、有改时间申请也一次解散）。
    只能在开始写戏之前；能返回空，不能返回原因。"""
    if not room or room["status"] != "open":
        return "这一场已经结束或取消了。"
    if not any(m["role_id"] == role_id for m in members(room["id"])):
        return "你不是这个房间的参与者。"
    if is_official(room):
        return f"{tr('官约')} / {tr('官电')}是节目组安排的，不能拒绝；有事请找管理员。"
    if room["kind"] in NO_DECLINE_KINDS:
        return f"{tr(room['kind'])}不能拒绝；不想去了请「结束{tr(room['kind'])}」，或找管理员。"
    if started(room["id"]):
        return f"这场戏已经开始写了，不能拒绝了；不想继续请「结束{room_kind(room)}」。"
    return ""


# ---------- 申请加入别人正在进行的约会 ----------

def find_joinable(target_id: int, start_hm: str = "") -> list:
    """对方现在参与的、可以申请加入的房间（类型按「申请加入」设置，默认约会/心愿，不含官约、电话和微信）。"""
    kinds = joinable_kinds()
    if not kinds:
        return []
    with get_conn() as c:
        rs = c.execute("SELECT r.* FROM rooms r JOIN room_members m ON m.room_id=r.id WHERE m.role_id=? AND r.status='open' "
                       f"AND r.kind IN ({','.join('?' * len(kinds))}) ORDER BY r.id", (target_id, *kinds)).fetchall()
    rs = [r for r in rs if not is_official(r)]
    if start_hm:
        a = parse_hm(f"{start_hm}-23:59") if re.fullmatch(r"\d{1,2}:?\d{2}", start_hm) else None
        rs = [r for r in rs if a and r["start_hm"] == a[0]]
    return rs


def request_join(room_id: int, role_id: int) -> tuple[bool, str, int]:
    if not joinreq_enabled():
        return False, "申请加入没有开放。", 0
    r = get(room_id)
    if not r or r["status"] != "open":
        return False, "这个房间已经结束了。", 0
    if any(m["role_id"] == role_id for m in members(room_id)):
        return False, "你已经在这个房间里了。", 0
    bad = join_problem(r, role_id)
    if bad:
        return False, bad, 0
    if r["kind"] in ("约会", "心愿"):
        hit_cap = date_cap_hit(role_id)
        if hit_cap:
            return False, hit_cap, 0
    hit = conflict(role_id, r["day"], r["start_hm"], r["end_hm"])
    if hit:
        return False, f"你在 {clash_when(hit, r['day'])} 已经有安排了。", 0
    with get_conn() as c:
        old = c.execute("SELECT id FROM join_requests WHERE room_id=? AND role_id=? AND status='pending'", (room_id, role_id)).fetchone()
        if old:
            return False, "你已经申请过了，等对方回复。", 0
        return True, "", c.execute("INSERT INTO join_requests(room_id, role_id, created_ts) VALUES(?,?,?)", (room_id, role_id, int(time.time()))).lastrowid


def drop_requests(room_id: int) -> list[int]:
    """房间没了（结束、取消、被删）：还没人答复的加入申请都作废，返回申请的人，由调用方去告诉他们。"""
    with get_conn() as c:
        ids = [r["role_id"] for r in c.execute("SELECT role_id FROM join_requests WHERE room_id=? AND status='pending' ORDER BY id", (room_id,))]
        c.execute("UPDATE join_requests SET status='rejected' WHERE room_id=? AND status='pending'", (room_id,))
    return ids


def pending_requests(role_id: int) -> list:
    """别人想加入我所在房间的申请。申请加入关着时一律当没有（「我的待回」也不再提醒以前剩下的）。"""
    if not joinreq_enabled():
        return []
    with get_conn() as c:
        return c.execute("SELECT q.*, a.name AS applicant, r.kind, r.day, r.start_hm, r.end_hm FROM join_requests q "
                         "JOIN rooms r ON r.id=q.room_id JOIN roles a ON a.id=q.role_id "
                         "JOIN room_members m ON m.room_id=q.room_id AND m.role_id=? "
                         "WHERE q.status='pending' AND r.status='open' ORDER BY q.id", (role_id,)).fetchall()


def answer_request(req_id: int, role_id: int, accept: bool) -> tuple[bool, str, dict | None]:
    if not joinreq_enabled():
        return False, "申请加入没有开放。", None
    with get_conn() as c:
        q = c.execute("SELECT * FROM join_requests WHERE id=?", (req_id,)).fetchone()
        if not q or q["status"] != "pending":
            return False, "这条申请已经有人答复过了，或者那一场已经结束了，不用再管。" if q else "没有这个编号的申请。发「加入请求」看现在有哪些。", None
        if not c.execute("SELECT 1 FROM room_members WHERE room_id=? AND role_id=?", (q["room_id"], role_id)).fetchone():
            return False, "这条申请不是发给你的。", None
    if accept:
        ok, why = join(q["room_id"], q["role_id"])
        if not ok:
            return False, why, None
    with get_conn() as c:
        c.execute("UPDATE join_requests SET status=? WHERE id=?", ("accepted" if accept else "rejected", req_id))
    return True, "", dict(q)
