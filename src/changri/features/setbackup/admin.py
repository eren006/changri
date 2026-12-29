"""设置平台 · 备份设置：存到长日官网（恢复码）、存成文件、找回。整个后台共用一页，还没接机器人的时候也能打开（重装后就是从这里找回）。
对比页上打开的那一份只放在内存里半小时：里面可能有解开了的机器人密钥，不写硬盘、不进 cookie。"""
import secrets
import time
from functools import wraps
from urllib.parse import urlparse

from flask import Response, abort, flash, redirect, render_template, request, session, url_for

from changri.core import botconf, cloudbackup, netcheck, qqpool, setbackup
from changri.core.db import list_bot_ids, use_bot

KEEP = 1800
_open: dict[str, dict] = {}              # 记号 → 打开着的那一份
KIND = {"first": "第一次存", "auto": "自动存的", "manual": "手动存的", "wipe": "换季收尾前"}
GUIDE_TXT = """长日bot 的恢复码：{code}

重装以后怎么用：
1. 把长日bot 重新装好（https://system.changri.work 有安装指南），打开后台，重新设一个登录账号。
2. 在后台点「设置 → 备份设置」，在「找回设置」里填上面这个恢复码，点「找回」，看一眼，点「恢复选中的」。
3. 换了服务器的，要把新服务器的 IP 加进 QQ 开放平台的白名单，后台「机器人接入」页有一步步的说明。
4. 用 QQ 小号的，要重新装 LLBot，用小号扫码登录，再打开连接。备份设置页的「重装后怎么恢复」里有要填的端口和 Token。

有这个码的人就能拿到你的设置，不要发到群里。
"""


def _keep(d: dict) -> str:
    now = time.time()
    for k in [k for k, v in _open.items() if now - v["ts"] > KEEP]:
        _open.pop(k, None)
    while len(_open) >= 5:
        _open.pop(min(_open, key=lambda k: _open[k]["ts"]))
    t = secrets.token_urlsafe(16)
    _open[t] = {**d, "ts": now, "uid": session.get("uid")}
    return t


def _got(t: str) -> dict | None:
    d = _open.get(t or "")
    return d if d and d["uid"] == session.get("uid") and time.time() - d["ts"] <= KEEP else None


def _bots() -> list[dict]:
    return [{"id": a["app_id"], "name": a["note"] or f"机器人 {a['app_id'][-4:]}"} for a in botconf.list_accounts()]


def _small() -> list[dict]:
    """每个机器人连着的 QQ 小号：LLBot 里要填的端口和 Token。"""
    out = []
    for b in _bots():
        with use_bot(b["id"]):
            for ln in qqpool.links():
                try:
                    u = urlparse(ln["url"])
                    port, here = u.port or "", u.hostname in ("127.0.0.1", "localhost")
                except ValueError:
                    port, here = "", False
                out.append({"bot": b, "name": ln["name"], "port": port, "token": ln["token"], "here": here, "url": ln["url"]})
    return out


def _view(d: dict, args) -> list[dict]:
    """对比页：备份里的每个机器人要恢复到哪、哪几块不一样。"""
    mine, rows = setbackup.targets(), []
    ids = {b["id"] for b in mine}
    back = {str(a.get("app_id")) for a in (d.get("private") or {}).get("bots") or []}
    for b in d["pack"]["bots"]:
        if b["id"] in ids:
            to, how = b["id"], "same"
        elif b["id"] in back:                               # 这台机器上还没有，但备份里有它的密钥：恢复时先接回来
            to, how = b["id"], "add"
        else:
            to, how = args.get("to_" + b["id"], ""), "pick"
            to = to if to in ids else ""
        if how == "add":
            secs = [{"id": k, "label": label, "mode": m, "new": [], "changed": [], "only": []} for k, label, m in setbackup.SECTIONS if b["s"].get(k)]
        else:
            secs = setbackup.diff(to, b) if to else []
        rows.append({"id": b["id"], "name": b["name"], "to": to, "how": how, "secs": secs})
    return rows


def register(app, login_required):
    def owner(view):
        @wraps(view)
        @login_required
        def wrapper(*a, **k):
            if not session.get("owner"):
                abort(403)
            return view(*a, **k)
        return wrapper

    def home(anchor: str = ""):
        return redirect(url_for("setbackup_page") + anchor)

    def trying(fn, anchor: str = ""):
        """做一件要连官网的事：成了说结果，没成说为什么。"""
        try:
            msg = fn()
        except cloudbackup.CloudError as e:
            flash(f"没办成：{e}", "error")
        else:
            if msg:
                flash(msg)
        return home(anchor)

    @app.route("/setbackup")
    @owner
    def setbackup_page():
        st, undo = cloudbackup.state(), cloudbackup.undo_info()
        left = _got(session.get("setbackup_done", ""))
        code = st.get("code", "")
        return render_template("setbackup.html", on=bool(code), code=cloudbackup.show(code), seen=bool(st.get("seen")), st=st, bots=_bots(), small=_small(),
                               undo=undo, left=left, ip=netcheck.public_ip_cached(), manual_max=cloudbackup.MANUAL_PER_DAY, sections=[s[1] for s in setbackup.SECTIONS])

    @app.post("/setbackup/start")
    @owner
    def setbackup_start():
        def go():
            cloudbackup.start(request.form.get("secrets") == "1")
        return trying(go)

    @app.post("/setbackup/seen")
    @owner
    def setbackup_seen():
        if cloudbackup.on():
            cloudbackup._update(seen=1)
        return home()

    @app.route("/setbackup/code.txt")
    @owner
    def setbackup_code():
        if not cloudbackup.on():
            abort(404)
        return _file(GUIDE_TXT.format(code=cloudbackup.show(cloudbackup.state()["code"])).replace("\n", "\r\n").encode("utf-8-sig"), "长日bot恢复码.txt", "text/plain")

    @app.post("/setbackup/now")
    @owner
    def setbackup_now():
        return trying(cloudbackup.save_now)

    @app.post("/setbackup/rotate")
    @owner
    def setbackup_rotate():
        def go():
            cloudbackup.rotate()
            return "恢复码换好了，旧的已经不能用。把新的存到别的地方。"
        return trying(go)

    @app.post("/setbackup/secrets")
    @owner
    def setbackup_secrets():
        return trying(lambda: cloudbackup.set_secrets(request.form.get("on") == "1"))

    @app.post("/setbackup/stop")
    @owner
    def setbackup_stop():
        def go():
            cloudbackup.stop()
            return "已经停止，长日官网上存的都删掉了，恢复码也作废了。"
        return trying(go)

    # ---------- 存成文件 ----------

    def _file(data: bytes, name: str, mime: str):
        from urllib.parse import quote
        return Response(data, mimetype=mime, headers={"Content-Disposition": f"attachment; filename=\"changri-backup\"; filename*=UTF-8''{quote(name)}", "Cache-Control": "no-store"})

    @app.route("/setbackup/file")
    @owner
    def setbackup_file():
        return _file(setbackup.dump(setbackup.pack()), f"长日bot设置备份-{time.strftime('%Y-%m-%d')}.json", "application/json")

    @app.post("/setbackup/upload")
    @owner
    def setbackup_upload():
        f = request.files.get("file")
        if not f or not f.filename:
            flash("先选一个备份文件。", "error")
            return home("#file")
        try:
            p = setbackup.load(f.read(setbackup.MAX_BYTES + 1))
        except setbackup.BadPack as e:
            flash(str(e), "error")
            return home("#file")
        return redirect(url_for("setbackup_restore", t=_keep({"pack": p, "private": None, "copies": [], "copy": 0, "code": "", "reissued": False})))

    # ---------- 找回 ----------

    @app.post("/setbackup/find")
    @owner
    def setbackup_find():
        old = _got(request.form.get("t", ""))                  # 对比页上换一份日期：码还记着，不用重填
        text = old["code"] if old else request.form.get("code", "")
        try:
            d = cloudbackup.find(text, request.form.get("copy", type=int) or 0)
        except cloudbackup.CloudError as e:
            flash(str(e), "error")
            return home("#find")
        return redirect(url_for("setbackup_restore", t=_keep(d)))

    @app.route("/setbackup/restore")
    @owner
    def setbackup_restore():
        t = request.args.get("t", "")
        d = _got(t)
        if not d:
            flash("这一页放得太久了，再填一次恢复码（或者重新选一次文件）就好。", "error")
            return home("#find")
        priv = d["private"] or {}
        have = {b["id"] for b in _bots()}
        small = {b: len(x.get("links") or []) for b, x in (priv.get("small") or {}).items()}
        return render_template("setbackup_restore.html", t=t, d=d, rows=_view(d, request.args), mine=setbackup.targets(), kinds=KIND, small=small,
                               adding=[a for a in priv.get("bots") or [] if str(a.get("app_id")) not in have],
                               locked=any(c["id"] == d["copy"] and c["locked"] for c in d["copies"]), can_adopt=bool(d["code"]) and not cloudbackup.on())

    @app.post("/setbackup/restore")
    @owner
    def setbackup_apply():
        f = request.form
        d = _got(f.get("t", ""))
        if not d:
            flash("这一页放得太久了，刚才没有恢复任何东西。再填一次恢复码（或者重新选一次文件）就好。", "error")
            return home("#find")
        priv, notes, done = d["private"], [], []
        if f.get("bots") == "1":
            names = cloudbackup.add_accounts(priv)
            if names:
                done.append(f"接回了机器人：{'、'.join(names)}")
        ids, todo = set(list_bot_ids(False)), []
        available = {item["id"] for item in setbackup.targets()}
        for b in d["pack"]["bots"]:
            to, secs = f.get("to_" + b["id"], ""), [k for k in f.getlist("s_" + b["id"]) if k in setbackup.LABELS]
            if secs and to in available:
                if (":" in to or ":" in b["id"]) and to != b["id"] and "groups" in secs:
                    secs.remove("groups")
                    notes.append("季度不同，群设置已保留。请在对应季度里核对群。")
                if not secs:
                    continue
                todo.append((to, b, secs))
            elif secs and to:
                notes.append(f"「{b['name']}」的设置没有恢复：这台机器上还没有接这个机器人。先到「机器人接入」把它接好，再回来恢复一次。")
        if todo:
            what: dict[str, list[str]] = {}
            for to, _b, secs in todo:
                what[to] = sorted({*what.get(to, []), *secs})
            cloudbackup.keep_undo(what)                       # 先把现在的样子留一份，后悔了能退回
        for to, b, secs in todo:
            notes += setbackup.apply(to, b, secs, d["pack"]["machine"])
        if todo:
            done.append(f"恢复了 {sum(len(s) for _t, _b, s in todo)} 块设置")
        if f.get("small") == "1":
            n1 = n2 = 0
            for bid in (priv or {}).get("small") or {}:
                if bid in ids:
                    a, b_, bad = cloudbackup.add_small(bid, priv)
                    n1, n2, notes = n1 + a, n2 + b_, notes + bad
            if n1 or n2:
                done.append(f"接回了 {n1} 个 QQ 小号的连接、{n2} 个群")
        if d["code"] and f.get("adopt") == "1" and not cloudbackup.on():
            try:
                new = cloudbackup.adopt(d["code"], d["reissued"], bool(priv))
                done.append("以后每天接着自动存" + ("。恢复码换成了新的，请把下面这个存到别的地方，刚才用的那个已经不能用了；密钥和 QQ 小号要不要一起存，也在下面打开" if new else "，还是用这个恢复码"))
            except cloudbackup.CloudError as e:
                notes.append(f"设置恢复好了，但是自动存没有打开：{e}过一会儿再到这一页打开。")
        d.pop("private", None)                                # 用完了，解开的密钥不再留在内存里
        _open.pop(f.get("t", ""), None)
        if not done:
            flash("没有恢复任何东西" + ("，原因写在下面。" if notes else "：一项都没有勾。"), "error")
        else:
            flash("；".join(done) + "。")
        session["setbackup_done"] = _keep({"notes": notes, "steps": True})
        return home("#guide" if done and not notes else "")

    @app.post("/setbackup/undo")
    @owner
    def setbackup_undo():
        notes = cloudbackup.undo()
        flash("退回到恢复之前的样子了。恢复时新加进来的东西还在，不想要的到各自的页面删。")
        session["setbackup_done"] = _keep({"notes": notes, "steps": False})
        return home()
