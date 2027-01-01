"""设置平台（Flask）外壳：登录、首次设置、选机器人、机器人接入、账号、更新、远程访问、HTTPS、扩展。
各功能的页面在 features/<功能>/admin.py，公用的东西在 admin/common.py。"""
import importlib
import json
import os
import secrets
import time
from flask import Flask, Response, abort, flash, g, redirect, render_template, request, session, url_for
from functools import wraps
from markupsafe import Markup
from changri import config as _config
from changri.core import datekinds, smskinds, terms
from changri.core.db import DIAGNOSTICS
from changri.core import botconf, extensions as ext_core, loopbridge, netcheck, pool as pool_core, qqmanager as qqmanager_core, roles as roles_core, roomnotify as roomnotify_core, rooms as rooms_core, season as season_core, setupcode, updater, webusers
from changri.core import notices as author_notices
from changri.core import db as db_core
from changri.core.db import LEGACY_SINGLE, DB_PATH, current_bot, enter_bot, get_config, get_conn, init_db, leave_bot, list_bot_ids, set_config, use_bot
from changri.admin import checklist, owncolor  # noqa: E402
from changri.admin.common import GLOBAL_ENDPOINTS, HIDDEN_FIELDS, card_groups, group_card, LOCK_AFTER, LOCK_SECONDS, SECTIONS, SETTINGS, _bot_cards, _bot_label, _bot_status, _csrf_token, _dashboard, _fails, _secret_key, combine_sentences, field_view, group_fields, log
from changri.core.textutil import hm_text, next_day_mark

THEME_COOKIE = "admin_theme"
KEEP_ARGS = {"tab", "view", "cal", "round", "q", "st"}      # 网址里「正在看哪一块」的参数；「正在编辑哪一条」（edit、role…）不算，存完该收起来
REMEMBER_DAYS = 30       # 手机 App 的登录页勾了「保持登录」：多少天没打开过才要重新登录。网页端的登录不受影响
THEMES = {"starry", "lily", "ballet", "xmas", "sakura", "newyear", "catdiary", "poirot", owncolor.KEY}          # 样式在 templates/_themes.html（自选颜色那款在 owncolor.py 里算）；空 = 默认


def create_app() -> Flask:
    init_db()
    # 兼容旧部署：还没有任何账号、但 .env 里有 ADMIN_PASSWORD，就用它建出第一个账号 admin
    legacy = os.getenv("ADMIN_PASSWORD", "")
    if webusers.count() == 0 and legacy:
        ok, err = webusers.create_user("admin", legacy, "owner")
        log.warning("已用 .env 里的 ADMIN_PASSWORD 创建主账号 admin%s，登录后请在「账号」页改密码，并从 .env 里删掉它", "" if ok else f"（失败：{err}）")

    if webusers.count() == 0:
        log.warning("首次设置：从别的电脑打开设置平台时，需要验证码 %s（也在 data/.setup_code）", setupcode.code())
    app = Flask(__name__)
    from changri.core import repair
    repair.web(app, "/healthz")
    app.secret_key = _secret_key()
    # cookie 起个专属名字：浏览器按 IP / 域名存 cookie、不分端口，同一台服务器上别的网站也叫默认的「session」时会互相冲掉，
    # 冲掉以后提交表单对不上校验码，以前直接报 400 Bad Request（登录后跳不进去）
    app.config.update(SESSION_COOKIE_NAME="changri_admin", SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Lax",
                      PERMANENT_SESSION_LIFETIME=REMEMBER_DAYS * 86400)        # 只有手机 App 里勾了「保持登录」的用得上；每次打开都往后顺延
    app.jinja_env.filters["datetimefmt"] = lambda ts: time.strftime("%m-%d %H:%M", time.localtime(ts))
    from . import quarters
    app.jinja_env.globals["global_csrf"] = lambda: Markup(f'<input type="hidden" name="_csrf" value="{_csrf_token()}">')
    app.jinja_env.globals["csrf"] = lambda: Markup(f'<input type="hidden" name="_csrf" value="{quarters.token(_csrf_token())}">')
    app.jinja_env.globals["tr"] = terms.tr             # 后台一律显示默认词；只有填好要发给玩家的话才用
    app.jinja_env.globals["next_day"] = next_day_mark            # 跨午夜的约会在结束时间前显示「次日」
    from changri.core import npc as _npc
    app.jinja_env.filters["npc"] = _npc.jinja_filter("kind")     # 名单里 NPC 名字后面标「NPC」：{{ x.name|npc }}
    app.jinja_env.globals["NOTICE_GROUP"] = "120287262"       # 长日bot 通知群（作者的 QQ 群）；二维码在 static/notice-group-qr.png，换群要两个一起换

    from .botprefix import BotPrefix
    app.wsgi_app = BotPrefix(app.wsgi_app)

    loopbridge.install_flask_handler(app)            # 等机器人超时：提示「还在处理」，不出 500

    @app.before_request
    def config_snapshot():
        """看页面时设置只读一遍（见 db._Snap）。保存、开关这些 POST 不用，照旧每次读最新的。"""
        if request.method == "GET":
            g._cfg_snap = db_core.snap_begin()

    @app.teardown_request
    def config_snapshot_end(_exc):
        tok = g.pop("_cfg_snap", None)
        if tok is not None:
            db_core.snap_end(tok)

    @app.before_request
    def bot_context():
        """/b/<AppID>/… 下的请求都落在这个机器人的工作区；老网址（没有前缀的机器人页面）自动带上前缀。"""
        bid = request.environ.get("changri.bot", "")
        if bid:
            if bid not in list_bot_ids(False):
                abort(404)
            g._bot_token = enter_bot(bid)
            response = quarters.enter()
            if response is not None:
                return response
            if session.get("uid"):
                session["bot"] = bid
        elif session.get("uid") and request.endpoint and request.endpoint not in GLOBAL_ENDPOINTS and any(list_bot_ids(False)):
            ids = [i for i in list_bot_ids(False) if i]
            if request.method != "GET":      # 没带机器人前缀的写操作：不猜是哪个机器人，宁可拒绝，免得角色建到别人名下
                flash("没有选定机器人，这次操作没有执行。请先选择机器人，再从它的页面操作。", "error")
                return redirect("/?pick=1")
            if ids and request.path in ("/m", "/m/"):
                user = webusers.get_user(session["uid"])
                if user and user["role"] != "owner":
                    ids = [bid for bid in ids if quarter_access.can_see(bid, user["id"], False)]
                    if not ids:
                        abort(403)
            if ids:
                pick = session.get("bot") if session.get("bot") in ids else ids[0]
                return redirect(f"/b/{pick}{request.full_path.rstrip('?')}")

    @app.teardown_request
    def bot_context_end(_exc):
        quarters.leave()
        tok = g.pop("_bot_token", None)
        if tok is not None:
            leave_bot(tok)

    from changri.features import registry as _registry
    _guards = _registry.url_guards()

    def _csrf_failed():
        """表单校验码对不上：页面开太久、服务重启过、或者浏览器没把 cookie 带回来。不再报 400，回到原页面说清楚，换一个新的校验码。"""
        no_cookie = app.config["SESSION_COOKIE_NAME"] not in request.cookies
        session.pop("csrf", None)
        log.warning("表单校验码对不上：%s %s（%s）", request.method, request.path, "浏览器没带 cookie" if no_cookie else "校验码过期")
        flash("浏览器没有保存登录信息：请确认没有禁用 cookie，或者换个浏览器试试。" if no_cookie
              else "页面过期了（开太久或者服务刚重启过），已经刷新，请再操作一次。")
        if request.endpoint in ("login", "setup"):
            return redirect(url_for(request.endpoint, **({"m": 1} if request.args.get("m") == "1" else {})))
        return redirect(_back_here(url_for("dashboard")))

    def _back_here(default: str) -> str:
        """存完回到刚才那一页（同一个标签、同一个网址参数），不是跳回固定的页面：作者 2026-12-12 要的，改完一项还想接着改别的。
        只认本站、同一个机器人（/b/<AppID>/ 前缀一样）的来源页，别的一律回 default。"""
        from urllib.parse import parse_qsl, urlencode, urlparse
        ref = urlparse(request.referrer or "")
        if ref.netloc != request.host or not ref.path.startswith("/") or ref.path.startswith("//"):
            return default
        root = request.script_root
        if root and not (ref.path == root or ref.path.startswith(root + "/")):
            return default
        q = [(k, v) for k, v in parse_qsl(ref.query, keep_blank_values=True) if k not in ("restarting", "open")]     # 「正在重启」「打开某个设置框」只用一次
        return ref.path + (f"?{urlencode(q)}" if q else "")

    @app.before_request
    def guard():
        for prefix, ext_id in _guards:      # 扩展关了，页面网址也一并关掉（前缀在各功能的 FEATURE["url_prefixes"] 里）
            if request.path.startswith(prefix) and not ext_core.is_enabled(ext_id):
                abort(404)
        if request.method == "POST" and not secrets.compare_digest(request.form.get("_csrf", "").encode(), quarters.token(session.get("csrf", "-")).encode()):
            return _csrf_failed()

    def login_required(view):
        @wraps(view)
        def wrapper(*args, **kwargs):
            if webusers.count() == 0:
                return redirect(url_for("setup"))
            user = webusers.get_user(session.get("uid", 0)) if session.get("uid") else None
            if not user or user["disabled"] or session.get("ver", user["session_ver"]) != user["session_ver"]:      # 账号被删或被停用：已登录的会话也立刻失效。ver 只有手机 App 的登录才带：改过密码、点了「退出所有手机」就要重新登录
                session.clear()
                return redirect(url_for("login", **({"m": 1} if request.path == "/m" or request.path.startswith("/m/") else {})))      # 从手机首页来的，登录完回手机首页
            session["name"] = user["username"]
            session["owner"] = user["role"] == "owner"
            return view(*args, **kwargs)
        return wrapper

    def owner_required(view):
        @wraps(view)
        @login_required
        def wrapper(*args, **kwargs):
            if not session.get("owner"):
                abort(403)
            return view(*args, **kwargs)
        return wrapper

    @app.after_request
    def keep_tab(resp):
        """点完按钮回到同一页时，留在原来的标签、月份、搜索结果上：很多保存后的跳转只写了页名，会掉回第一个标签。"""
        if request.method != "POST" or resp.status_code not in (302, 303):
            return resp
        from urllib.parse import parse_qsl, urlencode, urlparse
        ref, to = urlparse(request.referrer or ""), urlparse(resp.headers.get("Location", ""))
        if ref.netloc != request.host or (to.netloc and to.netloc != request.host) or to.path != ref.path:
            return resp
        have = parse_qsl(to.query, keep_blank_values=True)
        more = [(k, v) for k, v in parse_qsl(ref.query) if k in KEEP_ARGS and k not in dict(have)]
        if more:
            resp.headers["Location"] = to._replace(query=urlencode(have + more)).geturl()
        return resp

    quarters.register(app, owner_required)
    from . import official_move
    official_move.register(app, owner_required)

    @app.before_request
    def protect_replacement():
        if request.endpoint in {"bots_erase","bots_toggle","bots_delete","bots_secret"} and request.view_args:
            from changri.core import db, official_move as move
            with db.get_global_conn() as conn:
                bid=request.view_args.get("app_id")
                if move.reserved(conn,bid) or bid==move.recent(conn).get("new"):
                    flash("正在更换官骰，请先核对更换结果。","error")
                    return redirect(url_for("replace_official"))

    @app.post("/theme")
    def theme_set():
        """后台外观（星夜 / 睡莲 / 芭蕾 / 圣诞 / 樱花 / 新春 / 猫咪日记 / 自选颜色 / 默认）：记在这个浏览器的 cookie 里，回到刚才的页面。"""
        theme = request.form.get("theme", "")
        color = owncolor.parse(request.form.get("color"))
        first = theme == owncolor.KEY and not color and not request.cookies.get(owncolor.COOKIE)      # 第一次选「自选颜色」：带到设置页挑颜色
        resp = redirect(url_for("settings") + "#look" if first else _back_here("/") + ("#look" if request.form.get("at") == "look" else ""))
        if theme == owncolor.KEY and color:
            resp.set_cookie(owncolor.COOKIE, color, max_age=365 * 86400, path="/", samesite="Lax", httponly=True)
        if theme in THEMES:
            resp.set_cookie(THEME_COOKIE, theme, max_age=365 * 86400, path="/", samesite="Lax", httponly=True)
        else:
            resp.delete_cookie(THEME_COOKIE, path="/")
        return resp

    @app.route("/theme/own.css")
    @login_required
    def theme_own_css():
        """「自选颜色」边挑边看：把这个颜色算出来的样式给页面，不保存。"""
        return Response(owncolor.css(request.args.get("c", "")), mimetype="text/css", headers={"Cache-Control": "private, max-age=600"})

    @app.context_processor
    def inject():
        in_bot = bool(request.script_root)
        theme = request.cookies.get(THEME_COOKIE, "")
        own = owncolor.parse(request.cookies.get(owncolor.COOKIE)) or owncolor.DEFAULT
        ctx = {"admin_theme": theme if theme in THEMES else "", "own_color": own, "own_css": Markup(owncolor.css(own)) if theme == owncolor.KEY else "", "own_paper": owncolor.papers(own) if theme == owncolor.KEY else ("", ""), "me": session.get("name", ""), "is_owner": bool(session.get("owner")), "disabled_nav": ext_core.disabled_nav(), "nav_ext": ext_core.nav_ext(),
               "in_bot": in_bot, "bot_id": request.environ.get("changri.bot", ""), "bots": [], "bot_label": "",
               "root_url": lambda ep, **kw: url_for(ep, **kw)[len(request.script_root):], "update_dot": "", "author_notices": [], "auto_note": None, "autostart_need": None}
        if session.get("uid") and in_bot:            # 模式圆钮：当前是哪个模式、点一下换成哪个
            try:
                from changri.admin import modes
                avail = modes.available(ctx["disabled_nav"])
                cur = modes.current(request.endpoint or "", request.cookies.get(modes.COOKIE, ""), avail)
                nxt = modes.next_of(cur, avail)
                ctx.update(mode=cur, mode_name=modes.NAMES[cur], mode_next=nxt, mode_next_name=modes.NAMES[nxt],
                           mode_avail=avail, group_mode=modes.GROUP_MODE)
            except Exception:  # noqa: BLE001  算不出来就照旧显示全部菜单
                pass
        if session.get("uid"):
            accs = botconf.list_accounts()
            from changri.core import quarter_access
            ctx["bots"] = [(a["app_id"], _bot_label(a)) for a in accs
                           if quarter_access.can_see(a["app_id"], session["uid"], session.get("owner"))]
            ctx["bot_label"] = next((_bot_label(a) for a in accs if a["app_id"] == ctx["bot_id"]), "")
            ctx["author_notices"] = author_notices.current()   # 作者的通知：base.html 里弹窗，总览页上列着
            ctx["checklist_float"] = None
            ep = request.endpoint or ""
            if (in_bot or LEGACY_SINGLE) and ep and ep != "dashboard" and not ep.startswith("longterm") and request.method == "GET":   # 长期群没有季度，用不上开季清单
                try:                                  # 开季前清单的浮窗：全做完就不显示（总览上的卡片还在）
                    cl = checklist.summary(url_for)
                    ctx["checklist_float"] = cl if cl["done"] < cl["total"] and season_core.phase() not in ("playing", "over") else None      # 开季以后收起来，不再一直挂着
                except Exception:  # noqa: BLE001  清单算不出来不能把页面弄挂
                    pass
            if session.get("owner"):                  # 「更新」页只有主账号能开，小红点也只给主账号看
                try:
                    ctx["update_dot"] = updater.update_badge()
                except Exception:  # noqa: BLE001
                    pass
                try:
                    from changri.core import autoupdate
                    ctx["auto_note"] = autoupdate.note()
                except Exception:  # noqa: BLE001
                    pass
                try:                                  # Windows 在窗口里跑、没设开机自启：base.html 弹窗提醒
                    from changri.platform import winstart
                    ctx["autostart_need"] = winstart.need_popup()
                except Exception:  # noqa: BLE001
                    pass
        return ctx

    @app.route("/setup", methods=["GET", "POST"])
    def setup():
        def already():
            if request.method == "POST":         # 连点了提交：账号由另一次提交建好了
                flash("账号已经建好，请直接登录。")
            return redirect(url_for("login"))

        if webusers.count() > 0:
            return already()
        need_code = setupcode.required_for(request.remote_addr)
        if need_code:
            setupcode.code()
        if request.method == "POST":
            if need_code and not setupcode.check(request.form.get("setup_code", "")):
                flash("验证码不对。验证码在安装完成时打印在屏幕上，也在服务器的 data/.setup_code 文件里。", "error")
            elif request.form.get("password") != request.form.get("again"):
                flash("两次输入的密码不一样。", "error")
            else:
                ok, err = webusers.create_user(request.form.get("username", "").strip(), request.form.get("password", ""), "owner")
                if ok:
                    setupcode.clear()
                    user = webusers.verify(request.form["username"].strip(), request.form["password"])
                    session["uid"] = user["id"]
                    return redirect(url_for("dashboard"))
                if webusers.count() == 0:
                    flash(err)
            if webusers.count() > 0:             # 处理到一半，另一次提交先建好了
                session.pop("_flashes", None)    # 「验证码不对」之类的提示已经不作数
                setupcode.clear()
                return already()
        return render_template("setup.html", need_code=need_code)

    @app.route("/login", methods=["GET", "POST"])
    def login():
        if webusers.count() == 0:
            return redirect(url_for("setup"))
        phone = request.args.get("m") == "1"                     # 手机 App 的登录页，样子和「保持登录」都是它自己的
        page = "mapp_login.html" if phone else "login.html"
        if request.method == "POST":
            name = request.form.get("username", "").strip()
            ip = request.remote_addr or "?"
            if webusers.take_reset_flag():
                _fails.clear()                                   # 刚在服务器上重设了主账号密码：之前输错攒下的锁全部作废
            keys = (f"{ip}|{name.lower()}", f"{ip}|*")          # 这个账号被猜、这个 IP 在乱猜，分开记
            now = time.time()
            for k in keys:
                _, until = _fails.get(k, (0, 0.0))
                if until > now:
                    flash(f"输错太多次了，请 {int((until - now) // 60) + 1} 分钟后再试。", "error")
                    return render_template(page), 429
            user = webusers.verify(name, request.form.get("password", ""))
            if user and user["disabled"]:
                flash("这个账号已被停用，请联系主账号。")
                return render_template(page), 403
            if user:
                for k in keys:
                    _fails.pop(k, None)
                session.clear()
                session["uid"] = user["id"]
                if phone:                                        # 手机 App 的登录：可以保持 30 天，能一起退出
                    session["ver"], session.permanent = user["session_ver"], request.form.get("remember") == "1"
                    return redirect("/m")
                return redirect(url_for("dashboard"))
            for k in keys:                                       # 累计失败不清零：每满 5 次锁一次，越错锁越久（5 分钟 → 1 小时 → 24 小时）
                n = _fails.get(k, (0, 0.0))[0] + 1
                lock = 0 if n % LOCK_AFTER else (86400 if n >= 3 * LOCK_AFTER else 3600 if n >= 2 * LOCK_AFTER else LOCK_SECONDS)
                _fails[k] = (n, now + lock if lock else 0.0)
            flash("账号或密码不对。请看看账号名有没有打错，密码大小写要一样。"
                  "主账号忘了密码，可以点下面「忘了密码？」照着在服务器上重设，屏幕上会写出账号和新密码。", "error")
        return render_template(page)

    def _stray_login(err):
        """网址后面不小心多带了 login（/login/、/loginlogin、/settings/login、收藏夹里存的旧链接……）：
        不报 400 / 404 / 405，直接跳到登录页（已经登录的跳到首页）。只管 GET，表单提交照旧报错，免得吞掉真正的问题。"""
        last = request.path.rstrip("/").rsplit("/", 1)[-1].lower()
        if request.method == "GET" and "login" in last and request.path != "/login":
            return redirect(url_for("dashboard") if session.get("uid") else url_for("login"))
        return _plain_error(getattr(err, "code", 500) or 500)

    # 出错页：以前是英文的「Not Found」「Internal Server Error」，装的人看不懂。改成「出了什么事 → 怎么办」。
    # 故意不用 base.html：页面出错时，带菜单的模板很可能也跟着出错。
    PLAIN_ERRORS = {
        400: ("没提交成功", "刚才那一下没送到。返回上一页再点一次就好。"),
        403: ("不能这样做", "这一步没有权限。用主账号登录再试，或者返回上一页。"),
        404: ("找不到这个页面", "可能是网址打错了，或者这个功能还没打开（在「功能」里打开）。"),
        405: ("没提交成功", "这个页面不能这样打开。返回上一页再点一次。"),
        413: ("文件太大", "上传的文件太大了，换一个小一点的再试。"),
        500: ("这一页出了点问题", "机器人照常在运行，不影响群里。刷新一下再试；还不行的话，「报错日志」里已经自动记下了，可以发给作者看。"),
    }

    def _plain_error(code: int):
        from markupsafe import escape
        title, msg = PLAIN_ERRORS.get(code, PLAIN_ERRORS[500])
        html = ('<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
                f'<title>{escape(title)}</title>'
                '<body style="font:16px/1.8 system-ui,-apple-system,sans-serif;max-width:520px;margin:12vh auto;padding:0 20px;text-align:center;color:#333;background:#faf8f5">'
                f'<h1 style="font-size:22px;margin-bottom:8px">{escape(title)}</h1><p>{escape(msg)}</p>'
                '<p style="margin-top:28px"><a href="javascript:history.back()" style="margin-right:20px">返回上一页</a>'
                '<a href="/">回后台首页</a></p></body>')
        return html, code

    for _code in (400, 404, 405):
        app.register_error_handler(_code, _stray_login)
    for _code in (403, 413, 500):
        app.register_error_handler(_code, lambda err, _c=_code: _plain_error(_c))

    @app.post("/logout")
    def logout():
        session.clear()
        return redirect(url_for("login"))

    @app.post("/quick/<path:key>")
    @login_required
    def quick_switch(key):
        """总览上的快捷开关（和「需要处理」里的一键按钮）：改的就是原页面上那个开关。"""
        from changri.admin import quick
        on = request.form.get("on") == "1"
        if not quick.set_switch(key, on):
            abort(404)
        flash(f"「{quick.label(key)}」已{'打开' if on else '关闭'}")
        return redirect(url_for("dashboard") + ("#todo" if request.form.get("from") == "todo" else "#quick"))

    def _fetching() -> bool:
        return request.headers.get("X-Requested-With") == "fetch"

    @app.post("/quick/mine/pick")
    @login_required
    def quick_mine_pick():
        """设置框里的☆、总览上的★：把一项设置加进 / 拿出自己的「快速开关」。页面上用 fetch 点，不刷新（设置框里没保存的改动不丢）。"""
        from flask import jsonify
        from changri.admin import quick
        key = request.form.get("key") or request.form.get("pick") or ""
        uid = session.get("uid")
        on = request.form.get("on", "1" if key not in quick.mine(uid) else "0") == "1"
        ok = quick.set_mine(uid, key, on)
        label = quick.pickable().get(key, {}).get("label", "这一项")
        msg = (f"「{label}」已加到「总览」最上面的「快速开关」" if on else f"「{label}」已从「快速开关」拿掉") if ok else "这一项不能加到快速开关"
        if _fetching():
            return jsonify(ok=ok, on=on, msg=msg), (200 if ok else 400)
        flash(msg, "message" if ok else "error")
        return redirect(_back_here(url_for("settings")))

    @app.post("/quick/mine/set/<key>")
    @login_required
    def quick_mine_set(key):
        """总览「快速开关」里直接改：开关、数字、选项。和设置框里保存的是同一个设置。"""
        from changri.admin import quick
        kind = quick.pickable().get(key, {}).get("kind")
        value = ("1" if request.form.get("on") else "0") if kind == "bool" else request.form.get("value", "")
        ok, msg = quick.set_value(key, value)
        flash(msg, "message" if ok else "error")
        return redirect(url_for("settings") + "#mine")

    @app.route("/")
    @login_required
    def dashboard():
        if not request.script_root:
            from changri.core import db as _db
            if not _db.LEGACY_SINGLE and not botconf.list_accounts() and session.get("owner"):
                return redirect(url_for("wizard"))          # 刚装好、还没接入机器人：走安装向导
            cards = _bot_cards()
            if not cards and botconf.list_accounts():
                abort(403)
            if len(cards) == 1 and not request.args.get("pick"):
                return redirect(f"/b/{cards[0]['id']}/" + ("?choose=1" if cards[0].get("quarter_count") else ""))          # 只有一个机器人：直接进去
            if cards:
                return render_template("picker.html", cards=cards)
        from changri.admin import quick
        from changri.core import errlog
        from changri.core import runlog as runlog_core
        with get_conn() as conn:
            live = conn.execute("SELECT * FROM rooms WHERE status='open' ORDER BY id").fetchall()
        live_rooms = [{**dict(r), "slot": ("不占时间线" if r["kind"] == "微信" else f"D{r['day']} {hm_text(r['start_hm'], r['end_hm'])}"),
                       "who": "、".join(m["name"] for m in rooms_core.members(r["id"])),
                       "grp": (pool_core.get(r["pool_id"]) if r["pool_id"] else None)} for r in live]
        err_rows = errlog.recent(errlog.KEEP)
        serious = [e for e in err_rows if e.get("kind") != "notice"]       # 提醒不让总览变红
        errors = (serious + [e for e in err_rows if e.get("kind") == "notice"])[:50]
        errors.sort(key=lambda e: e.get("ts", 0), reverse=True)
        return render_template("dashboard.html", phase=season_core.phase(), d=_dashboard(), errors=errors, err_serious=len(serious),
                               err_notices=len(err_rows) - len(serious), err_url=errlog.report_url(), err_contact=errlog.contact_qq(),
                               cal=season_core.month_grid(request.args.get("cal", "")), cal_line=season_core.upcoming_line(),
                               live_rooms=live_rooms, notify_max=roomnotify_core.limit(), notify_now=roomnotify_core.progress(), notify_last=roomnotify_core.last(), quick_groups=quick.groups(url_for), waiting_rooms=sum(1 for r in live_rooms if not r["grp"]),
                               ask_contact=_should_ask_contact(), checklist=checklist.summary(url_for),
                               runlog_ok=runlog_core.allowed(), runlog_sent=runlog_core.sent_at(),
                               my_quick=quick.mine_rows(session.get("uid"), url_for), tour_key=quick.tour_example())

    NOAT_TIP_DONE = "noat_tip_done"         # 总览上「不用 @ 也能回」卡片叉掉了（每个机器人各记各的）

    @app.post("/checklist/reset")
    @login_required
    def checklist_reset():
        checklist.reset()
        flash("开季前清单里手动勾的几项已经清掉，开下一季之前再走一遍。")
        return _checklist_back()

    def _checklist_back():
        """勾完回到哪：浮窗里勾的回原来那页并让浮窗开着；总览上勾的回总览的清单。只认本站的路径。"""
        nxt = request.form.get("next", "")
        if nxt.startswith("/") and not nxt.startswith("//") and "\\" not in nxt:
            return redirect(nxt + "#ckf")
        return redirect(url_for("dashboard") + "#setup")

    @app.post("/checklist/<key>")
    @login_required
    def checklist_tick(key):
        """开季前清单：手动勾 / 取消勾（只有机器人查不出来的那几项能手动勾）。"""
        if not checklist.set_tick(key, request.form.get("on") == "1"):
            abort(404)
        return _checklist_back()

    @app.route("/no-at")
    @login_required
    def noat_page():
        """怎么让官方机器人不用 @ 也能回：群主在群机器人管理里打开两个开关。说明以前只藏在备用群池页的折叠框里，很多人找不到。"""
        from changri.core import grpperm
        rows = grpperm.groups()
        return render_template("noat.html", rows=rows, n_ok=sum(1 for r in rows if r["ok"]),
                               n_probe=sum(1 for r in rows if r["push"] is not True))

    @app.post("/no-at/probe")
    @login_required
    def noat_probe():
        """「主动发言」还不确定或没开的群，各发一条测试消息，马上知道开没开。"""
        from changri.core import grpperm
        from changri.core.qqsend import make_send
        gids = [r["gid"] for r in grpperm.groups() if r["push"] is not True]
        if not gids:
            flash("每个群的「主动发言」都确认开着了，不用再试。")
            return redirect(url_for("noat_page") + "#check")
        ok, no = loopbridge.run(grpperm.probe(make_send(), current_bot(), gids), timeout=120)
        left = len(gids) - ok - no
        msg = f"试发了 {len(gids)} 个群：{ok} 个发出去了"
        if no:
            msg += f"，{no} 个还没开「主动发言」，请这些群的群主照上面的步骤打开"
        if left:
            msg += f"，{left} 个这次没发成（机器人可能不在线或者太忙），过一会儿再点一次"
        flash(msg + "。")
        return redirect(url_for("noat_page") + "#check")

    @app.route("/record-counts")
    @login_required
    def record_counts_page():
        """「第 N 次记录」公告现在数到第几次：看、手动改、按今天真实记录重算（作者 2026-12-15 要的，换天没清零时能紧急改回来）。"""
        from changri.core import milestone
        return render_template("record_counts.html", rows=milestone.overview_rows(), digest=milestone.mode() == "digest",
                               day=season_core.day_label() if season_core.running() else "今天")

    @app.post("/record-counts")
    @login_required
    def record_counts_save():
        from changri.core import milestone
        if request.form.get("how") == "real":
            new = milestone.real_today()
        else:
            new = {k: request.form.get(f"n_{k}", "") for k in milestone.all_kinds()}
        changed = milestone.set_counts(new)
        if changed:
            flash("已改好：" + "，".join(f"{milestone.label_of(k)[1]} {a} → {b}" for k, (a, b) in changed.items())
                  + "。之后的公告接着新的数字往下数。")
        else:
            flash("数字跟原来一样，没有改动。")
        return redirect(url_for("record_counts_page"))

    @app.post("/no-at/dismiss")
    @login_required
    def noat_dismiss():
        """叉掉总览上的卡片：设好了就不占位置。说明页还在左侧「通用」里。"""
        set_config(NOAT_TIP_DONE, "1")
        flash("好的，总览上不再显示。以后要看，在左侧「通用」里点「不用 @ 也能回」。")
        return redirect(url_for("dashboard"))

    CONTACT_PROMPT_DONE = "update_contact_prompt_done"      # update_ 开头 = 全局库，所有机器人共用一个「问过了」

    def _should_ask_contact() -> bool:
        """总览上弹一次「建议填联系 QQ」：主账号、报错会发出去、哪个机器人都没填、也没点过「不用了」。"""
        from changri.core import errlog
        try:
            return (bool(session.get("owner")) and get_config(CONTACT_PROMPT_DONE, "") != "1"
                    and errlog.report_url().lower().startswith(("http://", "https://")) and not errlog.contact_qq())
        except Exception:  # noqa: BLE001  弹窗只是建议，判断出错就不弹，不能把总览弄挂
            return False

    @app.post("/contact-prompt")
    @owner_required
    def contact_prompt():
        """弹窗的两个按钮：保存（填进当前机器人的「联系 QQ」）/ 不用了。两种都不再弹；以后想填或改去「基础」设置。"""
        from changri.core import errlog
        if request.form.get("action") == "save":
            qq = request.form.get("qq", "").strip()
            if not errlog._QQ.fullmatch(qq):
                flash("QQ 号要是 5 到 12 位数字。没保存，下次打开总览还会问你。", "error")
                return redirect(url_for("dashboard"))
            set_config("contact_qq", qq)
            flash(f"已保存联系 QQ {qq}。以后报错发给作者时会带上它；想改或删：总览「报错日志」展开后点「联系 QQ」，或者「功能 → 基础 → 进入设置」。")
        else:
            flash("好的，不填。以后想填：总览「报错日志」展开后点「联系 QQ」，或者「功能 → 基础 → 进入设置」。")
        set_config(CONTACT_PROMPT_DONE, "1")
        return redirect(url_for("dashboard"))

    @app.post("/rooms/notify")
    @login_required
    def rooms_notify():
        f = request.form
        try:
            hours = float(f.get("hours", "") or 0)
        except ValueError:
            hours = 0
        text = f.get("text", "").strip()
        if hours <= 0 or not text:
            flash("要写清楚多少小时，以及通知的内容", "error")
            return redirect(url_for("dashboard") + "#rooms")
        items = roomnotify_core.candidates(hours, "open" if f.get("mode") == "open" else "idle")
        if not items:
            flash("没有符合条件的房间", "error")
            return redirect(url_for("dashboard") + "#rooms")
        from changri.core.qqsend import make_send
        send = make_send()
        if not roomnotify_core.claim(items):
            flash("上一次的通知还在发，等它发完再点。", "error")
            return redirect(url_for("dashboard") + "#rooms")
        many = roomnotify_core.too_many(items)
        try:
            flash("通知发完了：" + loopbridge.run(roomnotify_core.run(items, text, current_bot(), send, qqmanager_core.room_say), timeout=5))
        except loopbridge.StillRunning:          # 故意发得慢，不让页面干等：结果写在「一键通知」下面
            flash(("要通知的房间群太多，怕 QQ 号被当成刷屏，改成在玩家的个人群提醒。" if many else "已经开始发了，为了 QQ 号安全，会一个群一个群慢慢发。")
                  + "你可以先去忙别的，过几分钟刷新这一页，结果写在「一键通知」下面。")
        return redirect(url_for("dashboard") + "#rooms")

    @app.post("/runlog/send")
    @login_required
    def runlog_send():
        """总览「报错日志」里的「马上发给作者」：把最近的运行记录传给作者（core/runlog.py，号码、密钥在本机先抹掉）。"""
        from changri.core import runlog
        flash(runlog.send("installer")[1])
        return redirect(url_for("dashboard") + "#errors")

    @app.post("/errors/clear")
    @login_required
    def errors_clear():
        from changri.core import errlog
        errlog.clear()
        flash("报错日志已清空")
        return redirect(url_for("dashboard"))

    @app.after_request
    def app_skin(resp):
        """手机 App 里打开的后台页面：末尾加一张皮肤样式表。浏览器里的网页端一个字节都不变。
        认两种：原生 App 的 User-Agent；添加到主屏幕的网页 App（mapp.html 的 visit）在 iframe 里开的同源页面。
        后者以前是页面画完后再由 visit 补皮肤，iPhone 上每点一个链接都会先闪一下网页端的旧配色、再变回金色（作者 2026-12-08 反馈）。"""
        h = request.headers
        framed = h.get("Sec-Fetch-Dest") == "iframe" and h.get("Sec-Fetch-Site") == "same-origin"
        if "Sec-Fetch-Dest" not in h and request.cookies.get("changri_frame") == "1":      # http 打开的后台、旧 iPhone 不带上面两样：visit 打开这一层时放的记号
            framed = True
        if ("ChangriAdminApp/" in h.get("User-Agent", "") or framed) and resp.mimetype == "text/html" and resp.status_code == 200 and not resp.direct_passthrough and not resp.is_streamed:
            body = resp.get_data(as_text=True)
            if 'class="shell"' in body and "</head>" in body:
                resp.set_data(body.replace("</head>", '<link rel="stylesheet" href="/static/app/skin.css?v=4"></head>', 1).replace("</body>", '<script src="/static/app/skin.js?v=1"></script></body>', 1))
        return resp

    @app.after_request
    def ios_tip(resp):
        """iPhone / iPad 的浏览器打开网页后台（含登录页）：末尾加一条「有手机版」的提示。只认 iPhone 的 User-Agent，电脑和安卓一个字节都不变。"""
        ua = request.headers.get("User-Agent", "")
        if ("iPhone" in ua or "iPad" in ua) and resp.mimetype == "text/html" and resp.status_code == 200 and not resp.direct_passthrough and not resp.is_streamed:
            body = resp.get_data(as_text=True)
            if "</body>" in body and ('class="shell"' in body or (request.path == "/login" and request.args.get("m") != "1")):
                resp.set_data(body.replace("</body>", '<script src="/static/app/ios-tip.js?v=1"></script></body>', 1))
        return resp

    @app.route("/app.webmanifest")
    def app_manifest():
        """添加到主屏幕用的。changri 这一项给安卓「长日后台」App 认：这个地址是不是长日bot 的后台。不用登录，不返回任何数据。"""
        return Response(json.dumps({"changri": "admin", "status": 1, "name": "长日后台", "short_name": "长日", "id": "/m", "start_url": "/m", "home": 1, "scope": "/",
                                    "display": "standalone", "background_color": "#fdf8ea", "theme_color": "#1d1f33",
                                    "icons": [{"src": f"/static/app/icon-{s}.png", "sizes": f"{s}x{s}", "type": "image/png", "purpose": "any"} for s in (192, 512)]
                                    + [{"src": "/static/app/icon-mask-512.png", "sizes": "512x512", "type": "image/png", "purpose": "maskable"}]},
                                   ensure_ascii=False), mimetype="application/manifest+json", headers={"Cache-Control": "no-cache"})

    @app.route("/healthz")
    def healthz():
        """网页自己轮询它：连不上就说明正在重启，页面上显示「正在重启」并在恢复后自动刷新。不需要登录、不返回任何数据。"""
        return Response("ok", mimetype="text/plain", headers={"Cache-Control": "no-store"})

    @app.route("/runtime", methods=["GET", "POST"])
    @owner_required
    def runtime_page():
        from changri.core import maintenance
        if request.method == "POST":
            action = request.form.get("action")
            if action == "release":
                result = maintenance.release()
                flash({"busy": "正在准备海报，请等画完后再试。",
                       "empty": "暂时没有需要释放的海报图片。",
                       "released": "已释放闲置的海报图片，所有季度照常运行。"}[result])
            elif action in ("enable", "disable"):
                enabled = action == "enable"
                maintenance.set_enabled(enabled)
                flash("已开启自动释放。" if enabled else "已关闭自动释放，仍可手动释放。")
            else:
                abort(400)
            return redirect(url_for("runtime_page"))
        return render_template("runtime.html", **maintenance.status())

    @app.route("/settings")
    @login_required
    def settings():
        """齿轮「设置」页：原来左边菜单里「通用」「全部机器人共用」两组、外观、默认模式、退出都收在这里（作者 2026-12-11 定）。"""
        from changri.admin import modes
        avail = modes.available(ext_core.disabled_nav()) if request.script_root else []
        return render_template("settings_hub.html", swatches=owncolor.SWATCHES, mode_names=modes.NAMES, mode_avail=avail,
                               mode_default=modes.default_mode(avail) if avail else "love")

    @app.post("/admin-mode/default")
    @login_required
    def admin_mode_default():
        """齿轮页里的「默认打开哪个模式」：每个机器人各记各的。"""
        from changri.admin import modes
        m = request.form.get("mode", "")
        if request.script_root and modes.set_default(m):
            flash(f"以后打开后台，默认是「{modes.NAMES[m]}」")
        resp = redirect(url_for("settings"))
        if m in modes.NAMES:
            resp.set_cookie(modes.COOKIE, m, path="/", samesite="Lax", httponly=True)
        return resp

    @app.route("/admin-mode/<m>")
    @login_required
    def admin_mode(m):
        """角上的模式圆钮：换到 m。在设置这类共用页面就留在原页；在总览、使用手册或别的模式的页面，就去新模式的第一页。"""
        from urllib.parse import urlparse
        from changri.admin import modes
        if m not in modes.NAMES:
            abort(404)
        back = request.args.get("back", "")
        u = urlparse(back)
        target = url_for(modes.HOME[m])
        if back.startswith("/") and not back.startswith("//") and not u.netloc:
            try:
                ep = app.url_map.bind("").match(u.path)[0]          # back 是不带 /b/<机器人> 前缀的路径（request.full_path）
            except Exception:  # noqa: BLE001  认不出来的网址：去新模式的第一页
                ep = ""
            if ep and not modes.page_mode(ep) and ep not in ("dashboard", "manual_page"):     # 总览是恋综的内容，换到跑团就去跑团的第一页
                target = request.script_root + back
        resp = redirect(target)
        resp.set_cookie(modes.COOKIE, m, path="/", samesite="Lax", httponly=True)     # 会话 cookie：关掉浏览器回到默认模式
        return resp

    @app.post("/settings/<group>")
    @login_required
    def settings_save(group):
        if group not in dict(SECTIONS):
            abort(404)
        card = group_card(group)                    # 一张卡片里可能有好几组（EXTRA_GROUPS），一起存
        keys = [k for g in (card_groups(card) if card else [group]) for k in dict(SECTIONS)[g]]
        try:
            was = json.loads(request.form.get("_was", "") or "{}")
        except ValueError:
            was = {}
        was = was if isinstance(was, dict) else {}

        def flat(v):
            return str(v).replace("\r\n", "\n").strip()
        if getattr(g, "multi", False) and "room_notify_max" in keys and "season_notify_max" in request.form:
            value = request.form["season_notify_max"].strip()
            if not value.isdecimal() or len(value) > 9:
                flash("本季通知数量不合适，请填零或正整数。", "error")
                return redirect(url_for("extensions_page"))
            if value != request.form.get("_old_limit"):
                set_config("season_notify_max", str(int(value)))
        for key in keys:
            # 只存改过的：页面开着的时候，别人（或手机 App）改了同一张卡的别的项，不能拿旧值盖回去
            if key in request.form and (key not in was or flat(request.form[key]) != flat(was[key])):
                set_config(key, request.form[key].strip())
        if "announce_on_date" in keys:       # 「哪些要播报」格子里的约会、电话小类：开关存在小类自己身上
            for key, kind, x in datekinds.switches():
                if key in request.form and (key not in was or flat(request.form[key]) != flat(was[key])):
                    datekinds.set_on(x["id"], request.form[key].strip() == "1", kind)
        if getattr(g, "multi", False):
            flash(f"「{group}」的设置已保存到「{quarters.context()['this_quarter']['name']}」。")
        else:
            flash(f"「{group}」的设置已保存，机器人马上按新设置运行")
        return redirect(_back_here(url_for("extensions_page")))

    @app.route("/wizard")
    @owner_required
    def wizard():
        """安装向导：每一步的完成状态都从真实情况算出来，随时离开、随时回来接着做。"""
        accs = botconf.list_accounts()
        acc = accs[0] if accs else None
        bid = acc["app_id"] if acc else ""
        online = bool(bid) and any(b["id"] == bid and b["online"] for b in _bot_status())
        n_admins = n_roles = 0
        phone_on = False
        if bid:
            with use_bot(bid), get_conn() as conn:
                n_admins = conn.execute("SELECT COUNT(*) FROM admins").fetchone()[0]
                n_roles = conn.execute("SELECT COUNT(*) FROM roles").fetchone()[0]
                phone_on = get_config("phone_enabled", "0") == "1"
        from changri.core import phoneserver
        steps = [bool(acc), online, n_admins > 0, n_roles > 0, phone_on]
        cur = next((i for i, d in enumerate(steps[:4]) if not d), 4)       # 第一个没完成的必做步骤
        return render_template("wizard.html", acc=acc, bid=bid, online=online, n_admins=n_admins, n_roles=n_roles, phone_on=phone_on,
                               steps=steps, cur=cur, ip=botconf.public_ip(), result=session.pop("bot_test", None),
                               admin_port=_config.admin_port(), phone_port=phoneserver.port())

    @app.route("/bots")
    @login_required
    def bots_page():
        owner = bool(session.get("owner"))
        status = {b["id"]: b for b in _bot_status()}
        accounts = []
        for a in botconf.list_accounts():
            if not quarter_access.can_see(a["app_id"], session["uid"], owner):
                continue
            st = status.get(a["app_id"], {"online": False, "seen": 0, "groups": 0, "admins": 0})
            accounts.append({**a, **st, "masked": botconf.mask(a["secret"])})
        return render_template("bots.html", accounts=accounts, owner=owner, ip=botconf.public_ip() if owner else "",
                               result=session.pop("bot_test", None))

    def _remember_test(app_id, secret):
        res = botconf.test_credentials(app_id, secret)
        session["bot_test"] = {**res, "app_id": app_id}
        return res

    @app.post("/bots/add")
    @owner_required
    def bots_add():
        app_id, secret = request.form.get("app_id", "").strip(), request.form.get("secret", "").strip()
        ok, err = botconf.add_account(app_id, secret, request.form.get("note", ""))
        if not ok:
            flash(err, "error")
        else:
            res = _remember_test(app_id, secret)
            flash("已保存，机器人会在几秒内自动连接。" if res["ok"] else "已保存，但连接检查没通过，请看下面的提示。")
        return redirect(url_for("wizard") if request.form.get("next") == "wizard" else url_for("bots_page"))

    @app.post("/bots/<app_id>/test")
    @owner_required
    def bots_test(app_id):
        acc = botconf.get_account(app_id)
        if acc:
            _remember_test(app_id, acc["secret"])
        return redirect(url_for("wizard") if request.form.get("next") == "wizard" else url_for("bots_page"))

    @app.post("/bots/<app_id>/secret")
    @owner_required
    def bots_secret(app_id):
        secret = request.form.get("secret", "").strip()
        ok, err = botconf.update_secret(app_id, secret)
        if ok:
            _remember_test(app_id, secret)
            flash("密钥已更新，机器人会自动重新连接（约 10 秒）。")
        else:
            flash(err)
        return redirect(url_for("bots_page"))

    @app.post("/bots/<app_id>/toggle")
    @owner_required
    def bots_toggle(app_id):
        botconf.set_enabled(app_id, request.form.get("on") == "1")
        if request.form.get("replace") and request.form.get("on") == "0":
            flash("原官骰已停用，资料保留。请接入新官骰。")
            return redirect(url_for("replace_official", old=app_id))
        flash("已更新，机器人会自动跟上。")
        return redirect(url_for("bots_page"))

    @app.post("/bots/<app_id>/erase")
    @owner_required
    def bots_erase(app_id):
        """彻底删除：账号 + 这个机器人的整套数据。要原样输入 AppID 确认。"""
        from changri.core import db as _db, phoneserver
        if request.form.get("confirm", "").strip() != app_id:
            flash("AppID 没对上，没有删除。", "error")
            return redirect(url_for("bots_page"))
        phoneserver.stop(app_id)
        botconf.delete_account(app_id)
        gone = _db.erase_workspace(app_id)
        tail = {"gone": "和它的全部数据。",
                "later": "。它的数据文件还被程序占着，下次重启长日bot 时会自动删掉。"}.get(gone, "（它本来就没有数据）。")
        flash(f"已彻底删除机器人 {app_id}{tail}这一步不能撤销。")
        return redirect(url_for("bots_page"))

    @app.post("/bots/<app_id>/delete")
    @owner_required
    def bots_delete(app_id):
        botconf.delete_account(app_id)
        flash("已移除这个机器人。它在群里绑定的角色和数据还保留着。")
        return redirect(url_for("bots_page"))

    from changri.core import quarter_access
    from changri.core.db import get_global_conn as db_access_connection

    @app.route("/accounts")
    @login_required
    def accounts_page():
        users = webusers.list_users() if session.get("owner") else []
        choices = quarter_access.catalog() if users and not LEGACY_SINGLE else {}
        assigned = {}
        for user in users:
            if user["role"] != "owner":
                tags = quarter_access.grants(user["id"])
                assigned[user["id"]] = tags if tags is not None else quarter_access.initial(user["id"], choices)
        return render_template("accounts.html", users=users, my_id=session["uid"],
                               choices=choices, assigned=assigned, cred=session.pop("new_cred", None))

    @app.post("/accounts/generate")
    @owner_required
    def accounts_generate():
        choices = quarter_access.catalog() if not LEGACY_SINGLE else {}
        selected = set(request.form.getlist("quarter"))
        if len(choices) == 1 and not request.form.get("selecting") and not selected:
            selected = set(choices)
        if not selected <= choices.keys() or (choices and not selected):
            flash("请先勾选要管理的季度，再生成账号。", "error")
            return redirect(url_for("accounts_page"))
        username, password = webusers.generate_admin(request.form.get("note", "").strip(),
                                                     quarters=selected if choices else None)
        session["new_cred"] = {"username": username, "password": password}
        return redirect(url_for("accounts_page"))

    @app.post("/accounts/<int:user_id>/quarters")
    @owner_required
    def accounts_access(user_id):
        choices = quarter_access.catalog()
        selected = set(request.form.getlist("quarter"))
        if not choices or not selected <= choices.keys() or not request.form.get("selecting"):
            flash("季度名单有变化，请刷新后重新选择。", "error")
            return redirect(url_for("accounts_page"))
        with db_access_connection() as c:
            c.execute("BEGIN IMMEDIATE")
            if not c.execute("SELECT 1 FROM web_users WHERE id=? AND role='admin'", (user_id,)).fetchone():
                abort(404)
            current = quarter_access.grants(user_id, c)
            if current is None:
                current = quarter_access.initial(user_id, choices)
            if set(request.form.getlist("before")) != current.intersection(choices):
                flash("管理范围刚刚有变化，请核对后再保存。", "error")
                return redirect(url_for("accounts_page"))
            quarter_access.save(c, user_id, selected)
        flash("已保存管理范围。这个账号只能管理勾选的季度。" if selected else "已取消这个账号的所有季度权限。")
        return redirect(url_for("accounts_page"))

    @app.post("/accounts/<int:user_id>/reset")
    @owner_required
    def accounts_reset(user_id):
        user = webusers.get_user(user_id)
        password = webusers.reset_password(user_id) if user and user["role"] != "owner" else None
        if password:
            session["new_cred"] = {"username": user["username"], "password": password}
        else:
            flash("不能重置这个账号的密码。", "error")
        return redirect(url_for("accounts_page"))

    @app.post("/accounts/<int:user_id>/disable")
    @owner_required
    def accounts_disable(user_id):
        off = request.form.get("off") == "1"
        ok, err = webusers.set_disabled(user_id, off)
        flash(("账号已停用，对方马上无法继续使用。" if off else "账号已恢复。") if ok else err)
        return redirect(url_for("accounts_page"))

    @app.post("/accounts/password")
    @login_required
    def accounts_password():
        if request.form.get("new") != request.form.get("again"):
            flash("两次输入的新密码不一样。", "error")
        else:
            ok, err = webusers.change_password(session["uid"], request.form.get("old", ""), request.form.get("new", ""))
            if ok and "ver" in session:
                session["ver"] = webusers.session_ver(session["uid"])      # 在手机 App 里改的：这台接着用
            flash("密码已修改" if ok else err)
        return redirect(url_for("accounts_page"))

    @app.post("/accounts/<int:user_id>/delete")
    @owner_required
    def accounts_delete(user_id):
        ok, err = webusers.delete_user(user_id, session["uid"])
        flash("账号已删除" if ok else err)
        return redirect(url_for("accounts_page"))

    # ---------- 在线更新（只有主账号） ----------
    @app.route("/update")
    @owner_required
    def update_page():
        failed = DB_PATH.parent / "update_failed.txt"
        done, info = request.args.get("done", ""), None
        # 点了「检查更新」，或者后台定时检查已经发现了新版本（小红点亮着）：打开页面就把这次更新了什么列出来
        if not done and (request.args.get("check") or get_config("update_latest", "")):
            try:
                info = updater.check()
                set_config("update_latest", info["version"] if info["newer"] else "")
            except updater.UpdateError as e:
                flash(str(e), "error")
        from changri.core import autoupdate
        cur = updater.current_version()
        review, confirm = [], ""
        if info and info.get("newer") and (info.get("repair") or info.get("gray")):
            from changri.core import updateguard
            try:
                review = updateguard.review(DB_PATH.parent)
                if any(r["busy"] for r in review):
                    confirm = repair.ticket(info, review)
            except updater.UpdateError as exc:
                flash(str(exc), "error")
        auto = autoupdate.status(info)
        if confirm:
            auto["decision"] = (False, "季度还没收尾，需要主账号确认")
        last = auto.get("last") or {}
        since = last.get("from", "") if last.get("to") == cur else ""
        mine = updater.installed_changes(cur, since)          # 后台每次检查更新时存的说明（启动 2 分钟后、之后每 6 小时）；打开页面不联网
        return render_template("update.html", current=cur, info=info, done=done, mine=mine, since=since if len(mine) > 1 else "",
                               skipped=get_config("update_skip", ""), failed=failed.read_text(encoding="utf-8") if failed.exists() else "",
                               auto=auto, beta=updater.is_beta(), review=review, confirm=confirm)

    @app.post("/update/auto")
    @owner_required
    def update_auto_save():
        """自动更新的开关和条件（存在主工作区，跟 update_skip 一样）。"""
        from changri.core import autoupdate
        set_config("auto_update_enabled", "1" if request.form.get("on") else "0")
        for key, lo, hi in (("auto_update_behind", 1, 50), ("auto_update_days", 1, 365)):
            v = request.form.get(key, "").strip()
            if v.isdigit() and lo <= int(v) <= hi:
                set_config(key, v)
        win = "-".join(x for x in (request.form.get("win_from", "").strip(), request.form.get("win_to", "").strip()) if x)
        if win and not autoupdate.parse_window(win):
            flash("更新时段要选两个不一样的时间，其他已保存", "error")
        else:
            if win:
                set_config("auto_update_window", autoupdate.window_text(autoupdate.parse_window(win)))
            flash("已保存")
        return redirect(url_for("update_page"))

    @app.post("/autostart/install")
    @owner_required
    def autostart_install():
        """后台弹窗「还没设开机自启」里点「现在设好」。"""
        from changri.platform import winstart
        flash(winstart.install_from_admin(request.remote_addr in ("127.0.0.1", "::1")))
        nxt = request.form.get("next", "")
        return redirect(nxt if nxt.startswith("/") and not nxt.startswith("//") else url_for("dashboard"))

    @app.post("/update/auto/seen")
    @owner_required
    def update_auto_seen():
        """顶上「已自动更新 / 自动更新没成功」的提示点了「知道了」。"""
        from changri.core import autoupdate
        autoupdate.mark_seen()
        nxt = request.form.get("next", "")
        return redirect(nxt if nxt.startswith("/") and not nxt.startswith("//") else url_for("update_page"))

    @app.post("/update/check")
    @owner_required
    def update_check():
        try:
            info = updater.check()
            set_config("update_latest", info["version"] if info["newer"] else "")
        except updater.UpdateError as e:
            flash(str(e), "error")
            return redirect(url_for("update_page"))
        return redirect(url_for("update_page", check=1))

    @app.post("/update/skip")
    @owner_required
    def update_skip():
        """「这次先不更新」：这个版本不再亮小红点，等有更新的版本出来再提醒。随时还能回「更新」页手动更新。"""
        ver = request.form.get("version", "")
        if updater.parse_version(ver):
            set_config("update_skip", ver)
            flash(f"好的，{ver} 先不更新。出了更新的版本会再提醒；想更新随时回这里点。")
        return redirect(url_for("update_page"))

    @app.post("/update/apply")
    @owner_required
    def update_apply():
        try:
            from changri.core import autoupdate
            token = request.form.get("repair", "")
            res = updater.update_now(extra=autoupdate.snapshot(), **({"confirm": token} if token else {}))       # 记下更新前的样子，新版本起来后对照检查
        except updater.UpdateError as e:
            flash(str(e), "error")
            return redirect(url_for("update_page"))
        except Exception as e:  # noqa: BLE001
            log.exception("更新失败")
            flash("更新没成功，原来的版本没有被改动，机器人照常运行。过一会儿再点一次；还不行的话，在「报错日志」里能看到详细情况。", "error")
            return redirect(url_for("update_page"))
        if res.get("protected"):
            updater.restart()
            return Response("<meta charset=utf-8><meta http-equiv=refresh content='10;url=/update'>正在重启并核对资料，请稍后刷新更新页。", mimetype="text/html")
        set_config("update_latest", "")
        (DB_PATH.parent / "update_failed.txt").unlink(missing_ok=True)
        updater.restart()
        return redirect(url_for("update_page", done=res["to"]))

    from changri.features import registry
    for page in registry.admin_pages():          # 各功能自己的页面：features/<功能>/admin.py
        importlib.import_module(page).register(app, login_required)

    # ---------- 远程访问（只放行名单里的 IP） ----------

    @app.route("/remote")
    @login_required
    def remote_page():
        from changri.admin.remote import parse_allow
        return render_template("remote.html", on=get_config("remote_admin_enabled", "0") == "1", ips=get_config("remote_admin_ips", ""),
                               port=str(_config.admin_port()), count=len(parse_allow(get_config("remote_admin_ips", ""))),
                               ip=netcheck.public_ip_cached())

    @app.post("/remote/save")
    @login_required
    def remote_save():
        from changri.admin.remote import parse_allow
        ips = request.form.get("ips", "").strip()
        want = bool(request.form.get("on"))
        if want and not parse_allow(ips):
            flash("要先填至少一个允许的 IP，否则不能开启（名单为空 = 谁都进不来）", "error")
            return redirect(url_for("remote_page"))
        set_config("remote_admin_ips", ips)
        set_config("remote_admin_enabled", "1" if want else "0")
        flash("已保存，马上生效（后台端口不变）")
        return redirect(url_for("remote_page"))

    # ---------- 一键 HTTPS（只有主账号；公网的「远程访问」里也不能做） ----------
    @app.route("/https")
    @owner_required
    def https_page():
        from changri.core import httpsproxy
        httpsproxy.activate_if_ready()
        return render_template("https.html", st=httpsproxy.status())

    @app.route("/https/status")
    @owner_required
    def https_status():
        from changri.core import httpsproxy
        ready = httpsproxy.activate_if_ready()
        return {"ready": ready, "blocked": False if ready else httpsproxy.blocked(httpsproxy.port80_state(), httpsproxy.port443_state())}

    @app.post("/https/enable")
    @owner_required
    def https_enable():
        from changri.core import httpsproxy
        try:
            subj = httpsproxy.enable(request.form.get("domain", ""))
        except httpsproxy.CaddyError as e:
            flash(f"没能开通：{e}", "error")
            return redirect(url_for("https_page"))
        from changri.platform import service
        fw = service.open_firewall() or service.firewall_hint()
        flash(f"已交给 Caddy，正在为 {subj} 申请证书，一般半分钟内好" + (f"。{fw}" if fw else ""))
        return redirect(url_for("https_page", wait=1))

    @app.post("/https/disable")
    @owner_required
    def https_disable():
        from changri.core import httpsproxy
        try:
            httpsproxy.disable()
            flash("已关闭 HTTPS，小手机网址改回 http")
        except httpsproxy.CaddyError as e:
            flash(f"网址已改回 http，但 Caddy 那边没清理掉：{e}")
        return redirect(url_for("https_page"))

    # ---------- 一键初始化 ----------

    @app.post("/init")
    @login_required
    def init_all():
        """一键初始化：补齐基础内容（HP、金币）和所有设置的默认值。
        补齐模式只填没设过的；恢复模式把所有设置改回默认（确认后才会做）。"""
        from changri.core import rpg
        mode = request.form.get("mode", "fill")
        made = rpg.seed_defaults(force=True)
        n = 0
        for key, (_label, default) in SETTINGS.items():
            if key in HIDDEN_FIELDS or ((key in DIAGNOSTICS or key == "room_notify_max") and getattr(g, "multi", False)):
                continue
            if mode == "reset" or get_config(key, "\0") == "\0":
                set_config(key, default)
                n += 1
        if mode == "reset":
            datekinds.reset(keep_old=True)
            smskinds.reset(keep_old=True)
            terms.reset()                  # 叫法单独一页，不在 SETTINGS 里
            ext_core.reset_personal()      # 个性化模块每次重置都回到关闭
        what = "、".join(made) if made else "基础内容都在"
        flash(("已恢复全部设置为默认" if mode == "reset" else "已补齐没设过的设置") + f"（{n} 项）；{what}。")
        return redirect(url_for("extensions_page"))

    def help_ids() -> set[str]:
        """有简介的功能：核心 / 辅助看 features/modhelp/guide.py，个性化模块看 modhelp 的 PAGES。"""
        from changri.features.modhelp.admin import PAGES
        from changri.features.modhelp.guide import GUIDE
        return set(GUIDE) | set(PAGES)

    @app.route("/extensions")
    @login_required
    def extensions_page():
        items = ext_core.list_all()
        for it in items:
            groups = card_groups(it)
            it["settings_group"] = groups[0] if groups else None
            it["fields"] = []
            for i, group_name in enumerate(groups):
                fs = [field_view(k, label, default, get_config(k, default)) for k, (label, default) in dict(SECTIONS)[group_name].items() if k not in HIDDEN_FIELDS]
                if i and fs:
                    fs[0]["sub"] = group_name                # 挂进来的组前面加个小标题
                it["fields"] += fs
            if getattr(g, "multi", False):
                it["shared_notify"] = any(f["key"] == "room_notify_max" for f in it["fields"])
                it["diagnostics"] = [f for f in it["fields"] if f["key"] in DIAGNOSTICS]
                it["fields"] = [f for f in it["fields"] if f["key"] != "room_notify_max" and f["key"] not in DIAGNOSTICS]
            it["fields"] = combine_sentences(it["fields"])     # 播报那几项合成一句话
            it["fields"] = group_fields(it["id"], it["fields"])  # 项目多的分组，第一组打开、其余收着
            it["grouped"] = any(f.get("grp") for f in it["fields"])
            it["load_error"] = it.get("error") or ext_core.load_error(it["id"])
            if it["kind"] == "user":
                it["vals"] = {st["key"]: ext_core.get_setting(it["id"], st["key"]) for st in it.get("settings", [])}
        from changri.core import leftovers
        for it in items:
            it["left"] = "" if it["enabled"] or it["kind"] != "official" else leftovers.note(it["id"])       # 关着的：还有什么没处理完
            it["group"] = "core" if it["kind"] == "core" else ("custom" if it.get("personal") else "aux")
        tab = request.args.get("tab", "core")
        from changri.admin import quick
        return render_template("extensions.html", my_quick=set(quick.mine(session.get("uid"))), items=items, tab=tab, cur=tab if tab in ("aux", "custom") else "core", pending=ext_core.pending_restart(),
                               owner=bool(session.get("owner")), restarting=request.args.get("restarting") == "1", ai_prompt=ext_core.ai_prompt() if request.args.get("tab") == "ai" else "",
                               api_ref=ext_core.api_reference() if tab == "api" else [], ready=ext_core.ready_made() if tab == "api" else [],
                               api_version=ext_core.API_VERSION, help_ids=help_ids())

    @app.route("/extensions/ready/<ext_id>.zip")
    @login_required
    def extensions_ready_zip(ext_id):
        from flask import Response, abort
        data = ext_core.ready_zip(ext_id)
        if data is None:
            abort(404)
        return Response(data, mimetype="application/zip", headers={"Content-Disposition": f"attachment; filename={ext_id}.zip"})

    @app.post("/extensions/ready/<ext_id>/install")
    @owner_required
    def extensions_ready_install(ext_id):
        ok, msg = ext_core.install_ready(ext_id, replace=request.form.get("replace") == "1")
        flash(msg, "message" if ok else "error")
        return redirect(url_for("extensions_page", tab="aux" if ok else "api"))

    @app.route("/extensions/ai-prompt.md")
    @login_required
    def extensions_ai_prompt():
        from flask import Response
        return Response(ext_core.ai_prompt(), mimetype="text/markdown; charset=utf-8",
                        headers={"Content-Disposition": "attachment; filename*=UTF-8''%E7%BB%99AI%E7%9A%84%E6%89%A9%E5%B1%95%E6%A8%A1%E6%9D%BF.md"})

    @app.route("/extensions/skeleton.zip")
    @login_required
    def extensions_skeleton():
        from flask import Response
        return Response(ext_core.skeleton_zip(), mimetype="application/zip", headers={"Content-Disposition": "attachment; filename=my_extension.zip"})

    @app.post("/extensions/toggle")
    @login_required
    def extensions_toggle():
        """自带的功能，管理员账号也能开关（作者 2026-12-24 定）；自己上传的扩展是外来代码，仍只有主账号能开关。"""
        ext_id, on = request.form.get("id", ""), request.form.get("on") == "1"
        kind = {e["id"]: e["kind"] for e in ext_core.list_all()}.get(ext_id)
        if kind is None:
            abort(404)
        if kind == "user" and not session.get("owner"):
            abort(403)
        ext_core.set_enabled(ext_id, on)
        if ext_id == "phone":                          # 小手机：扩展卡片和「小手机」页的开关是同一个，只管当前这个机器人，网页立刻启停
            from changri.core import outage, phoneserver
            outage.phone_set_by_admin()
            set_config("phone_enabled", "1" if on else "0")
            res = phoneserver.start()
            if on:
                from changri.platform import service
                service.open_firewall_async()
            flash(("已打开" if on else "已关闭") + f"这个机器人的小手机：{res}。别的机器人的小手机不受影响")
            return redirect(_back_here(url_for("extensions_page")))
        if ext_core.pending_restart():                 # 用户扩展这次启动还没加载过：要重启
            flash(("已打开" if on else "已关闭") + "（只管这个机器人），重启后生效（点右上角「重启并生效」）")
        else:
            from changri.core import leftovers
            left = "" if on else leftovers.note(ext_id)
            flash(("已打开" if on else "已关闭") + "，马上生效。只管这个机器人，别的机器人不受影响" + (f"。{left}" if left else ""))
        return redirect(_back_here(url_for("extensions_page")))

    @app.post("/extensions/upload")
    @owner_required
    def extensions_upload():
        f = request.files.get("file")
        if not f or not f.filename:
            flash("先选一个 zip 文件", "error")
            return redirect(_back_here(url_for("extensions_page")))
        ok, msg = ext_core.install_zip(f.read(ext_core.MAX_ZIP + 1), replace=request.form.get("replace") == "1")
        flash(msg, "message" if ok else "error")
        return redirect(_back_here(url_for("extensions_page")))

    @app.post("/extensions/<ext_id>/delete")
    @owner_required
    def extensions_delete(ext_id):
        flash("已删除，重启后生效" if ext_core.delete_user(ext_id) else "没有这个扩展")
        return redirect(_back_here(url_for("extensions_page")))

    @app.post("/extensions/<ext_id>/settings")
    @owner_required
    def extensions_settings(ext_id):
        n = ext_core.save_settings(ext_id, request.form)
        flash(f"已保存 {n} 项")
        return redirect(_back_here(url_for("extensions_page")))

    @app.post("/extensions/restart")
    @owner_required
    def extensions_restart():
        ext_core.restart_soon()
        return redirect(url_for("extensions_page", restarting=1))

    return app
