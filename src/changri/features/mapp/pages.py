"""手机 App 的页面：一页 = 标题、页签、几组行、底部最多一个主按钮，由 mapp.html 统一画。只取数据、排版面，规则都在 core/。

行的种类（一行只做一件事）：sw 开关 / edit 点开改一个值 / form 点开填几格 / go 进下一页 / href 打开网页 / hold 按住才做 / btn 行尾小按钮 / info 点开看。
排版的规矩（作者 2026-11-30）：每页一个主按钮，固定在底部；设置 = 左边名字右边现在的值；开关就是开关；说明收进右上角；一行只占一行字。"""
import re
import time

from flask import request, session, url_for

from changri.core import datekinds, extensions, leftovers, seasonstaff, terms
from changri.core.db import get_config, get_conn, set_config

def _can_toggle() -> bool:
    """能不能开关自带的功能：登录了就行（管理员账号也可以，作者 2026-12-24 定），但不能是从「远程访问」的公网进来的。"""
    return not request.environ.get("changri.remote")


def _can_restart() -> bool:
    """能不能重启：主账号，而且不是从「远程访问」的公网进来的。"""
    return bool(session.get("owner")) and not request.environ.get("changri.remote")


# ---------- 功能设置 ----------

# 长标签在手机上放不下的，给个短名。完整说明点开那一行就有
SHORT = {
    "hello_text": "/ping 的回复", "error_report_url": "报错发到哪", "usage_report": "匿名使用情况", "season_share_qq": "季度概况带 QQ 号", "season_save_reminder": "收尾前提醒存档", "d0_hello": "开始那天说一声", "collect_open_notice": "开始收时告诉玩家", "collect_staff_notice": "有人交了告诉后台群", "nightly_report": "每晚小结", "nightly_report_hm": "小结几点发", "season_poster_skin": "海报样式",
    "record_mode": "什么时候发", "record_target": "发到哪个群", "record_digest_times": "定时汇总的时刻", "announce_frequency": "每满几次发一句", "block_undo_hours": "拉黑多久才能解除",
    "image_min_chars": "至少多少字才发图", "qq_buttons": "列表下面挂按钮", "phone_card": "手机码附图文卡片", "require_prefix": "指令必须带前缀",
    "season_view_sms": "放短信", "season_view_gift": "放礼物", "season_view_lovemail": "放心动信", "season_view_precall": "放前置电话",
    "sms_cooldown_sec": "两条之间隔", "sms_daily_limit": "每人每天最多", "msg_max_len": "最多多少字", "sms_image_enabled": "可以带图片", "sms_image_max_mb": "单张图片最大", "allow_custom_sign": "可以自定义署名", "window_sms": "短信、礼物开放时段",
    "gift_image_enabled": "照片礼物", "gift_cooldown_sec": "两次之间隔", "gift_daily_limit": "每人每天最多", "gift_public_send": "公开播报", "gift_public_target": "播报到哪个群", "gift_public_chance": "播报的概率", "gift_hide_sender": "送礼人", "gift_hide_receiver": "收礼人",
    "window_date": "约会、电话、微信时段", "window_forum": "论坛开放时段", "min_minutes_约会": "约会最短", "min_minutes_电话": "电话最短", "room_redo_similarity": "重复发言的相似度", "arc_max_hours": "最长弧长", "arc_skip_rest": "睡觉时间不算弧长",
    "limit_约会": "每天约会", "limit_电话": "每天电话", "limit_微信": "每天微信", "phone_open_cap": "同时进行的电话", "date_open_cap": "同时进行的约会和心愿", "room_expire_enabled": "到时间自动结束", "room_expire_hours": "结戏限时", "room_expire_warn_hours": "结束前多久提醒", "room_notify_max": "小号最多通知几个群",
    "bind_nag": "催没绑 QQ 的玩家", "bind_nag_days": "最多催几天", "bind_nag_hm": "每天几点催", "pool_auto_free": "小号的群自动放回", "room_auto_review": "结束后自动发戏文",
    "lovemail_default_limit": "每人每天最多投", "lovemail_day_limits": "某几天单独的上限", "window_lovemail": "投稿时段", "lovemail_delivery_time": "每天派送", "lovemail_notice10": "派送前 10 分钟提醒玩家", "lovemail_notice5": "派送前 5 分钟发公告群",
    "lovemail_max_len": "一封最多多少字", "lovemail_image_enabled": "可以附一张图", "lovemail_expose": "随机曝光", "lovemail_expose_chance": "曝光的概率", "lovemail_expose_target": "曝光发到哪个群", "lovemail_hide_sender": "落款", "lovemail_hide_receiver": "收信人", "daily_tip": "派送后的小提示",
    "sheet_nag": "截止前自动催交", "sheet_nag_hours": "截止前几小时催", "rel_alert_hours": "多久没回算超时", "rel_confirm_nag": "开始前提醒确认", "rel_npc_free": "和 NPC 的线不占名额", "max_detail_chars": "一段最多多少字", "max_detail_count": "一条线最多几段", "max_rel_total_chars": "一条线总字数", "max_relationships_per_user": "每人最多发起", "max_relationships_total": "每人最多有",
    "dice_default_rule": "群里默认规则", "dice_card": "结果发成小卡片", "dice_status": "卡片上显示角色状态", "dice_status_color": "角色状态用彩色字", "item_tracker_success_rate": "追踪器成功率", "item_tracker_show_partner": "追踪器显示和谁在一起", "tap_blur": "窃听被干扰的概率",
    "limit_踩点": "每人每天最多", "min_minutes_踩点": "最短时长", "join_kinds": "哪些房间能申请", "wechat_max_groups": "最多同时占几个群", "wechat_pool_set": "微信专用群组",
    "window_wish": "开放时段", "wish_max_concurrent": "同时最多挂", "limit_挂心愿": "每天最多挂", "limit_摘心愿": "每天最多摘", "wish_stage_send": "挂心愿时发到戏群", "wish_public_send": "挂心愿时发到公告群",
    "gift_only_preset": "只能送店里的", "gift_shop_refresh_hours": "多久换一件新的", "gift_shop_bonus_pct": "顺手再捡一件的概率", "gift_steal_enabled": "可以偷礼物", "gift_steal_cooldown_hours": "两次之间隔", "gift_steal_fail_pct": "失手的概率", "gift_steal_take_pct": "带走原件的概率", "gift_steal_find_pct": "被发现的概率", "gift_steal_min_owned": "对方至少有几件",
    "bottle_daily_limit": "每人每天最多", "letter_public_send": "公开掉落", "letter_public_target": "掉落到哪个群", "letter_public_chance": "掉落的概率", "letter_hide_sender": "寄信人", "letter_hide_receiver": "收信人",
    "chaos_typo": "错字", "chaos_lose": "丢失后半截", "chaos_blackout": "涂黑", "chaos_reverse": "句子乱序", "chaos_sign": "落款写错", "chaos_mis": "误投给别人", "chaos_gift_lost": "礼物丢失", "chaos_gift_mis": "礼物送错人", "chaos_torn": "撕成两半",
    "dinner_poke_cooldown_min": "「戳你一下」冷却", "dinner_dessert_cooldown_sec": "「送甜点」冷却", "dinner_ihave_auto": "自动进下一轮", "dinner_ihave_wait_min": "每轮等多久", "dinner_paranoia_auto": "到点自动下一位", "dinner_paranoia_wait_min": "提问、回答各等多久", "dinner_callnum_auto": "到点自动叫下一位", "dinner_callnum_wait_min": "每人多久",
    **{f"announce_on_{k}": n for k, n in (("phone", "电话"), ("date", "约会"), ("official", "官约"), ("wish", "心愿"), ("sms", "短信"), ("gift", "礼物"), ("lovemail", "心动信"), ("relation", "关系线"), ("wechat", "微信"))},
    "forum_image_enabled": "主帖可以带图", "forum_image_total_mb": "图片一共最多占",
    "forum_notify": "被 @、被回复时提醒", "forum_notify_like": "被点赞时提醒",
    "song_daily_limit": "每人每天最多", "song_card": "发图文卡片", "sighting_chance": "看见的概率", "sighting_daily_limit": "每人每天最多看见", "sighting_overlap_pct": "重叠多少才算撞见", "sighting_seen_mode": "对方收到的提示", "sighting_notify_seen": "通知被看见的人", "sighting_include_ended": "结束了的约会也算",
    "precall_max_picks": "每轮最多选", "precall_mutual": "互相选了才接通", "precall_group_mode": "翻谁的资料卡", "precall_anonymous": "选人时匿名", "precall_msg_limit": "每人最多说几句", "place_system_enabled": "只能用预设地点", "allow_private_rooms": "可以用「某某的房间」",
    "overdue_phone_hours": "电话多久没回", "overdue_other_hours": "其他房间多久没回", "overdue_quiet": "睡觉时间",
    "wl_daily_limit": "每人每天最多寄", "wl_cooldown_min": "两封之间隔", "wl_reward": "每封给几个币", "wl_min_chars": "至少写多少字才给", "wl_wish_cost": "挂心愿要花", "wl_date_cost": "发起约会要花",
}
# 一张卡片里怎么分组；没列到的自动归到「其他」，不会漏（test_mapp 会查）
SECTS = {
    "base": [("开始那天", "d0_hello"), ("收集", "collect_open_notice collect_staff_notice"), ("后台群每晚小结", "nightly_report nightly_report_hm"), ("季末", "season_report season_poster_skin season_save_reminder"), ("第 N 次记录", "record_mode record_target record_digest_times announce_frequency"),
             ("哪些要播报", "announce_on_phone announce_on_date announce_on_official announce_on_wish announce_on_sms announce_on_gift announce_on_lovemail announce_on_relation announce_on_wechat"),
             ("回复的样子", "long_as_image image_min_chars qq_buttons phone_card require_prefix brand_name hello_text"), ("联系作者", "contact_qq error_report_url usage_report season_share_qq")],
    "season": [("复盘网页里", "season_view_sms season_view_gift season_view_lovemail season_view_precall")],
    "social": [("次数和字数", "sms_daily_limit sms_cooldown_sec msg_max_len"), ("什么时候能发", "window_sms"), ("能发什么", "sms_image_enabled sms_image_max_mb allow_custom_sign"), ("公开掉落", "letter_public_send letter_public_target letter_public_chance letter_hide_sender letter_hide_receiver")],
    "gift": [("次数", "gift_daily_limit gift_cooldown_sec gift_image_enabled"), ("公开播报", "gift_public_send gift_public_target gift_public_chance gift_hide_sender gift_hide_receiver")],
    "play": [("每人每天最多", "limit_约会 limit_电话 limit_微信"), ("同时最多", "date_open_cap phone_open_cap"), ("时间", "min_minutes_约会 min_minutes_电话 window_date window_forum"), ("弧长", "arc_max_hours arc_skip_rest overdue_quiet"),
             ("自动结束", "room_expire_enabled room_expire_hours room_expire_warn_hours"), ("复盘", "room_auto_review room_redo_similarity"), ("QQ 小号", "room_notify_max pool_auto_free bind_nag bind_nag_days bind_nag_hm")],
    "lovemail": [("投稿", "lovemail_default_limit lovemail_day_limits lovemail_max_len window_lovemail lovemail_image_enabled"), ("派送", "lovemail_delivery_time lovemail_notice10 lovemail_notice5 daily_tip"), ("曝光", "lovemail_expose lovemail_expose_chance lovemail_expose_target lovemail_hide_sender lovemail_hide_receiver")],
    "relations": [("公知和二表", "sheet_nag sheet_nag_hours"), ("关系线", "rel_confirm_nag rel_alert_hours rel_npc_free max_relationships_per_user max_relationships_total max_detail_count max_detail_chars max_rel_total_chars")],
    "wishes": [("次数", "wish_max_concurrent limit_挂心愿 limit_摘心愿"), ("时间", "window_wish"), ("发到群里", "wish_stage_send wish_public_send")],
    "giftshop": [("逛店", "gift_only_preset gift_shop_refresh_hours gift_shop_bonus_pct"), ("偷礼物", "gift_steal_enabled gift_steal_cooldown_hours gift_steal_min_owned gift_steal_fail_pct gift_steal_take_pct gift_steal_find_pct")],
    "chaos_letter": [("短信出岔子的概率", "chaos_typo chaos_mis chaos_torn chaos_lose chaos_blackout chaos_reverse chaos_sign"), ("礼物出岔子的概率", "chaos_gift_lost chaos_gift_mis")],
    "dinner": [("小动作", "dinner_poke_cooldown_min dinner_dessert_cooldown_sec"), ("我有你没有", "dinner_ihave_auto dinner_ihave_wait_min"), ("偏执狂", "dinner_paranoia_auto dinner_paranoia_wait_min"), ("叫号", "dinner_callnum_auto dinner_callnum_wait_min")],
    "letters": [("次数", "wl_daily_limit wl_cooldown_min"), ("写信币", "wl_reward wl_min_chars wl_wish_cost wl_date_cost")],
}
# 只有打开了前面那项才有用的：关着时这几行变淡
NEEDS = {"gift_public_target": "gift_public_send", "gift_public_chance": "gift_public_send", "gift_hide_sender": "gift_public_send", "gift_hide_receiver": "gift_public_send", "letter_public_target": "letter_public_send", "letter_public_chance": "letter_public_send", "letter_hide_sender": "letter_public_send", "letter_hide_receiver": "letter_public_send",
         "lovemail_expose_chance": "lovemail_expose", "lovemail_expose_target": "lovemail_expose", "lovemail_hide_sender": "lovemail_expose", "lovemail_hide_receiver": "lovemail_expose", "room_expire_hours": "room_expire_enabled", "room_expire_warn_hours": "room_expire_enabled", "bind_nag_days": "bind_nag", "bind_nag_hm": "bind_nag", "nightly_report_hm": "nightly_report",
         "sheet_nag_hours": "sheet_nag", "sms_image_max_mb": "sms_image_enabled", "forum_image_total_mb": "forum_image_enabled", "image_min_chars": "long_as_image", "season_poster_skin": "season_report",
         **{f"gift_steal_{k}": "gift_steal_enabled" for k in ("cooldown_hours", "fail_pct", "take_pct", "find_pct", "min_owned")},
         **{f"dinner_{g}_wait_min": f"dinner_{g}_auto" for g in ("ihave", "paranoia", "callnum")}}
PCT = {"sighting_chance", "sighting_overlap_pct", "room_redo_similarity"}
UNITS = {"sms_daily_limit": "条", "msg_max_len": "字", "sms_image_max_mb": "MB", "forum_image_total_mb": "MB", "gift_daily_limit": "次", "image_min_chars": "字", "block_undo_hours": "小时", "announce_frequency": "次", "arc_max_hours": "小时", "limit_约会": "次", "limit_电话": "次", "limit_微信": "次",
         "phone_open_cap": "个", "room_notify_max": "个", "date_open_cap": "个", "bind_nag_days": "天", "lovemail_default_limit": "封", "lovemail_max_len": "字", "rel_alert_hours": "小时", "max_detail_chars": "字", "max_detail_count": "段", "max_rel_total_chars": "字", "max_relationships_per_user": "条",
         "max_relationships_total": "条", "limit_踩点": "次", "wechat_max_groups": "个", "wish_max_concurrent": "条", "limit_挂心愿": "条", "limit_摘心愿": "条", "gift_shop_refresh_hours": "小时", "gift_steal_min_owned": "件", "bottle_daily_limit": "次",
         "dinner_ihave_wait_min": "分钟", "dinner_paranoia_wait_min": "分钟", "dinner_callnum_wait_min": "分钟", "song_daily_limit": "首", "sighting_daily_limit": "次", "precall_max_picks": "人", "precall_msg_limit": "句", "wl_daily_limit": "封", "wl_reward": "个", "wl_min_chars": "字", "wl_wish_cost": "个", "wl_date_cost": "个"}
PICK = {"sighting_seen_mode": ["匿名", "点名", "随机"], "dice_default_rule": ["coc", "dnd", "dg"]}
PICK_NAMES = {"coc": "COC", "dnd": "DND", "dg": "绿色三角洲"}
TIMES = {"lovemail_delivery_time", "bind_nag_hm", "nightly_report_hm"}
BLANK = {"brand_name": "默认", "contact_qq": "没填", "lovemail_day_limits": "没有", "daily_tip": "不发", "wechat_pool_set": "不限", "error_report_url": "不发"}


def _sub_switch(key: str) -> tuple[str, dict] | None:
    """key 是哪个小类的播报开关：(大类, 小类)；不是返回 None。"""
    return next(((k, x) for s, k, x in datekinds.switches() if s == key), None)


def store(key: str, v: str) -> None:
    """存一个设置项（key 是 field 认得的）。"""
    hit = _sub_switch(key)
    if hit:
        datekinds.set_on(hit[1]["id"], v == "1", hit[0])
    else:
        set_config(key, v)


def field(key: str) -> dict | None:
    """一个设置项：现在的值、怎么改。没有这一项返回 None。"""
    from changri.admin.common import HIDDEN_FIELDS, SETTINGS, field_view
    hit = _sub_switch(key)                                  # 约会、电话小类的播报开关：存在小类自己身上
    if hit:
        x = hit[1]
        return {"key": key, "label": x["name"], "full": x["name"], "hint": "", "value": str(x["on"]), "default": "1", "unit": "", "kind": "bool", "on": bool(x["on"]), "off": not x["on"], "show": ""}
    if key not in SETTINGS or key in HIDDEN_FIELDS:
        return None
    label, default = SETTINGS[key]
    if key == "room_notify_max":
        from changri.core import seasonwork
        if seasonwork.extra_keys():
            ceiling = get_config(key, default)
            value = get_config("season_notify_max", ceiling)
            return {"key":key, "kind":"number", "label":"本季半小时最多通知几个群", "value":value,
                    "show":value+" 个", "blank":"", "frac":False, "neg":False, "default":ceiling, "unit":"个", "full":"本季半小时最多通知几个群",
                    "hint":"只改本季。小号合计最多通知 "+ceiling+" 个群，超过时改发个人群。"}
    v = str(get_config(key, default))
    f = field_view(key, label, default, str(default))       # 哪一类按默认值认：存成小数、清空了也还是数字框
    if f["kind"] == "bool":
        f["checked"] = v.strip() not in ("", "0")
    elif f["kind"] == "choice":
        f["value"] = v if v in dict(f["options"]) else default
    out = {"key": key, "label": SHORT.get(key, f["label"]), "full": f["label"], "hint": re.sub(r"^[；，]|0–100(，下面几项一样)?|^默认关$", "", f["hint"]), "value": v, "default": str(default), "unit": UNITS.get(key) or f.get("unit") or ("分钟" if f["hint"].startswith("分钟") else "")}
    kind = f["kind"]
    if kind == "bool":
        return {**out, "kind": "bool", "on": f["checked"], "off": v.strip() in ("", "0")}
    if key in PICK:
        out.update(kind="choice", options=[[o, PICK_NAMES.get(o, o)] for o in PICK[key]])
    elif kind == "choice":
        out.update(kind="choice", options=[list(o) for o in f["options"]], value=f["value"])
    elif key.startswith("window_") or key == "overdue_quiet":
        out.update(kind="window", empty="全天" if key.startswith("window_") else "不设")
    elif key in TIMES:
        out["kind"] = "time"
    elif kind == "number" and (out["unit"] == "%" or key in PCT):
        out.update(kind="pct", unit="%")
    elif kind == "number":
        zero = re.search(r"0\s*=\s*([^，。；;）(（,]{1,8})", f["hint"])
        out.update(kind="number", zero=zero.group(1).strip() if zero else "", blank="跟总频率" if f.get("advanced") else "", frac="小数" in f["hint"] or key in ("arc_max_hours", "rel_alert_hours"))
    else:
        out.update(kind="lines" if kind == "lines" or key == "daily_tip" else "text", empty=BLANK.get(key, "没填"))
    out["show"] = show(out)
    return out


def show(f: dict) -> str:
    """一行右边写什么。"""
    v = f["value"].strip()
    k = f["kind"]
    if k == "choice":
        return dict((a, b) for a, b in f["options"]).get(f["value"], v)
    if k == "window":
        from changri.core import windows
        rng = windows.parse(v)
        return "–".join(windows._fmt(x) for x in rng) if rng else (v if v and f["key"] == "overdue_quiet" else f["empty"])
    if k == "number" and not v:
        return f["blank"] or f["default"]
    if k == "number" and v in ("0", "0.0") and f["zero"]:
        return f["zero"]
    if k in ("text", "lines"):
        one = " / ".join(x for x in v.splitlines() if x.strip())
        return (one[:12] + "…" if len(one) > 13 else one) or f["empty"]
    return f"{v} {f['unit']}" if f["unit"] not in ("", "%") else v + f["unit"]


def check(f: dict, raw: str) -> tuple[str | None, str]:
    """填的值 →（要存的, 哪里不对）。"""
    v, k = raw.strip(), f["kind"]
    if k == "bool":
        return ("1" if v == "1" else "0"), ""
    if k == "choice":
        return (v, "") if v in [o[0] for o in f["options"]] else (None, "没有这个选项")
    if k == "pct":
        return (str(int(v)), "") if v.isdigit() and int(v) <= 100 else (None, "填 0 到 100 的数字")
    if k == "number":
        if not v and f["blank"]:
            return "", ""
        if not re.fullmatch(r"\d{1,6}(\.\d{1,2})?" if f["frac"] else r"\d{1,6}", v):
            return None, "填数字"
        return v, ""
    if k == "time":
        return (v, "") if re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", v) else (None, "时间写成 22:00 这样")
    if k == "window":
        from changri.core import windows
        if not v:
            return "", ""
        if not windows.parse(v):
            return None, "开始和结束不能一样"
        return (v.replace(":", "") if f["key"] == "overdue_quiet" else v), ""
    if len(v) > 2000:
        return None, "太长了"
    if k == "text" and "\n" in v:
        v = v.replace("\n", " ")
    return v, ""


def _full(g: dict) -> bool:
    return any(g.get(k) for k in ("rows", "people", "tags", "nums", "cards", "mini", "tiles", "warn"))


def row_of(f: dict, **more) -> dict:
    off = bool(NEEDS.get(f["key"])) and not (field(NEEDS[f["key"]]) or {}).get("on", True)
    r = {"t": f["label"], "dim": off, **more}
    if f["kind"] == "bool":
        return {**r, "sw": f["on"], "act": "set", "arg": {"key": f["key"]}}
    if f["kind"] == "pct" and f["value"].isdigit():
        r["bar"] = min(100, int(f["value"]))
    return {**r, "v": f["show"], "edit": f}


def cards() -> list[dict]:
    from changri.features.manual import admin as manual
    from flask import g, has_request_context
    from changri.core.db import DIAGNOSTICS
    items = manual._cards()
    if has_request_context() and getattr(g, "multi", False):
        return [{**c, "fields": [f for f in c["fields"] if f["key"] not in DIAGNOSTICS]} for c in items]
    return items


def _all_cards() -> list[dict]:
    """「功能」里的每一张卡片（没有设置项的也在，能开关）。"""
    have = {c["id"]: c for c in cards()}
    out = []
    for c in extensions.CORE_CARDS + extensions.OFFICIAL:
        tab = "core" if c.get("kind") == "core" else "custom" if c.get("personal") else "aux"
        out.append({"id": c["id"], "name": c["name"], "tab": tab, "on": tab == "core" or extensions.is_enabled(c["id"]), "n": len(have.get(c["id"], {}).get("fields", [])), "keys": [f["key"] for f in have.get(c["id"], {}).get("fields", [])], "desc": c.get("description", "")})
    return out


def guide(ext_id: str, cards_: list[dict] | None = None) -> str:
    from changri.features.modhelp.guide import GUIDE
    g = GUIDE.get(ext_id)
    if not g:
        c = next((x for x in cards_ or _all_cards() if x["id"] == ext_id), None)
        return c["desc"] if c else ""
    return "\n\n".join(f"{t}：{g[k]}" for k, t in (("what", "是什么"), ("player", "玩家"), ("admin", "你")) if g.get(k)).replace("`", "")


# 「功能」：按拿它来干什么分，每张卡片写一句现状。(组, 功能)
KINDS = [("来往", "social gift lovemail letters wishes bottle song forum"), ("见面", "play wechat stakeout joinreq precall sighting dinner overdue rewards places"), ("这一季", "season entrance relations pairpick base storycal"),
         ("道具和玩法", "rpg giftshop gacha chaos_letter dice decks alarm"), ("别的", "phone paidan longterm")]
FICON = dict(social="say", gift="gift", lovemail="mail", letters="text", wishes="star", bottle="drop", song="song", forum="list", play="date", wechat="say", stakeout="eye", joinreq="plus", precall="call", pairpick="star", sighting="eye", dinner="cup", overdue="nag",
             rewards="star", places="pin", season="cal", entrance="ppl", relations="link", base="gear", storycal="cal", rpg="bag", giftshop="gift", gacha="dice", chaos_letter="shuffle", dice="dice", decks="cards", alarm="nag", phone="phone", paidan="list", longterm="door")


NAME = {"season": "季度", "relations": "公知与关系线", "wechat": "微信"}


def _now_line(ext_id: str) -> str:
    """这个功能现在是怎么设的，一句话。"""
    v = lambda k: (field(k) or {}).get("show", "")  # noqa: E731
    lines = {"social": lambda: f"每天{v('sms_daily_limit')}", "gift": lambda: f"每天{v('gift_daily_limit')}", "lovemail": lambda: f"{v('lovemail_delivery_time')} 派送",
             "play": lambda: f"每天{v('limit_约会')}", "wishes": lambda: f"同时挂 {v('wish_max_concurrent')}", "bottle": lambda: f"每天 {v('bottle_daily_limit')}", "song": lambda: "只发戏群", "sighting": lambda: f"看见 {v('sighting_chance')}",
             "chaos_letter": lambda: f"错字 {v('chaos_typo')}", "overdue": lambda: f"隔 {v('overdue_phone_hours')}", "dice": lambda: f"默认 {v('dice_default_rule')}", "letters": lambda: f"每天 {v('wl_daily_limit')}",
             "precall": lambda: f"每轮选 {v('precall_max_picks')}", "stakeout": lambda: f"每天{v('limit_踩点')}", "giftshop": lambda: f"{v('gift_shop_refresh_hours')}换一件"}
    return lines[ext_id]() if ext_id in lines else ""


# 没开的功能：一句话说清开了以后玩家能干什么（这一页是拿来决定要不要开的）
WHAT = {"wishes": "挂出想做的事，等别人来摘", "bottle": "匿名的话随机送到一个人手里", "song": "分享一首歌，点给某个人", "letters": "写正式的信，攒写信币", "wechat": "微信也用 QQ 群写", "stakeout": "一个人去某处踩点，占时间", "joinreq": "申请加入别人正在进行的场",
        "precall": "小手机里翻资料卡，选人通电话", "pairpick": "季末悄悄选人，互相选了才配成", "sighting": "约会时间地点撞上，会看见对方", "dinner": "入座、敬酒、我有你没有", "overdue": "轮到谁太久没回，自动提醒", "rewards": "结戏按字数段数发奖", "storycal": "现实一天当成好几个故事日", "giftshop": "逛店收集礼物，攒图鉴",
        "chaos_letter": "短信会错字、误投、撕成两半", "gacha": "放奖品的池子，按权重抽", "alarm": "到点在个人群叫自己", "phone": "网页小手机收发短信礼物", "paidan": "接稿排单，额度和兑换码", "longterm": "没有季度和时间线的长期群", "entrance": "抽顺序，在戏群里依次出场",
        "lovemail": "匿名投信，每天统一派送", "relations": "公知、二表，两个人一起写关系线", "dice": "COC、DND 检定和战斗", "forum": "群里和小手机都能发帖", "rpg": "物品、背包、货币商城", "places": "预设地点，可以带钥匙", "decks": "自己写牌堆，机器人抽"}


def _restart_dock() -> dict | None:
    return {"t": "重启并生效", "act": "ext_restart", "arg": {}, "note": "机器人停十几秒再回来，群里的戏不受影响。"} if _can_restart() and extensions.pending_restart() else None


def _tidy(gs: list[dict], most: int = 16, keep: int = 4) -> list[dict]:
    """长页只露前几组，后面的收成一行；只有一项、名字又跟标题重复的，不写标题。"""
    gs = [g for g in gs if _full(g)]
    for g in gs:
        if len(g["rows"]) == 1 and g["t"] and g["rows"][0]["t"].startswith(g["t"]):
            g["t"] = ""
    if sum(len(g["rows"]) for g in gs if not g.get("fold")) > most:
        for g in gs[keep:]:
            if g["t"]:
                g["fold"] = True
    return gs


def p_settings(arg: str) -> dict:
    every = _all_cards()                                    # 一页只算一次：每算一次要读几百项设置
    if not arg:
        arg = "on"
    if arg in ("on", "off"):
        cs = {c["id"]: c for c in every if c["on"] == (arg == "on") and (c["n"] or c["tab"] != "core")}
        n = {k: sum(1 for c in every if c["on"] == (k == "on") and (c["n"] or c["tab"] != "core")) for k in ("on", "off")}
        placed = [(t, [cs.pop(k) for k in ks.split() if k in cs]) for t, ks in KINDS]
        placed[-1][1].extend(cs.values())
        return {"title": "功能", "back": "all", "tabs": [["settings/on", f"开着的 {n['on']}"], ["settings/off", f"没开的 {n['off']}"]], "tab": f"settings/{arg}",
                "groups": [{"t": t, **({"rows": [], "cards": [{"t": NAME.get(c["id"], c["name"]), "s": _now_line(c["id"]), "ic": FICON.get(c["id"], "gear"), "go": f"settings/{c['id']}"} for c in cs_]} if arg == "on" else {"rows": [
                    {"t": c["name"], "s": leftovers.note(c["id"]) or WHAT.get(c["id"], ""), "sw": False, "act": "ext", "arg": {"id": c["id"]}, "off": not _can_toggle()} for c in cs_]})} for t, cs_ in placed if cs_],
                "empty": "" if n[arg] else "都开着。", "dock": _restart_dock()}
    c = next((x for x in every if x["id"] == arg), None)
    if not c:
        return {}
    keys = c["keys"]
    used, gs = set(), []
    if c["tab"] != "core":
        gs.append({"t": "", "rows": [{"t": f"开启{c['name']}", "sw": c["on"], "act": "ext", "arg": {"id": arg}, "off": not _can_toggle()}], "note": "" if _can_toggle() else "服务器开了「远程访问」，只能在服务器上开关。"})
    for title, ks in SECTS.get(arg, []):
        ks = [k for k in ks.split() if k in keys]
        used.update(ks)
        for own, kind in (("announce_on_date", "约会"), ("announce_on_phone", "电话")):
            if own in ks:
                i = ks.index(own) + 1
                ks[i:i] = [s for s, k, _x in datekinds.switches() if k == kind]
        gs.append({"t": title, "rows": [row_of(field(k)) for k in ks]})
        if "announce_frequency" in ks:
            adv = [k for k in keys if k.startswith("announce_frequency_")]
            used.update(adv)
            gs.append({"t": "第 N 次记录，每一类单独设", "fold": True, "rows": [row_of(field(k)) for k in adv]})
    rest = [row_of(field(k)) for k in keys if k not in used]
    if rest:
        gs.append({"t": "其他" if used else "", "rows": rest})
    from flask import g as current_request
    if arg == "base" and getattr(current_request, "multi", False) and session.get("owner"):
        gs.append({"t":"各季度共用", "rows":[{"t":"联系与检修", "href":url_for("extensions_page", open="contact_qq")}]})
    gs = _tidy(gs)
    links = {"lovemail": ("lovemail", "看信池、派送"), "relations": ("relations", "看谁交了没"), "season": ("season", "季度与出场")}
    if arg in links and c["on"]:
        gs.append({"t": "", "rows": [{"t": links[arg][1], "go": links[arg][0]}]})
    if arg == "play" and getattr(current_request, "multi", False):
        gs.append({"t":"本季备用群", "rows":[{"t":"群名和入群申请", "href":url_for("backup_pool_page", _anchor="room-rules")}]})
    return {"title": c["name"], "help": guide(arg, every), "groups": [g for g in gs if _full(g)], "dock": _restart_dock() if c["tab"] != "core" else None}


# ---------- 公知、二表、关系线 ----------

def p_relations(arg: str) -> dict:
    from changri.core import deadlines, relations, sheets
    tab = arg if arg in ("gongzhi", "erbiao", "rel") else "gongzhi"
    tabs = [["relations/gongzhi", "公知"], ["relations/erbiao", "二表"], ["relations/rel", "关系线"]]
    base = {"title": "公知与关系线", "tabs": tabs, "tab": f"relations/{tab}", "help": guide("relations"), "back": "all"}
    at, locked = deadlines.get(tab), deadlines.locked(tab)
    dl = {"t": "截止时间", "v": at[5:] if at else "没有", "edit": {"kind": "datetime", "label": "截止时间", "value": at, "key": tab, "hint": {
        "gongzhi": "到点自动给所有人看，公告群播一句，玩家不能再交或改。", "erbiao": "到点玩家不能再交或改，不展示、不播报。", "rel": "到点全部锁定，只能看。"}[tab], "act": "deadline", "empty": "没有"}}
    again = [{"t": "截止后重新开放", "sw": deadlines.reopened(tab), "act": "reopen", "arg": {"which": tab}}] if deadlines.passed(tab) or deadlines.reopened(tab) else []
    if tab == "rel":
        waits = relations.waiting_lines()
        late = {x["rel_id"] for x in relations.overdue()}
        with get_conn() as c:
            rels = [dict(r) for r in c.execute("SELECT x.*, a.name AS a, b.name AS b, a.is_npc AS a_npc, b.is_npc AS b_npc, (SELECT COUNT(*) FROM rel_details d WHERE d.rel_id=x.id) AS n FROM relations x "
                                               "JOIN roles a ON a.id=x.role_lo JOIN roles b ON b.id=x.role_hi ORDER BY x.id DESC")]
            people = [["", "选一个人"]] + [[str(r["id"]), r["name"] + ("（NPC）" if r["is_npc"] else "")] for r in c.execute("SELECT id, name, is_npc FROM roles ORDER BY is_npc, name")]
        wm = {x["rel_id"]: x for x in waits}

        def line(r):
            w = wm.get(r["id"])
            return {"t": f"{r['a']}{'（NPC）' if r['a_npc'] else ''} ⇄ {r['b']}{'（NPC）' if r['b_npc'] else ''}", "s": f"等 {w['waiting_on']} · {_ago(w['hours'])}" if w and not r["confirmed"] else "", "pill": "超时" if r["id"] in late else "管理员加的" if r["extra"] else "", "bad": r["id"] in late, "go": f"rel/{r['id']}"}
        open_ = [r for r in rels if not r["confirmed"]]
        open_.sort(key=lambda r: -(wm[r["id"]]["hours"] if r["id"] in wm else -1))
        done = [r for r in rels if r["confirmed"]]
        return {**base, "stats": [["进行中", len(open_), 0], ["超时", len(late), len(late)], ["写完了", len(done), 0]],
                "groups": [g for g in [{"t": "进行中", "rows": [line(r) for r in open_]}, {"t": "写完了", "rows": [line(r) for r in done], "fold": len(done) > 6},
                                       {"t": "设置", "rows": [dl, *again, row_of(field("rel_alert_hours")), {"t": "字数和条数上限", "go": "settings/relations"}]}] if _full(g)],
                "empty": "" if rels else "还没有人拉线。",
                "dock": {"t": "＋ 加一条关系线", "form": {"title": "加一条关系线", "act": "rel_add", "ok": "加上", "arg": {}, "fields": [
                    {"n": "a", "t": "谁", "v": "", "options": people}, {"n": "b", "t": "和谁", "v": "", "options": people},
                    {"n": "text", "t": "开头写一段（可以不写）。不占名额，两个人都会收到消息", "type": "lines"}]}} if len(people) > 2 else None}
    rows = [x for x in sheets.overview()]
    got, miss = [x for x in rows if x[tab]], [x for x in rows if not x[tab]]
    miss = [x for x in miss if not x["is_npc"]]
    nag = deadlines.missing(tab)
    w = deadlines.now_wait(tab)
    far = set(deadlines.unreachable(tab))
    sw = [{"t": "给所有玩家看", "sw": sheets.public(), "act": "switch", "arg": {"key": "gongzhi"}, "s": "到截止时间会自动打开" if at and not deadlines.passed(tab) else ""}] if tab == "gongzhi" else []
    dock = None
    if nag and not locked:
        dock = {"t": f"{w} 分钟后能再催" if w else f"催还没交的 {len(nag)} 人", "act": "nag", "arg": {"which": tab}, "off": bool(w), "wait": f"6 秒后催 {len(nag)} 个人"}
    return {**base, "progress": {"t": f"{at[5:]} 截止" if at else "没设截止时间", "n": len(got), "all": len(got) + len(miss), "lock": locked},
            "groups": [g for g in [{"t": f"还没交 {len(miss)} 人", "rows": [], "tags": [{"t": x["name"], "bad": x["name"] in far, "go": f"person/{x['id']}"} for x in miss], "note": "红框的没有个人群，催不到。" if far & {x["name"] for x in miss} else ""},
                                   {"t": f"交了 {len(got)} 人，点开看", "rows": [], "tags": [{"t": x["name"] + ("（NPC）" if x["is_npc"] else ""), "ok": True, "go": f"sheet/{tab}/{x['id']}"} for x in got]},
                                   {"t": "设置", "rows": [dl, *again, *sw, {"t": "自动催交", "v": "开" if get_config("sheet_nag", "1") != "0" else "关", "go": "settings/relations"}]}] if _full(g)], "dock": dock}


def _ago(h: float) -> str:
    return f"{max(1, round(h * 60))} 分钟" if h < 1 else f"{round(h)} 小时" if h < 48 else f"{round(h / 24)} 天"


def p_sheet(arg: str) -> dict:
    from changri.core import sheets
    kind, _, rid = arg.partition("/")
    sh = sheets.get(int(rid), kind) if kind in sheets.KINDS and rid.isdigit() else None
    if not sh:
        return {}
    return {"title": f"{sh['name']}的{sheets.KINDS[kind]}", "text": sh["text"], "imgs": [url_for("sheet_img", name=n) for n in sh["images"]], "groups": [],
            "dock": {"t": "改文字", "edit": {"kind": "long", "label": "改文字", "value": sh["text"], "key": f"{kind}/{rid}", "act": "sheet_text", "hint": "图片不动。玩家之后重新提交会覆盖。"}} if kind == "gongzhi" else None}


def p_rel(arg: str) -> dict:
    from changri.core import relations
    with get_conn() as c:
        r = c.execute("SELECT x.*, a.name AS a, b.name AS b FROM relations x JOIN roles a ON a.id=x.role_lo JOIN roles b ON b.id=x.role_hi WHERE x.id=?", (int(arg) if arg.isdigit() else 0,)).fetchone()
    if not r:
        return {}
    w = next((x for x in relations.waiting_lines() if x["rel_id"] == r["id"]), None)
    return {"title": f"{r['a']} ⇄ {r['b']}", "chat": ([{"who": "管理员写的开头", "me": False, "text": r["opening"], "ts": time.strftime("%m-%d %H:%M", time.localtime(r["created_ts"]))}] if r["opening"] else []) + [{"who": d["from_name"], "me": d["from_role_id"] == r["role_lo"], "text": d["text"], "ts": time.strftime("%m-%d %H:%M", time.localtime(d["created_ts"]))} for d in relations.details(r["id"])],
            "groups": [{"t": "", "rows": [{"t": "删掉这条关系线", "danger": True, "hold": {"title": f"删掉 {r['a']} 和 {r['b']} 的关系线？", "note": "写的内容一起删，找不回来。", "label": "按住删掉", "act": "rel_del", "arg": {"id": r["id"]}, "back": True}}]}],
            "dock": {"t": f"提醒 {w['waiting_on']}", "act": "rel", "arg": {"rel": r["id"]}, "wait": "6 秒后发出提醒"} if w and not r["confirmed"] else None}


# ---------- 备用群池 ----------

def p_pool(arg: str) -> dict:
    from changri.core import pool, qqpool
    gs = [g for g in pool.all_groups() if not pool.is_qq_only(g)]
    ok = [g for g in gs if not g["conflict"]]
    st = lambda s: [g for g in ok if g["in_pool"] and not g["moved"] and g["state"] == s]  # noqa: E731
    clean, free, busy, off = st("cleaning"), st("free"), st("occupied"), [g for g in ok if not g["in_pool"] or g["moved"]]
    name = lambda g: g["real_gid"] or g["label"] or f"没填群号（#{g['id']}）"  # noqa: E731
    small = [g for g in pool.usable_groups() if pool.is_qq_only(g)]
    small_free = sum(g["state"] == "free" for g in small)

    def line(g, **k):
        return {"t": name(g), "v": g["set_name"] or "", "go": f"group/{g['id']}", **k}
    sets: dict[str, list] = {}
    for g in ok:
        if g["set_name"]:
            sets.setdefault(g["set_name"], []).append(g)
    return {"title": "备用群池", "help": guide("play") + "\n\n加群：把机器人拉进空群，在群里发「设为备用群池」。官方机器人看不到群里还有谁，也改不了群名、踢不了人。",
            "stats": [["空闲", len(free), int(not free and not small_free)], ["在用", len(busy), 0], ["等退群", len(clean), len(clean)]],
            "groups": [g for g in [{"t": "QQ 小号的群", "note": "开房间时会自动领。上面三个数只算官方机器人的群。", "rows": [{"t": "这一季能用的", "v": f"{len(small)} 个，空闲 {small_free} 个"}] if small else []},
                                   {"t": "等退群 · 到 QQ 里看人退光了没", "rows": [line(g, btn={"t": "放回去", "act": "release", "arg": {"ids": g["id"]}}) for g in clean]},
                                   {"t": "空闲", "rows": [], "tags": [{"t": name(g), "go": f"group/{g['id']}"} for g in free]}, {"t": "在用", "rows": [line(g) for g in busy], "fold": len(busy) > 3},
                                   {"t": "没在用的", "rows": [line(g, pill="暂停") for g in off], "fold": len(off) > 3},
                                   {"t": "当不了房间的群", "note": "已经是个人群、戏群或公告群。", "rows": [line(g) for g in gs if g["conflict"]], "fold": True},
                                   {"t": "分组", "rows": [{"t": n, "sw": any(g["in_pool"] for g in x), "act": "pool_set", "arg": {"name": n}, "s": f"{len(x)} 个群"} for n, x in sets.items()]},
                                   {"t": "", "rows": [{"t": "空闲时的群名", "v": get_config("qqlink_free_name", qqpool.FREE_NAME_DEFAULT), "edit": {"kind": "text", "label": "空闲时的群名", "value": get_config("qqlink_free_name", qqpool.FREE_NAME_DEFAULT), "key": "", "act": "pool_name",
                                                                                                                                             "hint": "小号的群结束后会改回这个名字。官方机器人改不了群名，要群主自己改。"}}]}] if _full(g)],
            "dock": {"t": "加一个群", "info": {"title": "加一个群", "text": "1. 建一个空群，把机器人拉进去\n2. 在那个群里发下面这句\n3. 回来下拉刷新，就在「空闲」里", "copy": "设为备用群池" + seasonstaff.suffix()}}}


def p_group(arg: str) -> dict:
    from changri.core import pool
    g = next((x for x in pool.all_groups() if str(x["id"]) == arg), None)
    if not g:
        return {}
    states = {"free": "空闲", "occupied": "在用", "cleaning": "等退群"}
    ed = lambda k, t, h="": {"t": t, "v": g[k] or "没填", "edit": {"kind": "text", "label": t, "value": g[k] or "", "key": f"{g['id']}/{k}", "act": "pool_edit", "hint": h, "num": k == "real_gid"}}  # noqa: E731
    rows = [ed("real_gid", "群号", "玩家要靠它找到群。"), ed("set_name", "分组", "同一组的群可以一起暂停。"), ed("label", "备注")]
    if not g["conflict"]:
        rows.append({"t": "放进池子", "sw": bool(g["in_pool"]), "act": "pool_on", "arg": {"id": g["id"]}, "s": "关掉就不再分给新房间"})
    return {"title": g["real_gid"] or g["label"] or "没填群号", "back": "pool", "groups": [{"t": states.get(g["state"], g["state"]), "rows": rows}] +
            ([{"t": "", "rows": [{"t": "从池子里删掉", "danger": True, "hold": {"title": "从池子里删掉这个群？", "note": "群还在，机器人也还在群里。想要回来，在群里重新发「设为备用群池」。", "label": "按住删掉", "act": "pool_del", "arg": {"id": g["id"]}, "back": True}}]}] if g["state"] == "free" else []),
            "dock": {"t": "人退光了，放回去", "act": "release", "arg": {"ids": g["id"]}} if g["state"] == "cleaning" else None}


# ---------- 季度 ----------

def _range(s) -> str:
    y = time.strftime("%Y")
    if not s["start_date"].startswith(y) or not s["end_date"].startswith(y):
        return f"{s['start_date']} 到 {s['end_date']}" + (f"，补戏到 {s['supp_end']}" if s["supp_end"] else "")
    return f"{s['start_date'][5:]} 到 {s['end_date'][5:]}" + (f"，补戏到 {s['supp_end'][5:]}" if s["supp_end"] else "")


def _through(s) -> int:
    """这一季走了百分之几。"""
    p = [time.mktime(time.strptime(s[k], "%Y-%m-%d")) for k in ("start_date", "end_date")]
    return max(0, min(100, round((time.time() - p[0]) / max(86400, p[1] - p[0] + 86400) * 100)))


def _season_form(title: str, act: str, ok: str, s=None) -> dict:
    g = lambda k: s[k] if s else ""  # noqa: E731
    return {"title": title, "act": act, "ok": ok, "arg": {"id": s["id"]} if s else {}, "fields": [{"n": "name", "t": "名字", "v": g("name"), "ro": act == "season_dates"}, {"n": "start", "t": "从哪天", "type": "date", "v": g("start_date")},
                                                                                                  {"n": "end", "t": "到哪天", "type": "date", "v": g("end_date")}, {"n": "supp", "t": "补戏到（可以不填）", "type": "date", "v": g("supp_end")}]}


def p_season(arg: str) -> dict:
    from changri.core import entrance, npc, season
    s, ph = season.running(), season.phase()
    booked, past = season.booked(), [x for x in season.all_seasons() if x["status"] == "ended"]
    gs, dock, head = [], None, None
    book = {"t": "预订一季", "form": _season_form("预订一季", "season_book", "预订")}
    last = season.latest_ended()
    if s:
        n = season.current_day()
        head = {"t": s["name"], "big": season.day_label(), "s": _range(s), "pct": _through(s)}
        rows = [{"t": "每天 23:59 自动加一天", "sw": get_config("auto_day", "0") == "1", "act": "switch", "arg": {"key": "autoday"}}, {"t": "改天数", "v": f"D{n}" if n is not None else "筹备期",
                 "edit": {"kind": "number", "label": "现在是第几天", "value": str(n or 0), "key": "", "act": "season_day", "hint": "直接改成这一天，不发公告。", "unit": "", "zero": "", "blank": "", "frac": False}},
                {"t": "改档期", "v": s["end_date"][5:] + " 结束", "form": _season_form("改档期", "season_dates", "改好了", s)}]
        gs.append({"t": "", "rows": rows})
        if n is not None and ph in ("playing", "over"):
            dock = {"t": f"进 D{n + 1}", "tap": "day"}
    elif last and season.role_count() and get_config("season_wiped", "1") == "0":
        head = {"t": last["name"], "big": "已结束", "s": "看一眼有没有漏的，存好再清空"}
        dock = {"t": "去收尾", "go": "wrap"}
    elif booked:
        nxt = season.pick_booking() or booked[0]
        head = {"t": "还没开始", "big": nxt["name"], "s": _range(nxt)}
        dock = {"t": f"开始「{nxt['name']}」", "hold": {"title": f"开始「{nxt['name']}」？", "note": "到了档期直接进 D0，没到就先进筹备期，玩家可以先建角色。", "label": "按住开始", "act": "season_start", "arg": {"name": nxt["name"]}}}
    else:
        head = {"t": "", "big": "没有季度", "s": "先预订一季，再开始"}
        dock = book
    st = entrance.state()
    if st in ("on", "ready", "paused") and extensions.is_enabled("entrance"):
        gs.append({"t": "", "rows": [{"t": "出场", "v": f"轮到 {entrance.current()['name']}" if st == "on" else "没开始" if st == "ready" else "中途结束了", "href": url_for("season_page") + "#entrance"}]})
    gs.append({"t": "预订" if booked else "", "rows": [{"t": b["name"], "v": f"{b['start_date']} 开始", "form": {**_season_form("改预订", "season_edit", "改好了", b), "del": {"act": "season_del", "arg": {"id": b["id"]}, "label": "按住删掉预订"}}} for b in booked] + ([] if dock is book else [book])})
    npcs = npc.listing()
    gs.append({"t": "NPC" if npcs else "", "rows": [{"av": x["name"], "t": x["name"], "pill": "" if x["groups"] else "没有个人群", "bad": True, "go": f"person/{x['id']}"} for x in npcs]
               + [{"t": "新建 NPC", "form": {"title": "新建 NPC", "act": "npc_new", "ok": "新建", "arg": {}, "fields": [{"n": "name", "t": "名字"}]}}]})
    gs.append({"t": "", "rows": [{"t": "季末报告", "v": "开" if get_config("season_report", "0") == "1" else "关", "go": "settings/base"}, {"t": "复盘网页里放什么", "go": "settings/season"}]})
    gs.append({"t": "以前的季度", "fold": len(past) > 4, "rows": [{"t": x["name"], "v": f"{x['start_date'][2:7]}", "href": url_for("season_view", season_id=x["id"])} for x in past]})
    if s:
        gs.append({"t": "", "rows": [{"t": "结束这一季、收尾", "go": "wrap"}]})
    return {"title": "季度", "help": guide("season"), "head": head, "groups": [g for g in gs if _full(g)], "dock": dock}


# ---------- 心动信 ----------

def p_lovemail(arg: str) -> dict:
    from changri.core import announce, lovemail
    pool = lovemail.pool_all()
    to: dict[str, list] = {}
    for m in pool:
        to.setdefault(m["to_name"], []).append(m)
    opened = get_config("lovemail_enabled", "1") != "0"
    return {"title": "心动信", "help": guide("lovemail"), "stats": [["等派送", len(pool), 0], ["收信的人", len(to), 0]],
            "groups": [g for g in [{"t": "", "rows": [{"t": "信箱开着", "sw": opened, "act": "switch", "arg": {"key": "lovemail"}, "s": "" if opened else "玩家不能投，也不派送"}, row_of(field("lovemail_delivery_time")),
                                                      {"t": "公告群", "v": "设了" if announce.get_announce() else "没设", "info": {"title": "公告群", "text": "在要用的群里发下面这句，派送前的提醒会发到那里。", "copy": "设为公告群" + seasonstaff.suffix()}}, {"t": "其他设置", "go": "settings/lovemail"}]},
                                   {"t": "谁有信", "rows": [], "tags": [{"t": n, "n": len(ms), "go": f"mails/{ms[0]['to_role_id']}"} for n, ms in to.items()]}] if _full(g)],
            "dock": {"t": "现在派送", "tap": "deliver"} if pool and opened else None}


def p_mails(arg: str) -> dict:
    from changri.core import lovemail
    ms = [m for m in lovemail.pool_all() if str(m["to_role_id"]) == arg]
    if not ms:
        return {}
    return {"title": f"给 {ms[0]['to_name']} 的信", "back": "lovemail", "letters": [{"id": m["id"], "sign": m["signature"] or m["from_name"], "by": m["from_name"], "text": m["content"], "ts": time.strftime("%m-%d %H:%M", time.localtime(m["created_ts"]))} for m in ms], "groups": []}


# ---------- 官约 ----------

def p_official(arg: str) -> dict:
    from changri.core import rooms, season
    from changri.core.overview import slot_text
    with get_conn() as c:
        rs = [dict(r) for r in c.execute("SELECT * FROM rooms WHERE kind='官约' OR (kind='电话' AND note='官电') ORDER BY id DESC LIMIT 40")]
    wait = [r for r in rs if r["status"] == "open" and rooms.is_deferred(r)]
    live = [r for r in rs if r["status"] == "open" and not rooms.is_deferred(r)]
    old = [r for r in rs if r["status"] != "open"][:15]
    who = lambda r: " × ".join(m["name"] for m in rooms.members(r["id"]))  # noqa: E731
    return {"title": terms.tr("官约"), "help": "管理员直接排的场：占一个备用群，通知每位参与者。时间撞了会拒绝。", "groups": [g for g in [
        {"t": "进行中", "rows": [{"t": who(r), "s": f"R{r['id']} · {slot_text(r)}", "tap": "room", "id": r["id"]} for r in live]},
        {"t": "排好了，还没到那天", "note": "点一下可以取消。", "rows": [{"t": who(r), "s": f"R{r['id']} · {slot_text(r)}", "hold": {"title": f"取消 R{r['id']}？", "note": f"{who(r)}，{slot_text(r)}。会告诉参与的人，时间线上也拿掉。", "label": "按住取消这一场", "act": "cancel", "arg": {"room": r["id"]}}} for r in wait]},
        {"t": "以前的", "fold": True, "rows": [{"t": who(r), "s": f"R{r['id']} · {slot_text(r)}", "href": url_for("review_view", rid=r["id"]) if r["status"] == "ended" else ""} for r in old]}] if _full(g)],
        "empty": "" if rs else "还没有排过。\n发起以后占一个备用群，通知每位参与者。", "dock": {"t": "发起一场", "tap": "official"} if season.phase() == "playing" else {"t": "季度进行中才能发起", "off": True}}


# ---------- 一个人 ----------

def p_person(arg: str) -> dict:
    from changri.core import attrs, charprofile, godmode, mapp, phonecodes, roles, rpg  # noqa: F401
    r = roles.get_role(int(arg)) if arg.isdigit() else None
    if not r:
        return {}
    d, p = mapp.person(r["id"]), charprofile.get(r["id"])
    ed = lambda k, t, v, **m: {"t": t, "v": v or "没填", "edit": {"kind": "text", "label": t, "value": str(v or ""), "key": f"{r['id']}/{k}", "act": "profile", "hint": "", **m}}  # noqa: E731
    gs = [{"t": "", "tiles": [["给东西", "gift", "give1"], ["改数值", "dial", "attr1"], ["发句话", "say", "say1"], ["登录码", "phone", "code"],
                             ["锁时间", "lock", "go1", {"n": f"locks/{r['id']}"}], ["关系线", "link", "go1", {"n": f"lines/{r['id']}"}], ["功能", "sw", "go1", {"n": f"perms/{r['id']}"}], ["次数清零", "shuffle", "zero", {"id": r["id"]}]], "rows": []}]
    if not d["group"]:
        gs.append({"t": "", "rows": [], "warn": "还没有个人群，发不了消息给 TA。", "fix": {"t": "拿认群码", "act": "bindcode", "arg": {"role": r["id"]}}})
    turn = {x["id"] for x in mapp.rooms_open() if r["id"] in x["wait_ids"]}
    room_no = lambda x: next((int(n) for n in re.findall(r"R(\d+)", x)[:1]), 0)  # noqa: E731
    gs += [{"t": "待回", "rows": [{"t": x, "wrap": True, **({"btn": {"t": "提醒", "act": "remind", "arg": {"room": room_no(x)}}} if room_no(x) in turn and "轮到你" in x else {})} for x in d["todo"]]},
           {"t": "今天", "mini": [[x["k"], f"{x['n']}/{x['max']}" if x["max"] else str(x["n"])] for x in d["counts"]], "rows": []},
           {"t": "数值，点一下改", "rows": [], "nums": [{"t": x["k"], "v": str(x["v"]), "edit": {"kind": "number", "label": x["k"], "value": str(x["v"]), "key": f"{r['id']}/{x['k']}", "act": "attr_set", "hint": "", "unit": "", "zero": "", "blank": "", "frac": False, "neg": True}} for x in d["attrs"]]},
           {"t": "背包，点一下收回或改数量", "rows": [], "tags": [{"t": f"{b['name']} ×{b['n']}", "tap": 1, "edit": {"kind": "number", "label": b["name"], "value": str(b["n"]), "key": f"{r['id']}/{b['code']}", "act": "bag", "hint": f"{r['name']} 有几个，直接改成这个数。不会通知 TA。", "unit": "个", "zero": "全部收回", "blank": "", "frac": False}} for b in d["bag"]]},
           {"t": "档案", "fold": True, "rows": [ed("名字", "名字", r["name"]), ed("简称", "简称", p["short"], hint="数字、字母、汉字，最多 10 个。"), {"t": "性别", "v": p["gender"], "edit": {"kind": "choice", "label": "性别", "value": p["gender"], "options": [["女", "女"], ["男", "男"]], "key": f"{r['id']}/性别", "act": "profile", "hint": ""}},
                                 ed("年龄", "年龄", p["age"], num=True), ed("皮相", "皮相", p["look"]), ed("签名", "签名", p["bio"], kind="long")]},
           {"t": "", "rows": [{"t": "QQ", "v": "、".join(roles.qqs_of_role(r["id"])) or "没绑", "edit": {"kind": "text", "label": "绑一个 QQ", "value": "", "key": str(r["id"]), "act": "bindqq", "hint": "替 TA 补绑。", "num": True}},
                              {"t": "删掉这个" + ("NPC" if d["npc"] else "角色"), "danger": True, "type": {"title": f"删掉「{r['name']}」？", "note": terms.tr("TA 的短信、关系线、背包、朋友圈、时间线会全部删掉，TA 发起的约会整场删除，找不回来。"), "word": r["name"], "act": "erase", "arg": {"role": r["id"]}, "ok": "彻底删掉", "back": True}}]}]
    return {"title": r["name"], "back": "people", "person": d, "head": {"av": r["name"], "t": ("NPC · " if d["npc"] else "") + d["line"], "big": r["name"]}, "groups": [g for g in gs if _full(g)]}


def p_perms(arg: str) -> dict:
    from changri.core import godmode, roles
    r = roles.get_role(int(arg)) if arg.isdigit() else None
    if not r:
        return {}
    with get_conn() as c:
        closed = {x["feature"] for x in c.execute("SELECT feature FROM role_perms WHERE role_id=?", (r["id"],))}
    return {"title": f"{r['name']} 能用的功能", "back": f"person/{r['id']}", "groups": [{"t": "", "rows": [{"t": n, "sw": k not in closed, "act": "perm", "arg": {"role": r["id"], "k": k}} for k, n in godmode.shown_features().items()], "note": "关掉以后只有 TA 不能用。"}]}


from . import more, myphone, shop  # noqa: E402  里面要用到这个文件的 field、row_of，放在最后

PAGES = {k[2:]: v for m in (globals(), vars(more), vars(shop), vars(myphone)) for k, v in list(m.items()) if k.startswith("p_")}
# 网页端的页面 → App 里的页面：图标面板、搜索、待办都走这里，没有的才打开网页
NATIVE = {"extensions_page": "settings", "relations_page": "relations", "backup_pool_page": "pool", "season_page": "season", "lovemail_page": "lovemail", "official_page": "official",
          "rpg_page": "items", "rpg_places_page": "places", "gacha_page": "gacha", "phone_page": "phone"}


# ---------- 搜索 ----------

def find_items() -> list[dict]:
    """搜索用：每个设置项（带现在的值、能直接改）、每个页面。"""
    out = []
    for c in cards():
        for f in c["fields"]:
            x = field(f["key"])
            if x:
                out.append({"q": x["label"], "more": x["full"] + " " + x["hint"][:80], "in": c["name"], "page": f"settings/{c['id']}", "on": c["on"], "low": bool(x.get("blank")) or (bool(NEEDS.get(f["key"])) and not (field(NEEDS[f["key"]]) or {}).get("on", True)), "row": row_of(x)})
    return out
