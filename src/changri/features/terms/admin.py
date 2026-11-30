"""设置平台 · 叫法：约会、电话这些词一张表，一次改完。"""
from flask import flash, redirect, render_template, request, url_for

from changri.core import terms


def register(app, login_required):
    def page(values: dict[str, str]):
        rows = [{"word": w, "value": values.get(w, ""), "cmds": list(cmds)} for w, cmds in terms.COMMANDS.items()]
        return render_template("terms.html", rows=rows, changed=bool(terms.custom()), max_len=terms.MAX_LEN)

    @app.route("/terms")
    @login_required
    def terms_page():
        return page(terms.custom())

    @app.post("/terms")
    @login_required
    def terms_save():
        new = {w: request.form.get(w, "").strip() for w in terms.WORDS}
        why = terms.save(new)
        if why:
            flash(f"没有保存：{why}", "error")
            return page(new)                       # 填的留着，改一个词就行，不用全部重填
        flash("叫法已保存，马上生效")
        return redirect(url_for("terms_page"))

    @app.post("/terms/reset")
    @login_required
    def terms_reset():
        terms.reset()
        flash("全部换回默认叫法了")
        return redirect(url_for("terms_page"))
