"""设置平台 · 手机 App。逻辑在 core/appstatus.py。"""
from urllib.parse import quote

from flask import abort, flash, jsonify, make_response, redirect, render_template, request, session, url_for
from markupsafe import Markup

from changri.admin.remote import LOCAL
from changri.core import adminpush, appstatus, httpsproxy, phonedoor, qr, webusers
from changri.core.db import get_config

IN_APP = "ChangriAdminApp/"
PHONE_UA = (IN_APP, "iPhone", "Android")             # 手机上用手机版式，电脑上带左侧菜单
SITE = "https://system.changri.work/admin-app/"
LOCAL_HOSTS = ("localhost", "127.0.0.1", "[::1]")


def _address() -> tuple[str, bool]:
    """(手机上该填的地址, 是不是猜的)。在服务器本机打开的后台，地址换成公网 IP。"""
    host = request.host
    name = host.rsplit(":", 1)[0] if not host.endswith("]") else host
    if name not in LOCAL_HOSTS:
        return f"{request.scheme}://{host}", False
    if httpsproxy.active() and httpsproxy.subject():                # 开了 HTTPS：码里直接给加密的地址
        return f"https://{httpsproxy.subject()}:{httpsproxy.ADMIN_HTTPS_PORT}", False
    from changri import config
    from changri.admin.common import _public_ip_cached
    ip = _public_ip_cached()
    return (f"http://{ip}:{config.admin_port()}", True) if ip else ("", True)


def register(app, login_required):
    def me():
        return webusers.get_user(session["uid"])

    @app.route("/app")
    @login_required
    def app_page():
        addr, guessed = _address()
        local = request.remote_addr in LOCAL                 # 认手机的码只有在服务器本机（或隧道）打开才出
        in_app = IN_APP in request.headers.get("User-Agent", "")
        code = phonedoor.new_code(me()) if local and not in_app and addr else ""
        # 装了 App 的扫 = 加这台服务器；没装的用相机扫 = 打开下载页。# 后面的不会发给官网
        link = f"{SITE}#u={quote(addr, safe='')}" + (f"&c={code}" if code else "") if addr else ""
        resp = make_response(render_template("adminapp.html" if any(x in request.headers.get("User-Agent", "") for x in PHONE_UA) else "adminapp_web.html", addr=addr, guessed=guessed, qr=Markup(qr.svg(link, "用「长日后台」App 扫这个码添加")) if link else "",
                               in_app=in_app, site=SITE, trust=bool(code), gate=get_config("remote_admin_enabled", "0") == "1", ttl=phonedoor.CODE_TTL, phone=request.args.get("phone", "")[:30], auto=request.args.get("go") == "1", devices=appstatus.devices(me()), pushes=adminpush.listing(me()), plain=request.scheme != "https", https_on=httpsproxy.active()))
        resp.headers["Cache-Control"] = "no-store"
        return resp

    @app.post("/app/push/<int:pid>/delete")
    @login_required
    def app_push_del(pid):
        if not adminpush.remove(session["uid"], pid):
            abort(404)
        flash("删掉了，不再往那台发")
        return redirect(url_for("app_page"))

    @app.post("/app/pair")
    @login_required
    def app_pair():
        """在 App 里点「允许这台手机」：发一个只读凭证，页面用 App 自己的链接交给它。别的浏览器里点没有用，不发。"""
        if IN_APP not in request.headers.get("User-Agent", ""):
            flash("这一步要在「长日后台」App 里点。", "error")
            return redirect(url_for("app_page"))
        resp = make_response(render_template("adminapp_paired.html", token=appstatus.issue(me(), request.form.get("phone", ""))))
        resp.headers["Cache-Control"] = "no-store"
        resp.headers["Referrer-Policy"] = "no-referrer"
        return resp

    @app.post("/app/<int:token_id>/revoke")
    @login_required
    def app_revoke(token_id):
        if not appstatus.revoke(session["uid"], token_id):
            abort(404)
        flash("已收回，那台手机要重新认、重新允许")
        return redirect(url_for("app_page"))

    @app.post("/app/sign-out")
    @login_required
    def app_signout():
        """手机丢了：这个账号在所有手机 App 里的登录和提醒都作废。网页端的登录不受影响。"""
        ver = webusers.sign_out_everywhere(session["uid"])
        if "ver" in session:
            session["ver"] = ver
        flash("其他手机都退出了")
        return redirect(url_for("app_page"))

    @app.route("/app/status")
    def app_status():
        """App 定时来问的。只认凭证，不认登录 cookie。"""
        auth = request.headers.get("Authorization", "")
        user = appstatus.user_for(auth[7:] if auth.startswith("Bearer ") else "")
        if not user:
            resp = jsonify(error="unauthorized")
            resp.status_code = 401
        else:
            resp = jsonify(appstatus.for_user(appstatus.status(), user))
        resp.headers["Cache-Control"] = "no-store"
        return resp
