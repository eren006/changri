"""季度选择固定在本页网址，避免切换另一个标签页后写错季度。"""
import hashlib
import hmac
from flask import abort, flash, g, redirect, request, session, url_for
from changri.core import db, parallel, webusers


def enter():
    key = request.environ.get("changri.quarter")
    if not parallel.ready():
        if key:
            abort(404)
        return
    from changri.core import seasonwork
    keys = seasonwork.extra_keys()
    if not keys and not key:
        if session.get("uid") and not parallel.allowed("", session["uid"], session.get("owner")):
            abort(403)
        return
    key = key or ""
    if key and key not in keys:
        abort(404)
    uid = session.get("uid")
    if not uid:
        if key:
            abort(403)
        return
    user = webusers.get_user(uid)
    if not user or user["disabled"] or session.get("ver", user["session_ver"]) != user["session_ver"]:
        abort(403)
    owner = user["role"] == "owner"
    if not key and request.method == "GET" and request.path in ("/", "/m", "/m/") and request.args.get("choose"):
        return choose(uid, owner)
    if not parallel.allowed(key, uid, owner):
        if not key and request.method == "GET" and request.path in ("/", "/m", "/m/"):
            return choose(uid, owner)
        abort(403)
    g.multi = True
    if request.method == "GET" and request.path in ("/m", "/m/") and not key and not request.args.get("selected"):
        if request.args.get("choose") or "ChangriAdminApp/" in request.user_agent.string:
            return choose(uid, owner)
    if request.method == "POST":
        if request.endpoint in ("qqlink_roomname", "qqlink_join_approve"):
            abort(403)
        if not owner and request.endpoint in ("errors_clear", "runlog_send", "contact_prompt"):
            abort(403)
        if request.endpoint == "settings_save" and db.DIAGNOSTICS.intersection(request.form):
            abort(403)
        if (request.endpoint in ("m_do", "quick_mine_set", "quick_switch")
                and (request.form.get("key") in db.DIAGNOSTICS or
                     (request.view_args or {}).get("key") in db.DIAGNOSTICS)):
            abort(403)
        if request.endpoint == "settings_save" and "room_notify_max" in request.form:
            abort(400)
    binding = request.endpoint in ("qqlink_bind", "qqlink_unbind")
    if not key and request.path.startswith("/qqlink") and not binding and not owner:
        abort(403)
    if key and not binding and (request.path == "/qqlink" or request.path.startswith("/qqlink/")):
        # 小号连接和群号组存在原季度那份数据里、各季共用。网址留在选好的季度，菜单和标题才不会换成别的季度：
        # 看页面照常进这一季，页面自己去共用那份取数（qqlink_page）；改东西只碰共用那份，不进这一季。
        if not owner or request.form.get("back") == "pool":
            abort(403)
        if request.method == "POST":
            with seasonwork.scope(key):
                g.scope_tag = seasonwork.tag()       # 校验码跟页面上的一样，按这一季算
            return
    if not key:
        return
    context = seasonwork.scope(key)
    context.__enter__()
    g.quarter = context


def _visible_quarters(uid, owner):
    rows = [r for r in parallel.entries() if parallel.allowed(r["key"], uid, owner)]
    for row in rows:
        label = row["state"]
        if label.startswith("D") and label[1:].isdigit():
            row["state"] = f"进行中 · 第 {label[1:]} 天"
    return rows


def choose(uid, owner):
    from flask import render_template
    rows = _visible_quarters(uid, owner)
    if not rows:
        abort(403)
    mobile = request.path.startswith("/m")
    if len(rows) == 1:
        return redirect(rows[0]["root"] + ("/m?selected=1" if mobile else "/"))
    return render_template("_quarter_pick.html", choices=rows, mobile=mobile)


def leave():
    context = g.pop("quarter", None)
    if context is not None:
        context.__exit__(None, None, None)


def token(value):
    k = request.environ.get("changri.quarter")
    if not k and not getattr(g, "multi", False):
        return value
    from changri.core import seasonwork
    if not hasattr(g, "scope_tag"):
        g.scope_tag = seasonwork.tag()
    target = request.script_root + ":" + g.scope_tag
    return hmac.new(value.encode(), target.encode(), hashlib.sha256).hexdigest()


def context():
    if not session.get("uid") or not request.environ.get("changri.bot") or not parallel.ready():
        return {}
    owner = session.get("owner")
    rows = _visible_quarters(session["uid"], owner)
    this = next((r for r in rows if r["selected"]), None)
    out = {"quarters": rows, "this_quarter": this, "can_parallel": bool(owner)}
    if this:
        out["shared_limit"] = db.get_config("room_notify_max", "5")
        out["season_limit"] = db.get_config("season_notify_max", out["shared_limit"])
        out["season_staff_ids"] = db.get_config("season_staff", "").split(",")
    if request.endpoint in ("extensions_page", "m_home"):
        from changri.core import seasonwork
        from .common import SETTINGS
        compare = {}
        for row in rows:
            if row["selected"]:
                continue
            with seasonwork.scope(row["key"]):
                for field, unit in (("room_expire_hours", "小时"), ("sms_daily_limit", "条"),
                                    ("room_expire_warn_hours", "小时"), ("date_open_cap", "个")):
                    value = db.get_config(field, SETTINGS[field][1])
                    if str(value).isdigit():
                        compare.setdefault(field, []).append(f"{row['name']} · {value} {unit}")
        out["scope_compare"] = {field:"　".join(values) for field, values in compare.items()}
    if request.endpoint == "season_page" and owner:
        from changri.core import seasonwork
        out["quarter_staff"] = [u for u in webusers.list_users() if not u["disabled"] and u["role"] != "owner"]
        out["season_staff_ids"] = [str(u["id"]) for u in out["quarter_staff"]
                                   if parallel.allowed(seasonwork.current_key(), u["id"], False)]
    if request.endpoint == "backup_pool_page" and rows:
        from changri.core import qqpool, joinapprove
        out.update(room_name=db.get_config("qqlink_room_name", "auto"), presets=list(qqpool.ROOM_NAME_PRESETS),
                   allow_join=joinapprove.enabled())
    if request.endpoint == "qqlink_page" and rows:
        from changri.core import seasonpool
        from changri.core import pool
        pins, _ = seasonpool.assignments()
        me = this["key"] if this else ""
        small = [x for x in pool.usable_groups() if pool.is_qq_only(x) and x["state"] == "free"]
        own = sum(1 for x in small if pins.get(x["set_name"]) == me)
        out.update(my_sets=[n for n, k in pins.items() if k == me], my_free=own, shared_free=len(small) - own)
        out["quarter_pins"] = {name: next((r["name"] for r in rows if r["key"] == k), "其他季度")
                               for name, k in pins.items()}
    return out


def group_board():
    """每个能看的季度各设了哪些群，并排给「季度与出场」页看，设错季度一眼能看出来。"""
    from changri.core import announce, seasonwork
    rows = context().get("quarters") or []
    if not rows:
        return [{"name": "", "selected": True, "groups": announce.overview()}]
    out = []
    for row in rows:
        with seasonwork.scope(row["key"]):
            out.append({"name": row["name"], "selected": row["selected"], "root": row["root"], "groups": announce.overview()})
    return sorted(out, key=lambda r: not r["selected"])


def register(app, owner_required):
    app.context_processor(context)

    @app.post("/season/room-rules")
    def season_room_rules():
        if not getattr(g, "multi", False):
            abort(403)
        from changri.core import qqpool, joinapprove
        f = request.form
        template = f.get("room_name", "auto").strip() or "auto"
        if template not in {"auto", db.get_config("qqlink_room_name"), *(t for t, _ in qqpool.ROOM_NAME_PRESETS)}:
            abort(400)
        db.set_config("qqlink_room_name", template)
        db.set_config("qqlink_free_name", f.get("free_name", "").strip()[:30] or qqpool.FREE_NAME_DEFAULT)
        joinapprove.save(f.get("join_approve") == "1")
        flash("已保存「" + context()["this_quarter"]["name"] + "」的群名和入群设置。")
        return redirect(url_for("backup_pool_page"))

    @app.post("/season/access")
    @owner_required
    def quarter_access():
        if not getattr(g, "multi", False):
            abort(404)
        staff = set(request.form.getlist("staff"))
        ids = [str(u["id"]) for u in webusers.list_users() if not u["disabled"]
               and u["role"] != "owner" and str(u["id"]) in staff]
        from changri.core import quarter_access, seasonwork
        if not seasonwork.tag():
            abort(409)
        quarter_access.assign(seasonwork.tag(), ids)
        flash("已保存「" + context()["this_quarter"]["name"] + "」的管理员名单。")
        return redirect(url_for("season_page"))

    @app.post("/settings-shared/diagnostics")
    @owner_required
    def shared_diagnostics():
        if not getattr(g, "multi", False) or request.form.get("_shared") != "yes":
            abort(403)
        from .common import SETTINGS
        from changri.core.seasonwork import bot_connection
        with bot_connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            for key in sorted(db.DIAGNOSTICS):
                if key not in request.form:
                    continue
                old = request.form.get("old_" + key)
                value = request.form[key].strip()
                if value == old:
                    continue
                if old != db.get_config(key, SETTINGS[key][1]):
                    conn.rollback()
                    flash("其他人刚改过检修设置，请刷新后重新核对。", "error")
                    return redirect(url_for("extensions_page"))
                conn.execute("INSERT OR REPLACE INTO config(key,value) VALUES(?,?)", (key, value))
        flash("已保存各季度共用的检修设置。")
        return redirect(url_for("extensions_page"))

    @app.post("/settings-shared/notify")
    @owner_required
    def shared_notify():
        if not getattr(g, "multi", False) or request.form.get("_shared") != "yes":
            abort(403)
        value = request.form.get("limit", "")
        if not value.isdecimal() or len(value) > 9:
            flash("通知数量不合适，请填零或正整数。", "error")
        elif not save_limit(request.form.get("old"), value):
            flash("通知上限刚刚变了，请刷新后重新核对。", "error")
        else:
            flash(f"这个官骰下各季度的通知上限已改为 {int(value)} 个群。")
        return redirect(url_for("qqlink_page", view="settings", _anchor="safe-limit"))

    @app.post("/season/parallel")
    @owner_required
    def book_parallel():
        if not request.environ.get("changri.bot") or not parallel.ready():
            abort(404)
        f = request.form
        key, note = parallel.book(f.get("name",""), f.get("start",""), f.get("end",""),
                                  f.get("supp",""), f.get("inherit") == "1", f.getlist("staff"))
        flash(note, "message" if key else "error")
        if not key:
            return redirect(url_for("season_page"))
        return redirect(f"/b/{db.current_bot()}/q/{key}/season")

    @app.post("/season/pin")
    @owner_required
    def pin_quarter():
        if not request.environ.get("changri.bot") or not parallel.ready():
            abort(404)
        from changri.core import seasonpool
        k = request.form.get("quarter")
        if k not in [r["key"] for r in parallel.entries() if r["state"] != "已收尾"] + ["shared"]:
            abort(400)
        ok, why = seasonpool.pin(request.form.get("group",""), None if k == "shared" else k)
        flash(why, "message" if ok else "error")
        return redirect(url_for("qqlink_page", view="settings", _anchor="sets"))

def save_limit(old, value):
    from changri.core.seasonwork import bot_connection
    with bot_connection() as c:
        c.execute("BEGIN IMMEDIATE")
        if db.get_config("room_notify_max", "5") != old:
            return False
        c.execute("INSERT OR REPLACE INTO config(key,value) VALUES('room_notify_max', ?)", (str(int(value)),))
    return True
