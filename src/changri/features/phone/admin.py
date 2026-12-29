"""设置平台 · 小手机。由 changri.admin.create_app 调用 register(app, login_required) 挂上路由（路由名不变，模板里的 url_for 照常用）。"""
import json
import time
from flask import abort, flash, session, redirect, render_template, request, url_for
from changri.core import extensions as ext_core, netcheck, outage, phonecodes, roles as roles_core
from changri.core import phonebgm as _bgm, seasonphone
from changri.core.db import current_bot, get_config, set_config


def _sync_ext(on: bool) -> None:
    """「扩展」页的小手机卡片跟着这里变（两边是同一个开关：这个机器人的 phone_enabled）。"""
    if ext_core.is_enabled("phone") != on:
        ext_core.set_enabled("phone", on)


def _apply_port(port, base):
    from changri.core import phoneserver
    from changri.core.db import list_bot_ids
    old = get_config(phoneserver.PORT_KEY, "")
    if old == str(int(port)):
        return base
    shared = bool(seasonphone.keys() or len(list_bot_ids(False)) > 1)
    if shared:
        if not session.get("owner") or request.form.get("_shared") != "yes":
            abort(403)
        if request.form.get("_port_before") != old:
            flash("其他人刚改过连接设置，请刷新后再试。", "error")
            return None
    try:
        if shared:
            phoneserver.set_port(int(port), expected=old)
        else:
            phoneserver.set_port(int(port))
    except Exception:
        flash("有些季度的网址没能一起保存，请核对小手机连接设置后再试。", "error")
        return None
    return phoneserver.retarget(base, int(port)) if old else base


def register(app, login_required):
    @app.route("/phone")
    @login_required
    def phone_page():
        from changri.phone.themes import PHONE_COPY, PHONE_THEMES
        from changri import config as _config
        from changri.core import phoneserver
        port = phoneserver.port() if get_config(phoneserver.PORT_KEY, "") or phoneserver.phone_bots() else phoneserver.suggest_port()   # 所有机器人共用；第一次开：建议一个没被占的
        try:
            last = json.loads(get_config("phone_net_last", "") or "null")
        except ValueError:
            last = None
        try:
            theme = json.loads(get_config("phone_theme_config", "") or "{}")
        except ValueError:
            theme = {}
        return render_template("phone.html", saved_port=get_config(phoneserver.PORT_KEY, ""), port=port, admin_port=_config.admin_port(), lights=netcheck.lights(port, last), last=last, codes=phonecodes.listing(),
                               base=get_config("phone_base_url", ""), enabled=get_config("phone_enabled", "0") == "1",
                               paused=get_config("phone_paused", "0") == "1",
                               stuck=bool(phoneserver.phone_bots()) and not phoneserver.running(),   # 开着却没在接人：页面最上面出红框 + 重新打开按钮
                               suggest=netcheck.default_base_url() if not get_config("phone_base_url", "") else "",
                               themes=PHONE_THEMES, copies=PHONE_COPY, theme=theme,
                               feats={k: ext_core.is_enabled(k) for k in ext_core.PHONE_FEATURES},
                               bgm_opts=_bgm.tracks(), bgm_status=_bgm.status(), bgm_cur=get_config("phone_bgm", _bgm.DEFAULT),
                               fcfg={"moment_daily_posts": get_config("moment_daily_posts", "20"),
                                     "game_daily_attempts": get_config("game_daily_attempts", "3")})

    @app.post("/phone/reopen")
    @login_required
    def phone_reopen():
        """玩家打不开时（开着却没在接人）：只重开小手机这一块，机器人不掉线。作者 2026-12-18 要的后路，平时有 ensure() 自动重开。"""
        from changri.core import phoneserver
        with phoneserver._start_lock:
            phoneserver._stop_server()
            res = phoneserver.start()
        flash(res if "没能" in res else "小手机重新打开了，玩家现在可以进了", "error" if "没能" in res else "message")
        return redirect(url_for("phone_page"))

    @app.post("/phone/features")
    @login_required
    def phone_features():
        """小手机自己的功能：开关 + 设置。不算额外扩展，改了立刻生效。"""
        f = request.form
        for k in ext_core.PHONE_FEATURES:
            set_config(f"ext:{k}", "1" if f.get(f"feat_{k}") == "1" else "0")
        for k, lo in (("moment_daily_posts", 0), ("game_daily_attempts", 1)):
            v = f.get(k, "").strip()
            if v.isdigit() and int(v) >= lo:
                set_config(k, v)
        if f.get("phone_bgm"):
            _bgm.set_track(f.get("phone_bgm"))
        _bgm.prefetch()
        flash("小手机的功能设置已保存")
        return redirect(url_for("phone_page"))

    @app.post("/phone/open-as/<int:role_id>")
    @login_required
    def phone_open_as(role_id):
        """管理员以某个角色的身份打开小手机（代发短信、查看、排查问题）：发一枚 60 秒、只能用一次的令牌，跳到小手机端换成登录状态。"""
        import secrets as _sec
        import time as _time
        base = get_config("phone_base_url", "").rstrip("/")
        if get_config("phone_enabled", "0") != "1" or not base or not roles_core.get_role(role_id):
            flash("小手机还没开启，或者找不到这个角色", "error")
            return redirect(url_for("phone_page"))
        phonecodes.code_for_role(role_id)
        tok = _sec.token_urlsafe(24)
        set_config(f"phone_as:{tok}", f"{role_id}|{int(_time.time()) + 60}")
        return redirect(f"{base}{seasonphone.prefix()}/p/as/{tok}?b={current_bot()}")          # b=：共用端口时让小手机知道是哪个机器人

    @app.post("/phone/open-admin")
    @login_required
    def phone_open_admin():
        """打开「管理员手机」：同样发一枚 60 秒、一次性的令牌，换成手机端的管理员登录（12 小时）。"""
        import secrets as _sec
        import time as _time
        base = get_config("phone_base_url", "").rstrip("/")
        if get_config("phone_enabled", "0") != "1" or not base:
            flash("小手机还没开启", "error")
            return redirect(url_for("phone_page"))
        tok = _sec.token_urlsafe(24)
        set_config(f"phone_admin:{tok}", str(int(_time.time()) + 60))
        return redirect(f"{base}{seasonphone.prefix()}/p/admin/enter/{tok}?b={current_bot()}")

    @app.post("/phone/admin-link")
    @login_required
    def phone_admin_link():
        """打开「管理员手机」：同样发一枚 60 秒、一次性的令牌，换成手机端的管理员登录（12 小时）。"""
        import secrets as _sec
        import time as _time
        base = get_config("phone_base_url", "").rstrip("/")
        if get_config("phone_enabled", "0") != "1" or not base:
            flash("小手机还没开启", "error")
            return redirect(url_for("phone_page"))
        tok = _sec.token_urlsafe(24)
        set_config(f"phone_admin:{tok}", str(int(_time.time()) + 600))
        flash("管理员链接（10 分钟内、只能用一次，别发给玩家）。复制到恋综专属 App 的「App 设置 → 管理员入口」：")
        flash(f"{base}{seasonphone.prefix()}/p/admin/enter/{tok}?b={current_bot()}")
        return redirect(url_for("phone_page"))

    @app.post("/phone/enable")
    @login_required
    def phone_enable():
        """开启小手机的初始化：装的人自己决定端口（默认 5092），确认后才真正开。"""
        from changri.core import phoneserver
        port = request.form.get("phone_port", "").strip()
        if bad := phoneserver.check_port(port):
            flash(bad, "error")
            return redirect(url_for("phone_page"))
        base = request.form.get("phone_base_url", "").strip().rstrip("/")
        if base and not base.startswith(("http://", "https://")):
            flash("网址要以 http:// 或 https:// 开头", "error")
            return redirect(url_for("phone_page"))
        base = _apply_port(port, base)
        if base is None:
            return redirect(url_for("phone_page"))
        ip = netcheck.public_ip_cached()
        set_config("phone_base_url", base or (f"http://{ip}:{port}" if ip else ""))
        set_config("phone_https", "1" if base.startswith("https://") else "0")
        outage.phone_set_by_admin()
        set_config("phone_enabled", "1")
        _sync_ext(True)                                      # 扩展卡片和这里是同一个开关
        res = phoneserver.start()
        if "没能" in res:
            set_config("phone_enabled", "0")
            _sync_ext(False)
            flash(res)
        else:
            from changri.platform import service
            fw = service.open_firewall() or service.firewall_hint()
            flash(f"{res}。" + (f"{fw}。" if fw else "") + f"最后一步：到云服务商控制台的安全组放行 {port} 端口，再点下面的「检查玩家能不能打开」。")
            from changri.core import httpsproxy
            if err := httpsproxy.sync():
                flash(err, "error")
        return redirect(url_for("phone_page"))

    @app.post("/phone/settings")
    @login_required
    def phone_save():
        f = request.form
        from changri.core import phoneserver
        port = f.get("phone_port", str(phoneserver.port())).strip()
        if bad := phoneserver.check_port(port):
            flash(bad, "error")
            return redirect(url_for("phone_page"))
        base = f.get("phone_base_url", "").strip().rstrip("/")
        if base and not base.startswith(("http://", "https://")):
            flash("网址要以 http:// 或 https:// 开头", "error")
            return redirect(url_for("phone_page"))
        old_port, old_on = str(phoneserver.port()), get_config("phone_enabled", "0")
        base = _apply_port(port, base)
        if base is None:
            return redirect(url_for("phone_page"))
        set_config("phone_base_url", base)
        on = "1" if f.get("phone_enabled") else "0"
        if on != old_on:                         # 只是改了别的设置、开关没动的，不算管理员自己开的
            outage.phone_set_by_admin()
        set_config("phone_enabled", on)
        _sync_ext(on == "1")                          # 扩展卡片和这里是同一个开关
        set_config("phone_paused", "1" if f.get("phone_paused") else "0")
        set_config("phone_https", "1" if base.startswith("https://") else "0")
        theme = {"visual": f.get("visual", "modern"), "copy": f.get("copy", "modern")}
        set_config("phone_theme_config", json.dumps(theme, ensure_ascii=False))
        msg = "已保存"
        if old_port != port or old_on != get_config("phone_enabled"):
            from changri.core import phoneserver
            msg += "。" + phoneserver.start()
            if get_config("phone_enabled") == "1":
                from changri.platform import service
                fw = service.open_firewall() or service.firewall_hint()
                msg += (f"。{fw}" if fw else "") + f"。别忘了到云服务商的安全组放行 {port} 端口，然后点下面的「检查玩家能不能打开」"
            from changri.core import httpsproxy
            if err := httpsproxy.sync():
                msg += "。" + err
        flash(msg)
        return redirect(url_for("phone_page"))

    @app.post("/phone/check")
    @login_required
    def phone_check():
        from changri.core import phoneserver
        res = netcheck.probe_outside(phoneserver.port())
        res.update(port=phoneserver.port(), ts=time.time())                 # /log end 发链接前会看这个结果（netcheck.cached_probe）
        set_config("phone_net_last", json.dumps(res, ensure_ascii=False))
        return redirect(url_for("phone_page"))

    @app.post("/phone/codes/generate")
    @login_required
    def phone_generate():
        flash(f"已给 {phonecodes.generate_all()} 个角色生成激活码")
        return redirect(url_for("phone_page"))

    @app.post("/phone/codes/<int:role_id>/reset")
    @login_required
    def phone_reset(role_id):
        phonecodes.reset(role_id)
        flash("已重置，旧码立刻失效")
        nxt = request.form.get("next", "")
        return redirect(nxt if nxt.startswith("/") and not nxt.startswith("//") else url_for("phone_page"))
