"""QQ 号掉线备案：监听用的 QQ 号掉线时，房间 QQ 群里的发言记不进复盘。这时把进行中的戏挪到小手机上写。

- 掉线（qqwatch 发出掉线提醒的同时）：记下哪个 QQ 号掉了；小手机没开就自动打开（记住是「自动开的」）；
  通知所有玩家暂停在 QQ 群回戏、到小手机上接着写，附上各自的激活码（plugins/qqwatch.py 发）。
- 掉线期间：这个号管的房间群在小手机上可以发言（平时只能看），写的内容进同一份复盘记录，接着原来的进度。
- 恢复：所有掉线的号都回来了才算恢复；小手机是自动开的就关回去；通知大家回 QQ 群接着写。
几个季度同时开着时：小号是共用的，所以开关、检查结果都看原季度那份；掉线记录、小手机开关、通知玩家各季各做各的。
设置项 qqdown_phone_fallback（默认关，在「QQ 小号与群号组（双骰）」页打开）。要先在「小手机」页把端口、网址准备好，否则玩家打不开（ready() 会列出缺什么）。
"""
from __future__ import annotations

import json

from . import pool, qqpool, seasonpool
from .db import get_config, get_conn, set_config

DOWN_KEY = "qqdown_links"            # 正在掉线、已经切到小手机的 QQ 号连接（JSON 列表）
AUTO_KEY = "qqdown_phone_auto"       # 1 = 小手机是因为掉线自动打开的，恢复后要关回去


def enabled() -> bool:
    """各季共用一个开关：「QQ 小号与群号组」页不管从哪个季度打开，都存在原季度那份里。"""
    with seasonpool.root():
        return get_config("qqdown_phone_fallback", "0") == "1"


def _base_url() -> str:
    """玩家用的小手机网址。这一季没单独填的（建季度时还没设好小手机），用原季度的：各季是同一个小手机。"""
    own = get_config("phone_base_url", "").strip()
    if not own:
        with seasonpool.root():
            own = get_config("phone_base_url", "").strip()
    return own.rstrip("/")


def _net_ok() -> bool:
    """「检查玩家能不能打开」通过了没有。端口是共用的，在哪个季度的「小手机」页检查的都算。"""
    def passed():
        try:
            return (json.loads(get_config("phone_net_last", "") or "null") or {}).get("state") == "ok"
        except ValueError:
            return False
    if passed():
        return True
    with seasonpool.root():
        return passed()


def ready() -> list[str]:
    """备案能不能用：返回还缺的东西（空 = 准备好了）。"""
    missing = []
    if not enabled():
        missing.append("上面的「掉线时自动切到小手机」关着")
    if not _base_url():
        missing.append("「小手机」页还没开过、没有玩家用的网址")
    if not _net_ok():
        missing.append("还没在「小手机」页点「检查玩家能不能打开」并通过（云服务器的安全组要放行小手机端口）")
    return missing


def down_links() -> list[int]:
    try:
        return [int(x) for x in json.loads(get_config(DOWN_KEY, "") or "[]")]
    except (ValueError, TypeError):
        return []


def active() -> bool:
    return bool(down_links())


def any_active() -> bool:
    """有没有哪个季度正切在小手机上（共用的「QQ 小号与群号组」页用）。"""
    from . import seasonwork
    for k in ["", *seasonwork.extra_keys()]:
        with seasonwork.scope(k):
            if active():
                return True
    return False


def _save(links: list[int]) -> None:
    set_config(DOWN_KEY, json.dumps(sorted(set(links))))


def room_down(room) -> bool:
    """这个房间的群是不是归掉线的 QQ 号管（掉线期间可以在小手机上写）。"""
    down = down_links()
    if not down or not room or room["status"] != "open" or not room["pool_id"]:
        return False
    g = pool.get(room["pool_id"])
    if not g or not pool.is_qq_only(g):
        return False
    owner = qqpool.owner_of(g["real_gid"])
    return owner in down or not owner           # 没认领过归属的群：只要有号掉线就算（宁可让玩家能写）


def rooms_down_for(role_id: int) -> list:
    """这个玩家参与的、正在掉线的房间。"""
    if not active():
        return []
    with get_conn() as c:
        rows = c.execute("SELECT r.* FROM rooms r JOIN room_members m ON m.room_id=r.id WHERE m.role_id=? AND r.status='open' "
                         "AND r.pool_id IS NOT NULL ORDER BY r.id", (role_id,)).fetchall()
    return [r for r in rows if room_down(r)]


def _restart_phone() -> None:
    """按新的开关启停小手机。启停出错只记日志：掉线已经记下了，玩家照样要收到通知。"""
    from . import phoneserver
    try:
        phoneserver.start()
    except Exception:  # noqa: BLE001
        import logging
        logging.getLogger(__name__).exception("掉线备案：小手机启停出错")


def start(link_id: int) -> dict:
    """记下掉线。返回 {"first": 是不是这次掉线的第一个号, "phone_opened": 小手机是不是刚被自动打开}。"""
    links = down_links()
    first = not links
    if link_id in links:
        return {"first": False, "phone_opened": False}
    _save(links + [link_id])
    opened = False
    if get_config("phone_enabled", "0") != "1":
        set_config("phone_enabled", "1")
        set_config(AUTO_KEY, "1")
        opened = True
    _restart_phone()
    return {"first": first, "phone_opened": opened}


def end(link_id: int) -> dict:
    """这个号恢复了。返回 {"all_clear": 所有号都恢复了, "phone_closed": 自动开的小手机关回去了}。"""
    links = [x for x in down_links() if x != link_id]
    _save(links)
    if links:
        return {"all_clear": False, "phone_closed": False}
    closed = False
    if get_config(AUTO_KEY, "0") == "1":
        set_config("phone_enabled", "0")
        closed = True
    set_config(AUTO_KEY, "0")
    _restart_phone()
    return {"all_clear": True, "phone_closed": closed}


def phone_set_by_admin() -> None:
    """管理员自己开 / 关了小手机：以管理员的为准，QQ 号恢复后不再自动关。要在改扩展卡片之前叫。"""
    set_config(AUTO_KEY, "0")


def gone_links() -> list[int]:
    """记着掉线、但连接已经被管理员删掉的号：它们等不到「恢复」，要当成结束处理，不然小手机一直停在掉线状态。"""
    have = {x["id"] for x in qqpool.links()}
    return [x for x in down_links() if x not in have]


def players() -> list[int]:
    with get_conn() as c:
        return [r["id"] for r in c.execute("SELECT id FROM roles WHERE is_npc=0 ORDER BY id")]


def down_text(role_id: int) -> str:
    """掉线通知（发到每个玩家的个人群）。备案准备好了就带上小手机网址和这个人的激活码。"""
    from . import phonecodes, seasonphone
    head = "⚠️ 拉群用的 QQ 号掉线了，QQ 群里的发言现在记不进复盘，请先暂停在 QQ 群里回戏。"
    base = _base_url()
    if not enabled() or not base:
        return head + "\n管理员正在处理，恢复后会再通知你。"
    code = phonecodes.code_for_role(role_id)
    return (head + f"\n进行中的戏请到小手机上接着写，之前的发言都在里面：{base}{seasonphone.prefix()}/p"
            f"\n你的激活码：{code}（只给你自己用，别发给别人）\nQQ 号恢复后会再通知你回 QQ 群。")


GONE_TEXT = "✅ 掉线的那个 QQ 号已经换下来了，可以回 QQ 群接着回戏了。小手机上写的已经记进复盘，从那里的进度接着来就行。"
UP_TEXT = "✅ 拉群用的 QQ 号已经恢复，可以回 QQ 群接着回戏了。小手机上写的已经记进复盘，从那里的进度接着来就行。"
