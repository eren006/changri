"""设置平台 · 心愿：看现在挂着、还没被摘的心愿（真名），替玩家撤下写错的、不合适的。
撤下只改状态（跟玩家自己「撤心愿」一样），不删记录；挂的人个人群里会收到一句。"""
from flask import flash, redirect, render_template, url_for

from changri.core import wishes as wishes_core
from changri.core.terms import tr


def register(app, login_required):
    @app.route("/wishes")
    @login_required
    def wishes_admin():
        rows = [dict(w, left=wishes_core.left_hours(w)) for w in wishes_core.list_open()]
        return render_template("wishes_admin.html", wishes=rows)

    @app.post("/wishes/<int:wish_id>/withdraw")
    @login_required
    def wishes_admin_withdraw(wish_id):
        w = wishes_core.get(wish_id)
        ok, why = wishes_core.admin_withdraw(wish_id)
        if not ok:
            flash(why)
            return redirect(url_for("wishes_admin"))
        told = _tell(w["poster_id"], f"你挂的{tr('心愿')} #{wish_id}（{w['place']}）被管理员撤下了，别人看不到、也摘不了了。有疑问可以问管理员。")
        flash(f"已撤下{tr('心愿')} #{wish_id}。" + ("已在「" + w["poster_name"] + "」的个人群里告诉 TA。" if told
                                                 else "没能通知到「" + w["poster_name"] + "」（机器人不在线，或者 TA 还没有个人群），需要的话自己跟 TA 说一声。"))
        return redirect(url_for("wishes_admin"))


def _tell(role_id: int, text: str) -> bool:
    """往这个人的个人群发一句；发不出去不影响撤下。"""
    try:
        from changri.core import loopbridge, messaging
        from changri.core.qqsend import make_send
        ok, _ = loopbridge.run(messaging.push_to_role(role_id, text, make_send()), timeout=20)
        return bool(ok)
    except Exception:
        return False
