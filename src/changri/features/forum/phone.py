"""小手机 · 论坛（设计 P1：群里的论坛搬到小手机）。规则都在 core/forum.py，跟群里「发帖」「回复帖子」「点赞」同一套：
开放时段（windows）、上帝模式（godmode）、违禁词和暂停通讯（_gate）。署名随便写，真实角色只有后台看得到。"""
import re

from changri.core import forum, forumimages, godmode, loopbridge, windows
from flask import abort, flash, make_response, redirect, request, url_for

MAX_LEN = forum.MAX_LEN


def register(app, ctx):
    _ext_or_404, _fmt, _gate, need_login, page = ctx._ext_or_404, ctx._fmt, ctx._gate, ctx.need_login, ctx.page

    def _announce(n: int, sign: str, content: str) -> None:
        """新帖跟群里一样往戏群播全文（带按钮）；发不出去不影响发帖。"""
        try:
            from changri.plugins import forum as forum_plugin
            pics = forumimages.blobs(n)
            loopbridge.run(forum_plugin._tell_announce(*forum_plugin.new_post_text(n, sign, content), images=pics),
                           timeout=6 if pics else 20)      # 图一张张发要好几秒：等一会儿就先让玩家看到帖子，剩下的在后面接着发
        except Exception:  # noqa: BLE001
            pass

    app.config.setdefault("FORUM_ANNOUNCE", _announce)

    def _closed(role) -> str:
        return windows.check("forum") or godmode.check(role["id"], "forum")

    def _sign(raw: str, role) -> str:
        s = re.sub(r"\s+", " ", (raw or "").strip())[:12]
        return s or role["name"]

    @app.route("/p/me/forum")
    def forum_page():
        _ext_or_404("forum")
        role, bad = need_login()
        if bad:
            return bad
        posts, rows = [], forum.list_posts(50)
        pics = forumimages.ids_by_post([p["id"] for p in rows])
        for p in rows:
            up, down = forum.tally(f"p{p['id']}")
            posts.append({"id": p["id"], "no": forum.pid(p["id"]), "sign": p["sign"], "text": p["content"], "n": p["n"], "pics": pics.get(p["id"], []),
                          "up": up, "down": down,
                          "time": f"最后回复 · {forum.when(p['last_ts'])}" if p["n"] else forum.when(p["created_ts"])})   # 作者 2026-12-03 要
        return page("forum.html", role=role, mode="discover", posts=posts, closed=_closed(role), max_len=MAX_LEN,
                    last_sign=forum.last_sign(role["id"]), images_ok=forumimages.enabled(), max_images=forumimages.MAX)

    @app.route("/p/me/forum/img/<int:image_id>")
    def forum_image(image_id: int):
        _ext_or_404("forum")
        role, bad = need_login()
        data = None if bad else forumimages.image(image_id, request.args.get("s") == "thumb")
        if not data:
            abort(404)
        resp = make_response(data)
        resp.headers["Content-Type"] = "image/jpeg"
        resp.headers["Cache-Control"] = "private, max-age=86400"
        return resp

    @app.post("/p/me/forum/new")
    def forum_new():
        _ext_or_404("forum")
        role, bad = need_login()
        if bad:
            return bad
        back = redirect(url_for("forum_page"))
        content = request.form.get("content", "").strip()
        sign = _sign(request.form.get("sign", ""), role)
        files = [d for d in (f.read(forumimages.MAX_FILE + 1) for f in request.files.getlist("images") if f and f.filename) if d]
        if not content and files:
            content = forumimages.ONLY_PIC
        if not content:
            flash("写点内容再发")
            return back
        if len(content) > MAX_LEN:
            flash(f"帖子太长了（最多 {MAX_LEN} 字）")
            return back
        why = _closed(role) or forum.sign_problem(sign, role["id"]) or _gate(role, "论坛", sign, content)
        if why:
            flash(why)
            return back
        pics, why = forumimages.prepare(files)
        if why:
            flash(why)
            return back
        n = forum.new_post(role["id"], sign, content, pics)
        app.config["FORUM_ANNOUNCE"](n, sign, content)
        flash(f"已发帖，贴号 {forum.pid(n)}")
        return redirect(url_for("forum_thread", post_id=n))

    @app.route("/p/me/forum/<int:post_id>")
    def forum_thread(post_id: int):
        _ext_or_404("forum")
        role, bad = need_login()
        if bad:
            return bad
        t = forum.thread(post_id)
        if not t:
            abort(404)
        p, rs = t
        up, down = forum.tally(f"p{post_id}")
        floors = []
        for r in rs:
            fu, fd = forum.tally(f"r{r['id']}")
            floors.append({"floor": r["floor"], "sign": r["sign"], "quote": r["quote"], "text": r["content"], "up": fu, "down": fd,
                           "time": _fmt(r["created_ts"])})
        return page("forum_thread.html", role=role, mode="forum", post={"id": p["id"], "no": forum.pid(p["id"]), "sign": p["sign"],
                    "text": p["content"], "up": up, "down": down, "time": _fmt(p["created_ts"]),
                    "pics": forumimages.ids_by_post([post_id]).get(post_id, [])}, floors=floors,
                    closed=_closed(role), max_len=MAX_LEN, last_sign=forum.last_sign(role["id"]), quote=request.args.get("quote", type=int) or 0)

    @app.post("/p/me/forum/<int:post_id>/reply")
    def forum_reply(post_id: int):
        _ext_or_404("forum")
        role, bad = need_login()
        if bad:
            return bad
        back = redirect(url_for("forum_thread", post_id=post_id) + "#reply")
        content = request.form.get("content", "").strip()
        cut = len(content) > MAX_LEN                       # 太长照发前 1000 字，但要说一声（作者 2026-12-03 定）
        content = content[:MAX_LEN]
        sign = _sign(request.form.get("sign", ""), role)
        quote = request.form.get("quote", type=int) or 0
        if not content:
            flash("回复内容不能为空")
            return back
        why = windows.check("forum") or forum.sign_problem(sign, role["id"]) or _gate(role, "论坛", sign, content)
        if why:
            flash(why)
            return back
        ok, why, floor = forum.new_reply(post_id, role["id"], sign, content, quote if quote >= 1 else 0)
        if not ok:
            flash(why)
            return back
        flash(f"已回复，你在 {floor} 楼" + (forum.CUT_NOTE.replace("\n", "。") if cut else ""))
        return redirect(url_for("forum_thread", post_id=post_id) + f"#f{floor}")

    @app.post("/p/me/forum/<int:post_id>/vote")
    def forum_vote(post_id: int):
        _ext_or_404("forum")
        role, bad = need_login()
        if bad:
            return bad
        if not forum.get_post(post_id):
            abort(404)
        floor = request.form.get("floor", type=int) or 1
        val = 1 if request.form.get("val") == "1" else -1
        if floor == 1:
            ref, anchor = f"p{post_id}", "#f1"
        else:
            rid = forum.reply_id(post_id, floor)
            if not rid:
                abort(404)
            ref, anchor = f"r{rid}", f"#f{floor}"
        ok, why = forum.vote(ref, role["id"], val)
        if not ok:
            flash(why)
        return redirect(url_for("forum_thread", post_id=post_id) + anchor)
