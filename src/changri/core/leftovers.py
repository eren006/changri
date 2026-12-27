"""关掉一个功能时，还有什么没处理完。关了以后指令停用、后台页面也藏起来，这些东西就停在那里；
关的时候说一声，关着时也写在功能卡片上，免得管理员忘了、又找不到地方看。"""
from .db import get_conn
from .terms import tr


def _count(sql: str) -> int:
    with get_conn() as c:
        return c.execute(sql).fetchone()[0]


def _lovemail() -> str:
    from . import lovemail
    n = len(lovemail.pool_all())
    return f"还有 {n} 封心动信没派送" if n else ""


def _letters() -> str:
    n = _count("SELECT COUNT(*) FROM letters WHERE status='held'")
    return f"还有 {n} 封信被羽毛笔扣着，没寄到" if n else ""


def _wishes() -> str:
    from . import wishes
    n = len(wishes.list_open())
    return f"还有 {n} 条{tr('心愿')}挂着没人摘" if n else ""


def _relations() -> str:
    n = _count("SELECT COUNT(*) FROM relations WHERE confirmed=0")
    return f"还有 {n} 条关系线没确认" if n else ""


def _joinreq() -> str:
    n = _count("SELECT COUNT(*) FROM join_requests q JOIN rooms r ON r.id=q.room_id WHERE q.status='pending' AND r.status='open'")
    return f"还有 {n} 个加入申请没人回" if n else ""


def _entrance() -> str:
    from . import entrance
    return f"出场还在进行，轮到「{entrance.current()['name']}」" if entrance.state() == "on" else ""


def _pairpick() -> str:
    from . import pairpick
    return pairpick.leftover()


_CHECKS = {"lovemail": _lovemail, "letters": _letters, "wishes": _wishes, "relations": _relations, "joinreq": _joinreq, "entrance": _entrance, "pairpick": _pairpick}
_AFTER = {"wishes": "重新打开后，没满 24 小时的还能摘"}


def note(ext_id: str) -> str:
    """没处理完的事，一句话；没有就是空串。数不出来不能挡住开关。"""
    if ext_id not in _CHECKS:
        return ""
    try:
        what = _CHECKS[ext_id]()
    except Exception:  # noqa: BLE001
        import logging
        logging.getLogger(__name__).exception("数没处理完的事出错：%s", ext_id)
        return ""
    return f"{what}。关着时会停在那里，{_AFTER.get(ext_id, '重新打开后接着来')}。" if what else ""
