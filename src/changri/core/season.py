"""季度与游戏天数（不依赖 QQ/NoneBot，方便测试）。

一个季度 = 预订（名字 + 档期 + 补戏期 + NPC 名单）→ 开始 → 结束 → 收尾（清空本季数据）。
- 开始后、档期开始日之前是「筹备期」，没有天数；开始日到了自动进入 D0，并打开自动天数和心动信。
- 自动天数：每天 23:59 加一天；档期（含补戏期）结束后自动关闭自动天数和心动信。
- 「每天」的计数（心动信每天投稿上限）按 day_key() 分，天数一变计数就是新的；没有进行中的季度时退回自然日。
"""
import datetime
import re
import time

from .updateguard import protect_start
from .db import get_config, get_conn, set_config
from changri.core.terms import tr

SEP = re.compile(r"[、,，\s]+")


def today(now: time.struct_time | None = None) -> str:
    return time.strftime("%Y-%m-%d", now or time.localtime())


# ---------- 日期 ----------

def parse_range(text: str, base: str | None = None, near: str = "") -> tuple[str, str] | None:
    """「1115-1120」→ ('YYYY-11-15', 'YYYY-11-20')；也认 2026-11-15~2026-11-20。结束早于开始就算跨年。
    只写月日时年份这样定：给了 near（正在进行的那一季的开始日）取开始日离它最近的一年；没给取还没过完的最近一档
    （12 月预订 0101-0110 是明年 1 月，不是已经过去的今年 1 月）。"""
    text = text.strip()
    m1 = re.fullmatch(r"(\d{2})(\d{2})\s*[-~到至]\s*(\d{2})(\d{2})", text)
    if m1:
        base = base or today()
        a, b = (int(m1[1]), int(m1[2])), (int(m1[3]), int(m1[4]))
        picks = []
        for y in range(int((near or base)[:4]) - 1, int((near or base)[:4]) + 2):
            try:
                picks.append((datetime.date(y, *a), datetime.date(y + (b < a), *b)))
            except ValueError:                  # 没有这一天（1315、平年的 0229）
                continue
        if not picks:
            return None
        if near:
            sa, sb = min(picks, key=lambda p: abs((p[0] - datetime.date.fromisoformat(near)).days))
        else:
            sa, sb = next((p for p in picks if p[1].isoformat() >= base), picks[-1])
        return sa.isoformat(), sb.isoformat()
    m2 = re.fullmatch(r"(\d{4}-\d{2}-\d{2})\s*[~到至-]\s*(\d{4}-\d{2}-\d{2})", text)
    if m2 and m2[1] <= m2[2]:
        return m2[1], m2[2]
    return None


def parse_mmdd(text: str, base: str | None = None, after: str = "") -> str | None:
    """「1123」→ 'YYYY-11-23'。给了 after（档期开始日）时，月日比它早半年以上的算下一年
    （档期 1230-0103、补戏 0105 那种跨年的补戏期）。"""
    text = text.strip().lstrip("补戏")
    m = re.fullmatch(r"(\d{2})(\d{2})", text)
    if m:
        y = int((after or base or today())[:4])
        d = "%04d-%s-%s" % (y, m[1], m[2])
        if after:
            try:
                if (datetime.date.fromisoformat(after) - datetime.date.fromisoformat(d)).days > 180:
                    d = "%04d-%s-%s" % (y + 1, m[1], m[2])
            except ValueError:
                return None
    elif re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
        d = text
    else:
        return None
    try:
        time.strptime(d, "%Y-%m-%d")
    except ValueError:
        return None
    return d


# ---------- 查询 ----------

def running():
    with get_conn() as conn:
        return conn.execute("SELECT * FROM seasons WHERE status='running'").fetchone()


def booked() -> list:
    with get_conn() as conn:
        return conn.execute("SELECT * FROM seasons WHERE status='booked' ORDER BY start_date").fetchall()


def all_seasons() -> list:
    with get_conn() as conn:
        return conn.execute("SELECT * FROM seasons ORDER BY start_date DESC, id DESC").fetchall()


def last_end(s) -> str:
    return s["supp_end"] or s["end_date"]


def npc_names(s=None) -> list[str]:
    """NPC 是角色上的标记（设为NPC / 创建NPC），不再来自季度预订名单。"""
    from . import npc
    return npc.names()


def current_day() -> int | None:
    v = get_config("game_day", "")
    return int(v) if v.strip().lstrip("-").isdigit() else None


def phase(now: str | None = None) -> str:
    """none 没有季度 / prep 筹备期 / playing 进行中 / over 档期已过还没结束 / ended 已封存待收尾"""
    s = running()
    if s:
        t = now or today()
        if current_day() is None:
            return "prep"
        return "over" if t > last_end(s) else "playing"
    return "ended" if get_config("season_wiped", "1") == "0" else "none"


def day_label() -> str:
    p = phase()
    if p in ("none", "ended"):
        return "—"
    d = current_day()
    return "筹备期" if d is None else f"D{d}"


def day_key() -> str:
    """每日计数用的键：进行中的季度按「季度+天数+重置次数」，否则按自然日。"""
    s, d = running(), current_day()
    if s and d is not None:
        return f"S{s['id']}D{d}.{get_config('day_epoch', '0')}"
    return today()


def find_conflict(start: str, end: str, supp: str = "", exclude_id: int | None = None):
    """档期（含补戏期）和别的预订/进行中的季度撞车就返回那个季度，没撞返回 None。已结束的历史季度不算。"""
    last = supp or end
    with get_conn() as conn:
        for r in conn.execute("SELECT * FROM seasons WHERE status IN ('booked','running') ORDER BY start_date"):
            if exclude_id is not None and r["id"] == exclude_id:
                continue
            if start <= last_end(r) and r["start_date"] <= last:
                return r
    return None


def month_grid(ym: str = "", now: str | None = None) -> dict:
    """月历：周一开头的整周格子，每格列出那天占着档期的季度。ym 形如 2026-11，不合法就用本月。
    items 里 kind=main 是正式档期、supp 是补戏期；first=这一格是它在本月的起点（只在起点写名字）。"""
    import calendar as _cal
    t = now or today()
    try:
        y, m = int(ym[:4]), int(ym[5:7])
        if not 1 <= m <= 12:
            raise ValueError
    except (ValueError, IndexError):
        y, m = int(t[:4]), int(t[5:7])
    seasons = all_seasons()
    weeks = []
    for week in _cal.Calendar(0).monthdatescalendar(y, m):
        row = []
        for d in week:
            ds = d.isoformat()
            items = []
            for sn in seasons:
                if not sn["start_date"] <= ds <= last_end(sn):
                    continue
                kind = "main" if ds <= sn["end_date"] else "supp"
                items.append({"id": sn["id"], "name": sn["name"], "status": sn["status"], "kind": kind,
                              "first": ds == sn["start_date"] or (d.weekday() == 0) or d.day == 1 or (kind == "supp" and ds == _next_day(sn["end_date"]))})
            row.append({"date": ds, "day": d.day, "in_month": d.month == m, "today": ds == t, "items": items})
        weeks.append(row)
    py, pm = (y - 1, 12) if m == 1 else (y, m - 1)
    ny, nm = (y + 1, 1) if m == 12 else (y, m + 1)
    return {"year": y, "month": m, "label": f"{y} 年 {m} 月", "weeks": weeks, "prev": f"{py:04d}-{pm:02d}", "next": f"{ny:04d}-{nm:02d}",
            "this": f"{t[:7]}"}


def _next_day(ds: str) -> str:
    import datetime
    return (datetime.date.fromisoformat(ds) + datetime.timedelta(days=1)).isoformat()


def _prev_day(ds: str) -> str:
    import datetime
    return (datetime.date.fromisoformat(ds) - datetime.timedelta(days=1)).isoformat()


def upcoming_line(now: str | None = None) -> str:
    """dashboard 日历上方一句话：现在在哪一季 / 下一季几天后开始。"""
    t = now or today()
    s = running()
    if s:
        return f"「{s['name']}」进行中（{day_label()}），档期到 {last_end(s)}"
    b = next((r for r in booked() if last_end(r) >= t), None)
    if not b:
        return "还没有预订的季度"
    import datetime
    n = (datetime.date.fromisoformat(b["start_date"]) - datetime.date.fromisoformat(t)).days
    return f"下一季「{b['name']}」" + (f"{n} 天后开始（{b['start_date']}）" if n > 0 else f"档期已到（{b['start_date']}），还没点开始")


# ---------- 预订 / 开始 / 结束 ----------

def book(name: str, start: str, end: str, supp: str = "", npcs: str = "") -> tuple[bool, str]:
    name = name.strip()
    if not name or len(name) > 30:
        return False, "季度名要 1–30 个字。"
    if not (start and end) or start > end:
        return False, "档期的开始日要不晚于结束日。"
    if supp and supp < end:
        return False, "补戏截止日不能早于档期结束日。"
    clash = find_conflict(start, end, supp)
    if clash:
        return False, f"档期和「{clash['name']}」（{clash['start_date']} ~ {last_end(clash)}）撞了，换个时间。"
    try:
        with get_conn() as conn:
            conn.execute("INSERT INTO seasons(name, start_date, end_date, supp_end, npcs) VALUES(?,?,?,?,?)",
                         (name, start, end, supp, npcs.strip()))
    except Exception:  # noqa: BLE001
        return False, f"已经有叫「{name}」的季度了。"
    return True, f"已预订「{name}」：{start} ~ {end}" + (f"，补戏到 {supp}" if supp else "")


def delete_booking(season_id: int) -> bool:
    with get_conn() as conn:
        return conn.execute("DELETE FROM seasons WHERE id=? AND status='booked'", (season_id,)).rowcount > 0


def update_booking(season_id: int, name: str, start: str, end: str, supp: str = "") -> tuple[bool, str]:
    """修改还没开始的预订（名字、档期、补戏期）。"""
    name = name.strip()
    if not name or len(name) > 30:
        return False, "季度名要 1–30 个字。"
    if not (start and end) or start > end:
        return False, "档期的开始日要不晚于结束日。"
    if supp and supp < end:
        return False, "补戏截止日不能早于档期结束日。"
    clash = find_conflict(start, end, supp, exclude_id=season_id)
    if clash:
        return False, f"档期和「{clash['name']}」（{clash['start_date']} ~ {last_end(clash)}）撞了，换个时间。"
    try:
        with get_conn() as conn:
            n = conn.execute("UPDATE seasons SET name=?, start_date=?, end_date=?, supp_end=? WHERE id=? AND status='booked'",
                             (name, start, end, supp, season_id)).rowcount
    except Exception:  # noqa: BLE001
        return False, f"已经有叫「{name}」的季度了。"
    return (True, f"已修改「{name}」") if n else (False, "只能修改还没开始的预订。")


def get_season(season_id: int):
    with get_conn() as conn:
        return conn.execute("SELECT * FROM seasons WHERE id=?", (season_id,)).fetchone()


def latest_ended():
    with get_conn() as conn:
        return conn.execute("SELECT * FROM seasons WHERE status='ended' ORDER BY COALESCE(ended_ts, 0) DESC, id DESC LIMIT 1").fetchone()


def rename_season(season_id: int, name: str) -> tuple[bool, str]:
    """给历史季度改名（进行中、预订的季度不在这里改）。"""
    name = name.strip()
    s = get_season(season_id)
    if not s or s["status"] != "ended":
        return False, "只能给已结束的季度改名。"
    if not name or len(name) > 30:
        return False, "季度名要 1–30 个字。"
    try:
        with get_conn() as conn:
            conn.execute("UPDATE seasons SET name=? WHERE id=?", (name, season_id))
    except Exception:  # noqa: BLE001
        return False, f"已经有叫「{name}」的季度了。"
    return True, f"已改名为「{name}」"


def edit_history(season_id: int, name: str, start: str, end: str, supp: str = "") -> tuple[bool, str]:
    """编辑历史季度：名字和档期（只是记录，改了不影响别的季度，所以不查撞车）。"""
    s = get_season(season_id)
    if not s or s["status"] != "ended":
        return False, "只能编辑已结束的季度。"
    if not (start and end) or start > end:
        return False, "档期的开始日要不晚于结束日。"
    if supp and supp < end:
        return False, "补戏截止日不能早于档期结束日。"
    ok, msg = rename_season(season_id, name) if name.strip() != s["name"] else (True, "")
    if not ok:
        return ok, msg
    with get_conn() as conn:
        conn.execute("UPDATE seasons SET start_date=?, end_date=?, supp_end=? WHERE id=?", (start, end, supp, season_id))
    return True, f"已保存「{name.strip()}」"


def delete_history(season_id: int) -> tuple[bool, str]:
    """删除一个已结束的历史季度（连同它的档案）。刚结束、还没收尾的那一季不能删：收尾时还要给它存档案。"""
    s = get_season(season_id)
    if not s or s["status"] != "ended":
        return False, "只能删除已结束的季度。"
    last = latest_ended()
    if get_config("season_wiped", "1") == "0" and last and last["id"] == season_id:
        return False, "这一季刚结束、还没收尾，先收尾再删。"
    with get_conn() as conn:
        conn.execute("DELETE FROM season_archives WHERE season_id=?", (season_id,))
        conn.execute("DELETE FROM seasons WHERE id=?", (season_id,))
    return True, f"已删除历史季度「{s['name']}」和它的档案"


def _reopen_extended(s, t: str) -> bool:
    """到期自动关过、又把档期延长了：自动天数、心动信恢复成到期前的开关，下次到期照常再关。
    老版本没记到期前的开关：只让下次到期照常关，开关不动。返回有没有恢复了什么。"""
    if get_config("season_closed_notice") != str(s["id"]) or t > last_end(s):
        return False
    prev = get_config("season_closed_prev", "")
    set_config("season_closed_notice", "")
    set_config("season_closed_prev", "")
    auto, mail = prev[:1] == "1", prev[1:] not in ("", "0")
    if auto and get_config("auto_day") != "1":
        set_auto_day(True, t)
    if mail:
        set_config("lovemail_enabled", "1")
    return auto or mail


def update_schedule(start: str, end: str, supp: str = "", now: str | None = None) -> tuple[bool, str]:
    s = running()
    if not s:
        return False, "现在没有进行中的季度。"
    if start > end or (supp and supp < end):
        return False, "日期不合理：开始日 ≤ 结束日 ≤ 补戏截止日。"
    with get_conn() as conn:
        conn.execute("UPDATE seasons SET start_date=?, end_date=?, supp_end=? WHERE id=?", (start, end, supp, s["id"]))
    back = _reopen_extended(running(), now or today())
    return True, (f"「{s['name']}」档期改为 {start} ~ {end}" + (f"，补戏到 {supp}" if supp else "")
                  + ("。到期时自动关掉的自动天数、心动信已恢复成原来的开关" if back else ""))


def pick_booking(name: str = "", now: str | None = None):
    t = now or today()
    rows = booked()
    if name:
        return next((r for r in rows if r["name"] == name), None)
    inside = [r for r in rows if r["start_date"] <= t <= last_end(r)]
    if inside:
        return inside[0]
    upcoming = [r for r in rows if r["start_date"] > t]
    return upcoming[0] if upcoming else None


def role_count() -> int:
    with get_conn() as conn:
        return conn.execute("SELECT COUNT(*) FROM roles").fetchone()[0]


@protect_start
def start(name: str = "", clear: bool = False, now: str | None = None) -> tuple[bool, str]:
    if running():
        return False, f"已经有进行中的季度「{running()['name']}」，要先「结束季度」。"
    s = pick_booking(name, now)
    if not s:
        return False, (f"没有叫「{name}」的预订。" if name else "没有可以开始的预订：先在设置平台「季度」页预订，或发「预订季度 名字 MMDD-MMDD」。")
    if role_count() and not clear:
        return False, "NEEDS_WIPE"
    if role_count() and clear:
        wipe()
    t = now or today()
    with get_conn() as conn:
        conn.execute("UPDATE seasons SET status='running', started_ts=?, ended_ts=NULL WHERE id=?", (int(time.time()), s["id"]))
    _clear_old_switches()
    set_config("season_wiped", "1")
    set_config("season_closed_notice", "")
    set_config("season_closed_prev", "")
    set_config("game_day", "")
    set_config("day_epoch", "0")
    from . import milestone
    milestone.switches_for_prep()                  # 数量公告：筹备期只播关系线，进 D0 时全部打开
    if t >= s["start_date"]:
        enter_d0(t)
        return True, f"✅ 「{s['name']}」开始了，档期已经开始，直接进入 D0（自动天数、心动信、数量公告已打开）。"
    from . import seasonstaff
    return True, f"✅ 「{s['name']}」开始了，现在是筹备期；{s['start_date']} 自动进入 D0。\n玩家和 NPC 可以先「创建新角色 名字{seasonstaff.suffix()}」。筹备期的短信、礼物、心动信、{tr('心愿')}不会留下记录，进入 D0 时会清零；关系线和房间（包括已经结束的）会一直留着。"


def clear_prep_records() -> dict[str, int]:
    """筹备期的互动不记录：从筹备期进入 D0 时，把这段时间发的短信/礼物、心动信、心愿清掉，正式季第一天从零开始。
    角色、属性、群位、论坛帖子不动。
    关系线、房间（进行中的和已经结束的）也不动：玩家常在开场前就写好关系线、在微信群里做些事前的戏，清掉就白写了
    （作者定，2026-11-22）。返回各清了多少条。"""
    out = {}
    with get_conn() as conn:
        out["短信和礼物"] = conn.execute("DELETE FROM messages").rowcount
        for t in ("phone_cheers", "phone_cheer_notes"):                          # 亲友点在这些短信上的爱心、玫瑰、评论
            conn.execute(f"DELETE FROM {t} WHERE kind='msg'")
        conn.execute("DELETE FROM phone_reacts WHERE kind='msg'")                # 玩家互相贴在短信上的小表情
        out["心动信"] = conn.execute("DELETE FROM lovemails").rowcount
        out["心愿"] = conn.execute("DELETE FROM wishes").rowcount
    from . import milestone
    milestone.reset()                                                         # 「第 N 次记录」也从正式季第一天重新数
    return out


def enter_d0(day: str | None = None, skip_tonight: bool = True) -> None:
    """进入 D0。day = 进入的那天（不传就是真实的今天）。
    skip_tonight：当晚 23:59 不加一天（管理员手动开始时，可能已经很晚，D0 至少留到第二天）；
    到了开始日自动进入（凌晨）时传 False：开始日当天就是 D0，当晚 23:59 进 D1。"""
    if running() and current_day() is None:
        clear_prep_records()
    set_config("game_day", "0")
    set_config("day_epoch", str(int(get_config("day_epoch", "0")) + 1))
    set_config("auto_day", "1")
    d = day or today()
    set_config("auto_day_last", d if skip_tonight else _prev_day(d))    # auto_day_last = 已经推进过哪一天的 23:59（见 tick）
    set_config("lovemail_enabled", "1")
    from . import milestone
    milestone.switches_all_on()                    # 数量公告每一类的播报开关全部打开


def set_auto_day(on: bool, now: str | None = None) -> None:
    """开 / 关自动天数（后台、手机 App、群指令都走这里）。
    打开时只当「昨晚的 23:59 已经推进过」：当晚照常加一天，关着的那几天不补。
    以前记成今天，打开的当晚就被跳过，反复开关天数就一直不动。
    记录已经是今天的不改：今晚推进过了（23:59 那一分钟里关了再开不能加两次），或者手动开始、D0 要留到明天。"""
    set_config("auto_day", "1" if on else "0")
    if on:
        _mark_day(now or today())


def _mark_day(t: str) -> None:
    """管理员刚定下「t 这天是 D 几」：昨晚的 23:59 不用再补，当晚的照常（已经记成 t 的不动）。"""
    if get_config("auto_day_last", "") != t:
        set_config("auto_day_last", _prev_day(t))


def end() -> tuple[bool, str]:
    s = running()
    if not s:
        return False, "现在没有进行中的季度。"
    with get_conn() as conn:
        conn.execute("UPDATE seasons SET status='ended', ended_ts=? WHERE id=?", (int(time.time()), s["id"]))
        conn.execute("INSERT INTO config(key,value) VALUES('season_wiped','0') ON CONFLICT(key) DO UPDATE "
                     "SET value='0', updated_at=datetime('now','localtime')")
    set_config("auto_day", "0")
    set_config("lovemail_enabled", "0")        # 手动结束季度也关心动信：不然每晚的截止预告、公告群提醒照发（档期到期自动结束时本来就会关）
    _archive(s["id"])
    try:
        from . import seasonshare, usage
        try:
            info = seasonshare.build(s) if usage.enabled() else None      # 这一季的概况随上报交给作者
        except Exception:  # noqa: BLE001  算不出概况也照样记一季
            info = None
        usage.count_season(info)
    except Exception:  # noqa: BLE001
        pass
    from . import seasonstaff
    return True, f"⏹️ 「{s['name']}」已结束。核对完存档后发「收尾{seasonstaff.suffix()}」清空本季的角色和互动记录（先预览，再「收尾 确认{seasonstaff.suffix()}」）。"


def save_reminder() -> str:
    """结束季度时发到每位玩家个人群的「收尾前存档」提醒（以前玩家不知道收尾后角色、复盘、时间线、小手机都没了）。"""
    if get_config("season_save_reminder", "1") != "1":
        return ""
    phone = get_config("phone_enabled", "0") == "1"
    return ("📦 管理员「收尾」以后，本季的角色、时间线" + ("、小手机" if phone else "") + "都会清空。趁现在：\n"
            "· 复盘 R12 图片：把喜欢的那场戏存成长图（不加「图片」是文字；房间号见「时间线」）\n"
            "· 时间线：回看这一季的每一场" + ("\n· 小手机里想留的聊天、朋友圈，截图存好" if phone else ""))


async def remind_players(send) -> tuple[int, int]:
    """给每位玩家（不含 NPC）的个人群发 save_reminder。返回 (送达, 没送达)。"""
    from .messaging import push_to_role
    with get_conn() as c:
        ids = [r["id"] for r in c.execute("SELECT id FROM roles WHERE is_npc=0 ORDER BY id")]
    text, ok, bad = save_reminder(), 0, 0
    for rid in ids:
        try:
            done, _ = await push_to_role(rid, text, send, True)
        except Exception:  # noqa: BLE001
            done = False
        ok, bad = ok + int(done), bad + int(not done)
    return ok, bad


async def end_and_report(send, send_image=None) -> tuple[bool, str]:
    """结束季度；「基础」里开了季末报告就顺带给每个玩家发一份（给了 send_image 就先发一句文字、再单独发结算海报），
    「收尾前存档」的提醒并在报告里；没开季末报告就单独发一条提醒到每位玩家的个人群。"""
    ok, msg = end()
    if ok:
        from . import seasonreport
        if seasonreport.enabled():
            sent, bad = await seasonreport.send_all(send, send_image, tail=save_reminder())
            msg += f"\n📖 季末报告：已发给 {sent} 位玩家" + (f"，{bad} 位没发出去（个人群连不上）" if bad else "") + "。"
        elif save_reminder():
            sent, bad = await remind_players(send)
            msg += f"\n📦 已提醒 {sent} 位玩家收尾前存好喜欢的戏" + (f"，{bad} 位没发出去（个人群连不上）" if bad else "") + "。"
        msg += "\n" + await _season_view_to_staff(send)
    return ok, msg


async def _season_view_to_staff(send) -> str:
    """结束季度时自动打开复盘网页，把链接发到后台群（作者定的：不发公告群；没设后台群就不发）。返回给管理员看的一句。"""
    from . import announce, seasonview
    try:
        last = seasonview.latest_ended()
        if not last:
            return ""
        seasonview.publish(last["id"])
        if not seasonview.url(last["id"]):
            return "📖 复盘网页没生成：" + (seasonview.why_no_url() or "看后台「季度与出场 → 往季」。")
        staff = announce.get_backstage()
        if not staff:
            return "📖 复盘网页已打开，但还没设后台群，链接没发出去：在后台「季度与出场 → 往季」里能看到。"
        await send(staff[0], staff[1], seasonview.message(last["id"]))
        return "📖 复盘网页的链接已发到后台群。"
    except Exception:  # noqa: BLE001 发不出去不能拦住结束季度
        import logging
        logging.getLogger(__name__).exception("复盘网页链接没发出去")
        return "📖 复盘网页的链接没发出去，可以在后台「季度与出场 → 往季」里点「发到后台群」。"


def wipe_preview() -> dict[str, int]:
    """收尾会清掉什么、各有多少。角色一直列；其余有才列（以前只列 4 项，论坛帖子、信件、房间也会被删却没说）。
    房间的戏录收尾前存进往季档案（复盘网页、后台往季能看），双选也存（只有后台往季能看）；论坛、信件、心愿不存档。"""
    items = [("角色", "SELECT COUNT(*) FROM roles"),
             ("短信和礼物", "SELECT COUNT(*) FROM messages"),
             ("心动信", "SELECT COUNT(*) FROM lovemails"),
             ("关系线", "SELECT COUNT(*) FROM relations"),
             ("房间（戏录已存档）", "SELECT COUNT(*) FROM rooms"),
             ("前置电话（聊天已存档）", "SELECT COUNT(*) FROM precall_sessions"),
             ("前置电话的资料", "SELECT COUNT(*) FROM precall_profiles"),
             ("论坛帖子", "SELECT COUNT(*) FROM posts"),
             ("论坛图片", "SELECT COUNT(*) FROM forum_images"),
             ("论坛回复", "SELECT COUNT(*) FROM replies"),
             ("信件", "SELECT COUNT(*) FROM letters"),
             ("心愿", "SELECT COUNT(*) FROM wishes"),
             ("出场", "SELECT COUNT(*) FROM entrance"),
             ("双选（结果已存档）", "SELECT COUNT(*) FROM pair_picks"),
             ("拉黑", "SELECT COUNT(*) FROM blocks")]
    out = {}
    with get_conn() as conn:
        for label, sql in items:
            n = conn.execute(sql).fetchone()[0]
            if n or label == "角色":
                out[label] = n
    return out


def loose_ends() -> dict[str, int]:
    """收尾前还没了结的事：没写完的房间、还没到日子的官约、没派送的心动信、没确认的关系线。收尾会一起清掉，清之前先给管理员看。"""
    from . import extensions, lovemail, rooms
    with get_conn() as c:
        rs = c.execute("SELECT * FROM rooms WHERE status='open'").fetchall()
        rels = c.execute("SELECT COUNT(*) FROM relations WHERE confirmed=0").fetchone()[0]
    planned = sum(1 for r in rs if rooms.is_deferred(r))
    return {"rooms": len(rs) - planned, "planned": planned, "letters": len(lovemail.pool_all()) if extensions.is_enabled("lovemail") else 0,
            "rels": rels if extensions.is_enabled("relations") else 0}


def _archive(season_id: int) -> None:
    from . import seasonarchive
    try:
        seasonarchive.snapshot(season_id)
    except Exception:  # noqa: BLE001 存档失败不能拦住结束/收尾
        import logging
        logging.getLogger(__name__).exception("季度档案没存下来")


SEASON_CONFIG_KEYS = ("dinner_state", "dessert_game", "ihave_game", "paranoia_game", "callnum_game", "dinner_game", "guard_state", "hunt_scores",
                      "drink_game", "official_plans")       # 晚餐 / 送甜点 / 我有你没有 / 偏执狂 / 叫号 / 围猎 / 巡逻 / 狩猎排行 / 喝酒 / 计划官约


def _clear_old_switches(wiping: bool = False) -> None:
    from . import deadlines
    last = latest_ended()
    deadlines.clear_old_season(last["ended_ts"] if last else None, wiping)


def wipe() -> None:
    """清空本季数据：角色（连带群位、属性、出场、认群码）、短信、拉黑、心动信、关系线、公开播报、舞会（先存档）、扩展的本季数据。管理员、设置、季度记录都保留。
    清空之前先给刚结束的那一季存一份档案（房间复盘、统计），之后还能在「季度」页回看。"""
    from . import cloudbackup, seasonpool
    cloudbackup.before_wipe()                                                 # 叫法、小类、短信种类马上要清空：开了「备份设置」的先留一份
    last = latest_ended()
    if last and get_config("season_wiped", "1") == "0":
        _archive(last["id"])
    with get_conn() as conn:
        gone_roles = conn.execute("SELECT id, name FROM roles").fetchall()        # 删之前记下来：清插件里按角色记的旧数据要用
    from . import masquerade, precall
    precall.reset_season()
    try:
        masquerade.new_session()                                              # 舞会：这一场先存档（要趁角色还在，存档里有真名对照），再清空
    except Exception as e:  # noqa: BLE001  舞会存不了档不能拦住收尾
        import logging
        logging.getLogger(__name__).warning("[收尾] 舞会存档失败：%s", e)
    for k in ("masq_on", "masq_open_at", "masq_close_at"):                   # 舞会关掉，定好的开场/打烊也取消
        set_config(k, "0")
    with get_conn() as conn:
        conn.execute("DELETE FROM config WHERE key GLOB 'season_reserved:*' OR key GLOB 'season_identity:*'")
        for t in ("pair_picks", "pair_members", "pair_rounds", "tap_outbox", "item_taps", "letter_effects", "letters", "forum_notices", "votes", "replies", "forum_images", "posts", "wishes", "join_requests", "room_lines", "room_members", "rooms", "lovemails", "rel_details", "relations", "messages", "blocks", "entrance_images", "entrance", "bind_codes", "role_attrs", "role_groups", "roles",
                  "public_feed", "phone_reacts", "masq_reacts", "masq_dance_msgs", "masq_invites", "masq_msgs", "masq_sched", "masq_members"):
            conn.execute(f"DELETE FROM {t}")
        conn.execute("DELETE FROM sqlite_sequence WHERE name='rooms'")        # 新季度的 R 号从 1 重新开始
        if not seasonpool.active():
            conn.execute("UPDATE pool_groups SET state='free', room_id=NULL")
        # 存在设置里、记着本季角色的小游戏和计划：上季没「结束晚餐」等的话，新季的入座表里还是上季的人
        conn.execute(f"DELETE FROM config WHERE key IN ({','.join('?' * len(SEASON_CONFIG_KEYS))})", SEASON_CONFIG_KEYS)
        conn.execute("DELETE FROM config WHERE key LIKE 'poke_at:%' OR key LIKE 'alarm_last:%' "
                     "OR key GLOB 'mail_progress:*' OR key GLOB 'sms_drop:*'")
    from . import datekinds, milestone, smskinds, terms
    if seasonpool.active():
        seasonpool.finish()
    datekinds.reset()                                                         # 约会、电话的小类不带到下一季，只留默认的
    smskinds.reset()                                                          # 加的短信种类（小纸条）也一样
    terms.reset()                                                             # 叫法换季回到默认词（档案里存了这一季的）
    milestone.reset()                                                         # 「第 N 次记录」的计数跟着季度清零
    from . import extdata
    try:
        extdata.clear_season()                                                # 扩展按季度存的数据（season_data_set）一起清
        extdata.clear_role_keys([r["id"] for r in gone_roles], [r["name"] for r in gone_roles])   # 老插件按角色存进 data_set 的（先备份）
    except Exception as e:  # noqa: BLE001  插件数据清不掉不能拦住收尾
        import logging
        logging.getLogger(__name__).warning("[收尾] 清插件数据失败：%s", e)
    _clear_old_switches(wiping=True)
    set_config("season_wiped", "1")
    set_config("game_day", "")
    set_config("entrance_active", "0")


def prep_note(what: str) -> str:
    """筹备期的互动到 D0 会清掉（clear_prep_records）：在回执末尾告诉玩家，免得以为白写了。不是筹备期返回空。"""
    return f"\n⏳ 现在是筹备期：{what}到 D0（{running()['start_date'][5:]}）会被清掉，正式开季后再写才会留下。" if phase() == "prep" else ""


def stage_warnings(*, include_drop: bool = True) -> list[str]:
    """「季度状态」里的舞台检查：缺了会让某件事静悄悄做不成的设置，一条一句（缺什么、影响什么、怎么补）。都齐了返回空。"""
    from . import announce, entrance, pool, seasonstaff
    out, name = [], seasonstaff.suffix()               # 好几个季度没收尾时，要发的指令后面带上季度名
    if not announce.get_announce():
        out.append(f"没设公告群：D0 开演、每天换天的播报会改发到后台群（也没有后台群就发不出去）。在全员大群发「设为公告群{name}」。")
    if not announce.get_backstage():
        out.append(f"没设后台群：系统提醒、复盘网页链接收不到。在管理员内部群发「设为后台群{name}」。")
    if not entrance.get_stage():
        out.append(f"没设戏群：「开始出场」用不了。在出场用的群发「设为戏群{name}」。")
    elif entrance.get_stage() == announce.get_announce():
        out.append("戏群和公告群是同一个群（不允许，作者 2026-12-02 定）：论坛、点歌、各种公开播报会混进公告群。"
                   f"在真正演戏的那个群里重新发「设为戏群{name}」。")
    if include_drop and get_config("lovemail_expose", "0") == "1" and not announce.broadcast_targets("lovemail"):
        out.append(f"心动信掉落开着，但戏群和公告群都没设：被风吹散的信没地方发。在演戏用的群里发「设为戏群{name}」。")
    free = pool.counts()["free"]
    if free == 0:
        out.append(f"备用群池没有空群：{tr('约会')}、{tr('电话')}开不了（不会排队）。在空群里发「设为备用群 群号{name}」。")
    elif free < 3:
        out.append(f"备用群池只剩 {free} 个空群，{tr('约会')}多的时候可能不够。")
    if running() and not role_count():
        out.append("还没有玩家建角色：让玩家在自己的个人群发「创建新角色 名字{name}」。")
    return out


def advances_tonight(now: time.struct_time | None = None) -> bool:
    """今晚 23:59 会不会自动加一天（App 首页的标记看这个）。跟 tick 里的判断一致。"""
    s, t = running(), today(now)
    return bool(s and current_day() is not None and get_config("auto_day") == "1"
                and t <= last_end(s) and get_config("auto_day_last", "") < t)


def set_day(n: int, now: str | None = None) -> None:
    """管理员手动设天数。now = 今天的日期（不传就是真实的今天）。
    断线时手动设的，上线后不会再补推进一天；从筹备期设的也算正式开始，和自动进 D0 一样打开自动天数、心动信。"""
    t = now or today()
    s = running()
    if s and current_day() is None:
        clear_prep_records()
        if t <= last_end(s):
            set_config("auto_day", "1")
            set_config("lovemail_enabled", "1")
            from . import milestone
            milestone.switches_all_on()
    _mark_day(t)
    _put_day(n)


def _put_day(n: int) -> None:
    old_day, old_key = current_day(), day_key()
    set_config("game_day", str(n))
    set_config("day_epoch", str(int(get_config("day_epoch", "0")) + 1))   # 换新的计数键，当天的投稿次数等于清零
    from . import lovemail
    lovemail.move_tomorrow(old_key, same_day=old_day == n)                 # 昨晚派送后投的「算明天」的信，占新一天的次数
    from . import milestone
    milestone.new_day()                                                    # 「第 N 次记录」也每天从头数（照长日系统）


def day_summary_line(label: str = "今天") -> str:
    """全员今天（当前 day_key）一共发生了多少：天数推进时发到公告群（那时写「D0 一整天」，免得刚说完「计数已清空」又看到一串数字，以为没清）。撤回的短信、取消的房间不算；
    管理员在上帝模式里「重置今日次数」只影响个人上限，这里照实算。"""
    key = day_key()
    with get_conn() as c:
        room = {r[0]: r[1] for r in c.execute(
            "SELECT kind, COUNT(*) FROM rooms WHERE dkey=? AND status!='cancelled' GROUP BY kind", (key,))}
        msg = {r[0]: r[1] for r in c.execute(
            "SELECT kind, COUNT(*) FROM messages WHERE day=? AND error!='已撤回' GROUP BY kind", (key,))}
        wish = c.execute("SELECT COUNT(*) FROM wishes WHERE dkey=?", (key,)).fetchone()[0]
    parts = [f"{tr(k)} {room.pop(k, 0)} 场" for k in ("约会", "电话", "官约")]
    parts += [f"{tr(k)} {n} 场" for k, n in room.items() if n]             # 微信、踩点、前置电话……有才显示
    parts += [f"短信 {msg.get('sms', 0)} 条", f"礼物 {msg.get('gift', 0)} 份"]
    if wish:
        parts.append(f"{tr('心愿')} {wish} 个")
    return f"🌐 全员{label}：" + "｜".join(parts)


# ---------- 定时 ----------

async def tick(send, announce, now: time.struct_time | None = None) -> str:
    """每 30 秒一次：到开始日进 D0；23:59 自动加一天；档期结束自动关闭。announce 是 (bot_id, group_openid) 或 None。返回做了什么。"""
    s = running()
    if not s:
        return "idle"
    now = now or time.localtime()
    t = today(now)

    async def say(text):
        if announce:
            try:
                await send(*announce, text)
            except Exception:  # noqa: BLE001
                pass

    if current_day() is None and t >= s["start_date"] and t <= last_end(s):
        enter_d0(t, skip_tonight=False)            # 到开始日自动进 D0：当天就是 D0，当晚 23:59 进 D1
        from . import storycal
        sl = storycal.stage_line(0)
        await say(f"📜 「{s['name']}」档期开始，现在是 D0。" + (f"\n🕰️ {sl}" if sl else "") + f"\n⚙️ 已自动打开：自动天数（每天 23:59 加一天）、心动信、数量公告。\n🧹 筹备期的短信、礼物、心动信、{tr('心愿')}已清零，从今天重新算（关系线和房间保留）。")
        return "d0"
    from . import seasonstaff
    _reopen_extended(s, t)
    if t > last_end(s) and get_config("season_closed_notice") != str(s["id"]):
        set_config("season_closed_notice", str(s["id"]))
        set_config("season_closed_prev", get_config("auto_day", "0") + get_config("lovemail_enabled", "1"))   # 延长档期时照这个恢复
        set_config("auto_day", "0")
        set_config("lovemail_enabled", "0")
        await say(f"📅 「{s['name']}」档期（含补戏期）已结束，已自动关闭自动天数和心动信（天数停在 {day_label()}）。\n接下来管理员发「结束季度{seasonstaff.suffix()}」→「收尾{seasonstaff.suffix()}」。")
        return "closed"
    # 自动天数：每天 23:59 加一天。auto_day_last 记「已经推进过哪一天的 23:59」。
    # 23:59 那一分钟机器人不在线（更新重启、断网），第二天上线时补推进一次，不会整季少一天。
    # 停了好几天也只补一天（只看「昨天」）；差得多的让管理员「设置天数」。
    # 老版本自动进 D0 时把 auto_day_last 记成空：不知道推进到哪天了，只在 23:59 推进，不补。
    late = now.tm_hour * 60 + now.tm_min == 1439
    due = t if late else _prev_day(t)
    last = get_config("auto_day_last", "")
    if get_config("auto_day") == "1" and current_day() is not None and last < due and (late or last):
        set_config("auto_day_last", due)
        prev = current_day()
        try:
            counts = "\n" + day_summary_line(f"D{prev} 一整天")          # 换天之前算，换了就是新一天的键了
        except Exception:  # noqa: BLE001
            counts = ""
        if late:
            try:
                from . import milestone
                milestone.queue_due_digest(now)         # 定在 23:59 的汇总：换天前就算好，不然数的是新一天的 0
            except Exception:  # noqa: BLE001  汇总算不出来不能拦住换天（auto_day_last 已经记了，拦住就丢一天）
                pass
            set_config("auto_day_advanced", t)          # 今晚真的换过天了（心动信派送看这个，见 schedule）
        _put_day(prev + 1)
        from . import storycal
        sl = storycal.stage_line(prev + 1)
        counts += f"\n🕰️ {sl}" if sl else ""
        head = (f"📜 自动天数推进：D{prev} → D{prev + 1}（今天的计数已清空）" if late else
                f"📜 自动天数补推进：昨晚 23:59 机器人不在线，现在补上 D{prev} → D{prev + 1}（今天的计数已清空）")
        await say(head + counts)
        return "advanced" if late else "caught_up"
    return "idle"
