"""设置平台 · 双选：开始、催、截止、看谁选了谁、公布结果。规则在 core/pairpick.py，消息由 plugins/pairpick.py 的定时任务发。"""
from flask import flash, redirect, render_template, request, url_for

from changri.core import announce, pairpick, seasonstaff


def register(app, login_required):
    @app.route("/pairpick")
    @login_required
    def pairpick_page():
        r = pairpick.current()
        rows = pairpick.board()
        return render_template("pairpick.html", season_tail=seasonstaff.suffix(), r=r, rows=rows, pairs=pairpick.pairs(), max_picks=pairpick.MAX_PICKS, backstage=announce.get_backstage() is not None,
                               done=sum(1 for x in rows if x["done"]), n_players=len(pairpick.players()), n_all=len(pairpick.players(True)))

    def back(msg: str, bad: bool = False):
        flash(msg, "error") if bad else flash(msg)
        return redirect(url_for("pairpick_page"))

    @app.post("/pairpick/start")
    @login_required
    def pairpick_start():
        n = request.form.get("picks", "1")
        ok, msg = pairpick.start(int(n) if n in ("1", "2", "3") else 1, request.form.get("npc") == "1", request.form.get("auto") == "1")
        return back(msg, not ok)

    @app.post("/pairpick/nag")
    @login_required
    def pairpick_nag():
        n = pairpick.nag()
        return back(f"正在催 {n} 个人，每人个人群里会收到一条。" if n else "没有要催的人，或者刚催过还在发。")

    @app.post("/pairpick/close")
    @login_required
    def pairpick_close():
        return back("双选截止了，还没公布。玩家要等你点「公布结果」才知道。" if pairpick.close() else "双选已经截止了。")

    @app.post("/pairpick/post")
    @login_required
    def pairpick_post():
        if not announce.get_backstage():
            return back("还没有后台群。先在管理员的群里发「设为后台群」，再回来点。", True)
        return back("正在发到后台群。" if pairpick.repost() else "双选还没截止，现在没有结果可以发。")

    @app.post("/pairpick/tell")
    @login_required
    def pairpick_tell():
        return back("公布了，正在往每个人的个人群发自己的结果。" if pairpick.tell() else "结果已经公布过了。")
