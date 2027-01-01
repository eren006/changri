"""小手机（玩家用的网页）：第二个 Flask 应用，监听公网端口；设置平台仍只开本机。
和机器人同进程、同一个 SQLite，网页直接读写核心表，没有「同步」这回事。"""
import hashlib
import hmac
from datetime import timedelta
import secrets
import time
import importlib
from pathlib import Path
from types import SimpleNamespace

from flask import Flask, abort, flash, g, jsonify, make_response, redirect, render_template, request, session, url_for

from changri.core import specials
from changri.core import precall, announce, song as song_core, games, masquerade, moments, publicfeed, profiles, bottle, collect, extensions, gacha, lovemail, relations, roles as roles_core, rooms as rooms_core, rpg, sheets, wishes, trpgexport, trpglog, trpgrender, blocks, gifts, loopbridge, messaging, msgimages, phonecodes, phonegate, season, sendmsg, smskinds
from changri.core.db import get_conn, get_config, get_int, set_config
from changri.core.lockstore import FailStore
from changri.phone.themes import PHONE_THEMES, phone_theme, team_theme
from changri.core.terms import chat_name, kind_name, tr

HERE = Path(__file__).resolve().parent
def _cookie() -> str:
    """同一台服务器上不同机器人的小手机只差端口，浏览器的 Cookie 不分端口，所以名字里带上机器人。"""
    from changri.core.db import current_bot
    b = current_bot()
    return f"phone_auth_{b[-6:]}" if b else "phone_auth"

SKIN_COOKIE = "phone_skin"
MAX_AGE = 30 * 86400
LOCK_AFTER, LOCK_SECONDS = 5, 300
_joins: dict[str, list[float]] = {}      # 亲友写称呼：一个 IP 一小时最多 10 次
_fails = FailStore("phone")      # 存数据库，重启不清零

def _sign(key: str, role_id: int, code: str, ts: int) -> str:
    return hmac.new(key.encode(), f"{role_id}|{code}|{ts}".encode(), hashlib.sha256).hexdigest()

def _serve_media_fallback(app: Flask) -> None:
    """大的图片在安装包里放在运行环境的 changri-media/ 下（不随每次更新重复下载）；背景音乐按需下载（platform/remote_media.py）。"""
    from flask import send_from_directory

    from flask import Response

    from changri.platform import remote_media
    from changri.platform.layout import MEDIA_DIR
    plain = app.view_functions["static"]
    media = MEDIA_DIR / "phone" / "static"

    def static(filename):
        resp = _static(filename)
        v = request.args.get("v", "")
        if v and filename.endswith(".m4a") and resp.status_code in (200, 206, 304) and v == remote_media.version(f"phone/static/{filename}"):
            resp.headers["Cache-Control"] = "public, max-age=2592000, immutable"
        return resp

    def _static(filename):
        if (HERE / "static" / filename).is_file():
            return plain(filename=filename)
        if (media / filename).is_file():
            return send_from_directory(media, filename, max_age=app.get_send_file_max_age(filename))
        rel = f"phone/static/{filename}"
        if remote_media.is_remote(rel):                # 背景音乐这类：安装包里不带，第一次用到时从主页下载一次
            try:
                path = remote_media.fetch(rel)
            except remote_media.MediaError as e:
                return Response(f"暂时取不到这个文件（{e}），稍后再试。", status=503, mimetype="text/plain")
            return send_from_directory(path.parent, path.name, max_age=app.get_send_file_max_age(filename))
        return plain(filename=filename)
    app.view_functions["static"] = static


def create_phone_app(secret_key: str) -> Flask:
    app = Flask(__name__, template_folder=str(HERE / "templates"), static_folder=str(HERE / "static"), static_url_path="/p/static")
    from changri.core import repair
    repair.web(app, "/p/health")
    _serve_media_fallback(app)
    app.config["MAX_CONTENT_LENGTH"] = 16 * 1024 * 1024        # 短信带图片：上传大小的硬上限，单张具体上限在设置里（msgimages）
    app.secret_key = secret_key
    app.permanent_session_lifetime = timedelta(days=30)   # QQ 内置浏览器关掉页面就丢「会话 cookie」，放得久了再点会 CSRF 失败；存 30 天
    app.jinja_env.globals["csrf"] = lambda: _csrf()
    app.jinja_env.globals["bot_tag"] = lambda: request.script_root + (_current_bot() or "")[-6:]   # 本机草稿的键：所有机器人共用一个网址，要分开
    app.jinja_env.globals["phone_themes"] = PHONE_THEMES
    from changri.core.textutil import next_day_mark
    app.jinja_env.globals.update(tr=tr, kind_name=kind_name, chat_name=chat_name, shown_desc=specials.shown_desc)
    app.jinja_env.globals["next_day"] = next_day_mark            # 跨午夜的约会在结束时间前显示「次日」
    from changri.core import npc as _npc
    app.jinja_env.filters["npc"] = _npc.jinja_filter("npc-tag")  # 名单里 NPC 名字后面标「NPC」

    def _csrf() -> str:
        if "csrf" not in session:
            session.permanent = True
            session["csrf"] = secrets.token_hex(16)
        return session["csrf"]

    def _current_bot() -> str:
        from changri.core.db import current_bot
        return current_bot() or ""

    def draft_done(key: str) -> None:
        """发送成功：告诉下一页把本机存的这份草稿清掉（键和模板里 data-draft 的一样，见 base.html）。"""
        session["draft_clear"] = (session.get("draft_clear") or [])[-5:] + [key]

    def _skin():
        return phone_theme(get_config("phone_theme_config", ""), request.cookies.get(SKIN_COOKIE, ""), request.headers.get("User-Agent", ""))

    def _base_url() -> str:
        return get_config("phone_base_url", "").rstrip("/")

    def media_url(path: str) -> str:
        """音乐的网址：带上文件的短校验值，手机可以长期缓存，换页不用每次回来核对。"""
        from changri.platform import remote_media
        return url_for("static", filename=path, v=remote_media.version("phone/static/" + path) or None)

    def _share_cookie() -> str:
        return _cookie().replace("phone_auth", "phone_share")

    def share_viewing() -> bool:
        """亲友只读链接进来的（自己没用激活码登录）：只能看。"""
        if "share_ro" not in g:
            current()
        return bool(g.get("share_ro"))

    def readonly() -> bool:
        """只读：管理员代看或亲友链接。不能操作、看过不算已读。（能不能看到署名背后是谁只看 admin_viewing）"""
        return admin_viewing() or share_viewing()

    def current():
        role = _current_own()
        g.share_ro = False
        if role is None:                                # 自己没登录：看有没有亲友链接
            from changri.core import phoneshare
            raw = request.cookies.get(_share_cookie(), "")
            tok, _, sig = raw.partition(".")
            if tok and hmac.compare_digest(sig, hmac.new(app.secret_key.encode(), f"share|{tok}".encode(), hashlib.sha256).hexdigest()):
                role = phoneshare.role_for_token(tok)
                g.share_ro = role is not None
        return role

    def _current_own():
        """cookie 里的角色，每次都回库核对码还在不在（重置码后旧登录立刻失效）。"""
        raw = request.cookies.get(_cookie(), "")
        try:
            rid, code, ts, sig = raw.split(".")
            rid, ts = int(rid), int(ts)
        except ValueError:
            return None
        if not hmac.compare_digest(sig, _sign(app.secret_key, rid, code, ts)) or time.time() - ts > MAX_AGE:
            return None
        role = phonecodes.role_for_code(code)
        if not role or role["id"] != rid:
            return None
        phonecodes.touch(rid)
        return role

    def _status(role) -> dict:
        """顶栏「今日 短信 1/3 · 礼物 0/2」用：没有上限（0）的不显示。"""
        out = {}
        for kind in ("sms", "gift"):
            lim = messaging.daily_limit(kind)
            out[kind] = (messaging.day_count(role["id"], kind), lim) if lim > 0 else None
        kinds = smskinds.left(role["id"]) if smskinds.items() else []           # 加了短信种类（小纸条）：每种各剩几条，输入框上面也按这个选
        out["kinds"] = [x for x in kinds if x["id"]]
        out["pick"] = kinds
        return out

    def _send_fn():
        from changri.core.qqsend import make_send
        return make_send()

    def page(template: str, **ctx):
        from changri.core import seasonphone, season
        if template == "inbox.html" and seasonphone.keys():
            live = season.running() or (season.latest_ended() if season.phase() == "ended" else None)
            ctx["quarter_name"] = live["name"] if live else ""
        ctx.setdefault("skin", _skin())
        ctx.setdefault("comm_paused", phonegate.comm_paused())
        ctx.setdefault("msg_paused", phonegate.msg_paused())
        ctx.setdefault("brand", ctx["skin"]["words"]["brand"])
        if ctx.get("role") is not None and "rel_unread" not in ctx and ctx.get("mode") in ("inbox", "discover", "profile"):
            ctx["rel_unread"] = relations.unread_total(ctx["role"]["id"]) if extensions.is_enabled("relations") and relations.enabled() else 0
        role = ctx.get("role")
        ctx.setdefault("admin_viewing", role is not None and admin_viewing())
        ctx.setdefault("share_viewing", role is not None and share_viewing())
        ctx.setdefault("readonly", role is not None and readonly())
        if ctx["share_viewing"]:
            f = _fan_row(role)
            if f:
                from changri.core import phoneshare
                ctx.setdefault("fan_name", f["name"])
                ctx.setdefault("fans_shared", phoneshare.shared(role["id"]))
                ctx.setdefault("fan_code", phoneshare.code(role["id"]) + f["suffix"])
        if role is not None and "bgm" not in ctx and ctx.get("mode") != "masq":       # 背景音乐：舞会有自己的曲子，不放
            from changri.core import phonebgm
            t = phonebgm.current()
            ctx["bgm"] = {"key": t["key"], "url": media_url(t["path"])} if t else None
        if role is not None and "phone_unread" not in ctx:
            try:
                ctx["phone_unread"] = sum(g["count"] for g in (ctx.get("updates") or _updates(role)))
            except Exception:  # noqa: BLE001 未读算错不能让页面打不开
                ctx["phone_unread"] = 0
        if role is not None and "status" not in ctx:
            ctx["status"] = _status(role)
        if role is not None and "draft_clear" in session and "draft_clear" not in ctx:
            ctx["draft_clear"] = session.pop("draft_clear", [])
        if role is not None:
            ctx.setdefault("disp", profiles.make_disp(role["id"]))
            ctx.setdefault("phone_avatars", profiles.avatar_versions())
            ctx.setdefault("my_remarks", profiles.remark_map(role["id"]))
        if role is not None and "outage_rooms" not in ctx:                # 拉群 QQ 号掉线：页顶提示到小手机上接着写
            from changri.core import outage
            ctx["outage_rooms"] = [{"id": r["id"], "kind": r["kind"], "sub": r["sub"]} for r in outage.rooms_down_for(role["id"])]
        if role is not None and "app_update" not in ctx:                       # 1.3 以前的团专属 App 自己不会查更新：页顶给一条
            from changri.core import appupdate
            ua = request.headers.get("User-Agent", "")
            if appupdate.old_app(ua):
                hp = request.host.rpartition(":")[2]
                ctx["app_update"] = appupdate.banner(ua, int(hp) if hp.isdigit() and len(hp) <= 5 else (443 if request.is_secure else 80))
        resp = make_response(render_template(template, **ctx))
        return resp

    loopbridge.install_flask_handler(app, home="/p")  # 等机器人超时：提示「还在处理」，不出 500

    # ---------- 出错页：一张中文页（跟着外观和深色），不出英文的 Bad Request / Not Found ----------
    OOPS = {
        400: ("没送出去", "页面放得太久，刚才那一下没送出去。返回再点一次就好，写的字还在。"),
        403: ("不能这样做", "这一步没有权限。返回上一页看看吧。"),
        404: ("找不到", "没有这个页面。"),
        405: ("没送出去", "这个页面不能这样打开。返回上一页再点一次。"),
        413: ("文件太大", "上传的图片太大了，换一张小一点的（或者截个图）再发。写的字还在。"),
        500: ("出了点问题", "出了点问题，稍后再试，或者告诉管理员。"),
    }

    def _oops(e):
        code = getattr(e, "code", None) or 500
        if code not in OOPS:
            code = 500
        title, msg = OOPS[code]
        off = False
        try:
            off = get_config("phone_enabled", "0") != "1"
        except Exception:  # noqa: BLE001 数据库出问题也要能出这一页
            pass
        if code == 404 and off:
            title, msg = "暂时关着", "小手机暂时关着，可以先在 QQ 里玩。"
        if code == 400 and request.method == "POST" and request.path == "/p/me/send":
            try:                                    # 会话丢了才走到这里：把这条短信先存进新会话，返回对话页时填回去
                to = request.form.get("to", "")
                if to.isdigit():
                    _keep_msg_draft(int(to), "gift" if request.form.get("kind") == "gift" else "sms",
                                    request.form.get("gift_name", "").strip(), request.form.get("text", "").strip())
            except Exception:  # noqa: BLE001
                pass
        if request.headers.get("X-Requested-With") or request.accept_mimetypes.best == "application/json":
            return jsonify(ok=False, msg=msg), code
        try:
            resp = page("oops.html", role=None, mode="oops", oops_code=code, oops_title=title, oops_msg=msg, phone_off=off)
        except Exception:  # noqa: BLE001 连外观都读不出来：退回一张最简单的页
            resp = make_response(f'<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
                                 f'<body style="font:17px/1.7 system-ui,sans-serif;padding:40px 24px;text-align:center">'
                                 f'<p>{msg}</p><p><a href="{request.script_root}/p" style="font-size:18px">返回小手机</a></p></body>')
        resp.status_code = code
        return resp

    for _code in OOPS:
        app.register_error_handler(_code, _oops)

    @app.after_request
    def headers(resp):
        if not (request.endpoint == "static" and "immutable" in resp.headers.get("Cache-Control", "")):    # 带校验值的音乐可以缓存（见 _serve_media_fallback），别的一律不留
            resp.headers["Cache-Control"] = "no-store"
        resp.headers["X-Robots-Tag"] = "noindex, nofollow"
        resp.headers["Referrer-Policy"] = "no-referrer"
        resp.headers["X-Frame-Options"] = "DENY"
        resp.headers["X-Content-Type-Options"] = "nosniff"
        # 刚登录（写了登录 cookie）：记下是哪个机器人，所有机器人共用一个端口，后面的请求靠它分给这个机器人（core/phoneserver.py）
        from changri.core.db import current_bot
        bot = current_bot()
        if bot and any(c.startswith((_cookie() + "=", _admin_cookie() + "=", _share_cookie() + "=")) and not c.startswith((_cookie() + "=;", _admin_cookie() + "=;", _share_cookie() + "=;"))
                       for c in resp.headers.getlist("Set-Cookie")):
            resp.set_cookie("phone_bot", bot, max_age=MAX_AGE, path="/p", httponly=True, samesite="Lax",
                            secure=get_config("phone_https", "0") == "1")
        return resp

    AS_COOKIE = "phone_admin_as"

    def admin_viewing() -> bool:
        """管理员从管理员手机「以角色身份进入」：只读（照老系统管理手机的「以某人视角看」）。设置平台开的 /p/as/<令牌> 不算，那个能正常操作。"""
        return request.cookies.get(AS_COOKIE) == "1" and is_admin()

    @app.before_request
    def guard():
        if (get_config("phone_enabled", "0") != "1" and not request.path.startswith("/p/static")
                and not (request.endpoint == "entry" and request.environ.get("changri.quarter_login"))):
            abort(404)
        if (get_config("phone_https", "0") == "1" and request.scheme == "http" and _base_url().startswith("https://")
                and request.path != "/p/health"):
            # 直接打开了 http 端口：跳到 https 网址（https 端口和 http 端口不是同一个，不能只换协议头）
            return redirect(_base_url() + request.script_root + request.full_path.rstrip("?"), 302)
        if request.method == "POST" and not secrets.compare_digest(request.form.get("_csrf", ""), session.get("csrf", "-")):
            abort(400)
        if request.method == "POST" and request.path.startswith(("/p/me", "/p/push", "/p/r/")) and readonly():
            # 管理员代看、亲友链接：只能看，不能替玩家发短信、送礼、拉黑、偷礼物……
            msg = "管理员只读查看，不能替玩家操作" if admin_viewing() else "亲友只读：只能看，不能操作"
            if request.accept_mimetypes.best == "application/json" or request.headers.get("X-Requested-With"):
                return jsonify(ok=False, msg=msg), 403
            flash(msg + "。")
            return redirect(request.referrer or url_for("inbox"))
        if request.method == "GET" and share_viewing() and request.path.startswith((
                "/p/me/search", "/p/me/todo", "/p/me/appoint", "/p/me/a/", "/p/me/bottles", "/p/me/ball", "/p/me/pairpick")):
            flash("亲友只读：这里不能用。")                     # 照老系统不开放搜索、待回、邀约；化名、漂流瓶、舞会、双选也不开放：亲友可能也是玩家，看了就掉马。心动信（已派送的）、前置电话（通话）、关系线能看（作者 2026-11-28）
            return redirect(url_for("inbox"))

        if share_viewing() and not admin_viewing() and request.path.startswith(("/p/me", "/p/r/")) and not _fan_row(current()):
            return redirect(url_for("fan_join"))           # 亲友还没写称呼（或者被请出去了）：先去写

    def need_login():
        role = current()
        if not role:
            return None, redirect(url_for("entry"))
        return role, None

    @app.route("/")
    def root():
        return redirect(url_for("entry"))

    @app.route("/p", methods=["GET", "POST"])
    @app.route("/p/", methods=["GET", "POST"])
    def entry():
        landing = request.environ.get("changri.quarter_login")
        if request.method == "GET" and not landing and not request.args.get("choose") and current():
            return redirect(url_for("inbox"))
        error = ""
        if request.method == "POST":
            ip = request.remote_addr or "?"          # 经 Caddy 转来的已由 LocalProxyFix 换成真实 IP；X-Real-IP 谁都能伪造，不再看
            n, until = _fails.get(ip, (0, 0.0))
            if n >= LOCK_AFTER and time.time() < until:
                error = f"输错太多次了，请 {int((until - time.time()) // 60) + 1} 分钟后再试"
            else:
                code = request.form.get("code", "").strip().upper()
                from changri.core import seasonphone, phoneserver
                if not request.script_root and seasonphone.keys():
                    # 通用入口沿用原登录校验和限次。只按唯一激活码进入，专属链接绝不改投。
                    targets = seasonphone.code_targets(code, phoneserver.phone_bots())
                    if len(targets) > 1:
                        _fails[ip] = (n + 1, time.time() + LOCK_SECONDS)
                        return page("entry.html", error="这个码对应多个季度，请从本季的专属链接进入。")
                    if targets and targets[0][1]:
                        from changri.core import db
                        bid, key = targets[0]
                        with db.use_bot(bid), seasonphone.scope(key):
                            role = phonecodes.role_for_code(code)
                            secure = get_config("phone_https", "0") == "1"
                            if not role or (secure and request.scheme != "https"):
                                return page("entry.html", error="请从本季的专属链接进入小手机。")
                            ts = int(time.time())
                            sig = _sign(phoneserver._bot_app(bid).secret_key, role["id"], code, ts)
                            resp = redirect(seasonphone.prefix() + "/p/me")
                            resp.set_cookie("q_" + key + "_" + _cookie(), f"{role['id']}.{code}.{ts}.{sig}",
                                            max_age=MAX_AGE, path="/p", httponly=True, samesite="Lax", secure=secure)
                            resp.delete_cookie("q_" + key + "_" + AS_COOKIE, path="/p")
                            _fails.pop(ip, None)
                            return resp
                if landing:
                    _fails[ip] = (n + 1, time.time() + LOCK_SECONDS)
                    return page("entry.html", error="没找到这个季度的角色，请核对激活码，或用本季的专属链接进入。")
                role = phonecodes.role_for_code(code)
                if role:
                    _fails.pop(ip, None)
                    ts = int(time.time())
                    resp = redirect(url_for("inbox"))
                    resp.set_cookie(_cookie(), f"{role['id']}.{code}.{ts}.{_sign(app.secret_key, role['id'], code, ts)}",
                                    max_age=MAX_AGE, path="/p", httponly=True, samesite="Lax",
                                    secure=get_config("phone_https", "0") == "1")
                    resp.delete_cookie(AS_COOKIE, path="/p")        # 自己用激活码登录：不再是管理员代看
                    return resp
                from changri.core import phoneshare
                tok = phoneshare.token_for_code(code)
                if tok:                                             # 亲友码：只读进来
                    _fails.pop(ip, None)
                    who = phoneshare.role_for_token(tok)
                    return _share_login(tok, phoneshare.fan_for_code(who["id"], code) if who else None)
                n = (n + 1) if time.time() < until or n < LOCK_AFTER else 1
                _fails[ip] = (n, time.time() + LOCK_SECONDS)
                error = "激活码不对，请核对后再输入（激活码 10 位，亲友码 8 位，亲友的专属码 11 位）"
        return page("entry.html", error=error)

    @app.route("/p/as/<tok>")
    def enter_as(tok):
        """设置平台发来的一次性令牌（管理员以某角色身份打开小手机）。60 秒内有效，用过即废。"""
        key = f"phone_as:{tok}"
        raw = get_config(key, "")
        set_config(key, "")
        try:
            rid, until = (int(x) for x in raw.split("|"))
        except ValueError:
            abort(404)
        role = phonecodes.role_by_id(rid)
        if not role or time.time() > until:
            abort(404)
        code = phonecodes.code_for_role(rid)
        ts = int(time.time())
        resp = redirect(url_for("inbox"))
        resp.set_cookie(_cookie(), f"{rid}.{code}.{ts}.{_sign(app.secret_key, rid, code, ts)}", max_age=MAX_AGE, path="/p", httponly=True,
                        samesite="Lax", secure=get_config("phone_https", "0") == "1")
        resp.delete_cookie(AS_COOKIE, path="/p")              # 设置平台开的：能正常操作（比如替 NPC 发消息），不是只读代看
        return resp

    @app.route("/p/card.png")
    def phone_card_png():
        """「手机码」图文卡片的封面：QQ 来取，不用登录，里面没有玩家信息。"""
        from changri.core import phonecard
        resp = make_response(phonecard.cover())
        resp.headers["Content-Type"] = "image/png"
        resp.headers["Cache-Control"] = "public, max-age=86400"
        return resp

    @app.route("/p/logout", methods=["POST"])
    def logout():
        resp = redirect(url_for("entry"))
        resp.delete_cookie(_cookie(), path="/p")
        resp.delete_cookie(AS_COOKIE, path="/p")
        resp.delete_cookie(_share_cookie(), path="/p")
        return resp

    # ---------- 亲友只读链接（照老系统）：玩家在「我的」里生成，发给亲友；亲友点开只能看 ----------

    @app.route("/p/s/<token>")
    def share_enter(token: str):
        from changri.core import phoneshare
        role = phoneshare.role_for_token(token)
        if not role:
            return ("<meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'>"
                    "<body style='font:16px -apple-system,sans-serif;padding:48px 24px;text-align:center;line-height:1.8'>"
                    "这个亲友链接已经失效或被关闭了。<br>请向对方要一个新的。", 404)
        resp = redirect(url_for("inbox"))
        own = _current_own()
        if own and own["id"] == role["id"]:          # 自己点自己的链接：保持完整登录，不降成只读
            return resp
        return _share_login(token)

    def _fan_cookie(resp, fan: str):
        resp.set_cookie(FAN_COOKIE, fan, max_age=365 * 86400, path="/p", httponly=True, samesite="Lax", secure=get_config("phone_https", "0") == "1")

    def _share_login(token: str, fan: dict | None = None):
        """亲友进来。fan：输的是专属码，直接认出是谁；只有亲友码 / 链接的，没写过称呼会被带去写（guard）。"""
        resp = redirect(url_for("inbox"))
        resp.delete_cookie(_cookie(), path="/p")     # 这台设备登着别人的手机：换成亲友身份，免得一直看到之前那个人的
        resp.delete_cookie(AS_COOKIE, path="/p")
        if fan:
            _fan_cookie(resp, fan["fan"])
        sig = hmac.new(app.secret_key.encode(), f"share|{token}".encode(), hashlib.sha256).hexdigest()
        resp.set_cookie(_share_cookie(), f"{token}.{sig}", max_age=MAX_AGE, path="/p", httponly=True, samesite="Lax",
                        secure=get_config("phone_https", "0") == "1")
        return resp

    # ---------- 亲友点爱心、送玫瑰：只有手机的主人看得到（core/phonefans.py） ----------

    FAN_COOKIE = "phone_fan"

    def _fan_row(role) -> dict | None:
        """现在这位亲友（写过称呼、没被请出去）。"""
        from changri.core import phonefans
        if "fan_row" not in g:
            g.fan_row = phonefans.get(role["id"], request.cookies.get(FAN_COOKIE, "")) if role is not None and share_viewing() else None
            if g.fan_row:
                phonefans.seen(g.fan_row["fan"])
        return g.fan_row

    def _fan() -> str:
        f = _fan_row(current())
        return f["fan"] if f else ""

    def _fan_name() -> str:
        f = _fan_row(current())
        return f["name"] if f else ""

    def cheers(role, kind: str) -> dict:
        """页面上每一句旁边画什么：亲友看自己点过的，本人看合计；管理员代看什么都没有。"""
        from changri.core import phonefans
        if role is None or admin_viewing():
            return {"who": "", "map": {}}
        if share_viewing():
            from changri.core import phoneshare
            sh = phoneshare.shared(role["id"])
            return {"who": "fan", "map": phonefans.for_fan(role["id"], _fan(), kind, sh), "kind": kind, "shared": sh}
        return {"who": "me", "map": phonefans.totals(role["id"], kind), "kind": kind}

    def reacts(role, keys) -> dict:
        """玩家互相贴的小表情：页面上每一条下面画什么。亲友链接、管理员代看只能看，不能贴。"""
        from changri.core import phonereact
        if role is None or not phonereact.enabled():
            return {"on": False, "map": {}}
        return {"on": True, "can": not readonly(), "emojis": phonereact.EMOJIS, "map": phonereact.summary(role["id"], keys)}

    @app.post("/p/me/react")
    def react_toggle():
        role = current()
        if not role:
            return jsonify(ok=False, msg="手机登录已失效，重新输一次手机码"), 401
        if readonly():
            return _mjson(False, "现在是只能看的模式，贴不了表情")
        from changri.core import phonereact
        if phonegate.comm_paused():
            return _mjson(False, phonegate.PAUSE_MSG)
        kind, ref = request.form.get("kind", ""), request.form.get("id", type=int) or 0
        ok, msg = phonereact.toggle(role["id"], kind, ref, request.form.get("emoji", "").strip())
        rx = reacts(role, [(kind, ref)])
        return _mjson(ok, msg, html=render_template("_phone_react_one.html", rx=rx, kind=kind, ref=ref) if ok else "")

    @app.post("/p/fan/cheer")
    def fan_cheer():
        from changri.core import phonefans
        role = current()
        if not role or not share_viewing() or admin_viewing():
            return jsonify(ok=False, msg="只有亲友能点。"), 403
        fan, ref = _fan(), request.form.get("id", "")
        if not fan:
            return jsonify(ok=False, msg="请重新输一次亲友码。"), 403
        ok, msg, me = phonefans.cheer(role["id"], fan, _fan_name(), request.form.get("kind", ""), int(ref) if ref.isdigit() and len(ref) < 12 else 0, request.form.get("what", ""))
        from changri.core import phoneshare
        tot = phonefans.counts(role["id"], request.form.get("kind", ""), int(ref)) if ok and phoneshare.shared(role["id"]) else {"hearts": me.get("heart", 0), "roses": me.get("rose", 0)}
        return jsonify(ok=ok, msg=msg, **me, **tot)

    @app.post("/p/fan/note")
    def fan_note():
        """亲友写评论 / 删自己写的；本人删自己手机里的。"""
        from changri.core import phonefans
        role = current()
        if not role or admin_viewing():
            return jsonify(ok=False, msg="请重新进来。"), 403
        ref = request.form.get("id", "")
        ref = int(ref) if ref.isdigit() and len(ref) < 12 else 0
        if request.form.get("what") == "del":
            ok = phonefans.delete_note(role["id"], ref, _fan() if share_viewing() else None)
            return jsonify(ok=ok, msg="" if ok else "这条已经不在了。")
        if not share_viewing() or not _fan():
            return jsonify(ok=False, msg="只有亲友能写。"), 403
        text = request.form.get("text", "")
        if phonegate.comm_paused():
            return jsonify(ok=False, msg="通讯暂时关闭了，稍后再写。")
        if phonegate.blocked_hit("亲友", "评论", text[:1000]):
            return jsonify(ok=False, msg="里面有不能发的词，改一改再发。")
        ok, msg, n = phonefans.comment(role["id"], _fan(), _fan_name(), request.form.get("kind", ""), ref, text)
        return jsonify(ok=ok, msg=msg, note=n)

    @app.route("/p/fan/join", methods=["GET", "POST"])
    def fan_join():
        """第一次进来：写称呼，拿到自己的专属码。"""
        from changri.core import phonefans, phoneshare
        role = current()
        if not role or not share_viewing():
            return redirect(url_for("entry"))
        if _fan_row(role):
            return redirect(url_for("inbox"))
        error = ""
        if request.method == "POST":
            name = request.form.get("name", "")
            ip = request.remote_addr or "?"
            if phonefans.clean_name(name) and phonegate.blocked_hit("亲友", "称呼", phonefans.clean_name(name)):
                error = "这个称呼里有不能用的词，换一个吧。"
            elif len([t for t in _joins.get(ip, []) if time.time() - t < 3600]) >= 10:
                error = "进来得太频繁了，过一会儿再试。"
            else:
                f, error = phonefans.join(role["id"], name)
                if f:
                    _joins[ip] = [t for t in _joins.get(ip, []) if time.time() - t < 3600] + [time.time()]
                    if len(_joins) > 2000:
                        _joins.clear()
                    resp = make_response(page("fan_join.html", mode="entry", role=None, shared=phoneshare.shared(role["id"]), owner=role["name"], fan=f, code=phoneshare.code(role["id"]) + f["suffix"], error=""))
                    _fan_cookie(resp, f["fan"])
                    return resp
        return page("fan_join.html", mode="entry", role=None, owner=role["name"], fan=None, code="", error=error, shared=phoneshare.shared(role["id"]))

    @app.post("/p/fan/name")
    def fan_name():
        from changri.core import phonefans
        role = current()
        if not role or not share_viewing() or admin_viewing() or not _fan():
            abort(403)
        name = phonefans.clean_name(request.form.get("name", ""))
        err = "这个称呼里有不能用的词，换一个吧。" if name and phonegate.blocked_hit("亲友", "称呼", name) else phonefans.rename(role["id"], _fan(), name)
        flash(err or "称呼改好了")
        return redirect(request.referrer if (request.referrer or "").startswith(request.host_url) else url_for("inbox"))

    @app.post("/p/me/fans/remove")
    def fan_remove():
        from changri.core import phonefans
        role, bad = need_login()
        if bad:
            return bad
        flash("已移除，TA 点过的、写过的也清掉了。TA 要是还记得 8 位亲友码，能重新进来；不想的话再点「重置链接」。" if phonefans.remove(role["id"], request.form.get("suffix", "")) else "这位亲友已经不在了。")
        return redirect(url_for("profile") + "#shareBox")

    @app.route("/p/me/fans")
    def fans_page():
        """「亲友」会话：本人看到所有亲友点的、写的、留的话；亲友只看到自己的，下面有输入框。"""
        from changri.core import phonefans
        role, bad = need_login()
        if bad:
            return bad
        if admin_viewing() or (share_viewing() and not _fan()):
            return redirect(url_for("inbox"))
        fan = _fan() if share_viewing() else ""                 # 亲友只看得到自己点的、写的
        _read(role, "fans")
        rows = phonefans.feed(role["id"], fan=fan)
        for x in rows:
            x["url"] = "" if x["kind"] == "talk" else (url_for("archive_view", rid=x["target"], _anchor=f"l{x['id']}") if x["kind"] == "line" else
                        (url_for("thread", other=x["target"]) if x["kind"] == "r" else url_for("sign_thread", sign=x["target"])) + f"#m{x['id']}")
            x["time"] = time.strftime("%m-%d %H:%M", time.localtime(x["ts"]))
        return page("fans.html", role=role, mode="thread", rows=rows, sum=None if fan else phonefans.summary(role["id"]), owner=role["name"], talk_max=phonefans.TALK_MAX)

    def share_url(role_id: int) -> str:
        from changri.core import phoneshare
        tok = phoneshare.link_token(role_id)
        return ((_base_url() or request.host_url.rstrip("/")) + url_for("share_enter", token=tok)) if tok else ""

    @app.post("/p/me/share")
    def share_manage():
        role, bad = need_login()
        if bad:
            return bad
        from changri.core import phoneshare
        op = request.form.get("op", "")
        if op in ("create", "reset"):
            phoneshare.reset(role["id"])
            flash("已生成亲友码和亲友链接，发给亲友吧" if op == "create" else "已重置，旧的码和链接马上失效，新的在下面")
        elif op == "shared":
            phoneshare.set_shared(role["id"], request.form.get("on") == "1")
            flash("亲友之间能互相看到了" if request.form.get("on") == "1" else "已关，亲友各看各的")
        elif op == "close":
            phoneshare.close(role["id"])
            flash("亲友已关闭，之前发出去的码和链接都进不来了")
        return redirect(url_for("profile") + "#shareBox")

    def _updates(role):
        """未读（照老系统）：会话列表顶上的卡片、每行的未读数、底栏角标、新消息弹窗都用这一份。"""
        from changri.core import phoneunread
        rows = phoneunread.updates(role, song_on=extensions.is_enabled("song"), steal_on=gifts.enabled(),
                                   lovemail_on=extensions.is_enabled("lovemail"), rel_on=extensions.is_enabled("relations") and relations.enabled(), fans_on=not readonly())
        for g in rows:
            g["url"] = {"r": lambda t: url_for("thread", other=t), "s": lambda t: url_for("sign_thread", sign=t),
                        "alias": lambda t: url_for("alias_thread", alias_id=t), "song": lambda t: url_for("sys_thread", kind="song"),
                        "steal": lambda t: url_for("sys_thread", kind="steal"), "fans": lambda t: url_for("fans_page"), "torn": lambda t: url_for("sys_thread", kind="torn"), "lovemail": lambda t: url_for("lovemail_page"),
                        "rel": lambda t: url_for("rel_line", other=t), "precall": lambda t: url_for("precall_call", session_id=t),
                        "bottle": lambda t: url_for("bottle_thread", bid=t)}[g["kind"]](g["target"])
        return rows

    def _read(role, key):
        """打开会话算读过；管理员以玩家视角来看不算（照老系统）。"""
        from changri.core import phoneunread
        if not readonly():
            phoneunread.mark_read(role["id"], key)

    @app.get("/p/me/poll")
    def poll():
        """页面开着时每 30 秒问一次：有几条未读、最新一条是什么（新消息弹窗、底栏角标用）。"""
        role = current()
        if not role:
            return jsonify(error="手机登录已失效"), 401
        rows = _updates(role)
        top = rows[0] if rows else None
        return jsonify(total=sum(g["count"] for g in rows), latest=top["ts"] if top else 0,
                       top={"name": top["name"], "label": top["label"], "url": top["url"]} if top else None)

    @app.route("/p/me")
    def inbox():
        role, bad = need_login()
        if bad:
            return bad
        rid = role["id"]
        from changri.core import phoneview          # 按落款认人；匿名对话、点歌台、偷盗记录各自一个会话（照老系统）
        threads = phoneview.inbox(role, song_on=extensions.is_enabled("song"), steal_on=gifts.steal_enabled() or bool(gifts.steal_log(rid, 1)), fans_on=not readonly())
        updates = _updates(role)
        if share_viewing():                            # 列表里也不露出化名对话和这些私密入口的摘要
            threads = [t for t in threads if t["url_kind"] in ("r", "s", "precall")]
            updates = [g for g in updates if g["kind"] in ("r", "s", "precall", "lovemail", "rel")]
        counts = {g["key"]: g["count"] for g in updates}
        for t in threads:
            t["unread"] = counts.get({"r": f"r:{t['key']}", "s": f"s:{t['key']}", "alias": f"a:{t['key']}", "precall": f"pc:{t['key']}"}.get(t["url_kind"], t["url_kind"]), 0)
        return page("inbox.html", role=role, threads=threads, updates=updates, mode="inbox", pub_last=publicfeed.last_line(),
                    ball=masquerade.inbox_row(rid) if extensions.is_enabled("masquerade") and not role["is_npc"] else None)

    @app.route("/p/me/<int:other>")
    def thread(other: int):
        role, bad = need_login()
        if bad:
            return bad
        rid = role["id"]
        with get_conn() as c:
            who = c.execute("SELECT name FROM roles WHERE id=?", (other,)).fetchone()
            if not who or other == rid:
                abort(404)
        from changri.core import phoneview
        _read(role, f"r:{other}")
        msgs = phoneview.thread_messages(rid, other)          # 收到的按落款认人：带别的署名的匿名短信不会出现在真名会话里
        pics = msgimages.ids_by_msg([m["id"] for m in msgs])
        with get_conn() as c:
            favs = {r[0] for r in c.execute("SELECT message_id FROM phone_favs WHERE role_id=?", (rid,))}
        items = [{"id": m["id"], "fav": m["id"] in favs, "mine": m["from_role_id"] == rid, "kind": m["kind"], "title": m["title"], "text": phoneview.text_of(m, rid), "imgs": pics.get(m["id"], []), "sub": m["sub"],
                  "time": time.strftime("%m-%d %H:%M", time.localtime(m["created_ts"]))} for m in msgs]
        blk = blocks.get_block(role["id"], other)
        d = session.get("msg_draft") or {}
        if d.get("to") == other and d.get("bot", "") == _current_bot():                 # 上一下没发出去（被拦下、页面放太久……）：把写的字填回去
            session.pop("msg_draft", None)
        else:
            d = {}
        return page("thread.html", cheers=cheers(role, "msg"), rx=reacts(role, [("msg", m["id"]) for m in items]), role=role, me=role["name"], other=who["name"], other_id=other, items=items, mode="thread",
                    blocked=blk, can_recall=bool(messaging.last_recallable(role["id"])),
                    recall_ids={r["id"] for r in messaging.recallable(role["id"])},
                    items_catalog=gifts.catalog(role["id"]), only_preset=gifts.only_preset(), draft_gift=request.args.get("gift", "") or d.get("gift", ""), draft_text=d.get("text", ""),
                    allow_sign=get_config("allow_custom_sign", "0") == "1", images_ok=msgimages.enabled(), gift_images_ok=msgimages.gift_enabled(), image_mb=msgimages.max_bytes() // 1024 // 1024)

    # ---------- 特别的会话：署名、点歌台、偷盗记录、匿名对话（照老系统） ----------

    def _sub_id() -> int:
        """选的是哪种短信（core/smskinds.py），记住给下次用；没有这一栏（没加过种类、旧页面）就是默认的短信。送礼不看。"""
        v = request.form.get("sub", "")
        n = int(v) if v.isdigit() and len(v) < 9 else 0
        if v and request.form.get("kind") != "gift":
            session["sms_sub"] = n
        return n

    def _bubbles(msgs, rid):
        pics = msgimages.ids_by_msg([m["id"] for m in msgs])
        from changri.core.phoneview import text_of
        return [{"id": m["id"], "mine": m["from_role_id"] == rid, "kind": m["kind"], "title": m["title"], "text": text_of(m, rid), "imgs": pics.get(m["id"], []), "sub": m["sub"],
                 "time": time.strftime("%m-%d %H:%M", time.localtime(m["created_ts"]))} for m in msgs]

    @app.route("/p/me/s/<path:sign>")
    def sign_thread(sign: str):
        """署名不是任何角色的匿名短信/礼物：单独一个会话，只能看、不能回（回不到真名上，免得穿帮）。"""
        role, bad = need_login()
        if bad:
            return bad
        from changri.core import phoneview
        msgs = phoneview.sign_messages(role["id"], sign)
        if not msgs:
            abort(404)
        _read(role, f"s:{sign}")
        note = "这是带署名的匿名来信，不知道是谁寄的，不能直接回复。"
        if admin_viewing():                                       # 只有管理员能看到署名背后是谁
            with get_conn() as c:
                who = sorted({c.execute("SELECT name FROM roles WHERE id=?", (m["from_role_id"],)).fetchone()["name"] for m in msgs})
            note += f"（管理员可见：实际是 {'、'.join(who)} 寄的）"
        return page("special_thread.html", role=role, title=sign, items=_bubbles(msgs, role["id"]), mode="thread", note=note, cheers=cheers(role, "msg"))

    @app.route("/p/me/sys/<kind>")
    def sys_thread(kind: str):
        """系统会话：点歌台（点给你的、你点给别人的）、偷盗记录（按身份写的那句话）。"""
        role, bad = need_login()
        if bad:
            return bad
        from changri.core import phoneview
        if kind in ("song", "steal", "torn"):
            _read(role, kind)
        if kind == "song":
            rows, title = phoneview.song_items(role), phoneview.SONG_THREAD
        elif kind == "steal":
            rows, title = phoneview.steal_items(role["id"]), phoneview.STEAL_THREAD
        elif kind == "torn":
            rows, title = phoneview.torn_items(role["id"]), phoneview.TORN_THREAD
        else:
            abort(404)
        items = [{"id": 0, "song_id": r.get("song_id", 0), "mine": r["mine"], "kind": "sms", "title": "", "text": r["text"], "imgs": [], "url": r.get("url", ""),
                  "time": time.strftime("%m-%d %H:%M", time.localtime(r["ts"]))} for r in rows]
        rx = reacts(role, [("song", m["song_id"]) for m in items if m["song_id"]]) if kind == "song" else None
        return page("special_thread.html", role=role, title=title, items=items, mode="thread", note="", rx=rx)

    @app.post("/p/me/alias")
    def alias_create():
        """「新信息」页勾选匿名：写化名、选收件人，开一段匿名对话（对同一个人最多 3 个化名）。"""
        role, bad = need_login()
        if bad:
            return bad
        from changri.core import aliases
        to = request.form.get("to", "")
        why = _gate(role, "化名", request.form.get("alias", ""))
        if why:
            flash(why)
            return redirect(url_for("new_chat"))
        ok, msg, aid = aliases.create(role["id"], int(to) if to.isdigit() else 0, request.form.get("alias", ""))
        if not ok:
            flash(msg)
            return redirect(url_for("new_chat"))
        return redirect(url_for("alias_thread", alias_id=aid))

    @app.route("/p/me/a/<int:alias_id>")
    def alias_thread(alias_id: int):
        role, bad = need_login()
        if bad:
            return bad
        from changri.core import aliases
        a = aliases.get(alias_id)
        who = aliases.side(a, role["id"])
        if not who:
            abort(404)
        _read(role, f"a:{alias_id}")
        return page("special_thread.html", role=role, title=aliases.title_for(a, role["id"]), items=_bubbles(aliases.messages(alias_id, role["id"]), role["id"]),
                    mode="thread", alias=a, alias_side=who, alias_wait=aliases.wait_minutes(a),
                    note=(("你在用化名「%s」和 %s 聊，对方看不到你的真名。" % (a["alias"], a["target_name"])) if who == "owner"
                          else "这是一段匿名对话，对方用的是化名。你回的话会写你的名字。")
                    + (f"（管理员可见：化名「{a['alias']}」是 {a['owner_name']}）" if admin_viewing() else ""))

    @app.post("/p/me/a/<int:alias_id>/send")
    def alias_send(alias_id: int):
        role, bad = need_login()
        if bad:
            return bad
        from changri.core import aliases
        text = request.form.get("text", "")
        why = _gate(role, "匿名短信", text)
        if why:
            flash(why)
            return redirect(url_for("alias_thread", alias_id=alias_id))
        ok, msg = loopbridge.run(aliases.send(role, alias_id, text, _send_fn(), sub_id=_sub_id()))
        if not ok:
            flash(msg)
        else:
            draft_done(f"alias:{alias_id}")
        return redirect(url_for("alias_thread", alias_id=alias_id))

    @app.post("/p/me/a/<int:alias_id>/block")
    def alias_block(alias_id: int):
        """「拉黑并结束 / 解除拉黑」：只作用于这个化名，不牵涉任何真实身份。"""
        role, bad = need_login()
        if bad:
            return bad
        from changri.core import aliases
        ok, msg = aliases.block(role, alias_id, unblock=request.form.get("action") == "unblock")
        flash(msg)
        return redirect(url_for("alias_thread", alias_id=alias_id))

    @app.route("/p/img/<int:img_id>")
    def msg_image(img_id: int):
        """短信里的图：只有收发双方登录后能看。"""
        role, bad = need_login()
        if bad:
            return bad
        row = msgimages.get(img_id)
        if not row or role["id"] not in (row["from_role_id"], row["to_role_id"]):
            abort(404)
        resp = make_response(row["data"])
        resp.headers["Content-Type"] = row["mime"]
        resp.headers["Cache-Control"] = "private, max-age=86400"
        resp.headers["X-Content-Type-Options"] = "nosniff"
        return resp

    @app.route("/p/me/new")
    def new_chat():
        role, bad = need_login()
        if bad:
            return bad
        with get_conn() as c:
            others = c.execute("SELECT id, name FROM roles WHERE id!=? ORDER BY name", (role["id"],)).fetchall()
        gift = request.args.get("gift", "")
        counts = None
        if not gift:                                   # 好友列表顶上的「今天的数量」（和 QQ 里「我的数量」同一份）
            from changri.core.overview import my_counts
            counts = my_counts(role["id"])
        from changri.core import aliases
        return page("new.html", role=role, others=others, gift=gift, mode="new", counts=counts, anon=None if gift or share_viewing() else aliases.overview(role["id"]),
                    day_label=season.day_label() if season.running() else "今天")

    def _keep_msg_draft(to: int, kind: str, gift: str, text: str) -> None:
        """没发出去的短信先放进会话，回到对话页时填回输入框（本机草稿之外再保一份，QQ 浏览器可能不让存本机）。
        会话在 cookie 里，限 4KB，所以截一下。"""
        if text or (kind == "gift" and gift):
            session["msg_draft"] = {"bot": _current_bot(), "to": to, "gift": gift[:30] if kind == "gift" else "", "text": text[:500]}

    @app.post("/p/me/send")
    def send():
        role, bad = need_login()
        if bad:
            return bad
        to = request.form.get("to", "")
        target = phonecodes.role_by_id(int(to)) if to.isdigit() else None
        if not target:
            abort(404)
        kind = "gift" if request.form.get("kind") == "gift" else "sms"
        gift = request.form.get("gift_name", "").strip()
        text = request.form.get("text", "").strip()
        _redirect = redirect(url_for("thread", other=target["id"]))

        def back():
            _keep_msg_draft(target["id"], kind, gift, text)
            return _redirect
        images = []
        up = request.files.get("image")
        if up and up.filename:
            data = up.read(msgimages.max_bytes() + 1)
            why = msgimages.check(data)
            if why:
                flash(why)
                return back()
            images = [data]
        # 暂停通讯、没开季、违禁词在 sendmsg.send 里查（QQ 和小手机同一道闸）
        sign = request.form.get("sign", "").strip() if get_config("allow_custom_sign", "0") == "1" else ""
        try:
            ok, msg = loopbridge.run(sendmsg.send(role, target, kind, gift, text, sign, _send_fn(), images, gift_by_name_ok=True, sub_id=_sub_id(), from_phone=True))
        except Exception as e:  # noqa: BLE001
            ok, msg = False, loopbridge.friendly_error(e, "发送失败")
        flash(msg)
        if not ok:
            return back()
        session.pop("msg_draft", None)
        draft_done(f"msg:{target['id']}")
        if sign and sign != role["name"]:                         # 带匿名的归匿名对话，跳过去才看得到刚发的
            from changri.core import aliases
            hit = next((x for x in aliases.overview(role["id"])["mine"] if x["other"] == target["name"] and aliases.norm(x["alias"]) == aliases.norm(sign)), None)
            if hit:
                return redirect(url_for("alias_thread", alias_id=hit["id"]))
        return _redirect

    @app.post("/p/me/recall")
    def recall():
        role, bad = need_login()
        if bad:
            return bad
        mid = request.form.get("id", "")
        rows = messaging.recallable(role["id"], int(mid)) if mid.isdigit() else messaging.recallable(role["id"])[:1]
        m = rows[0] if rows else None                 # 点了哪条撤哪条；没带编号（菜单里的「撤回刚发的一条」）就撤最近一条
        back = redirect(request.referrer or url_for("inbox"))
        why = messaging.dropped_block(role["id"], msg_id=int(mid) if mid.isdigit() else 0)
        if why:
            flash(why)
            return back
        if not m:
            late = messaging.too_late(role["id"], int(mid) if mid.isdigit() else 0)
            flash(sendmsg.too_late_text(late) if late else "这条撤回不了：只能撤回自己 2 分钟内发出的短信/礼物。")
            return back
        from changri.core.qqsend import RecallTooLate
        try:
            loopbridge.run(sendmsg.recall(m))
        except RecallTooLate:
            flash(sendmsg.too_late_text(m))
            return back
        except Exception as e:  # noqa: BLE001
            if isinstance(e, loopbridge.StillRunning):
                flash(str(e))
            else:
                app.logger.warning("[撤回] 失败：%s", e)
                flash("没撤回成功：机器人可能刚好不在线。过一会儿再试一次；还不行，" + sendmsg.ASK_ADMIN)
            return back
        flash(f"已撤回发给「{m['to_name']}」的{sendmsg.word_of(m)}，今天的次数已返还。")
        return back

    @app.post("/p/me/block")
    def block():
        role, bad = need_login()
        if bad:
            return bad
        other = request.form.get("to", "")
        if not other.isdigit() or int(other) == role["id"] or not phonecodes.role_by_id(int(other)):
            abort(404)
        other = int(other)
        if request.form.get("action") == "unblock":
            ok, msg = blocks.unblock(role["id"], other)
            flash("已解除拉黑。" if ok else (f"还要等 {msg[5:]} 分钟才能解除拉黑。" if msg.startswith("wait:") else "你没有拉黑 TA。"))
        else:
            blocks.block(role["id"], other, request.form.get("silent") == "1")
            flash("已拉黑。TA 发起的短信和礼物都不会送达你。")
        return redirect(url_for("thread", other=other))

    @app.route("/p/me/shop")
    def shop():
        role, bad = need_login()
        if bad:
            return bad
        mine = gifts.unlocked(role["id"]) if gifts.enabled() else []
        for x in mine:
            x["code"] = gifts.code(x["id"])
        steal = None
        if gifts.steal_enabled():
            with get_conn() as c:
                targets = [dict(r) for r in c.execute("SELECT id, name FROM roles WHERE id!=? ORDER BY id", (role["id"],))]
            steal = {"wait": gifts.steal_wait_min(role["id"]), "targets": targets, "log": gifts.steal_log(role["id"], 20)}
        return page("shop.html", role=role, shop_on=gifts.enabled(), total=len(gifts.items()) if gifts.enabled() else 0, mine=mine,
                    album=gifts.received(role["id"]), only=gifts.only_preset(), mode="shop", steal=steal)

    @app.post("/p/me/shop/steal")
    def shop_steal():
        """偷取礼物：和群里「偷礼物 对方名」同一套（core/gifts.steal）；被偷的人个人群收到提醒。"""
        role, bad = need_login()
        if bad:
            return bad
        why = _gate(role, "偷礼物")
        if why:
            flash(why)
            return redirect(url_for("shop"))
        target = request.form.get("target", "")
        ok, text, row = gifts.steal(role["id"], int(target)) if target.isdigit() else (False, "选一个要下手的人。", None)
        flash(text if ok else f"❌ {text}")
        if ok and row:
            note = gifts.steal_text(row, row["victim_id"])
            if note:
                try:
                    loopbridge.run(messaging.push_to_role(row["victim_id"], "🕵️ " + note, _send_fn()), timeout=10)
                except Exception:  # noqa: BLE001 机器人不在线也不影响偷的结果；对方在小手机礼品店的偷盗记录里照样看得到
                    pass
        return redirect(url_for("shop"))

    @app.post("/p/me/shop/visit")
    def shop_visit():
        """逛一逛：和群里发「礼品店」是同一套（随机收进图鉴、冷却）。"""
        role, bad = need_login()
        if bad:
            return bad
        if not gifts.enabled():
            abort(404)
        flash(gifts.visit(role["id"])["text"])
        return redirect(url_for("shop"))

    # ---------- 各功能页面共用的小工具（功能页面本身在 features/<功能>/phone.py） ----------

    def _chat_or_404():
        if not (extensions.is_enabled("phone") and (extensions.is_enabled("chatroom") or extensions.is_enabled("groupchat") or rooms_core.has_kind("前置电话"))):
            abort(404)

    def _ext_or_404(ext_id: str):
        if not extensions.is_enabled(ext_id):
            abort(404)

    def _fmt(ts) -> str:
        return time.strftime("%m-%d %H:%M", time.localtime(ts)) if ts else ""

    app.jinja_env.filters["rel_time_short"] = _fmt

    def _push(role_id: int, text: str) -> bool:
        try:
            ok, _ = loopbridge.run(messaging.push_to_role(role_id, text, _send_fn()))
            return bool(ok)
        except Exception:  # noqa: BLE001
            return False

    def _gate(role, field: str, *texts: str) -> str:
        """发送类入口的闸：暂停通讯、违禁词（档期由各功能自己的规则管，群里同一功能也不看季度）。"""
        if phonegate.comm_paused() or (field in ("匿名短信", "论坛") and phonegate.msg_paused()):
            return phonegate.PAUSE_MSG
        return "内容里有不能发送的词，请改一改再发" if phonegate.blocked_hit(role["name"], field, *texts) else ""

    def _pair(role_id: int) -> dict | None:
        """「发现」「桌面」上的双选：有一轮、TA 参加了才出现；亲友看不到。"""
        from changri.core import pairpick
        return pairpick.state(role_id) if extensions.is_enabled("pairpick") and not share_viewing() else None

    @app.route("/p/me/discover")
    def discover():
        role, bad = need_login()
        if bad:
            return bad
        return page("discover.html", role=role, mode="discover", collecting=len(collect.open_now()), rel_unread=relations.unread_total(role["id"]) if extensions.is_enabled("relations") else 0,
                    on={k: extensions.is_enabled(k) for k in ("lovemail", "wishes", "bottle", "relations", "moments", "masquerade", "games", "chatroom", "groupchat", "song", "precall", "dailyquote", "forum")},
                    pair=_pair(role["id"]),
                    moments_latest=moments.latest() if extensions.is_enabled("moments") else None,
                    masq_on=extensions.is_enabled("masquerade") and masquerade.is_on(),
                    precall_badge=precall.badge(role["id"]) if extensions.is_enabled("precall") else 0)

    @app.route("/p/me/quote")
    def daily_quote():
        """发现页「每日一句」：页面先出来，再由页面里的脚本来取（第一次要去外面拉，可能慢几秒）。"""
        from changri.core import dailyquote
        if not current():
            return jsonify(quotes=[]), 401
        if not dailyquote.enabled():
            return jsonify(quotes=[])
        return jsonify(quotes=dailyquote.today())

    @app.route("/p/me/desktop")
    def desktop():
        """桌面（照老系统）：底栏「桌面」进来，一格一个应用图标——小手机、关系线、邀约、前置电话、戏录、RPG。"""
        role, bad = need_login()
        if bad:
            return bad
        rel_on = extensions.is_enabled("relations") and relations.enabled()
        return page("desktop.html", role=role, mode="desktop", rel_on=rel_on,
                    rel_unread=relations.unread_total(role["id"]) if rel_on else 0,
                    appt_on=extensions.is_enabled("chatroom") or extensions.is_enabled("groupchat"),
                    pair=_pair(role["id"]), precall_on=extensions.is_enabled("precall"),
                    precall_badge=precall.badge(role["id"]) if extensions.is_enabled("precall") else 0)

    # ---------- 时间线、搜索与收藏 ----------

    @app.route("/p/me/timeline")
    def timeline_page():
        role, bad = need_login()
        if bad:
            return bad
        from changri.core import overview
        view = request.args.get("view", "")
        view = view if view in ("counts", "inter", "arc", "stats") else "timeline"
        extra = {}
        if view == "stats":
            from changri.core import mystats
            extra = {"data": mystats.page(role["id"])}
        elif view == "counts":                       # 数量：和 QQ「我的数量」、好友列表顶上同一份
            mine, totals = overview.my_counts(role["id"])
            extra = {"mine": mine, "totals": totals, "day_label": season.day_label() if season.running() else "今天"}
        elif view == "inter":                        # 互动：跟每个人的往来（照老系统）
            extra = {"inter": overview.interactions(role["id"])}
        elif view == "arc":                          # 弧长：和群里「我的弧长」同一份
            from changri.core import arclen
            extra = {"data": arclen.report_data(role["id"])}
        return page("timeline.html", role=role, mode="discover", view=view, days=overview.timeline_days(role["id"]) if view == "timeline" else [], today=season.current_day(),
                    chat_on=extensions.is_enabled("chatroom") or extensions.is_enabled("groupchat"), **extra)

    def _snip(text: str, q: str):
        i = text.lower().find(q.lower())
        a = max(0, i - 14)
        return (("…" if a else "") + text[a:i], text[i:i + len(q)], text[i + len(q):i + len(q) + 28])

    @app.route("/p/me/search")
    def search_page():
        role, bad = need_login()
        if bad:
            return bad
        rid = role["id"]
        q = request.args.get("q", "").strip()[:30]
        groups, favs = [], []
        like = "%" + q.replace("%", "").replace("_", "") + "%"
        with get_conn() as c:
            if q:
                # 功能入口（照老系统 _phone_feature_entries）：标题、搜得到的词、一句说明、页面、要开的扩展（空 = 一直有）
                feats = [
                    ("朋友圈", "发朋友圈 动态 评论 点赞", "看大家发的、发一条", ("moments_feed", {}), "moments"),
                    ("心动信箱", "写信 心动信 匿名信 收到的 寄出的", "写信、看收到的信", ("lovemail_page", {}), "lovemail"),
                    ("点歌台", "点歌 音乐 网易云 qq音乐 歌", "点一首歌", ("songs_page", {}), "song"),
                    ("邀约", f"邀约 电话 私约 约会 打电话 发起 踩点 聊天室 多人群聊 {tr('电话')} {tr('约会')} {tr('踩点')} {chat_name()}", f"发起{tr('约会')}、{tr('电话')}、{tr('踩点')}", ("appoint_page", {}), "chatroom"),
                    (tr("心愿"), f"挂心愿 摘心愿 悬赏 许愿 心愿墙 {tr('心愿')}", f"看{tr('心愿')}墙、挂、摘、撤", ("wishes_page", {}), "wishes"),
                    ("关系线", "关系线 拉线 补充内容 交流 重要时间点 确认", "和某人的交流、补充内容、时间点", ("rel_page", {}), "relations"),
                    ("公知", "公知 公开资料 提交公知", "看大家提交的公知", ("rel_page", {"tab": "gongzhi"}), "relations"),
                    ("漂流瓶", "扔瓶子 瓶子 匿名 纸条", "扔一个、回信", ("bottle_page", {}), "bottle"),
                    ("我的匿名", "我的匿名 匿名 化名 署名 匿名短信", "匿名找过你的、你在用的匿名", ("new_chat", {}), ""),
                    ("论坛", "论坛 发帖 回帖 帖子 楼层 点赞 点踩", "看帖、发帖、回帖", ("forum_page", {}), "forum"),
                    ("前置电话", "前置电话 滑卡 选人 配对 资料 交友 电话", "填资料、翻资料卡选人", ("precall_page", {}), "precall"),
                    ("双选", "双选 互选 选人 配对 最后一晚", "悄悄选人，互相选了才算配成", ("pairpick_phone", {}), "pairpick"),
                    ("匿名舞会", "舞会 面具 蒙面 匿名 跳舞 邀请", "戴上面具聊天、邀请跳舞", ("masq_page", {}), "masquerade"),
                    ("戏录", "戏录 复盘 往期 场次 回看 查看复盘", "看往期场次正文", ("archive_page", {}), ""),
                    ("小游戏", "游戏 2048 贪吃蛇 打地鼠 合成大西瓜 跳一跳 排行榜 排行", "几个小游戏和排行榜", ("games_page", {}), "games"),
                    ("礼品店", "礼物 货架 图鉴 收藏 礼品 逛一逛", "逛货架、看图鉴", ("shop", {}), "giftshop"),
                    ("背包与属性", "背包 属性 道具 装备 角色 金币", "只读的背包和属性", ("char_page", {}), "rpg"),
                    ("抽卡", "抽取 抽卡 卡池 池子 抽奖", "在背包里抽取", ("char_page", {"view": "draw"}), "gacha"),
                    ("时间线与统计", "时间线 日程 数量 弧长 字数 互动 统计 本场统计", "日程、数量、互动、弧长", ("timeline_page", {}), ""),
                    ("我的待回", "待回 回复 催 超时", "还没回的场次、信和关系线", ("todo_page", {}), ""),
                    ("公开播报", "播报 公告 广播 全员今天", "大家能看到的播报", ("public_page", {}), ""),
                    ("本机收藏", "收藏 星标 ☆", "对话里收藏的消息", ("search_page", {}), ""),
                    ("头像与外观", "头像 外观 主题 主题色 字号 深色 换肤 微信名 备注", "换头像、主题、字号", ("profile", {}), ""),
                    ("使用指南", "帮助 怎么用 指南 说明", "各功能在哪里用", ("guide", {}), ""),
                ]
                ql = q.lower()

                def feat_on(ext: str) -> bool:
                    if not ext:
                        return True
                    if ext == "chatroom":
                        return extensions.is_enabled("chatroom") or extensions.is_enabled("groupchat")
                    if ext == "precall":
                        return extensions.is_enabled("phone") and extensions.is_enabled("precall")
                    return extensions.is_enabled(ext)
                hit = [{"title": t, "sub": sub, "url": url_for(ep, **kw)} for t, words, sub, (ep, kw), ext in feats
                       if (ql in t.lower() or ql in words.lower()) and feat_on(ext)]
                if hit:
                    groups.append({"label": "功能", "items": hit})
                ppl = c.execute("SELECT id, name FROM roles WHERE id!=? AND name LIKE ? ORDER BY name LIMIT 8", (rid, like)).fetchall()
                if ppl:
                    groups.append({"label": "好友列表", "items": [{"title": r["name"], "sub": "点击开始对话", "url": url_for("thread", other=r["id"])} for r in ppl]})
                from changri.core import phoneview
                from changri.core.messaging import not_received_sql
                # 发件人搜的是自己原本写的、挂在原本发给的人名下（混乱短信改过的字和误投只给收件人看）；收件人没真收到的不搜
                rows = c.execute("SELECT m.*, f.name AS fname, t.name AS tname FROM messages m JOIN roles f ON f.id=m.from_role_id "
                                 "JOIN roles t ON t.id=CASE WHEN m.from_role_id=?1 THEN COALESCE(NULLIF(m.orig_to, 0), m.to_role_id) ELSE m.to_role_id END "
                                 f"WHERE (m.from_role_id=?1 OR (m.to_role_id=?1 AND {not_received_sql('m.')})) AND m.alias_id IS NULL AND NOT (m.orig_alias!=0 AND m.from_role_id=?1) AND m.error!='已撤回' "
                                 "AND (CASE WHEN m.from_role_id=?1 THEN COALESCE(m.orig_content, m.content) ELSE m.content END LIKE ?2 OR m.title LIKE ?2) ORDER BY m.id DESC LIMIT 12",
                                 (rid, like)).fetchall()
                if rows:
                    items = []
                    for m in rows:
                        other = m["tname"] if m["from_role_id"] == rid else m["fname"]
                        oid = c.execute("SELECT id FROM roles WHERE name=?", (other,)).fetchone()
                        body = ((m["title"] + " ") if m["kind"] == "gift" else "") + (phoneview.text_of(m, rid) or "")
                        pre, hit_, post = _snip(body, q) if q.lower() in body.lower() else ("", body[:20], "")
                        items.append({"title": other, "sub": ("我" if m["from_role_id"] == rid else other) + " · " + _fmt(m["created_ts"]), "pre": pre, "hit": hit_, "post": post,
                                      "url": url_for("thread", other=oid["id"]) + f"#m{m['id']}" if oid else ""})
                    groups.append({"label": "短信和礼物", "items": items})
                if extensions.is_enabled("lovemail"):               # 心动信：我寄出的（写收件人）和已经送到我这里的（匿名）
                    lms = c.execute("SELECT l.content, l.created_ts, l.from_role_id, t.name AS tname FROM lovemails l JOIN roles t ON t.id=l.to_role_id "
                                    "WHERE (l.from_role_id=?1 OR (l.to_role_id=?1 AND l.status='sent')) AND l.content LIKE ?2 ORDER BY l.id DESC LIMIT 8",
                                    (rid, like)).fetchall()
                    if lms:
                        groups.append({"label": "心动信", "items": [
                            dict(zip(("title", "sub", "pre", "hit", "post", "url"),
                                     ("寄给 " + r["tname"] if r["from_role_id"] == rid else "匿名来信", _fmt(r["created_ts"]), *_snip(r["content"], q), url_for("lovemail_page"))))
                            for r in lms]})
                if extensions.is_enabled("moments"):
                    ms = c.execute("SELECT m.id, m.content, m.created_ts, r.name FROM moments m JOIN roles r ON r.id=m.role_id WHERE m.deleted=0 AND m.content LIKE ? ORDER BY m.id DESC LIMIT 8", (like,)).fetchall()
                    if ms:
                        groups.append({"label": "朋友圈", "items": [dict(zip(("title", "sub", "pre", "hit", "post", "url"), (r["name"], _fmt(r["created_ts"]), *_snip(r["content"], q), url_for("moments_feed")))) for r in ms]})
            else:
                from changri.core import phoneview
                for m in c.execute("SELECT m.*, f.name AS fname, t.name AS tname FROM phone_favs v JOIN messages m ON m.id=v.message_id "
                                   "JOIN roles f ON f.id=m.from_role_id JOIN roles t ON t.id=CASE WHEN m.from_role_id=?1 THEN COALESCE(NULLIF(m.orig_to, 0), m.to_role_id) ELSE m.to_role_id END "
                                   "WHERE v.role_id=?1 AND m.error!='已撤回' AND m.alias_id IS NULL AND NOT (m.orig_alias!=0 AND m.from_role_id=?1) ORDER BY v.created_ts DESC LIMIT 100", (rid,)):
                    other_id = (m["orig_to"] or m["to_role_id"]) if m["from_role_id"] == rid else m["from_role_id"]
                    favs.append({"id": m["id"], "who": "我" if m["from_role_id"] == rid else m["fname"], "with": m["tname"] if m["from_role_id"] == rid else m["fname"],
                                 "text": ("［礼物］" + m["title"] + " " if m["kind"] == "gift" else "") + (phoneview.text_of(m, rid) or ""), "time": _fmt(m["created_ts"]), "url": url_for("thread", other=other_id) + f"#m{m['id']}"})
        return page("search.html", role=role, mode="discover", q=q, groups=groups, favs=favs)

    @app.post("/p/me/fav")
    def fav_toggle():
        role, bad = need_login()
        if bad:
            return bad
        mid = request.form.get("id", type=int) or 0
        with get_conn() as c:
            m = c.execute("SELECT from_role_id, to_role_id FROM messages WHERE id=?", (mid,)).fetchone()
            if not m or role["id"] not in (m["from_role_id"], m["to_role_id"]):
                abort(404)
            on = c.execute("DELETE FROM phone_favs WHERE role_id=? AND message_id=?", (role["id"], mid)).rowcount == 0
            if on:
                c.execute("INSERT INTO phone_favs(role_id, message_id, created_ts) VALUES(?,?,?)", (role["id"], mid, int(time.time())))
        if request.headers.get("X-Requested-With"):          # 对话页的星星：不刷新页面，输入框里写了一半的字不受影响
            return jsonify(ok=True, fav=on)
        nxt = request.form.get("next", "")
        return redirect(nxt if nxt.startswith("/p/me/") else url_for("search_page"))

    # ---------- 待办与个人页 ----------

    @app.route("/p/me/todo")
    def todo_page():
        role, bad = need_login()
        if bad:
            return bad
        from changri.core import overview
        try:
            linger = loopbridge.run(overview.lingering(role), timeout=8)   # 问 QQ 小号群成员要回到机器人的事件循环里跑；最多等 8 秒
        except Exception:  # noqa: BLE001 机器人没起来（只开了网页）时就不列「还没退的群」
            linger = []
        from changri.core import pending as pending_core
        off = pending_core.dismissed(role["id"])
        entries = overview.todo_rows(role, linger)
        return page("todo.html", role=role, mode="discover", chat_on=extensions.is_enabled("chatroom") or extensions.is_enabled("groupchat"), items=[e for e in entries if e[0] not in off],
                    folded=[e for e in entries if e[0] in off])

    @app.post("/p/me/todo/dismiss")
    def todo_dismiss():
        """「暂不提醒 / 恢复提醒」：只影响小手机上的提醒，不算已回复；群里「我的待回」照旧列出（照老系统）。"""
        role, bad = need_login()
        if bad:
            return bad
        from changri.core import pending as pending_core
        key = request.form.get("key", "").strip()
        if key:
            pending_core.set_dismissed(role["id"], key, request.form.get("action") != "restore")
        return redirect(url_for("todo_page"))

    @app.route("/p/me/profile")
    def profile():
        role, bad = need_login()
        if bad:
            return bad
        return page("profile.html", role=role, mode="profile", season=season.running(), https=get_config("phone_https", "0") == "1",
                    my_nick=profiles.nick_map().get(role["name"], ""), nick_max=profiles.NICK_MAX,
                    in_app="ChangriTeamApp/" in request.headers.get("User-Agent", ""), share_link=share_url(role["id"]) if not readonly() else "", **_fan_box(role))

    def _fan_box(role) -> dict:
        if readonly():
            return {}
        from changri.core import phonefans, phoneshare
        code = phoneshare.code(role["id"])
        return {"share_code": code, "fans_shared": phoneshare.shared(role["id"]), "fan_sum": phonefans.summary(role["id"]),
                "fans": [{**f, "code": code + f["suffix"], "last": _fmt(f["last_ts"])} for f in phonefans.fans(role["id"])]}

    # ---------- 房间小工具（邀约、戏录、前置电话共用） ----------

    def _room_row(r) -> dict:
        from changri.core.overview import slot_text
        return {"id": r["id"], "kind": r["kind"], "sub": r["sub"], "slot": slot_text(r), "who": "、".join(m["name"] for m in rooms_core.members(r["id"])),
                "web": not r["pool_id"] and r["status"] == "open", "grp": rooms_core.group_info(r), "gid": rooms_core.real_gid(r)}

    # ---------- 管理员手机：设置平台发一枚一次性令牌进来，不另设密码；能切到任意角色、看所有房间的戏录、开关暂停通讯 ----------

    def _admin_cookie() -> str:
        return _cookie().replace("phone_auth", "phone_admin")

    def is_admin() -> bool:
        raw = request.cookies.get(_admin_cookie(), "")
        try:
            ts, sig = raw.split(".")
            ts = int(ts)
        except ValueError:
            return False
        return hmac.compare_digest(sig, _sign(app.secret_key, 0, "admin", ts)) and time.time() - ts < 12 * 3600

    def _admin_or_404():
        if not is_admin():
            abort(404)

    @app.route("/p/admin/enter/<tok>")
    def admin_enter(tok):
        key = f"phone_admin:{tok}"
        raw = get_config(key, "")
        set_config(key, "")
        try:
            until = int(raw)
        except ValueError:
            abort(404)
        if time.time() > until:
            abort(404)
        ts = int(time.time())
        resp = redirect(url_for("admin_home"))
        resp.set_cookie(_admin_cookie(), f"{ts}.{_sign(app.secret_key, 0, 'admin', ts)}", max_age=12 * 3600, path="/p", httponly=True,
                        samesite="Lax", secure=get_config("phone_https", "0") == "1")
        return resp

    @app.route("/p/admin")
    def admin_home():
        _admin_or_404()
        with get_conn() as c:
            rs = c.execute("SELECT id, name FROM roles ORDER BY name").fetchall()
            n_open = c.execute("SELECT COUNT(*) FROM rooms WHERE status='open'").fetchone()[0]
        return page("admin_home.html", mode="discover", roles=rs, paused=get_config("phone_paused", "0") == "1", n_open=n_open)

    @app.route("/p/admin/pause", methods=["POST"])
    def admin_pause():
        _admin_or_404()
        set_config("phone_paused", "0" if get_config("phone_paused", "0") == "1" else "1")
        return redirect(url_for("admin_home"))

    @app.route("/p/admin/as/<int:rid>", methods=["POST"])
    def admin_as(rid):
        _admin_or_404()
        role = phonecodes.role_by_id(rid)
        if not role:
            abort(404)
        code = phonecodes.code_for_role(rid)
        ts = int(time.time())
        resp = redirect(url_for("inbox"))
        resp.set_cookie(_cookie(), f"{rid}.{code}.{ts}.{_sign(app.secret_key, rid, code, ts)}", max_age=MAX_AGE, path="/p", httponly=True,
                        samesite="Lax", secure=get_config("phone_https", "0") == "1")
        resp.set_cookie(AS_COOKIE, "1", max_age=MAX_AGE, path="/p", httponly=True, samesite="Lax", secure=get_config("phone_https", "0") == "1")   # 只读代看
        return resp

    # ---------- 管理员手机 · 违禁词：加词、停用、恢复（小手机和 QQ 发短信共用，改了马上生效） ----------

    @app.route("/p/admin/words")
    def admin_words():
        _admin_or_404()
        return page("admin_words.html", mode="discover", w=phonegate.word_lists(), locked=phonegate.LOCKED)

    @app.post("/p/admin/words/add")
    def admin_words_add():
        _admin_or_404()
        ok, bad = phonegate.add_words(request.form.get("words", "")[:4000])
        flash("；".join(x for x in (f"加了 {len(ok)} 个：" + "、".join(ok[:12]) if ok else "", "没加：" + "、".join(bad[:8]) if bad else "") if x) or "写上要加的词")
        return redirect(url_for("admin_words"))

    @app.post("/p/admin/words/set")
    def admin_words_set():
        _admin_or_404()
        w, on = request.form.get("word", ""), request.form.get("on") == "1"
        flash(phonegate.toggle_word(w, on) or (f"「{w}」恢复拦截了" if on else f"「{w}」不再拦了"))
        return redirect(url_for("admin_words"))

    # ---------- 管理员手机 · 商城：上架、改价、下架（跟设置平台「物品与商城」同一份） ----------

    @app.route("/p/admin/shop")
    def admin_shop():
        _admin_or_404()
        its = rpg.items()
        listed = {x["item_code"] for x in rpg.listings()}
        return page("admin_shop.html", mode="discover", listings=rpg.listings(), currencies=[x for x in its if x["kind"] == "currency"],
                    unlisted=[x for x in its if x["kind"] != "currency" and x["code"] not in listed])

    @app.post("/p/admin/shop/save")
    def admin_shop_save():
        _admin_or_404()
        f = request.form
        ok, msg = rpg.set_listing(f.get("item", ""), f.get("price", ""), f.get("currency", ""))
        flash(("已保存：" + (rpg.find_item(f.get("item", "")) or {"name": ""})["name"]) if ok else msg)
        return redirect(url_for("admin_shop"))

    @app.post("/p/admin/shop/off")
    def admin_shop_off():
        _admin_or_404()
        flash("已下架" if rpg.unlist(request.form.get("item", "")) else "这件本来就没上架")
        return redirect(url_for("admin_shop"))

    @app.route("/p/admin/rooms")
    def admin_rooms():
        _admin_or_404()
        from changri.core import roomlog
        items = roomlog.archive_all()
        for x in items:
            x["who"] = "、".join(m["name"] for m in rooms_core.members(x["id"]))
        items.sort(key=lambda x: x["status"] != "open")
        return page("archive.html", mode="discover", items=items, admin=True)

    @app.route("/p/admin/rooms/<int:rid>")
    def admin_room_view(rid):
        _admin_or_404()
        r = rooms_core.get(rid)
        if not r:
            abort(404)
        return ctx.archive_render(r, None)          # 戏录页的渲染，在 features/archive/phone.py 里挂到 ctx 上

    @app.post("/p/admin/msg/<int:mid>/delete")
    def admin_msg_delete(mid):
        """管理员删短信/礼物（照老系统）：在只读代看的对话里点「删除」。"""
        _admin_or_404()
        flash("已删除这条，小手机里都看不到了。对方 QQ 群里那条要在那个群里长按它、点「撤回」（你得是那个群的群主或管理员）。" if messaging.admin_delete(mid) else "没有这条。")
        return redirect(request.referrer or url_for("admin_home"))

    @app.post("/p/admin/song/<int:sid>/delete")
    def admin_song_delete(sid):
        _admin_or_404()
        song_core.delete(sid)
        flash("已删除这条点歌。")
        return redirect(request.referrer or url_for("admin_home"))

    @app.route("/p/admin/logout", methods=["POST"])
    def admin_logout():
        resp = redirect(url_for("entry"))
        resp.delete_cookie(_admin_cookie(), path="/p")
        return resp


    def _room_for(role, rid):
        r = rooms_core.get(rid)
        if not r or not rooms_core.is_member(rid, role["id"]):
            abort(404)
        return r

    # ---------- JSON 回应（朋友圈、匿名舞会、小游戏、聊天室共用） ----------

    def _mjson(ok: bool, msg: str = "", **extra):
        return jsonify(ok=ok, msg=msg, **extra), (200 if ok else 400)

    @app.route("/p/me/public")
    def public_page():
        role, bad = need_login()
        if bad:
            return bad
        from changri.core import overview          # 顶上「全员今天」统计条（照老系统的公开播报 ticker）
        _mine, totals = overview.my_counts(role["id"])
        items = publicfeed.recent()
        return page("public.html", role=role, items=items, mode="public", totals=totals,
                    rx=reacts(role, [("song" if it["kind"] == "song" else "pub", it["id"]) for it in items]),
                    day_label=season.day_label() if season.running() else "今天")

    @app.post("/p/me/nickname")
    def set_nickname():
        role, bad = need_login()
        if bad:
            return bad
        nick = request.form.get("nick", "").strip()
        why = _gate(role, "微信名", nick) if nick else ""
        if why:
            flash(why)
        else:
            flash(profiles.set_nick(role["id"], nick)[1])
        return redirect(url_for("profile"))

    @app.post("/p/me/remark")
    def set_remark():
        role, bad = need_login()
        if bad:
            return bad
        tid = request.form.get("target", "")
        text = request.form.get("remark", "").strip()
        why = _gate(role, "备注", text) if text else ""
        if why or not tid.isdigit():
            flash(why or "找不到这个人")
            return redirect(url_for("inbox"))
        flash(profiles.set_remark(role["id"], int(tid), text)[1])
        return redirect(url_for("thread", other=int(tid)))

    @app.post("/p/me/avatar")
    def avatar_upload():
        role, bad = need_login()
        if bad:
            return jsonify(ok=False, msg="手机登录已失效"), 401
        f = request.files.get("avatar")
        ok, msg, v = profiles.set_avatar(role["id"], f.read(profiles.MAX_UPLOAD + 1) if f else b"")
        return jsonify(ok=ok, msg=msg, v=v)

    @app.post("/p/me/avatar/delete")
    def avatar_delete():
        role, bad = need_login()
        if bad:
            return jsonify(ok=False, msg="手机登录已失效"), 401
        profiles.remove_avatar(role["id"])
        return jsonify(ok=True, msg="已换回名字头像")

    @app.route("/p/me/avatar/<name>")
    def avatar_image(name: str):
        role, bad = need_login()
        if bad:
            abort(404)
        data = profiles.avatar_data(name)
        if not data:
            abort(404)
        resp = make_response(data)
        resp.headers["Content-Type"] = "image/jpeg"
        return resp

    @app.route("/p/me/skin", methods=["POST"])
    def set_skin():
        role, bad = need_login()
        if bad:
            return bad
        pick = request.form.get("skin", "")
        resp = redirect(url_for("profile"))
        if pick in PHONE_THEMES or (pick == "team" and team_theme(request.headers.get("User-Agent", ""))):
            resp.set_cookie(SKIN_COOKIE, pick, max_age=365 * 86400, path="/p", samesite="Lax")
        elif team_theme(request.headers.get("User-Agent", "")):      # App 里默认是专属配色，「跟随本季」要记下来
            resp.set_cookie(SKIN_COOKIE, "season", max_age=365 * 86400, path="/p", samesite="Lax")
        else:
            resp.delete_cookie(SKIN_COOKIE, path="/p")
        return resp

    @app.route("/p/guide")
    def guide():
        return page("guide.html", mode="guide")

    # ---------- 提醒：网页推送（照老系统；通知里不写发信人和正文）。苹果手机要「添加到主屏幕」后从图标打开才能收；地址全用相对路径，跟着机器人自己的公网地址走 ----------

    SW_JS = """
self.addEventListener('install', function () { self.skipWaiting(); });
self.addEventListener('activate', function (e) { e.waitUntil(self.clients.claim()); });
self.addEventListener('push', function (e) {
  var d = {};
  try { d = e.data ? e.data.json() : {}; } catch (_) {}
  e.waitUntil(self.registration.showNotification(d.title || '小手机', {
    body: d.body || '你有新消息', tag: d.tag || 'phone-msg', renotify: true,
    icon: '/p/icon-192.png', badge: '/p/badge-96.png', data: { url: d.url || '/p/me' }
  }));
});
self.addEventListener('notificationclick', function (e) {
  e.notification.close();
  var url = (e.notification.data && e.notification.data.url) || '/p/me';
  e.waitUntil(self.clients.matchAll({ type: 'window', includeUncontrolled: true }).then(function (list) {
    for (var i = 0; i < list.length; i++) {
      if (list[i].url.indexOf('/p/') !== -1 && 'focus' in list[i]) { list[i].navigate(url); return list[i].focus(); }
    }
    return self.clients.openWindow(url);
  }));
});
"""

    @app.route("/p/sw.js")
    def sw_js():
        resp = make_response(SW_JS)
        resp.headers["Content-Type"] = "text/javascript; charset=utf-8"
        resp.headers["Service-Worker-Allowed"] = "/p/"
        return resp

    @app.route("/p/badge-96.png")
    def badge_png():
        from flask import send_from_directory
        return send_from_directory(HERE / "static" / "themes" / "phone-icons", "badge-96.png")

    @app.get("/p/push/key")
    def push_key():
        if not current():
            return jsonify(ok=False), 401
        from changri.core import webpush
        return jsonify(ok=True, key=webpush.public_key())

    @app.post("/p/push/subscribe")
    def push_subscribe():
        role = current()
        if not role:
            return jsonify(ok=False, msg="手机登录已失效"), 401
        from changri.core import webpush
        f = request.form
        ok, msg = webpush.subscribe(role["id"], f.get("endpoint", ""), f.get("p256dh", ""), f.get("auth", ""))
        return _mjson(ok, msg)

    @app.post("/p/push/unsubscribe")
    def push_unsubscribe():
        role = current()
        if not role:
            return jsonify(ok=False, msg="手机登录已失效"), 401
        from changri.core import webpush
        webpush.unsubscribe(role["id"], request.form.get("endpoint", ""))
        return _mjson(True, "已关闭")

    _push_test_last: dict[int, float] = {}

    @app.post("/p/push/test")
    def push_test():
        role = current()
        if not role:
            return jsonify(ok=False, msg="手机登录已失效"), 401
        from changri.core import webpush
        if time.time() - _push_test_last.get(role["id"], 0) < 10:
            return _mjson(False, "刚试过，等几秒再点")
        _push_test_last[role["id"]] = time.time()
        subs = webpush.subs_of(role["id"])
        if not subs:
            return _mjson(False, "这台设备还没开启提醒")
        ok = sum(1 for s in subs if webpush.send(s, {"title": _skin()["words"]["brand"], "body": "测试通知：能看到这条，说明提醒已经通了", "url": request.script_root + "/p/me", "tag": "phone-test"}))
        return _mjson(bool(ok), "已发出，几秒内应该会弹出" if ok else "发送失败，稍后再试")

    @app.route("/p/manifest.json")
    def manifest():
        return jsonify({"name": _skin()["words"]["brand"], "short_name": "小手机", "start_url": request.script_root + "/p/me", "scope": request.script_root + "/p/", "display": "standalone",
                        "background_color": "#ffffff", "theme_color": "#ffffff",
                        "icons": [{"src": "/p/icon-192.png", "sizes": "192x192", "type": "image/png"}, {"src": "/p/icon-512.png", "sizes": "512x512", "type": "image/png"}]})

    @app.route("/p/icon-<int:size>.png")
    def icon(size: int):
        from flask import send_from_directory
        if size not in (180, 192, 512):
            abort(404)
        return send_from_directory(HERE / "static" / "themes" / "phone-icons", f"icon-{size}.png")

    @app.route("/l/<token>")
    def trpg_log_share(token):
        """跑团 log 的只读分享页：不用登录，token 是长随机串；只有 /log end 或 /log get 公开过的才能打开。"""
        log = trpglog.by_token(token)
        if not log:
            abort(404)
        st = trpglog.stats(log["id"])
        resp = make_response(trpgrender.render_html(log, trpglog.lines(log["id"]), download_url=url_for("trpg_log_zip", token=token),
                                                    stats=st, highlights=trpglog.highlights(st)))
        resp.headers["Cache-Control"] = "no-store"
        resp.headers["Referrer-Policy"] = "no-referrer"
        resp.headers["X-Robots-Tag"] = "noindex"
        resp.headers["Content-Security-Policy"] = "default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; base-uri 'none'"
        return resp

    @app.route("/l/<token>/zip")
    def trpg_log_zip(token):
        from urllib.parse import quote
        log = trpglog.by_token(token)
        if not log:
            abort(404)
        data, fname, mime = trpgexport.build(log, "zip")
        resp = make_response(data)
        resp.headers["Content-Type"] = mime
        resp.headers["Content-Disposition"] = f"attachment; filename*=UTF-8''{quote(fname)}"
        return resp

    @app.route("/p/health")
    def health():
        return "ok"

    ctx = SimpleNamespace(cheers=cheers, media_url=media_url, _chat_or_404=_chat_or_404, _csrf=_csrf, _ext_or_404=_ext_or_404, _fmt=_fmt, _gate=_gate, _mjson=_mjson, _push=_push, _room_for=_room_for, _room_row=_room_row, _send_fn=_send_fn, current=current, draft_done=draft_done, need_login=need_login, page=page, is_admin=readonly, share_viewing=share_viewing)
    from changri.features import registry
    for mod in registry.phone_pages():          # 各功能自己的小手机页面：features/<功能>/phone.py
        importlib.import_module(mod).register(app, ctx)

    return app
