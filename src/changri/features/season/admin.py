"""设置平台 · 季度、出场与 NPC。由 changri.admin.create_app 调用 register(app, login_required) 挂上路由（路由名不变，模板里的 url_for 照常用）。"""
from flask import Response, abort, flash, redirect, render_template, request, url_for
from changri.core.seasonwork import key as workspace_key
from changri.core import loopbridge, npc as npc_core, season as season_core, seasonarchive, seasonstaff
from changri.core.db import current_bot, get_config, set_config

ENDING_TEXT = "季度已经结束，季末报告还在往玩家那里发（每人一张海报，人多要几分钟）。过一会儿刷新这一页，就能看到发了多少。"
IMG_BYTES = 8 * 1024 * 1024          # 跟群里收图的上限一样
_ending: dict = {}          # 机器人 → 还在发季末报告的那件事（concurrent.futures.Future）；页面先返回，不占着后台线程干等


def _ending_note() -> None:
    """上次「结束季度」页面先返回了、季末报告在后台发：发完了就把结果显示一次，没发完提示还在发。"""
    fut = _ending.get(workspace_key())
    if fut is None:
        return
    if not fut.done():
        flash(ENDING_TEXT)
        return
    _ending.pop(workspace_key(), None)
    try:
        flash(fut.result()[1])
    except Exception:  # noqa: BLE001
        import logging
        logging.getLogger(__name__).exception("[季度] 季末报告没发完")
        flash("季度已经结束，但季末报告没发完（多半是机器人刚好不在线，或者群里没开主动发言）。季度数据不受影响，可以到公告群看看缺了哪些。")


def _entrance_images(files) -> tuple[list[bytes], str]:
    """替人交出场时带的图：返回 (图片, 不行的原因)。"""
    from changri.core import entrance, imgload
    files = [f for f in files if f and f.filename]
    if len(files) > entrance.IMG_MAX:
        return [], f"图片最多放 {entrance.IMG_MAX} 张，这次没有交。"
    out = []
    for f in files:
        data = f.read(IMG_BYTES + 1)
        if len(data) > IMG_BYTES:
            return [], "有一张图片太大了（最大 8 MB），换一张小一点的再试，这次没有交。"
        try:
            imgload.open_upload(data)
        except Exception:  # noqa: BLE001
            return [], "有一张图片打不开，换一张 JPG 或 PNG 的再试，这次没有交。"
        out.append(data)
    return out, ""


def register(app, login_required):
    def _report_ctx():
        from changri.core import seasonreport
        from changri.core.render import season_poster
        live = [] if season_core.phase() == "none" else seasonreport.live_players()
        return {"on": seasonreport.enabled(), "skin": seasonreport.skin(), "skins": season_poster.skin_choices(),
                "live": [{"id": p["id"], "name": p["name"]} for p in live]}

    @app.route("/season")
    @login_required
    def season_page():
        from changri.core import entrance as entrance_core, extensions
        _ending_note()
        from changri.admin import quarters
        return render_template("season.html", season_tail=seasonstaff.suffix(), group_board=quarters.group_board(), running=season_core.running(), phase=season_core.phase(), day=season_core.day_label(),
                               auto=get_config("auto_day") == "1", booked=season_core.booked(), past=[x for x in season_core.all_seasons() if x["status"] == "ended"], archived=seasonarchive.archived_ids(), cal=season_core.month_grid(request.args.get("cal", "")), cal_line=season_core.upcoming_line(), report=_report_ctx(),
                               preview=season_core.wipe_preview(), stage=entrance_core.get_stage(), queue=entrance_core.queue(),
                               ent_on=extensions.is_enabled("entrance"), ent_state=entrance_core.state(), ent_cur=entrance_core.current(), npcs=npc_core.listing())

    @app.post("/season/groups/say")
    @login_required
    def season_group_say():
        """不知道设的是哪个群时：让机器人在那个群里说一句，管理员去 QQ 里看是哪个群响了。"""
        from changri.core import announce, grpperm, seasonstaff
        from changri.core.db import current_bot
        from changri.core.qqsend import make_send
        back = redirect(url_for("season_page") + "#groups")
        kinds = {r["key"]: r["label"] for r in announce.overview() if r["set"]}
        key = request.form.get("kind", "")
        if key not in kinds:
            flash("这个群还没设，或者刚刚被取消了。请刷新页面再看。", "error")
            return back
        label, (_, gid) = kinds[key], announce._get(key)
        name = seasonstaff.title()
        text = f"（这个群现在是{name + '的' if name else ''}{label}。这句是管理员在后台点出来核对的，不用回复。）"
        ok, no = loopbridge.run(grpperm.probe(make_send(), current_bot(), [gid], text), timeout=60)
        if ok:
            flash(f"已经在{label}里说了一句。打开 QQ，看是哪个群收到了。")
        elif no:
            flash(f"没发出去：{label}还没打开「机器人主动在群聊内发言」。请群主到群设置 → 群机器人 → 管理里打开，再点一次。", "error")
        else:
            flash("没发出去：机器人可能不在线，或者太忙。过一会儿再点一次。", "error")
        return back

    @app.post("/season/entrance/<act>")
    @login_required
    def season_entrance(act):
        """出场的按钮。规则在 core/entrance.py，跟群里的指令是同一套。"""
        from changri.core import entrance, extensions
        from changri.core.qqsend import make_send, make_send_image
        back = redirect(url_for("season_page") + "#entrance")
        if not extensions.is_enabled("entrance"):
            flash("出场功能现在关着。先到「扩展」页打开「出场」，再回来操作。", "error")
            return back
        rid = request.form.get("role", "")
        rid = int(rid) if rid.isdigit() else 0
        go = False                    # 要不要接着往戏群发、提醒下一位
        if act == "draw":
            rows = entrance.draw()
            ok, msg = bool(rows), f"出场顺序抽好了，一共 {len(rows)} 位。" if rows else "还没有可以出场的角色（NPC 不参加出场）。"
        elif act == "start":
            ok, msg = entrance.start()
            go = ok
        elif act == "end":
            ok, msg = entrance.end()
        elif act == "skip":
            ok, msg = entrance.skip(rid)
            go = ok
        elif act == "remove":
            ok, msg, go = entrance.remove(role_id=rid)
        elif act == "add":
            ok, msg = entrance.add(role_id=rid)
        elif act == "submit":
            row = next((r for r in entrance.queue() if r["role_id"] == rid), None)
            files, bad = _entrance_images(request.files.getlist("images"))
            if not row:
                ok, msg = False, "这个角色已经不在出场顺序里了，刷新看看。"
            elif bad:
                ok, msg = False, bad
            else:
                ok, msg = entrance.submit_as(row, request.form.get("text", "").replace("\r\n", "\n"), files)
                go = ok
        else:
            abort(404)
        flash(msg, "message" if ok else "error")
        if go:
            err = loopbridge.run(entrance.advance_safe(make_send(), act != "submit", make_send_image()), timeout=60)
            if err:
                flash(err, "error")
        return back

    @app.post("/season/book")
    @login_required
    def season_book():
        f = request.form
        ok, msg = season_core.book(f.get("name", ""), f.get("start", ""), f.get("end", ""), f.get("supp", ""))
        flash(msg, "message" if ok else "error")
        return redirect(url_for("season_page"))

    @app.post("/season/npc/create")
    @login_required
    def season_npc_create():
        uni = request.form.get("universal") == "1"
        ok, msg = npc_core.create(request.form.get("name", ""), universal=uni)
        flash(msg, "message" if ok else "error")
        return redirect(url_for("god_page") + ("#uninpc" if uni else "#npc"))

    @app.post("/season/npc/<int:role_id>/profile")
    @login_required
    def season_npc_profile(role_id):
        """NPC 改档案（和玩家在群里发的「修改名字 / 性别 / 年龄 / 皮相 / 签名 / 简称」同一套规则；管理员代改不受冷却限制）。"""
        from changri.core import charprofile, roles as roles_core
        r = roles_core.get_role(role_id)
        if not r or not r["is_npc"]:
            flash("没有这个 NPC", "error")
        else:
            text = request.form.get("lines", "").strip()
            flash(charprofile.edit(r, text, admin=True) if text else "写上要改的，比如：修改皮相 某某")
        return redirect(url_for("god_page") + "#npc")

    @app.post("/season/npc/universal")
    @login_required
    def season_npc_universal():
        ok, msg = npc_core.set_universal(request.form.get("role_id", 0, type=int), request.form.get("on") == "1")
        flash(msg, "message" if ok else "error")
        return redirect(url_for("god_page") + "#uninpc")

    @app.post("/season/npc/flag")
    @login_required
    def season_npc_flag():
        ok, msg = npc_core.set_flag(request.form.get("name", ""), request.form.get("on") == "1")
        flash(msg, "message" if ok else "error")
        return redirect(url_for("god_page") + "#npc")

    @app.post("/season/<int:season_id>/delete")
    @login_required
    def season_delete(season_id):
        flash("预订已删除" if season_core.delete_booking(season_id) else "只能删除还没开始的预订")
        return redirect(url_for("season_page"))

    @app.post("/season/<int:season_id>/edit")
    @login_required
    def season_edit(season_id):
        f = request.form
        flash(season_core.update_booking(season_id, f.get("name", ""), f.get("start", ""), f.get("end", ""), f.get("supp", ""))[1])
        return redirect(url_for("season_page"))

    # ---------- 历史季度：回看、改名、删除 ----------

    def _past_or_404(season_id):
        s = season_core.get_season(season_id)
        if not s or s["status"] != "ended":
            abort(404)
        return s

    @app.route("/season/<int:season_id>")
    @login_required
    def season_view(season_id):
        s = _past_or_404(season_id)
        arc = seasonarchive.get(season_id)
        players = sorted(arc["summary"].get("players", []), key=lambda p: (p["npc"], -p["chars"], p["name"])) if arc else []
        poster_idx = {p["name"]: i for i, p in enumerate([p for p in (arc["summary"].get("players", []) if arc else []) if p.get("report")])}
        from changri.core import seasonview
        return render_template("season_view.html", s=s, arc=arc, players=players, poster_idx=poster_idx, counts=arc["summary"].get("counts", {}) if arc else {},
                               has_letters=any(p.get("letter_sent") or p.get("letter_recv") for p in players),
                               rooms=arc["rooms"] if arc else [], pp=arc["summary"].get("pairpick") if arc else None, sv_on=seasonview.is_published(season_id), sv_url=seasonview.url(season_id),
                               sv_why=seasonview.why_no_url(), sv_skin=seasonview.skin(season_id), sv_skins=seasonview.SKINS)

    @app.post("/season/<int:season_id>/view")
    @login_required
    def season_view_toggle(season_id):
        """复盘网页：打开 / 关闭 / 换链接 / 换皮肤 / 发到后台群。"""
        from changri.core import announce, seasonview
        _past_or_404(season_id)
        act = request.form.get("act", "")
        if act == "off":
            seasonview.unpublish(season_id)
            flash("复盘网页已关闭，原来的链接打不开了。")
        elif act in ("on", "new"):
            seasonview.publish(season_id, new_link=(act == "new"))
            flash("已换新链接，旧链接失效。" if act == "new" else "复盘网页已打开。")
        elif act == "skin":
            flash(f"复盘网页的皮肤换成「{seasonview.set_skin(season_id, request.form.get('skin', ''))}」，已经打开网页的人刷新一下就能看到。")
        elif act == "send":
            staff = announce.get_backstage()
            if not staff:
                flash(f"还没设后台群：在后台群里发「设为后台群{seasonstaff.suffix()}」。", "error")
            elif not seasonview.url(season_id):
                flash(seasonview.why_no_url() or "先打开复盘网页。")
            else:
                from changri.core.qqsend import make_send
                loopbridge.run(make_send()(staff[0], staff[1], seasonview.message(season_id)), timeout=60)
                flash("链接已发到后台群。")
        return redirect(url_for("season_view", season_id=season_id))

    @app.route("/season/<int:season_id>/txt.zip")
    @login_required
    def season_txt_zip(season_id):
        """整季每场一个 TXT，打包下载。"""
        from urllib.parse import quote
        from changri.core import seasonview
        s = _past_or_404(season_id)
        if not seasonarchive.get(season_id):
            abort(404)
        return Response(seasonview.all_text_zip(season_id), mimetype="application/zip",
                        headers={"Content-Disposition": f"attachment; filename=S{season_id}-txt.zip; filename*=UTF-8''{quote(s['name'] + '_戏录.zip')}"})

    @app.route("/season/<int:season_id>/room/<int:rid>")
    @login_required
    def season_room(season_id, rid):
        s = _past_or_404(season_id)
        arc = seasonarchive.get(season_id)
        room = next((r for r in (arc["rooms"] if arc else []) if r["id"] == rid), None)
        if not room:
            abort(404)
        return render_template("season_room.html", s=s, room=room)

    @app.route("/season/<int:season_id>/room/<int:rid>/export")
    @login_required
    def season_room_export(season_id, rid):
        s = _past_or_404(season_id)
        arc = seasonarchive.get(season_id)
        room = next((r for r in (arc["rooms"] if arc else []) if r["id"] == rid), None)
        if not room:
            abort(404)
        return Response(seasonarchive.room_text(s["name"], room), mimetype="text/plain; charset=utf-8",
                        headers={"Content-Disposition": f"attachment; filename=S{season_id}-R{rid}.txt"})

    @app.post("/season/<int:season_id>/rename")
    @login_required
    def season_rename(season_id):
        f = request.form
        if f.get("start"):                         # 列表上的「编辑」：名字 + 档期
            msg = season_core.edit_history(season_id, f.get("name", ""), f.get("start", ""), f.get("end", ""), f.get("supp", ""))[1]
        else:
            msg = season_core.rename_season(season_id, f.get("name", ""))[1]
        flash(msg)
        return redirect(url_for("season_page") + "#past" if f.get("back") == "list" else url_for("season_view", season_id=season_id))

    @app.post("/season/<int:season_id>/delete-history")
    @login_required
    def season_delete_history(season_id):
        s = season_core.get_season(season_id)
        back = request.form.get("back") == "list"
        if not s or request.form.get("confirm", "").strip() != s["name"]:
            flash("没有删除：确认框里要输入这个季度的名字", "error")
            return redirect(url_for("season_page") + "#past" if back or not s else url_for("season_view", season_id=season_id))
        ok, msg = season_core.delete_history(season_id)
        flash(msg, "message" if ok else "error")
        return redirect(url_for("season_page") + "#past" if ok or back else url_for("season_view", season_id=season_id))

    @app.post("/season/start")
    @login_required
    def season_start():
        ok, msg = season_core.start(request.form.get("name", ""), clear=request.form.get("clear") == "1")
        flash("上季的角色和互动记录还没清空：先点「收尾」，或勾选「清空后开始」" if msg == "NEEDS_WIPE" else msg)
        return redirect(url_for("season_page"))

    @app.post("/season/end")
    @login_required
    def season_end():
        from changri.core.qqsend import make_send, make_send_image
        fut = _ending.get(workspace_key())
        if fut is not None and not fut.done():         # 上一次的还在发：季度页会提示，不再结束一次
            return redirect(url_for("season_page"))
        try:
            flash(loopbridge.run(season_core.end_and_report(make_send(), make_send_image()), timeout=20)[1])
        except loopbridge.StillRunning as e:          # 每人一张海报，人多要几分钟：页面先返回（季度页提示还在发），发完的结果下次打开季度页时显示
            _ending[workspace_key()] = e.future
        return redirect(url_for("season_page"))

    # ---------- 季末报告：开关、样式、下载 ----------

    def _safe(name: str) -> str:
        import re
        return re.sub(r'[\\/:*?"<>|\s]+', "_", name).strip("_") or "海报"

    def _download(data: bytes, filename: str, mimetype: str):
        from urllib.parse import quote
        return Response(data, mimetype=mimetype, headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(filename)}", "Cache-Control": "no-store"})

    def _live_show():
        s = season_core.running() or season_core.latest_ended()
        return s["name"] if s else ""

    @app.post("/season/report")
    @login_required
    def season_report_save():
        from changri.core.render import season_poster
        f = request.form
        if "on" in f:
            set_config("season_report", "1" if f.get("on") == "1" else "0")
            flash("季末报告已" + ("打开：结束季度时会给每位有互动的玩家发海报" if f.get("on") == "1" else "关闭"))
        if f.get("skin") in season_poster.SKINS:
            set_config("season_poster_skin", f["skin"])
            flash(f"海报样式换成「{season_poster.SKINS[f['skin']]['name']}」")
        return redirect(url_for("season_page") + "#report")

    @app.route("/season/poster/live/<int:role_id>.jpg")
    @login_required
    def season_poster_live(role_id):
        from changri.core import seasonreport
        p = next((x for x in seasonreport.live_players() if x["id"] == role_id), None)
        if not p:
            abort(404)
        return _download(seasonreport.poster_bytes(p["data"], _live_show()), f"{_safe(_live_show())}-{_safe(p['name'])}.jpg", "image/jpeg")

    @app.route("/season/poster/live.zip")
    @login_required
    def season_poster_live_zip():
        from changri.core import seasonreport
        ps = seasonreport.live_players()
        if not ps:
            flash("现在没有可以出海报的玩家（还没有互动，或者已经收尾清空了；收尾后到历史季度里下载）", "error")
            return redirect(url_for("season_page") + "#report")
        show = _live_show()
        return _download(seasonreport.zip_posters([(_safe(p["name"]), p["data"]) for p in ps], show), f"{_safe(show)}-季末海报.zip", "application/zip")

    def _archived_players(season_id):
        s = _past_or_404(season_id)
        arc = seasonarchive.get(season_id)
        ps = [p for p in (arc["summary"].get("players", []) if arc else []) if p.get("report")]
        return s, ps

    @app.route("/season/<int:season_id>/poster/<int:idx>.jpg")
    @login_required
    def season_poster_archived(season_id, idx):
        from changri.core import seasonreport
        s, ps = _archived_players(season_id)
        if not 0 <= idx < len(ps):
            abort(404)
        return _download(seasonreport.poster_bytes(ps[idx]["report"], s["name"]), f"{_safe(s['name'])}-{_safe(ps[idx]['name'])}.jpg", "image/jpeg")

    @app.route("/season/<int:season_id>/posters.zip")
    @login_required
    def season_posters_archived_zip(season_id):
        from changri.core import seasonreport
        s, ps = _archived_players(season_id)
        if not ps:
            abort(404)
        return _download(seasonreport.zip_posters([(_safe(p["name"]), p["report"]) for p in ps], s["name"]), f"{_safe(s['name'])}-季末海报.zip", "application/zip")

    @app.route("/season/poster-preview")
    @login_required
    def season_poster_preview():
        """季末海报预览：用示例数据画一张（第一次用某款皮肤会先从主站下载素材）"""
        from flask import Response
        from changri.core.render import season_poster
        data = dict(season_poster.SAMPLE)
        s = season_core.running()
        if s:
            data["show_name"] = s["name"]
        return Response(season_poster.render(data, request.args.get("skin", "")), mimetype="image/jpeg", headers={"Cache-Control": "private, max-age=3600"})   # 季度页的样式缩略图，别每次都重画

    @app.post("/season/wipe")
    @login_required
    def season_wipe():
        if season_core.running():
            flash("季度还在进行中，先结束", "error")
        elif request.form.get("confirm") != "收尾":
            flash("没有清空：确认框里要输入「收尾」", "error")
        else:
            season_core.wipe()
            flash("已收尾，本季的角色和互动记录已清空")
        return redirect(url_for("season_page"))

    @app.post("/season/day")
    @login_required
    def season_day():
        raw = request.form.get("day", "").strip().upper().lstrip("D")
        if not season_core.running():
            flash("现在没有进行中的季度", "error")
        elif not raw.isdigit():
            flash("天数写成 D3 或 3", "error")
        else:
            season_core.set_day(int(raw))
            flash(f"现在是 D{int(raw)}")
        return redirect(url_for("season_page"))

    @app.post("/season/autoday")
    @login_required
    def season_autoday():
        on = request.form.get("on") == "1"
        from changri.admin import quick
        quick.set_switch("autoday", on)                 # 和总览上的快捷开关是同一个
        flash("自动天数已" + ("开启" if on else "关闭"))
        return redirect(url_for("season_page"))
