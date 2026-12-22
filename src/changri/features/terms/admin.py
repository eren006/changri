"""设置平台 · 叫法：约会、电话这些词一张表，一次改完；约会、电话下面还能加小类（core/datekinds.py）。
小类那几行的样子和点选在 admin/templates/_kind_rows.html，限定条件的规则在 core/limits.py。"""
from flask import flash, redirect, render_template, request, url_for

from changri.core import datekinds, limits, milestone, roles, specials, terms
from changri.core.db import set_config

PRE = {"约会": "", "电话": "call_"}              # 大类 → 页面上格子名字的开头


def _group(kind: str, base: dict, rows: list[dict]) -> dict:
    return {"pre": PRE[kind], "tap": kind == "电话", "eg": {"约会": "秘密约会 时间 地点 对方", "电话": "深夜电话 时间 对方"}[kind], "base": base, "rows": rows}


def _saved(kind: str) -> dict:
    st, on = datekinds.state(kind), milestone.announce_on(kind)
    return _group(kind, {**st["base"], "lim": datekinds.limits_of(0, kind), "on": on, "on_was": "1" if on else "0"},
                  [{**x, "key": str(x["id"]), "lim": datekinds.limits_of(x["id"], kind), "open": datekinds.open_count(x["id"], kind)} for x in st["items"]])


def _form(kind: str, f) -> dict:
    """页面上填的（没存成时照原样还给管理员）。key：已有的是编号，新加的是 n 开头。"""
    p, rows = PRE[kind], []
    for key in f.getlist(f"{p}sub"):
        rid = int(key) if key.isdigit() else 0
        rows.append({"id": rid, "key": key if rid else f"n{len(rows)}", "name": f.get(f"{p}sub_name_{key}", "").strip(),
                     **{k: f.get(f"{p}sub_{k}_{key}") == "1" for k in ("on", "use", "tap")},
                     "lim": limits.from_form(f, f"{p}sub_", f"_{key}"), "open": datekinds.open_count(rid, kind) if rid else 0})
    return _group(kind, {**{k: f.get(f"{p}base_{k}") == "1" for k in ("on", "use", "tap")},
                         "lim": limits.from_form(f, f"{p}base_"), "on_was": f.get(f"{p}base_on_was", "")}, rows)


def register(app, login_required):
    def page(values: dict[str, str], groups: dict):
        rows = [{"word": w, "value": values.get(w, ""), "cmds": list(cmds)} for w, cmds in terms.COMMANDS.items()]
        return render_template("terms.html", rows=rows, changed=bool(terms.custom()), max_len=terms.MAX_LEN, kinds=groups, max_subs=datekinds.MAX,
                               can=limits.KEYS, tap_item=specials.where("SPEC_006"), days=limits.season_days(), roles=[{"id": r["id"], "name": r["name"]} for r in roles.list_all()])

    @app.route("/terms")
    @login_required
    def terms_page():
        return page(terms.custom(), {k: _saved(k) for k in PRE})

    @app.post("/terms")
    @login_required
    def terms_save():
        f = request.form
        new = {w: f.get(w, "").strip() for w in terms.WORDS}
        mine = {k: _form(k, f) for k, p in PRE.items() if f"{p}base_row" in f}        # 更新前就开着的旧页面没有小类那一块：不动它
        edits = {}
        for k, g in mine.items():
            gone = f.get(f"{PRE[k]}sub_del", type=int) or 0
            edits[k] = {"rows": g["rows"], "base": g["base"], "delete": gone, "seen": f.get(f"{PRE[k]}sub_seen_{gone}", type=int) or 0}
        why = datekinds.save_all(edits, new)
        if why:
            flash(f"没有保存：{why}", "error")
            return page(new, {k: mine.get(k) or _saved(k) for k in PRE})             # 填的留着，改一个词就行，不用全部重填
        for k, g in mine.items():
            on = "1" if g["base"]["on"] else "0"
            if g["base"]["on_was"] != on:                  # 没动过就不存：开着这页时进了 D0、播报自动打开了，不能又被这页关回去
                set_config(milestone.switch_key(k), on)
        flash("叫法已保存，马上生效")
        return redirect(url_for("terms_page"))

    @app.post("/terms/reset")
    @login_required
    def terms_reset():
        terms.reset()
        flash("七个词全部换回默认叫法了")
        return redirect(url_for("terms_page"))
