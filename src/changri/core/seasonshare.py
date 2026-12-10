"""结束季度时，把这一季的概况随使用情况上报交给作者（core/usage.py 带上去），作者在自己的后台看「哪个团跑完了哪一季、每个人写了多少」。

带的东西：系统名称（后台「基础」里填的，一般就是团名）、季名、档期、结束时间、玩家人数、房间场数，
每个玩家（不含 NPC）的角色名、本季戏文字数、演过几场、弧长（平均、最长、计时的回复次数）。
玩家绑定的 QQ 号默认一起带（作者 2026-12-09 定：作者后台按 QQ 号把同一个人不同季的数据归到一起），装的人能在后台「基础」里关掉「季度概况带上玩家 QQ 号」。
「匿名使用情况上报」关着就什么都不发。不带聊天内容、戏文、群号。
"""
from __future__ import annotations

import time

from .db import get_config, get_conn

PLAYERS_MAX = 150          # 一季最多带多少个玩家（再多的按字数取前面的）
NAME_MAX = 30


def qq_enabled() -> bool:
    return get_config("season_share_qq", "1") == "1"


def _arc_by_role() -> dict[int, dict]:
    try:
        from . import arclen
        return {p["id"]: p for p in arclen.stats()["people"]}
    except Exception:  # noqa: BLE001  算不出弧长也照样报别的
        return {}


def build(season) -> dict:
    """season：刚结束的那一季（seasons 表的一行）。要在 season.end 改完状态、存完档以后调，弧长才按这一季的档期算。"""
    arc = _arc_by_role()
    with_qq = qq_enabled()
    with get_conn() as c:
        roles = c.execute("SELECT id, name, member_openid FROM roles WHERE is_npc=0 ORDER BY id").fetchall()
        chars = {r["role_id"]: int(r["n"] or 0) for r in c.execute(
            "SELECT l.role_id, SUM(l.chars) AS n FROM room_lines l JOIN rooms r ON r.id=l.room_id "
            "WHERE l.is_rp=1 AND l.role_id IS NOT NULL AND r.kind!='微信' AND r.status!='cancelled' GROUP BY l.role_id")}
        scenes = {r["role_id"]: int(r["n"]) for r in c.execute(
            "SELECT l.role_id, COUNT(DISTINCT l.room_id) AS n FROM room_lines l JOIN rooms r ON r.id=l.room_id "
            "WHERE l.is_rp=1 AND l.role_id IS NOT NULL AND r.kind!='微信' AND r.status!='cancelled' GROUP BY l.role_id")}
        rooms = c.execute("SELECT COUNT(*) FROM rooms WHERE status='ended'").fetchone()[0]
        qqs: dict[str, list[str]] = {}
        if with_qq:
            for q in c.execute("SELECT qq, member_openid FROM person_qq ORDER BY created_ts"):
                qqs.setdefault(q["member_openid"], []).append(str(q["qq"]))
    players = []
    for r in roles:
        a = arc.get(r["id"]) or {}
        p = {"name": str(r["name"])[:NAME_MAX], "chars": chars.get(r["id"], 0), "scenes": scenes.get(r["id"], 0),
             "replies": int(a.get("replies") or 0),
             "arc_avg": round(float(a.get("avg") or 0), 2), "arc_max": round(float(a.get("longest") or 0), 2)}
        if with_qq and qqs.get(r["member_openid"]):
            p["qq"] = qqs[r["member_openid"]][:3]
        players.append(p)
    players.sort(key=lambda p: -p["chars"])
    keys = season.keys() if hasattr(season, "keys") else []
    return {"name": str(season["name"])[:40], "brand": str(get_config("brand_name", "") or "")[:40],
            "start": str(season["start_date"] or ""), "end": str(season["end_date"] or ""),
            "started_ts": int(season["started_ts"] or 0) if "started_ts" in keys else 0, "ended_ts": int(time.time()),
            "rooms": int(rooms), "players": players[:PLAYERS_MAX]}
