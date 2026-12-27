"""设置平台 · 短信种类：默认的短信之外再加几种（「小纸条」），每种有自己的条数、开关、限定条件（core/smskinds.py）。
每一行的样子和点选在 admin/templates/_kind_rows.html，跟「叫法」页共用。"""
from flask import flash, redirect, render_template, request, url_for

from changri.core import extensions, limits, phonegate, roles, smskinds, specials
from changri.core.db import get_config, get_int, set_config

SAY = {"unit": "条", "hours": "几点到几点能发", "total": "每人整季几条", "roles": "谁能发", "again": "发新的"}


def _saved() -> dict:
    st, n = smskinds.state(), str(get_int("sms_daily_limit", 0))
    return {"base": {**st["base"], "n": n, "n_was": n}, "rows": [{**x, "key": str(x["id"])} for x in st["items"]]}


def _form(f) -> dict:
    """页面上填的（没存成时照原样还给管理员）。key：已有的是编号，新加的是 n 开头。"""
    rows = []
    for key in f.getlist("sub"):
        rid = int(key) if key.isdigit() else 0
        rows.append({"id": rid, "key": key if rid else f"n{len(rows)}", "name": f.get(f"sub_name_{key}", "").strip(), "n": f.get(f"sub_n_{key}", "").strip(),
                     **{k: f.get(f"sub_{k}_{key}") == "1" for k in ("use", *smskinds.FLAGS)}, "lim": limits.from_form(f, "sub_", f"_{key}", smskinds.LIMITS)})
    return {"base": {"use": f.get("base_use") == "1", "lim": limits.from_form(f, "base_", can=smskinds.LIMITS),
                     "n": f.get("base_n", "").strip(), "n_was": f.get("base_n_was", "")}, "rows": rows}


def register(app, login_required):
    def page(data: dict):
        return render_template("sms_kinds.html", **data, can=smskinds.LIMITS, max_kinds=smskinds.MAX, max_n=smskinds.MAX_N, say=SAY,
                               spy=[specials.where("SPEC_007"), specials.where("SPEC_008")],
                               chaos_on=extensions.is_enabled("chaos_letter"), drop_on=get_config("letter_public_send", "0") == "1",
                               days=limits.season_days(), players=[{"id": r["id"], "name": r["name"]} for r in roles.list_all()])

    @app.route("/sms-kinds")
    @login_required
    def sms_kinds_page():
        return page(_saved())

    @app.post("/sms-kinds")
    @login_required
    def sms_kinds_save():
        data = _form(request.form)
        n = data["base"]["n"]
        why = "" if n.isascii() and n.isdigit() and int(n) <= smskinds.MAX_N else f"「短信」每天能发几条，要填 0 到 {smskinds.MAX_N} 的数字，0 就是不限。"
        why = why or smskinds.save(data["rows"], data["base"], request.form.get("sub_del", type=int) or 0)
        if why:
            flash(f"没有保存：{why}", "error")
            return page(data)
        if n != data["base"]["n_was"]:                 # 没动过就不存：开着这页时在「短信」设置里改过的，不能又被这页改回去
            set_config("sms_daily_limit", str(int(n)))
        flash("短信种类已保存，马上生效")
        return redirect(url_for("sms_kinds_page"))

    # ---------- 违禁词：跟管理员手机里的是同一份。群里的短信、礼物、论坛也查，所以小手机关着时这里也要能改 ----------

    @app.route("/words")
    @login_required
    def words_page():
        return render_template("words.html", w=phonegate.word_lists(), locked=phonegate.LOCKED)

    @app.post("/words/add")
    @login_required
    def words_add():
        ok, bad = phonegate.add_words(request.form.get("words", "")[:4000])
        if ok:
            flash(f"加了 {len(ok)} 个：" + "、".join(ok[:12]))
        if bad or not ok:
            flash("没加：" + "、".join(bad[:8]) if bad else "先写上要加的词，再点「加上」。", "error")
        return redirect(url_for("words_page"))

    @app.post("/words/set")
    @login_required
    def words_set():
        w, on = request.form.get("word", ""), request.form.get("on") == "1"
        why = phonegate.toggle_word(w, on)
        flash(why or (f"「{w}」恢复拦截了" if on else f"「{w}」不再拦了"), "error" if why else "message")
        return redirect(url_for("words_page"))
