"""催没绑 QQ 的玩家去绑。只在用了 QQ 小号时生效（formats.qq_needed()）：房间群靠绑的 QQ 认人，不绑的话说话不算到场、复盘里记不到。
没用小号时官方机器人自己认得出人，不打扰。
- 回复末尾那一句：没绑的人在自己的个人群里发消息，回完再补一句提醒，每人每天最多一次（plugins/bindnag.py）。
- 每天定时 @ 一次：到点（默认 20:00）在个人群 @ 本人，每人最多催几天（默认 3 天），之后不再定时 @，回复末尾那句照旧。
- 后台总览「需要处理」列出还有几个人没绑（admin/common.py）。
NPC 不催；没认好个人群的不催（没地方发）。"""
import json
import re
import time

from .db import get_config, get_conn, get_int, set_config
from .formats import qq_needed

_TAIL_KEY = "bind_nag_tail"         # {角色 id: "YYYY-MM-DD"}：回复末尾那句今天发过没有
_COUNT_KEY = "bind_nag_count"       # {角色 id: 已经定时 @ 过几次}
_DAILY_KEY = "bind_nag_daily_date"  # 定时 @ 今天跑过没有
_LATE_WINDOW = 180                  # 到点后 3 小时内还没跑（比如刚好重启）就补跑；再晚就算了，免得半夜 @ 人

BIND_HOWTO = "在你的个人群里发「绑定QQ 你的QQ号」（填你自己正在用的 QQ 号）。"
WARNING = ("⚠️ 你还没绑 QQ：房间群里认人靠 QQ 号，不绑的话你在房间群里说的话认不出是你，不算到场，"
           "复盘里也记不到你的戏，群里发指令也认不出你。")


def enabled() -> bool:
    return qq_needed() and get_config("bind_nag", "1") == "1"


def days() -> int:
    return max(0, min(30, get_int("bind_nag_days", 3)))


def daily_hm() -> int | None:
    """每天几点 @（当天的第几分钟）；写错了按 20:00。"""
    m = re.fullmatch(r"\s*(\d{1,2}):?(\d{2})\s*", get_config("bind_nag_hm", "20:00") or "")
    if not m or int(m[1]) > 23 or int(m[2]) > 59:
        return 20 * 60
    return int(m[1]) * 60 + int(m[2])


def unbound() -> list:
    """还没绑 QQ 的玩家（不含 NPC，只算认好了个人群的）。按建角色的先后排。"""
    with get_conn() as conn:
        return conn.execute(
            "SELECT r.id, r.name FROM roles r WHERE r.is_npc=0 "
            "AND EXISTS (SELECT 1 FROM role_groups g WHERE g.role_id=r.id AND COALESCE(g.group_openid,'')!='') "
            "AND NOT EXISTS (SELECT 1 FROM person_qq q WHERE q.member_openid=r.member_openid) ORDER BY r.id").fetchall()


def admin_hint(rows) -> str:
    """给管理员看的一句话（总览「需要处理」和开季前清单共用）：甲和乙还没有绑定真实 QQ 号，请让他们……"""
    names = [r["name"] for r in rows]
    if not names:
        return ""
    if len(names) > 5:
        who = "、".join(names[:5]) + f" 等 {len(names)} 人"
    elif len(names) == 1:
        who = names[0]
    else:
        who = "、".join(names[:-1]) + "和" + names[-1]
    them = " TA " if len(names) == 1 else "他们"
    return f"{who}还没有绑定真实 QQ 号，请让{them}在自己的个人群里发「绑定QQ 自己的QQ号」绑定，不然无法进行复盘。"


def is_unbound(role_id: int) -> bool:
    with get_conn() as conn:
        return conn.execute("SELECT 1 FROM roles r WHERE r.id=? AND r.is_npc=0 "
                            "AND NOT EXISTS (SELECT 1 FROM person_qq q WHERE q.member_openid=r.member_openid)", (role_id,)).fetchone() is not None


def _load(key: str) -> dict:
    try:
        v = json.loads(get_config(key, "{}") or "{}")
        return v if isinstance(v, dict) else {}
    except ValueError:
        return {}


def _today(now: float | None = None) -> str:
    return time.strftime("%Y-%m-%d", time.localtime(now or time.time()))


def tail_text(role_id: int, now: float | None = None) -> str:
    """这个人在个人群里发了消息：今天该补提醒就返回提醒的话，不该就返回空。发出去以后调 mark_tail。"""
    if not enabled() or not is_unbound(role_id):
        return ""
    if _load(_TAIL_KEY).get(str(role_id)) == _today(now):
        return ""
    return f"{WARNING}\n{BIND_HOWTO}"


def mark_tail(role_id: int, now: float | None = None) -> None:
    today = _today(now)
    sent = {k: v for k, v in _load(_TAIL_KEY).items() if v == today}     # 只留今天的，不越攒越多
    sent[str(role_id)] = today
    set_config(_TAIL_KEY, json.dumps(sent))


def take_tail(role_id: int, now: float | None = None) -> str:
    """tail_text + mark_tail 一起做（不关心发没发出去的地方用）。"""
    text = tail_text(role_id, now)
    if text:
        mark_tail(role_id, now)
    return text


def due_daily(now: float | None = None) -> bool:
    """现在该不该跑今天的定时 @：开着、催的天数不是 0、到点了（3 小时内）、今天还没跑。"""
    if not enabled() or not days():
        return False
    t = time.localtime(now or time.time())
    cur, start = t.tm_hour * 60 + t.tm_min, daily_hm()
    if not (start <= cur < start + _LATE_WINDOW):
        return False
    return get_config(_DAILY_KEY, "") != _today(now)


def daily_targets() -> list[tuple[int, str]]:
    """今天要 @ 的人和要发的话：没绑、还没催满天数的。"""
    counts, n = _load(_COUNT_KEY), days()
    out = []
    for r in unbound():
        k = counts.get(str(r["id"]), 0)
        if k >= n:
            continue
        last = "（这是最后一次定时提醒）" if k + 1 >= n else ""
        out.append((r["id"], f"{WARNING}\n{BIND_HOWTO}{last}"))
    return out


def mark_daily(sent_ids: list[int], now: float | None = None) -> None:
    counts = _load(_COUNT_KEY)
    for rid in sent_ids:
        counts[str(rid)] = counts.get(str(rid), 0) + 1
    set_config(_COUNT_KEY, json.dumps(counts))
    set_config(_DAILY_KEY, _today(now))


async def push_daily(send, now: float | None = None) -> int:
    """跑今天的定时 @。返回发出去几条。发不出去的（个人群里没有机器人等）不算次数，明天再试。"""
    from . import messaging
    if not due_daily(now):
        return 0
    done = []
    for rid, text in daily_targets():
        ok, _ = await messaging.push_to_role(rid, text, send, at=True)
        if ok:
            done.append(rid)
    mark_daily(done, now)
    return len(done)
