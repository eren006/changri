"""小手机 · 点歌台。由 changri.phone.app.create_phone_app 调用 register(app, ctx) 挂上路由（路由名不变）。"""
import time

from changri.core import announce, blocks, loopbridge, phonecodes, song as song_core
from changri.core.db import get_conn
from flask import flash, jsonify, redirect, request, url_for


def register(app, ctx):
    _ext_or_404, _gate, need_login, page = ctx._ext_or_404, ctx._gate, ctx.need_login, ctx.page

    def _song_announce(req, sg):
        from changri.plugins import song as song_plugin
        return loopbridge.run(song_plugin.announce_song(req, sg), timeout=60)

    app.config["SONG_ANNOUNCE"] = _song_announce

    app.config["SONG_SEARCH"] = lambda kw, pf: song_core.search(kw, pf)

    app.config["SONG_BILI"] = lambda found: song_core.bili_lookup(found)
    app.config.setdefault("SONG_CANDIDATES", lambda kw, pf: song_core.candidates(kw, pf))
    app.config.setdefault("SONG_BY_PICK", lambda pf, sid, mid: song_core.by_pick(pf, sid, mid))

    @app.route("/p/me/songs")
    def songs_page():
        _ext_or_404("song")
        role, bad = need_login()
        if bad:
            return bad
        with get_conn() as c:
            others = c.execute("SELECT id, name FROM roles WHERE id!=? ORDER BY name", (role["id"],)).fetchall()
        cap = song_core.daily_limit()
        return page("songs.html", role=role, mode="discover", others=others, used=song_core.day_count(role["id"]), cap=cap,
                    recent=song_core.recent(15), has_ann=bool(announce.broadcast_targets("song")), where=announce.broadcast_label("song"))

    _search_at: dict[int, float] = {}

    @app.get("/p/me/songs/search")
    def songs_search():
        """先搜再挑：返回几首候选（歌名、歌手、平台、编号、封面），页面上点选一首再点歌。"""
        _ext_or_404("song")
        role, bad = need_login()
        if bad:
            return jsonify(error="手机登录已失效"), 401
        now = time.time()                               # 照老系统：每人每秒最多搜一次，免得把音乐平台的接口刷爆
        if now - _search_at.get(role["id"], 0) < 1:
            return jsonify(error="搜得太快了，稍等一下"), 429
        _search_at[role["id"]] = now
        if len(_search_at) > 5000:
            _search_at.clear()
        kw = request.args.get("q", "").strip()[:40]
        pf = request.args.get("platform") or None
        if pf not in ("qq", "163"):
            pf = None
        if not kw:
            return jsonify(songs=[])
        try:
            songs = app.config["SONG_CANDIDATES"](kw, pf)
        except RuntimeError as e:
            return jsonify(error=str(e)), 502
        keep = ("platform", "id", "mid", "title", "artist", "cover")
        return jsonify(songs=[{k: x.get(k, "") for k in keep} for x in songs])

    @app.post("/p/me/songs/pick")
    def songs_pick():
        _ext_or_404("song")
        role, bad = need_login()
        if bad:
            return bad
        f = request.form
        text = f.get("keyword", "").strip()[:80]
        msg = f.get("message", "").strip()[:60]
        to_id = f.get("to", type=int) or 0
        pf = f.get("platform") or None
        if pf not in ("qq", "163"):
            pf = None
        back = redirect(url_for("songs_page"))
        if not text:
            flash("写上歌名（可以加歌手），或者贴一个 B 站链接")
            return back
        why = _gate(role, "点歌", text, msg)
        if why:
            flash(why)
            return back
        why = song_core.limit_reached(role["id"])
        if why:
            flash(why.replace("🎵 ", ""))
            return back
        if not announce.broadcast_targets("song"):
            flash("管理员还没设置戏群或公告群，点歌暂时发不出去")
            return back
        to_name = ""
        if to_id:
            to = phonecodes.role_by_id(to_id)
            if not to or to["id"] == role["id"]:
                flash("选一个有效的对象，或者选「大家」")
                return back
            blk = blocks.get_block(to["id"], role["id"])
            if blk and not blk["silent"]:
                flash(f"{to['name']} 已拒绝你的联络")
                return back
            to_name = to["name"]
        req = {"platform": pf, "keyword": text, "to": to_name, "message": msg, "signer": ""}
        pick_pf, pick_id, pick_mid = f.get("pick_platform", ""), f.get("pick_id", "").strip(), f.get("pick_mid", "").strip()
        try:
            bili, _rest = song_core.find_bili(text)
            if pick_pf in ("qq", "163") and (pick_id or pick_mid):          # 在候选里点选了一首：按编号重新查，以平台为准
                sg, source = app.config["SONG_BY_PICK"](pick_pf, pick_id, pick_mid), "search"
                if sg and _gate(role, "点歌", sg["title"], sg.get("artist", "")):
                    flash("这首歌的名字里有不能发送的词，换一首吧")
                    return back
            elif bili:
                sg, source = app.config["SONG_BILI"](bili), "bili"
            else:
                sg, source = app.config["SONG_SEARCH"](text, pf), "search"
        except RuntimeError as e:
            flash(str(e))
            return back
        if not sg:
            flash(f"没搜到「{text}」，试试加上歌手")
            return back
        rid = song_core.record(role["id"], req, sg, source)
        err = app.config["SONG_ANNOUNCE"](req, sg)
        if err:
            song_core.delete(rid)
            flash(f"没能送到{announce.broadcast_label('song') or '群里'}，稍后再试")
            return back
        song_core.mark_announced(rid)
        flash(f"已把《{sg['title']}》点{('给 ' + to_name) if to_name else '给大家'}，{announce.broadcast_label('song')}里能看到")
        return back
