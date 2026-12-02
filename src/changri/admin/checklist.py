"""总览上的「开季前清单」：开一季之前管理员要做的几件事，做完一件勾一件。
- 机器人自己查得出来的（公告群、QQ 管理员、备用群池、季度、玩家绑 QQ）自动打勾，不能手动勾。
- 查不出来的（群主在 QQ 里改的设置、对一遍后台设置）由管理员自己勾，记在 setup_checklist（每个机器人各记各的）。
- 「重新检查」清掉手动勾的，下一季开之前再走一遍。
原来总览顶上那张「玩家不 @ 机器人就没反应？」的卡片并进了第 3 项；那张卡片叉掉过的，第 3 项算已经勾上。"""
import json

from changri.core.db import get_config, get_conn, set_config

_KEY = "setup_checklist"
NOAT_TIP_DONE = "noat_tip_done"      # 老卡片叉掉过 = 第 3 项做过了
MANUAL = ("bot_perm", "pool_join", "settings")


def _ticked() -> dict:
    try:
        v = json.loads(get_config(_KEY, "{}") or "{}")
        return v if isinstance(v, dict) else {}
    except ValueError:
        return {}


def set_tick(key: str, on: bool) -> bool:
    if key not in MANUAL:
        return False
    t = _ticked()
    if on:
        t[key] = 1
    else:
        t.pop(key, None)
        if key == "bot_perm":
            set_config(NOAT_TIP_DONE, "")
    set_config(_KEY, json.dumps(t))
    return True


def reset() -> None:
    set_config(_KEY, "{}")
    set_config(NOAT_TIP_DONE, "")


def items(url_for) -> list[dict]:
    """清单的每一项：key、标题、说明、去哪做（链接和按钮字）、做完没有、能不能手动勾、配图。"""
    from changri.core import bindnag, pool as pool_core, season as season_core
    from changri.core.announce import get_announce, get_backstage
    from changri.core.formats import qq_needed
    t = _ticked()
    ann, back = get_announce(), get_backstage()
    with get_conn() as c:
        n_admins = c.execute("SELECT COUNT(*) FROM admins").fetchone()[0]
    in_pool = [g for g in pool_core.all_groups() if g["in_pool"]]
    n_pool = len(in_pool)
    qq = qq_needed()
    perm_all_ok, perm_hint = _perm()
    pool_url = url_for("qqlink_page", view="guide") if qq else url_for("backup_pool_page")
    missing = "" if (ann and back) or not (ann or back) else ("还差后台群。" if ann else "还差公告群。")
    out = [
        {"key": "announce", "title": "设好公告群和后台群", "done": bool(ann) and bool(back),
         "hint": missing,
         "href": url_for("admins_page"), "go": "去看"},
        {"key": "admins", "title": "加 QQ 管理员", "done": n_admins > 0,
         "hint": "有管理员才能在群里用管理指令。", "href": url_for("admins_page"), "go": "去加"},
        {"key": "bot_perm", "title": "打开官方机器人的两个开关", "manual": True,
         "done": perm_all_ok or bool(t.get("bot_perm")) or get_config(NOAT_TIP_DONE, "") == "1",
         "hint": perm_hint, "href": url_for("noat_page"), "go": "看要开哪些群、每个群开没开"},       # 说明都在「不用 @ 也能回」页，不在这里再写一遍
        {"key": "pool", "title": "备用群池里放好群", "done": n_pool > 0,
         "hint": f"私约、电话从这里分群。现在 {n_pool} 个。", "href": pool_url, "go": "去放群"},
        {"key": "pool_join", "title": "备用群设成「允许任何人加群」", "manual": True, "done": bool(t.get("pool_join")),
         "hint": "这样玩家可以自主入群。",
         "img": "qq-group-open-settings.png", "img_alt": "QQ 群开放设置：允许任何人加群，通过群号搜索",
         "img_w": 312, "img_h": 157, "href": pool_url, "go": "去看"},
        {"key": "season", "title": "建好季度", "done": bool(season_core.running() or season_core.booked()),
         "hint": "", "href": url_for("season_page"), "go": "去建"},
    ]
    if qq:                                               # 连了 QQ 小号才要绑；没用小号时不列这项
        nb = bindnag.unbound()
        out.append({"key": "bind", "title": "玩家都绑了 QQ", "done": not nb,
                    "hint": bindnag.admin_hint(nb), "href": url_for("qqlink_page", view="settings") + "#binds", "go": "去看"})
    out.append({"key": "settings", "title": "对一遍所有设置", "manual": True, "done": bool(t.get("settings")),
                "hint": "确保所有需要打开和关上的无误。", "href": url_for("manual_page") + "#all", "go": "打开全部设置"})
    return out


def _names(xs: list[str], n: int = 3) -> str:
    return "、".join(xs[:n]) + (f" 等 {len(xs)} 个群" if len(xs) > n else "")


def _perm() -> tuple[bool, str]:
    """第 3 项能不能自动打勾、底下写什么：机器人从收发消息里推出来的每个群开没开（core/grpperm.py）。"""
    from changri.core import grpperm
    try:
        s = grpperm.summary()
    except Exception:  # noqa: BLE001  查不了就当还不知道，清单照常显示
        return False, ""
    if not s["total"]:
        return False, ""
    if s["ok"] == s["total"]:
        return True, f"{s['total']} 个群都开好了。"
    if s["bad"]:
        return False, f"{_names(s['bad'])}还没开「主动发言」，请群主去开。"
    return False, f"{_names(s['unknown'])}还不确定，点右边去看。"


def summary(url_for) -> dict:
    xs = items(url_for)
    return {"rows": xs, "done": sum(1 for x in xs if x["done"]), "total": len(xs)}
