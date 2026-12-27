"""设置平台 · 公知、二表与关系线。由 changri.admin.create_app 调用 register(app, login_required) 挂上路由（路由名不变，模板里的 url_for 照常用）。"""
import logging

from flask import Response, abort, flash, jsonify, redirect, render_template, request, url_for
from changri.core import relations as relations_core, sheets as sheets_core
from changri.core.db import get_config, get_conn, set_config
from changri.admin.common import _fmt_ts

log = logging.getLogger(__name__)

# 公知、二表、关系线各自的开关（作者 2026-12-14 要的）：设置项键名 → (页面上的名字, 开着时说什么, 关着时说什么)
SWITCHES = {
    "gongzhi": ("gongzhi_enabled", "收公知", "已打开「收公知」：玩家又可以交、改公知了",
                "已关闭「收公知」：玩家不能再交、改公知，也不催交；已经交的照样能看"),
    "erbiao": ("erbiao_enabled", "收二表", "已打开「收二表」：玩家又可以交、改二表了",
               "已关闭「收二表」：玩家不能再交、改二表，也不催交；已经交的照样能看"),
    "npc_free": ("rel_npc_free", "和 NPC 的线不占名额", "已打开：和 NPC 的关系线不占名额，NPC 可以跟每个人都拉一条",
                 "已关闭：和 NPC 的关系线也算进名额了，已经拉好的不受影响"),
    "rel": ("rel_enabled", "关系线", "已打开关系线：玩家又可以拉线、接着写了",
            "已关闭关系线：玩家不能拉新线，也不能接着写、改、撤回或确认；已有的照样能看"),
}


def _switches() -> dict[str, bool]:
    return {k: get_config(key, "1") != "0" for k, (key, *_rest) in SWITCHES.items()}


def tell_both(a: int, b: int) -> str:
    """加好以后告诉两个人，返回给管理员看的一句。没送到不影响，线已经加上了。电脑和手机后台都用。"""
    from changri.core import loopbridge
    from changri.core.qqsend import make_send
    try:
        missed = loopbridge.run(relations_core.tell_added(a, b, make_send()), timeout=30)
    except loopbridge.StillRunning:
        return "消息还在发。"
    except Exception:  # noqa: BLE001 机器人没连上
        log.warning("加关系线的通知没发出去", exc_info=True)
        return "不过机器人现在没连上，两个人都没收到消息，你跟他们说一声。"
    if missed:
        return f"不过 {'、'.join(missed)} 没收到消息，你跟 TA 说一声，或者看看 TA 的个人群开没开「机器人主动在群聊内发言」。"
    return "两个人的群里都收到消息了。"


def register(app, login_required):
    @app.route("/relations")
    @login_required
    def relations_page():
        with get_conn() as conn:
            rels = conn.execute(
                "SELECT x.*, a.name AS a_name, b.name AS b_name, i.name AS init_name, a.is_npc OR b.is_npc AS npc_pair, "
                "(SELECT COUNT(*) FROM rel_details d WHERE d.rel_id=x.id) AS n, "
                "(SELECT COALESCE(SUM(LENGTH(text)),0) FROM rel_details d WHERE d.rel_id=x.id) AS chars "
                "FROM relations x JOIN roles a ON a.id=x.role_lo JOIN roles b ON b.id=x.role_hi JOIN roles i ON i.id=x.initiator_id "
                "ORDER BY x.id DESC").fetchall()
        waits = {w["rel_id"]: w for w in relations_core.waiting_lines()}
        people: dict[int, dict] = {}                       # 每个角色：发起几条、收到几条、各条线的概况（页面上点开才看）
        for r in rels:
            for me, other, sent in ((r["role_lo"], r["b_name"], r["initiator_id"] == r["role_lo"]), (r["role_hi"], r["a_name"], r["initiator_id"] == r["role_hi"])):
                p = people.setdefault(me, {"id": me, "name": r["a_name"] if me == r["role_lo"] else r["b_name"], "sent": 0, "got": 0, "free": 0, "lines": []})
                free = relations_core._is_free(r, bool(r["npc_pair"]))
                p["free" if free else "sent" if sent else "got"] += 1
                w = waits.get(r["id"])
                p["lines"].append({"id": r["id"], "other": r["b_name"] if me == r["role_lo"] else r["a_name"], "sent": sent, "n": r["n"], "chars": r["chars"],
                                   "confirmed": r["confirmed"], "wait": w, "extra": r["extra"], "free": free})
        with get_conn() as conn:
            roles = conn.execute("SELECT id, name, is_npc FROM roles ORDER BY is_npc, name").fetchall()
        sheets = sheets_core.overview()
        view = "relations" if request.args.get("view") == "relations" else "sheets"
        from changri.core import deadlines
        dl = {k: {"at": deadlines.get(k), "passed": deadlines.passed(k), "reopened": deadlines.reopened(k)} for k in deadlines.KEYS}
        nag = {k: {"n": len(deadlines.missing(k)), "wait": deadlines.now_wait(k), "locked": deadlines.locked(k)} for k in deadlines.NAG_KINDS}
        return render_template("relations.html", nag=nag, view=view, roles=roles, max_rel=relations_core.rule()["max_rel"], max_chars=relations_core.rule()["max_chars"], rels=rels, people=sorted(people.values(), key=lambda x: x["name"]), stats=relations_core.stats(), waits=waits,
                               late=relations_core.overdue(), limit=relations_core.alert_hours(), sheets=sheets, dl=dl,
                               sheets_public=get_config("gongzhi_public", "0") == "1", sw=_switches(),
                               n_gz=sum(1 for x in sheets if x["gongzhi"]), n_eb=sum(1 for x in sheets if x["erbiao"]))

    @app.route("/relations/<int:rel_id>/view")
    @login_required
    def relation_view(rel_id):
        with get_conn() as conn:
            r = conn.execute("SELECT x.*, a.name AS a_name, b.name AS b_name FROM relations x JOIN roles a ON a.id=x.role_lo JOIN roles b ON b.id=x.role_hi WHERE x.id=?", (rel_id,)).fetchone()
        if not r:
            abort(404)
        return jsonify({"title": f"{r['a_name']} ⇄ {r['b_name']}", "confirmed": bool(r["confirmed"]), "opening": r["opening"],
                        "details": [{"id": d["id"], "from": d["from_name"], "text": d["text"], "ts": _fmt_ts(d["created_ts"])} for d in relations_core.details(rel_id)],
                        "chats": _items(rel_id, "chat"), "times": _items(rel_id, "time")})

    def _items(rel_id, kind):
        with get_conn() as conn:
            rows = conn.execute("SELECT i.*, r.name AS from_name FROM rel_items i JOIN roles r ON r.id=i.from_role_id WHERE i.rel_id=? AND i.kind=? ORDER BY i.id",
                                (rel_id, kind)).fetchall()
        return [{"id": i["id"], "from": i["from_name"], "label": i["label"] or "", "text": i["text"], "ts": _fmt_ts(i["created_ts"])} for i in rows]

    @app.post("/relations/part/<kind>/<int:part_id>/delete")
    @login_required
    def relations_part_delete(kind, part_id):
        """管理员删线里的一段，弹窗里点「删除」用；回 JSON，页面不跳。"""
        if kind not in ("detail", "chat", "time"):
            abort(404)
        if not relations_core.admin_delete_part(kind, part_id):
            return jsonify({"ok": False, "msg": "这一段已经没有了，刷新页面看看。"}), 404
        return jsonify({"ok": True})

    @app.route("/sheets/view/<kind>/<int:role_id>")
    @login_required
    def sheet_view(kind, role_id):
        sh = sheets_core.get(role_id, kind) if kind in sheets_core.KINDS else None
        if not sh:
            abort(404)
        return jsonify({"title": f"{sh['name']}的{sheets_core.KINDS[kind]}", "text": sh["text"], "ts": _fmt_ts(sh["updated_ts"]),
                        "images": [url_for("sheet_img", name=n) for n in sh["images"]]})

    @app.post("/sheets/gongzhi/<int:role_id>/edit")
    @login_required
    def sheet_gongzhi_edit(role_id):
        """管理员改某人的公知文字（照老系统）：图片不动；玩家之后重新提交会覆盖。"""
        flash("公知文字已改好。玩家之后重新「提交公知」会覆盖。" if sheets_core.set_text(role_id, "gongzhi", request.form.get("text", ""))
              else "这个人还没交公知。")
        return redirect(url_for("relations_page", view="sheets"))

    @app.route("/sheets/img/<name>")
    @login_required
    def sheet_img(name):
        got = sheets_core.image_bytes(name)
        if not got:
            abort(404)
        return Response(got[0], mimetype=got[1], headers={"Cache-Control": "private, max-age=3600", "X-Content-Type-Options": "nosniff"})

    @app.post("/sheets/public")
    @login_required
    def sheets_public():
        on = request.form.get("on") == "1"
        from changri.admin import quick
        quick.set_switch("gongzhi", on)                 # 和总览上的快捷开关是同一个
        flash("已开启展示公知：玩家发「查看公知」看到所有人的，发「查看公知 角色名」只看这一个人" if on else "已关闭展示公知：玩家只能看自己的")
        return redirect(url_for("relations_page", view="sheets"))

    @app.post("/sheets/switch/<which>")
    @login_required
    def sheets_switch(which):
        """管理页上「收公知 / 收二表 / 关系线：开 关」：改的就是设置框里那个开关（快速开关里也是它）。"""
        if which not in SWITCHES:
            abort(404)
        key, _name, on_msg, off_msg = SWITCHES[which]
        on = request.form.get("on") == "1"
        from changri.admin import quick
        if not quick.set_switch(f"cfg:{key}", on):
            set_config(key, "1" if on else "0")
        flash(on_msg if on else off_msg)
        return redirect(url_for("relations_page", view="relations" if which in ("rel", "npc_free") else "sheets"))

    @app.post("/deadlines/<which>")
    @login_required
    def deadline_set(which):
        """公知、关系线的截止时间（可选）。空 = 没有截止。"""
        from changri.core import deadlines
        if which not in deadlines.KEYS:
            abort(404)
        back = redirect(url_for("relations_page", view="relations" if which == "rel" else "sheets"))
        raw = "" if request.form.get("clear") else request.form.get("at", "")
        if not deadlines.set(which, raw):
            flash("时间看不懂，请用页面上的日期时间选择器选，或者写成 2026-11-25 20:00", "error")
            return back
        name = deadlines.NAMES[which]
        at = deadlines.get(which)
        if not at:
            flash(f"已取消{name}截止时间")
        elif which == "gongzhi":
            flash(f"公知 {at} 截止：到点自动对所有人展示、公告群播一句，玩家不能再交或修改（后台还能改文字）")
        elif which == "erbiao":
            flash(f"二表 {at} 截止：到点玩家不能再交或修改，不展示、不播报")
        else:
            flash(f"关系线 {at} 截止：到点后全部锁定，只能看")
        return back

    @app.post("/sheets/<which>/nag")
    @login_required
    def sheets_nag(which):
        """「催没交的人」：在个人群 @ 还没交的玩家，不发公告群。"""
        from changri.core import deadlines, loopbridge
        from changri.core.qqsend import make_send
        if which not in deadlines.NAG_KINDS:
            abort(404)
        back = redirect(url_for("relations_page", view="sheets"))
        name = deadlines.NAMES[which]
        if not sheets_core.enabled(which):
            flash(f"{name}现在关着，玩家交不了。要催先把「收{name}」打开", "error")
        elif deadlines.locked(which):
            flash(f"{name}已经截止，玩家交不了。要催先按「重新开放{name}」", "error")
        elif wait := deadlines.now_wait(which):
            flash(f"刚催过{name}，{wait} 分钟后再催", "error")
        else:
            far = deadlines.unreachable(which)
            tail = f"；{'、'.join(far)} 还没有个人群，催不到" if far else ""
            try:
                ok, bad = loopbridge.run(deadlines.nag_now(which, make_send()), timeout=60)
            except loopbridge.StillRunning:
                flash(f"人比较多，{name}还在一个个催，不用再按{tail}")
                return back
            if bad:
                tail = f"；没发出去：{'、'.join(bad)}（看看他们的个人群开没开「机器人主动在群聊内发言」）" + tail
            flash((f"已在个人群催{name}：{'、'.join(ok)}" if ok else f"没有催到人（{name}）") + tail, "error" if bad and not ok else "message")
        return back

    @app.post("/deadlines/<which>/reopen")
    @login_required
    def deadline_reopen(which):
        """截止以后的手动后门：「重新开放」↔「重新关闭」，同一个按钮来回切。"""
        from changri.core import deadlines
        if which not in deadlines.KEYS:
            abort(404)
        on = request.form.get("on") == "1"
        deadlines.set_reopened(which, on)
        name = deadlines.NAMES[which]
        flash(f"已重新开放{name}：玩家又可以{'交和改' if which != 'rel' else '写、改、撤回'}了。要锁回去，按「重新关闭{name}」。" if on
              else f"已重新关闭{name}：玩家只能看。")
        return redirect(url_for("relations_page", view="relations" if which == "rel" else "sheets"))

    @app.post("/relations/alert")
    @login_required
    def relations_alert():
        try:
            hours = max(0.0, float(request.form.get("hours", "0") or 0))
        except ValueError:
            flash("请填数字，0 表示不提醒", "error")
            return redirect(url_for("relations_page", view="relations"))
        set_config("rel_alert_hours", f"{hours:g}")
        flash("已保存：" + (f"超过 {hours:g} 小时没回复会提醒" if hours else "不再提醒"))
        return redirect(url_for("relations_page", view="relations"))

    @app.post("/relations/add")
    @login_required
    def relations_add():
        """管理员在名额之外给两个人加一条线（老系统叫「设置强制关系线」）。"""
        a, b = (request.form.get(k, "") for k in ("a", "b"))
        a, b = (int(x) if x.isdigit() else 0 for x in (a, b))
        ok, msg = relations_core.admin_add(a, b, request.form.get("text", ""))
        flash(msg + ("。" + tell_both(a, b) if ok else ""), "message" if ok else "error")
        return redirect(url_for("relations_page", view="relations"))

    @app.post("/relations/<int:rel_id>/delete")
    @login_required
    def relations_delete(rel_id):
        relations_core.delete_rel(rel_id)
        flash("关系线已删除")
        return redirect(url_for("relations_page", view="relations"))
