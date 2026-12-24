"""好友列表：先选人、再选做什么（作者定，2026-11-23）。「玩家名单」并进来。

· 「好友列表」：名单照旧，下面一人一个按钮，点了直接发「好友列表 张三」。
· 「好友列表 张三」：张三的小卡片（档案、你们的关系线、最近一次来往），下面是能对 TA 做的事：
  短信、送礼、心动信、拉线 → 把对象已经写好的格式填进输入框，补完再发；
  约会、电话 → 今天能用的每一种（小类）一个按钮，多了先选哪一种；约会有预设地点就直接进选地点（datepick.place_card），没有就填进输入框；
  看关系线、看公知、戳一下 → 直接发。功能关着、截止锁上、不是邻座的，不出那个按钮。
· 按钮上的人名照 charprofile.btn_name（简称优先、最多 3 个字）；指令里用全名。
"""
from __future__ import annotations

import time

from .buttons import CARD_PER_ROW, MAX_ROWS
from .db import get_conn
from changri.core.terms import tr

DATES_MAX = 3                                      # 一个人的卡片上最多直接放几种约会
SMS_MAX = 4                                        # 一个人的卡片上最多放几种短信（含默认的）
LIST_MAX = MAX_ROWS * CARD_PER_ROW - 1             # 一条消息放得下的按钮 - 「帮助」（以前写死 24，20 个以后的和「帮助」会被挤掉）


def list_card(me_id: int | None) -> tuple[str, list[tuple[str, str, bool]]]:
    """「好友列表」：(名单正文, 按钮)。不知道是谁（没角色）就只有名单、没有按钮。"""
    from . import charprofile, datepick
    text = charprofile.roster()
    if not me_id:
        return text, []
    shown, more = datepick.people(me_id, LIST_MAX)
    btns = [(charprofile.btn_name(r["name"], r["short"]), f"好友列表 {r['name']}", True) for r in shown]
    hint = f"👇 点名字，看能和 TA 做什么（发短信、送礼、{tr('约会')}……）"
    if more:
        hint += f"\n还有 {more} 位没放下：发「好友列表 名字」"
    return text + "\n\n" + hint, btns + [("帮助", "帮助", True)]


def _last_contact(me_id: int, other_id: int) -> str:
    with get_conn() as c:
        # 对方发给我的只算署了本名的：匿名、自定义署名、化名的短信礼物我不该知道是 TA 发的（时间一对就露了）
        r = c.execute("SELECT kind, sub, from_role_id, created_ts FROM messages WHERE (from_role_id=? AND to_role_id=?) OR (from_role_id=? AND to_role_id=? AND sign='') "
                      "ORDER BY id DESC LIMIT 1", (me_id, other_id, other_id, me_id)).fetchone()
    if not r:
        return ""
    what = (r["sub"] or "短信") if r["kind"] == "sms" else "礼物"
    who = "你给 TA 发了" if r["from_role_id"] == me_id else "TA 给你发了"
    when = time.strftime("%m-%d %H:%M", time.localtime(r["created_ts"]))
    return f"最近：{who}{what}（{when}）"


def _date_buttons(me_id: int, name: str, kind: str = "约会") -> list[tuple[str, str, bool]]:
    """约会 / 电话按钮：今天能用的每一种一个（默认的 + 小类，core/datekinds.py）。停用的、今天不开放的不出，免得点了才说不能用。"""
    from . import datekinds, datepick
    if kind == "约会" and datepick.places_for(me_id):
        return [(w, f"{w} {name}", True) for w in datekinds.open_names(kind, me_id)]               # 下一步选地点
    return [(w, datepick.fill_for(kind, name, word=w), False) for w in datekinds.open_names(kind, me_id)]


def date_card(me, target, kind: str = "约会") -> tuple[str, list[tuple[str, str, bool]]]:
    """「好友列表 张三 约会」：能用的种类多，张三的卡片放不下时，单独一张选哪一种。「好友列表 张三 电话」也一样。"""
    btns = _date_buttons(me["id"], target["name"], kind)
    text = (f"和 {target['name']} 约哪一种？" if kind == "约会" else f"给 {target['name']} 打哪一种？") if btns else f"现在没有可以用的{tr(kind)}，请等管理员开放。"
    return text, btns + [("返回", f"好友列表 {target['name']}", True)]


def person_card(me, target) -> tuple[str, list[tuple[str, str, bool]]]:
    """「好友列表 张三」：(卡片正文, 按钮)。me、target 是角色行。"""
    from . import charprofile, datekinds, dinner, formats, relations, sheets, smskinds, storycal
    name = target["name"]
    p = charprofile.get(target["id"])
    head = f"{p['short']}（{name}）" if p["short"] else name
    lines = [f"📇 {head}", f"{p['gender']} · {p['age']} 岁 · 皮相 {p['look']}"]
    if p["bio"]:
        lines.append(f"签名：{p['bio']}")
    rel = relations.get_rel(me["id"], target["id"]) if formats._relations() else None
    if rel:
        it = next((x for x in relations.list_for(me["id"]) if x["rel_id"] == rel["id"]), None)
        if it:
            lines.append(f"关系线：{it['count']} 段" + ("，轮到你回" if it["pending"] else "") + ("（已确认完成）" if it["confirmed"] else ""))
    last = _last_contact(me["id"], target["id"])
    if last:
        lines.append(last)
    lines.append("\n点下面的事，格式会填进输入框，对象已经写好，补完再发"
                 f"\n{tr('约会')}、{tr('电话')}：在最后写上时间再发，比如：{storycal.example_time()}")

    btns: list[tuple[str, str, bool]] = [(x["name"], formats.form_to(x["name"], name), False) for x in smskinds.open_kinds(me["id"])[:SMS_MAX]]      # 短信和加的种类（小纸条），今天能用的才出
    btns += [("送礼", formats.form_to("送礼", name), False)]
    if formats._lovemail():
        btns.append(("心动信", formats.form_to("心动信", name), False))
    for kind in datekinds.KEYS:
        some = _date_buttons(me["id"], name, kind)
        btns += some if len(some) <= DATES_MAX else [(tr(kind), f"好友列表 {name} {tr(kind)}", True)]      # 太多会把别的按钮挤掉：先选哪一种
    if formats._relations():
        if rel:
            btns.append(("看关系线", f"查看关系线 {name}", True))
        elif not relations.closed_note():
            btns.append(("拉线", f"拉线 {name} ", False))
        if sheets.public() and sheets.get(target["id"], "gongzhi"):
            btns.append(("看公知", f"查看公知 {name}", True))
    if name in dinner.neighbors(me["name"]):
        btns.append(("戳一下", f"戳你一下 {name}", True))
    btns.append(("换个人", "好友列表", True))
    return "\n".join(lines), btns
