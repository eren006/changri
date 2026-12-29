"""只有主账号可执行整台官骰更换。"""

import sqlite3
import time
from flask import flash, session, make_response, redirect, render_template, request, url_for

from ..core import official_check, loopbridge, move_guard, botconf, db, official_move as move, updater


def register(app, owner_required):
    @app.route("/bots/replace", methods=["GET", "POST"])
    @owner_required
    def replace_official():
        if request.method == "POST":
            form = request.form
            action = form.get("action")
            ticket = form.get("ticket", "")
            rid = form.get("row", "")
            try:
                if action == "remove_backup":
                    move_guard.remove(ticket, form.get("confirm_old", "").strip())
                    flash("已删除这次更换前的备份。更换记录和当前资料仍保留。")
                    return redirect(url_for("replace_official") + "#history")
                if action == "start":
                    move.start(
                        form.get("old", ""), form.get("new", "").strip(), form.get("secret", "").strip()
                    )
                    flash("更换前的完整备份已保存。请把每条指令单独交给对应的本人。")
                elif action == "issue":
                    move.issue(ticket, rid)
                    flash("已生成新指令，原指令失效。请私下交给本人。")
                elif action == "confirm":
                    move.confirm(ticket, rid, form.get("receipt", "").strip())
                    flash("已核对。")
                elif action == "probe":
                    loopbridge.run(official_check.probe(ticket, rid))
                    flash("这个群已通过主动发言检查。")
                elif action == "review":
                    move.review(ticket, accepted=form.get("untested") == "yes")
                    flash("已在副本上试迁移，仍未启用新官骰。")
                elif action in ("cancel", "activate"):
                    move.finish(ticket, action == "activate")
                    flash(
                        "已进入试运行。请先检查对账结果，确认保留后再恢复收发。"
                        if action == "activate"
                        else "已撤回，原官骰仍停用，原资料保留。"
                    )
                elif action in ("undo", "keep"):
                    move.undo(ticket, keep=action == "keep")
                    flash(
                        "已确认保留新官骰。请重新登记管理员和额外账号，检查群权限，重新领取小手机链接。"
                        if action == "keep"
                        else "已回到原官骰，仍保持停用。两份资料都已保留。"
                    )
                    if action == "keep":
                        return redirect(url_for("replace_official", register=form.get("bot")))
                    return redirect(url_for("bots_page"))
                elif action == "register":
                    result = move.registration(form.get("bot"), ticket=ticket, issue_tag=rid)
                    move.require(result, "请先确认保留新官骰，再生成管理员码。")
                    return redirect(url_for("replace_official", register=result["new"]) + "#admin" + rid)
                else:
                    flash("操作已过期，请刷新后再试。", "error")
            except loopbridge.StillRunning:
                flash("还在等待回复，请稍后刷新，不要重复点击。", "error")
            except move.Stop as e:
                if action in ("issue", "confirm") and len(rid) == 24:
                    session["move_failed"] = (rid, str(e))
                else:
                    flash(str(e), "error")
            except (sqlite3.Error, OSError, updater.UpdateError):
                flash("资料暂时无法核对，请检查可用空间并稍后刷新，确认进度再继续。", "error")
            target = url_for("replace_official")
            if action == "start" and form.get("old", "").isdigit():
                target = url_for("replace_official", old=form["old"])
            if action == "probe" and rid.isalnum():
                target += "#check" + rid
            if action in ("issue", "confirm") and rid.isalnum():
                target += "#r" + rid
            return redirect(target)
        with db.get_global_conn() as c:
            p = move.read(c)
            last = move.recent(c)
            history = move_guard.history(c)
        count = sum(bool(r.get("match") and not r.get("code")) for r in p.get("rows", []))
        accounts = botconf.list_accounts() if not (p or last) else []
        selected = next(
            (a for a in accounts if not a["enabled"] and a["app_id"] == request.args.get("old")), None
        )
        registration = move.registration(request.args.get("register")) if request.args.get("register") and not (p or last) else None
        if last or registration:
            step = 6
        elif p:
            step = 5 if p.get("review") else 4 if count == len(p["rows"]) else 3
        else:
            step = 2 if selected else 1
        failed_row, failed_reason = session.pop("move_failed", ("", ""))
        checks = list(official_check.groups(p)) if step in (4, 5) else []
        resp = make_response(
            render_template(
                "replace_official.html",
                p=p, history=history,
                last=registration or last, registration=registration,
                count=count,
                now=time.time(),
                accounts=accounts,
                selected=selected,
                failed_row=failed_row, failed_reason=failed_reason,
                interrupted=step == 5 and db.workspace_path(p["new"]).parent.exists(),
                checks=checks, online=bool(p and official_check.connected(p["new"])),
                untested=any(not g["plain"] or not g["push"] for g in checks),
                checking=any(g["waiting"] for g in checks),
                step=step,
            )
        )
        resp.headers["Cache-Control"] = "no-store"
        return resp
