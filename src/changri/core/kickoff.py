"""开始前一天和正式开始那天，在个人群里跟每个玩家说一声（作者 2026-12-26 定）。

· 开始前一天：手上还有没确认的关系线的，@ TA 一次，一人一行「确认 / 先看看」。设了关系线截止时间的，改在截止前一天发（截止后就不能确认了）。
  一条消息最多 5 行按钮，超过 5 个人的，这一批都确认了再出下一批（next_batch，plugins/relations.py 确认完叫）。
· 进 D0 那天：说一声开始了，挂「约人」「发短信」「看看有谁」。
都不在半夜发：0 点进 D0，也等到早上 9 点。没发到的存进 waiting_notices，TA 一说话就补（core/undelivered.py）。
"""
from __future__ import annotations

import json
import time
from datetime import datetime, timedelta

from .buttons import Btn, Rows, card, width
from .db import get_config, get_conn, set_config
from .terms import tr

FROM_HOUR, TO_HOUR = 9, 23         # 只在这几个钟头里 @ 人
NOON = 12                          # 前一天从中午开始发
BATCH = 5                          # 一条消息最多 5 行按钮，一人一行
REL_KEY, D0_KEY = "kickoff_rel", "kickoff_d0"


def _load(key: str, mark: str) -> dict:
    """{角色编号: …}；mark 变了（换了季度、改了时间）就从头算。"""
    try:
        d = json.loads(get_config(key, "") or "{}")
    except ValueError:
        d = {}
    return d["who"] if isinstance(d, dict) and d.get("mark") == mark and isinstance(d.get("who"), dict) else {}


def _save(key: str, mark: str, who: dict) -> None:
    set_config(key, json.dumps({"mark": mark, "who": who}))


def _players() -> list[int]:
    with get_conn() as c:
        return [r["id"] for r in c.execute("SELECT id FROM roles WHERE is_npc=0 ORDER BY id")]


# ---------- 开始前一天：确认关系线 ----------

def rel_end() -> tuple[datetime, bool] | None:
    """(到什么时候为止, 是不是关系线截止时间)。没有要提醒的返回 None。"""
    from . import deadlines, relations, season
    s = season.running()
    if not s or relations.closed_note() or get_config("rel_confirm_nag", "1") != "1":
        return None
    at = deadlines.get("rel")
    if at and not deadlines.passed("rel"):
        try:
            return datetime.strptime(at, deadlines.FMT), True
        except ValueError:
            return None
    if season.current_day() is not None:
        return None
    return datetime.fromisoformat(s["start_date"]), False


def rel_due(now: datetime) -> str:
    """现在该不该发：该发就返回这一次的标记，不该发是空串。"""
    from . import season
    got = rel_end()
    if not got:
        return ""
    end = got[0]
    since = datetime(end.year, end.month, end.day, NOON) - timedelta(days=1)
    return f"{season.running()['id']}|{end:%Y-%m-%d %H:%M}" if since <= now < end and FROM_HOUR <= now.hour < TO_HOUR else ""


def unconfirmed(role_id: int) -> list[dict]:
    """还没确认的关系线，在等 TA 回的排前面。"""
    from . import relations
    rows = [x for x in relations.list_for(role_id) if not x["confirmed"] and x["count"]]
    return sorted(rows, key=lambda x: not x["pending"])


def _confirm_label(name: str) -> str:
    """「确认 阿川」。名字长的放不下：先省掉空格，再不行截短。"""
    from . import charprofile
    short = charprofile.btn_name_of(name)
    if width(f"确认 {short}") <= 12:
        return f"确认 {short}"
    while width(f"确认{short}") > 12:
        short = short[:-2] + "…" if short.endswith("…") else short[:-1] + "…"
    return f"确认{short}"


def rel_card(rows: list[dict], head: str) -> tuple[str, str, list]:
    """→ (发不了按钮时的文字, 排好版的正文, 按钮)。"""
    mine = [x["other_name"] for x in rows if x["pending"]]
    theirs = [x["other_name"] for x in rows if not x["pending"]]
    quote = ([f"在等你回：{'、'.join(mine)}"] if mine else []) + ([f"你写完了，等对方：{'、'.join(theirs)}"] if theirs else [])
    tip = "两边都写好了就点确认。点了两边都算完成，之后还能接着写。"
    more = [f"还有 {len(rows) - BATCH} 个，这几个都确认了再给你。"] if len(rows) > BATCH else []
    btns = Rows([b for x in rows[:BATCH] for b in (Btn(_confirm_label(x["other_name"]), f"确认关系线 {x['other_name']}"),
                                                   Btn("先看看", f"查看关系线 {x['other_name']}", style="secondary"))])
    btns.per_row = 2
    plain = "\n".join([head, *quote, "两边都写好了就发「确认关系线 名字」，想先看内容发「查看关系线 名字」。确认了两边都算完成，之后还能接着写。"])
    return plain, card(head, quote, [tip, *more]), btns


async def rel_nag(send, now: datetime | None = None) -> int:
    """定时任务：到时候了，给每个还有没确认的关系线的玩家发一条。每人一次。返回发到了几个人。"""
    from . import messaging, undelivered
    from .errlog import is_content_error
    now = now or datetime.now()
    mark = rel_due(now)
    if not mark:
        return 0
    end, is_deadline = rel_end()
    day = "今天" if end.date() == now.date() else "明天"
    who, n = _load(REL_KEY, mark), 0
    for rid in _players():
        if str(rid) in who:
            continue
        rows = unconfirmed(rid)
        if not rows:                          # 现在没有的先不记：当天晚上又开了新线，还来得及提醒
            continue
        head = f"关系线{day} {end:%H:%M} 截止，你还有 {len(rows)} 条没确认。" if is_deadline else f"明天就正式开始了，你还有 {len(rows)} 条关系线没确认。"
        plain, md, btns = rel_card(rows, head)
        who[str(rid)] = [x["rel_id"] for x in rows[:BATCH]]
        _save(REL_KEY, mark, who)             # 先记再发：中途重启不会发两遍
        ok, info = await messaging.push_to_role(rid, plain, send, True, btns, md)
        if not ok and not is_content_error(info):
            undelivered.save(rid, plain, "rel", True, btns, md)
        n += ok
    return n


def next_batch(role_id: int, now: datetime | None = None) -> tuple[str, str, list] | None:
    """TA 刚确认完一条：上一批都确认了、后面还有，就给下一批的卡片。不在提醒那段时间里、还没确认完返回 None。"""
    got = rel_end()
    if not got or (now or datetime.now()) >= got[0]:
        return None
    from . import season
    mark = f"{season.running()['id']}|{got[0]:%Y-%m-%d %H:%M}"
    who = _load(REL_KEY, mark)
    shown = who.get(str(role_id))
    rows = unconfirmed(role_id)
    if not shown or not rows or any(x["rel_id"] in shown for x in rows):
        return None
    who[str(role_id)] = [x["rel_id"] for x in rows[:BATCH]]
    _save(REL_KEY, mark, who)
    return rel_card(rows, f"还有 {len(rows)} 条关系线没确认。")


# ---------- 正式开始那天 ----------

D0_TEXT = "从今天起，短信、约会都会记下来。先去认识一个人吧。"


async def d0_hello(send, now: datetime | None = None) -> int:
    """定时任务：进了 D0，跟每个玩家说一声。只发给开始时已经有角色的人，每人一次；换天了还没发的就算了。"""
    from . import messaging, season, undelivered
    from .errlog import is_content_error
    now = now or datetime.now()
    if season.current_day() != 0 or season.phase() != "playing" or get_config("d0_hello", "1") != "1":
        return 0
    mark = str(season.running()["id"])
    if not (FROM_HOUR <= now.hour < TO_HOUR):
        return 0
    try:
        st = json.loads(get_config(D0_KEY, "") or "{}")
    except ValueError:
        st = {}
    if not isinstance(st, dict) or st.get("mark") != mark:
        st = {"mark": mark, "left": _players()}
        set_config(D0_KEY, json.dumps(st))
    n, alive = 0, {*_players()}
    head, body = "📜 今天正式开始，现在是 D0。", tr(D0_TEXT)
    btns = [Btn("约人", tr("约会")), Btn("发短信", "短信", style="secondary"), Btn("看看有谁", "好友列表", style="secondary")]
    while st["left"]:
        rid = st["left"].pop(0)
        set_config(D0_KEY, json.dumps(st))
        if rid not in alive:
            continue
        ok, info = await messaging.push_to_role(rid, f"{head}\n{body}\n发「{tr('约会')}」约人，发「短信」给人发短信，发「好友列表」看看有谁。", send, True, btns, card(head, [], [body]))
        if not ok and not is_content_error(info):
            undelivered.save(rid, f"{head}\n{body}", "d0", True, btns, card(head, [], [body]))
        n += ok
    return n
