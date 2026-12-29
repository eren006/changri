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


def split_name(raw, name):
    """只认完整名字，剩下的是原指令的参数。"""
    value = raw.strip()
    if not name or not value.startswith(name):
        return None
    tail = value[len(name):]
    if tail and not tail[0].isspace():
        return None
    return tail.strip()
