"""公知、关系线的截止时间：后台可选填，不填就没有截止，和以前完全一样。按运行机器人的电脑的本地时间算。

· 公知截止后：自动对所有人展示（不用管理员再去开「展示公知」），公告群播一句（tick），玩家不能再交、也不能再改；
  管理员在后台照样能改文字。「展示公知」开关留着当后门：可以提前手动打开；要延后就改截止时间。
· 二表截止后：只是不能再交、再改，不展示、不播报；截止时间也可以不设。
· 公知、二表截止前（默认 12 小时、1 小时）：在个人群 @ 还没交的人，只发给本人（nag）。
· 关系线截止后：全部锁定、只能看（relations.closed_note）（作者定，2026-11-22）。
存成 "YYYY-MM-DD HH:MM"，空字符串 = 没有截止。
"""
from __future__ import annotations

import json
import time
from datetime import datetime

from .db import get_config, get_conn, set_config

KEYS = {"gongzhi": "gongzhi_deadline", "erbiao": "erbiao_deadline", "rel": "rel_deadline"}
NAMES = {"gongzhi": "公知", "erbiao": "二表", "rel": "关系线"}
NAG_KINDS = ("gongzhi", "erbiao")          # 截止前要催没交的人的
NAG_TRIES = 3                              # 一个人的一次催交最多试几回（个人群没开主动发言等）
FMT = "%Y-%m-%d %H:%M"


def get(which: str) -> str:
    return (get_config(KEYS[which], "") or "").strip()


def parse(raw: str) -> str | None:
    """后台填的值规整成 "YYYY-MM-DD HH:MM"。空 → ""（清掉截止）；看不懂 → None。网页的 datetime-local 带 T，也收。"""
    raw = (raw or "").strip().replace("T", " ")
    if not raw:
        return ""
    for f in (FMT, "%Y-%m-%d %H:%M:%S", "%Y-%m-%d"):
        try:
            return datetime.strptime(raw, f).strftime(FMT)
        except ValueError:
            continue
    return None


def set(which: str, raw: str) -> bool:
    """改截止时间。顺手把「重新开放」清掉：新的截止时间重新算。"""
    v = parse(raw)
    if v is None:
        return False
    if v != get(which):                                 # 从什么时候起算：设的时候已经过了的提醒点不补催
        set_config(f"{which}_deadline_set_ts", str(int(time.time())))
    set_config(KEYS[which], v)
    set_config(REOPEN[which], "0")
    return True


# 管理员的手动后门：截止以后按「重新开放」，玩家又能交/写；再按一次「重新关闭」又锁上。同一个按钮来回切。
# 只管能不能写，不管公知展不展示（截止了照样对所有人展示）。
REOPEN = {"gongzhi": "gongzhi_reopened", "erbiao": "erbiao_reopened", "rel": "rel_reopened"}


def clear_old_season(ended_ts: int | None, wiping: bool = False) -> None:
    """上一季的公知展示、截止时间、「重新开放」不带到下一季（以前新季公知一交就公开、二表和关系线一开始就锁着）。
    结束季度以后才设、还没到的截止时间是给下一季准备的，留着。没有结束过的季度就什么都不动。
    wiping：收尾时叫。公知展示、重新开放一律清（常在结束以后才打开给大家看）；已经过了的截止时间也清。
    不是收尾（开始季度时叫）：只清结束之前留下的，给更新前就收过尾的补一次。"""
    if not ended_ts:
        return
    before = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(ended_ts))
    with get_conn() as c:
        at = {r["key"]: r["updated_at"] for r in c.execute("SELECT key, updated_at FROM config")}
    old = lambda k: k in at and at[k] <= before
    for which, key in KEYS.items():
        if old(key) or (wiping and passed(which)):
            set_config(key, "")
        if wiping or old(REOPEN[which]):
            set_config(REOPEN[which], "0")
    if wiping or old("gongzhi_public"):
        set_config("gongzhi_public", "0")


def reopened(which: str) -> bool:
    return get_config(REOPEN[which], "0") == "1"


def set_reopened(which: str, on: bool) -> None:
    set_config(REOPEN[which], "1" if on else "0")


def locked(which: str, now: float | None = None) -> bool:
    """过了截止时间、管理员也没有重新开放：玩家不能写。"""
    return passed(which, now) and not reopened(which)


def passed(which: str, now: float | None = None) -> bool:
    d = get(which)
    if not d:
        return False
    try:
        at = datetime.strptime(d, FMT).timestamp()
    except ValueError:
        return False
    return (time.time() if now is None else now) >= at


GONGZHI_NOTICE = "📜 公知已截止，可以互相查看了。发「查看公知」看所有人的。"


async def tick(send, announce, now: float | None = None) -> bool:
    """定时检查（跟季度的定时任务一起，30 秒一次）：公知过了截止时间，往公告群播一句。
    每个截止时间只播一次：记下播过的是哪个时间，管理员改了截止时间会再播。没设公告群就先不播、也不记，设了以后补播。
    返回这次播了没有。"""
    from . import extensions, sheets
    at = get("gongzhi")
    if not extensions.is_enabled("relations") or not sheets.enabled("gongzhi"):    # 功能或公知开关关着：玩家查不了、后台也改不了截止时间，不播
        return False
    if not at or not passed("gongzhi", now) or get_config("gongzhi_deadline_announced", "") == at or not announce:
        return False
    set_config("gongzhi_deadline_announced", at)        # 先记再发：发失败也不会每 30 秒刷一遍
    await send(*announce, GONGZHI_NOTICE)
    return True


def label(which: str) -> str:
    """给玩家看的短写法，比如「11-25 20:00」。没有截止返回空。"""
    return get(which)[5:]


# ---------- 截止前催交 ----------

def nag_hours() -> list[float]:
    """截止前几小时催，从大到小；写错的跳过。关着返回空。"""
    if get_config("sheet_nag", "1") != "1":
        return []
    out = {}
    for x in (get_config("sheet_nag_hours", "12,1") or "").replace("，", ",").replace("、", ",").split(","):
        try:
            h = float(x)
        except ValueError:
            continue
        if 0 < h <= 720:
            out[h] = 1
    return sorted(out, reverse=True)


def _left(seconds: float) -> str:
    m = max(1, round(seconds / 60))
    if m < 60:
        return f"{m} 分钟"
    h = round(seconds / 3600)
    return f"{h} 小时" if h < 48 else f"{round(seconds / 86400)} 天"


def missing(which: str) -> list:
    """还没交的玩家（不含 NPC，只算认好了个人群的）。"""
    with get_conn() as c:
        return c.execute("SELECT r.id, r.name FROM roles r WHERE r.is_npc=0 "
                         "AND EXISTS (SELECT 1 FROM role_groups g WHERE g.role_id=r.id AND COALESCE(g.group_openid,'')!='') "
                         "AND NOT EXISTS (SELECT 1 FROM sheets s WHERE s.role_id=r.id AND s.kind=?) ORDER BY r.id", (which,)).fetchall()


async def nag(send, now: float | None = None) -> int:
    """到了提醒点，在个人群 @ 还没交的人。每个提醒点每人一次；停机错过几个点只补最近的那个；
    没发出去的下一轮再试，最多 NAG_TRIES 回。改了截止时间重新算。返回发出去几条。"""
    from . import extensions, messaging
    from .buttons import Btn
    hours = nag_hours()
    if not hours or not extensions.is_enabled("relations"):
        return 0
    now = time.time() if now is None else now
    sent = 0
    from . import sheets
    for which in NAG_KINDS:
        at = get(which)
        if not at or passed(which, now) or not sheets.enabled(which):   # 这一项关着就不催
            continue
        try:
            end = datetime.strptime(at, FMT).timestamp()
            since = float(get_config(f"{which}_deadline_set_ts", "0") or 0)
        except ValueError:
            continue
        due = [h for h in hours if since < end - h * 3600 <= now]
        if not due:
            continue
        mark = f"{at}|{min(due):g}"
        try:
            st = json.loads(get_config(f"{which}_nag_state", "") or "{}")
        except ValueError:
            st = {}
        tries = st["tries"] if isinstance(st, dict) and st.get("mark") == mark else {}
        for r in missing(which):
            k = str(r["id"])
            if tries.get(k, 0) >= NAG_TRIES:             # 发成功的直接记满
                continue
            name = NAMES[which]
            ok, _ = await messaging.push_to_role(
                r["id"], f"⏰ {name}还有 {_left(end - now)}截止（{label(which)}），你还没交。\n发「提交{name} 内容」，可以带图。",
                send, buttons=[Btn(f"交{name}", f"提交{name} ", enter=False)])
            tries[k] = NAG_TRIES if ok else tries.get(k, 0) + 1
            sent += ok
            set_config(f"{which}_nag_state", json.dumps({"mark": mark, "tries": tries}))    # 发一个记一个：中途重启不会重发
    return sent


NOW_COOLDOWN = 600         # 后台「催没交的人」两次之间隔 10 分钟，免得手滑连点


def now_wait(which: str, now: float | None = None) -> int:
    """还要等几分钟才能再按一次「催没交的人」；0 = 可以按。"""
    try:
        last = float(get_config(f"{which}_nag_now_ts", "0") or 0)
    except ValueError:
        last = 0
    return max(0, -int(-(last + NOW_COOLDOWN - (time.time() if now is None else now)) // 60))


def unreachable(which: str) -> list[str]:
    """没交、又没有认好个人群的玩家：催不到，要管理员自己去说。"""
    with get_conn() as c:
        return [r["name"] for r in c.execute(
            "SELECT r.name FROM roles r WHERE r.is_npc=0 AND NOT EXISTS (SELECT 1 FROM role_groups g WHERE g.role_id=r.id AND COALESCE(g.group_openid,'')!='') "
            "AND NOT EXISTS (SELECT 1 FROM sheets s WHERE s.role_id=r.id AND s.kind=?) ORDER BY r.id", (which,))]


async def nag_now(which: str, send, now: float | None = None) -> tuple[list[str], list[str]]:
    """管理员按「催没交的人」：在个人群 @ 每个没交的玩家，只发给本人。返回 (催到的, 没发出去的)。
    跟截止前的自动催互不影响；先记时间再发，连点两下不会催两遍。"""
    from . import messaging
    from .buttons import Btn
    name, t = NAMES[which], time.time() if now is None else now
    set_config(f"{which}_nag_now_ts", str(t))
    due = ""
    if get(which) and not passed(which, t):
        due = f"，{label(which)} 截止（还有 {_left(datetime.strptime(get(which), FMT).timestamp() - t)}）"
    ok, bad = [], []
    for r in missing(which):
        done, _ = await messaging.push_to_role(r["id"], f"📮 管理员提醒：你还没交{name}{due}。\n发「提交{name} 内容」，可以带图。",
                                               send, buttons=[Btn(f"交{name}", f"提交{name} ", enter=False)])
        (ok if done else bad).append(r["name"])
    return ok, bad
