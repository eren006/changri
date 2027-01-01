"""多人同时管理季度时，认后台群和管理员，不按指令里的名字跳转。"""
from contextlib import nullcontext
from time import monotonic

from . import db, season, announce

_previews = {}


def enabled():
    if not hasattr(db, "workspace_key") or db.LEGACY_SINGLE:
        return False
    from . import seasonstore
    return bool(seasonstore.list_keys())


def allowed(bot, group):
    return not enabled() or (bool(group) and bot == db.current_bot()
                             and announce.get_backstage() == (bot, group))


def title():
    if not enabled():
        return ""
    row = season.running()
    if not row and season.phase() == "ended":
        row = season.latest_ended()
    if not row:
        pending = season.booked()
        row = pending[0] if len(pending) == 1 else None
    return f"「{row['name']}」" if row else ""


def preview(group, member, row, *, confirm=False):
    """确认限同一管理员、同一后台群、同一份待收尾记录，一次有效。"""
    now = monotonic()
    for k, (_, expires) in list(_previews.items()):
        if expires <= now:
            _previews.pop(k, None)
    person = (db.current_bot(), member)
    target = (db.workspace_key(), group, row["id"], row["name"], row["ended_ts"])
    if not confirm:
        _previews[person] = (target, now + 300)
        return True
    seen = _previews.pop(person, None)
    return bool(seen and seen[0] == target and seen[1] > now)


def receipt():
    """开季、收尾完成后只有本次回执使用新状态，之前排队的消息仍按原来的季度核对。"""
    if enabled():
        from . import seasonroute
        return seasonroute._received()
    return nullcontext()


def names():
    """这个群所在的季度现在能用哪个名字：进行中的；没有就是结束没收尾的；再没有就是预订的（可能好几个）。"""
    if row := season.running():
        return [row["name"]]
    if season.phase() == "ended" and (row := season.latest_ended()):
        return [row["name"]]
    return [r["name"] for r in season.booked()]


def waiting():
    """还没收尾的季度名。只有一个时，指令不用写季度名。"""
    if not enabled():
        return []
    from . import seasonroute, seasonstore
    return seasonroute.unfinished(seasonstore.list_keys())


def suffix():
    """给人看的指令后面要不要带季度名：有好几个季度没收尾时是「 海边」，平时是空串。"""
    mine = names() if len(waiting()) > 1 else []
    return " " + mine[0] if mine else ""


def check(command, raw, mine, keep=lambda parts: 0, *, example="", need=True, exact=False):
    """核对指令里的季度名，返回（去掉季度名以后的内容, 不能执行的原因）。没有默认季度（作者 2026-12-31 定）：
    还有别的季度没收尾，没写季度名就不执行，回一句能照抄的。
    mine 是这个群能写的季度名；keep 数出开头有几段是指令自己要的内容，多出来的多半是写错的季度名；
    example 是没写内容时拿来举例的；exact 的指令（结束、开关自动天数）后面除了季度名不能有别的。"""
    from . import seasonroute, seasonstore
    raw = seasonroute.strip_at(raw)
    if not enabled():
        rest, _ = seasonroute.split_season(raw, mine)
        return (rest or raw.strip() if example == "阿姨" else rest), ""
    stores = seasonroute.all_names(seasonstore.list_keys())
    rest, name = seasonroute.split_season(raw, [n for s in stores for n in s])
    if name and not rest and example == "阿姨":            # 「创建NPC 海边」：只写了一个词，那是 NPC 的名字
        rest, name = name, ""
    if name and name not in mine:
        here = f"这个群属于「{mine[0]}」，在这里只能管「{mine[0]}」。" if mine else "这个群不归它管。"
        return rest, f"没有执行：{here}要管「{name}」，请到它自己的后台群里发。"
    parts, all_waiting = rest.split(), waiting()
    good = parts[:keep(parts)]
    odd = " ".join(parts[len(good):])
    must = need and len(all_waiting) > 1 and bool(mine)
    if exact and odd and name:
        return rest, f"没有执行：多写了「{odd}」。请照着发一条消息：\n{command} {name}"
    if name or not (must or (exact and odd)):
        return rest, ""
    listed = "、".join(all_waiting)
    why = f"没有叫「{odd}」的季度（现在有：{listed}）" if odd else f"现在有 {len(all_waiting)} 个季度（{listed}），要写明是哪一个"
    line = " ".join(x for x in (command, " ".join(good) or example, mine[0] if mine else "") if x)
    return rest, f"没有执行：{why}。请照着发一条消息：\n{line}" + ("\n\n要管别的季度，请到它自己的后台群里发。" if len(all_waiting) > 1 else "")
