"""小手机 · 双选：在这里选，群里不会留字。规则在 core/pairpick.py。"""
from flask import flash, redirect, request, url_for

from changri.core import pairpick, phonegate


def register(app, ctx):
    _ext_or_404, need_login, page = ctx._ext_or_404, ctx.need_login, ctx.page

    @app.route("/p/me/pairpick")
    def pairpick_phone():
        _ext_or_404("pairpick")
        role, bad = need_login()
        if bad:
            return bad
        st = pairpick.state(role["id"])
        opts = [r["name"] for r in pairpick.options(role["id"])] if st and st["open"] and not st["done"] else []
        return page("pairpick.html", role=role, mode="pairpick", st=st, when=pairpick.when(st["auto"]) if st else "", opts=opts, matched=pairpick.matched_with(role["id"]) if st and st["told"] else [],
                    why=phonegate.PAUSE_MSG if phonegate.comm_paused() else "")

    @app.post("/p/me/pairpick")
    def pairpick_post():
        _ext_or_404("pairpick")
        role, bad = need_login()
        if bad:
            return bad
        if phonegate.comm_paused():
            flash(phonegate.PAUSE_MSG)
            return redirect(url_for("pairpick_phone"))
        what = request.form.get("do", "")
        if what == "none":
            ok, msg = pairpick.finish(role["id"], nobody=True)
        elif what == "done":
            ok, msg = pairpick.finish(role["id"])
        elif what == "redo":
            ok, msg = pairpick.redo(role["id"])
        else:
            ok, msg = pairpick.choose(role["id"], request.form.get("to", ""))
        if not ok:
            flash(msg)
        return redirect(url_for("pairpick_phone"))
