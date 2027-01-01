"""公告群 / 后台群 / 水群：都记成「机器人ID|群openid」，因为群 openid 是每个机器人各一套，发的时候要用对应的机器人。

- 公告群（announce_group）：给玩家看的播报（心动信派送、季度开演和换天……）。
- 后台群（backstage_group）：给管理组看的提醒（QQ 号掉线等）。没设后台群时这些提醒退回发公告群。
- 水群（water_group）：玩家闲聊的群，记下来避免被当成房间放进群池。
"""
import time

from .botconf import configured_bot_ids
from .db import get_config, set_config

ANNOUNCE, BACKSTAGE, WATER = "announce_group", "backstage_group", "water_group"
LABELS = {ANNOUNCE: "公告群", BACKSTAGE: "后台群", WATER: "水群"}

# 设为公告群 / 后台群 / 水群 / 戏群之后跟在回执后面：这些群要收机器人自己发的消息（不是回复指令），QQ 默认不让发，
# 群里没打开的话日志会是「主动消息失败, 无权限」。
PUSH_HINT = ("\n\n⚠️ 还差一步：请群主在 QQ 里打开「机器人主动在群聊内发言」"
             "（群设置 → 群机器人 → 管理 → 点机器人；和总览页「不用 @ 也能回」那张卡片说的是同一处）。"
             "不打开的话，机器人只能回复指令，播报、提醒这类它自己发的消息会被 QQ 拦下。")


def _get(key: str) -> tuple[str, str] | None:
    raw = get_config(key, "")
    if not raw:
        return None
    if "|" in raw:
        bot_id, gid = raw.split("|", 1)
        return bot_id, gid
    ids = configured_bot_ids()           # 旧格式：只存了群 openid，归到第一个机器人
    return (ids[0], raw) if ids else None


def _set(key: str, bot_id: str, group_openid: str) -> None:
    set_config(key, f"{bot_id}|{group_openid}" if group_openid else "")
    set_config(key + "_at", str(int(time.time())) if group_openid else "")


def get_announce() -> tuple[str, str] | None:
    return _get(ANNOUNCE)


def set_announce(bot_id: str, group_openid: str) -> None:
    _set(ANNOUNCE, bot_id, group_openid)


def get_backstage() -> tuple[str, str] | None:
    return _get(BACKSTAGE)


def set_backstage(bot_id: str, group_openid: str) -> None:
    _set(BACKSTAGE, bot_id, group_openid)


def get_water() -> tuple[str, str] | None:
    return _get(WATER)


def set_water(bot_id: str, group_openid: str) -> None:
    _set(WATER, bot_id, group_openid)


def get_staff_notice() -> tuple[str, str] | None:
    """给管理组的提醒发到哪：后台群优先，没设就退回公告群。"""
    return get_backstage() or get_announce()


def overview() -> list[dict]:
    """后台「公告群这些设在哪」：当前季度的四种群各设了哪个群。QQ 不告诉官方机器人群名和群号，
    登记过群号的就显示群号，没登记过的只有一个代号（官骰看到的群标识前 8 位）和设置时间。"""
    from .db import get_conn
    out = []
    for key in (ANNOUNCE, BACKSTAGE, STAGE, WATER):
        got = _get(key)
        row = {"key": key, "label": "戏群" if key == STAGE else LABELS[key], "set": bool(got), "number": "", "code": "", "at": ""}
        if got:
            row["code"] = got[1][:8]
            with get_conn() as c:
                known = c.execute("SELECT real_gid FROM pool_groups WHERE bot_id=?1 AND group_openid=?2 AND real_gid!='' "
                                  "UNION ALL SELECT gid FROM qq_groups WHERE group_openid=?2 LIMIT 1", got).fetchone()
            row["number"] = known[0] if known else ""
            at = get_config(key + "_at", "")
            if at.isdigit():
                row["at"] = time.strftime("%m-%d %H:%M", time.localtime(int(at)))
        out.append(row)
    return out


def special_label(bot_id: str, group_openid: str) -> str:
    """这个群是不是公告群 / 后台群 / 水群 / 戏群（是就返回名字，否则空串）：这些群不能再当某个人的个人群。"""
    hit = roles_of(bot_id, group_openid)
    if hit:
        return hit[0]
    return "戏群" if get_config("stage_group", "") == f"{bot_id}|{group_openid}" else ""


def roles_of(bot_id: str, group_openid: str) -> list[str]:
    """这个群现在被设成了哪些（公告群/后台群/水群），用来提示「这个群同时也是…」。"""
    return [LABELS[k] for k in (ANNOUNCE, BACKSTAGE, WATER) if _get(k) == (bot_id, group_openid)]


# ---------- 玩家看的热闹播报发到哪个群（点歌、礼物公开、混乱短信） ----------
# 每一类一个设置项，值是下面三选一；默认发戏群（作者 2026-11-28 定）。
# 选的群没设时退回另一个，免得因为没设戏群就整个发不出去。
STAGE = "stage_group"
TARGET_CHOICES = [("stage", "戏群"), ("announce", "公告群"), ("both", "戏群和公告群都发")]
TARGET_KEYS = {"gift": "gift_public_target", "letter": "letter_public_target", "lovemail": "lovemail_expose_target"}
STAGE_ONLY = {"song", "forum"}   # 点歌、论坛新帖只发戏群，不能选、也不退回公告群（作者 2026-12-02 定）


def get_stage() -> tuple[str, str] | None:
    return _get(STAGE)


def broadcast_mode(kind: str) -> str:
    if kind in STAGE_ONLY:
        return "stage"
    mode = get_config(TARGET_KEYS[kind], "stage")
    return mode if mode in dict(TARGET_CHOICES) else "stage"


def broadcast_targets(kind: str) -> list[tuple[str, str]]:
    """kind 是 song / gift / letter / forum / lovemail（心动信掉落）。按设置返回要发的群（去重）；一个都没设就是空列表。"""
    stage, ann = get_stage(), get_announce()
    if kind in STAGE_ONLY:
        return [stage] if stage else []
    mode = broadcast_mode(kind)
    if mode == "both":
        out = [g for g in (stage, ann) if g]
    elif mode == "announce":
        out = [ann or stage] if (ann or stage) else []
    else:
        out = [stage or ann] if (stage or ann) else []
    return list(dict.fromkeys(out))


def broadcast_label(kind: str) -> str:
    """给玩家看的「发到了哪」：戏群 / 公告群 / 戏群和公告群；都没设时空串。"""
    stage, ann = get_stage(), get_announce()
    names = [n for g, n in ((stage, "戏群"), (ann, "公告群")) if g and g in broadcast_targets(kind)]
    return "和".join(names)


# 「设为戏群」回执里说一声哪些公开播报现在是关着的：玩家常以为设好戏群就会有心动信掉落，其实掉落默认关（2026-12-07 有玩家反馈）。
PUBLIC_SWITCHES = (("lovemail_expose", "0", "心动信掉落", "到后台「心动信」设置里打开「心动信曝光」"),
                   ("gift_public_send", "0", "礼物公开播报", "后台「礼物」设置里打开「礼物公开播报」"))


def public_off_notes() -> list[str]:
    """会发到戏群、但现在开关关着的公开播报，一条一句（叫什么 + 去哪打开）。都开着返回空。"""
    return [f"{name}现在是关着的（{how}）" for key, default, name, how in PUBLIC_SWITCHES if get_config(key, default) != "1"]


def where_text(kind: str) -> str:
    """后台说明里「发到哪」：戏群 / 公告群 / 戏群和公告群；两个都没设时说清楚发不出去。"""
    return broadcast_label(kind) or "群里（戏群和公告群都没设，请先设置其中一个群）"
