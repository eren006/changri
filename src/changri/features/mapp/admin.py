"""设置平台 · 手机首页 /m。页面是一个壳（mapp.html），数据走 /m/data，操作走 /m/do，都要登录；写操作查 CSRF（跟别的表单一样）。"""
import logging
import re

from flask import g, jsonify, make_response, redirect, render_template, request, session, url_for

from werkzeug.exceptions import BadRequestKeyError

from changri.admin.remote import LOCAL, is_blocked_path
from changri.core import adminpush, appstatus, httpsproxy, webusers, loopbridge, mapp, messaging, roles, rooms as rooms_core, season as season_core, terms
from changri.features.mapp import more, myphone, pages as P, shop
from changri.core.db import current_bot, list_bot_ids, set_config

log = logging.getLogger("changri.admin")
NEED_APP = "ChangriAdminApp/"
SW_JS = """// 只管收通知、点通知打开；不拦任何请求，网页端不受影响
self.addEventListener('install',function(){self.skipWaiting()});
self.addEventListener('activate',function(e){e.waitUntil(self.clients.claim())});
self.addEventListener('push',function(e){var d={};try{d=e.data?e.data.json():{}}catch(_){}
e.waitUntil(self.registration.showNotification(d.title||'长日后台',{body:d.body||'有新情况',tag:d.tag||'admin',silent:!d.ring,icon:'/static/app/icon-192.png',data:{url:/^\\/(?!\\/)/.test(d.url||'')?d.url:'/m'}}))});
self.addEventListener('notificationclick',function(e){e.notification.close();var u=(e.notification.data&&e.notification.data.url)||'/m';
e.waitUntil(self.clients.matchAll({type:'window',includeUncontrolled:true}).then(function(l){for(var i=0;i<l.length;i++)if('focus' in l[i]&&'navigate' in l[i]){return l[i].navigate(u).then(function(c){return(c||l[i]).focus()})}return self.clients.openWindow(u)}))});
"""

# 「全部」页：按平时要找的东西分，不照左侧菜单抄。(组, [(页面, 名字)])
PAGES = [
    ("这一季", [("season_page", "季度与出场"), ("lovemail_page", "心动信"), ("relations_page", "公知、二表与关系线"), ("official_page", "官约"), ("reviews_page", "复盘与弧长"), ("collect_page", "收集"), ("terms_page", "叫法"), ("sms_kinds_page", "短信种类"), ("words_page", "违禁词")]),
    ("玩法", [("extensions_page", "功能"), ("phone_page", "小手机"), ("forum_page", "论坛"), ("rpg_page", "物品与商城"), ("rpg_places_page", "地点"), ("rpg_attrs_page", "属性与货币"), ("rewards_page", "结戏奖励"), ("giftshop_page", "礼品店"), ("gacha_page", "抽取池"),
              ("sighting_page", "目击"), ("bottles_page", "漂流瓶"), ("precall_admin", "前置电话"), ("pairpick_page", "双选"), ("wishes_admin", "心愿"), ("autoreply_page", "自定义回复"), ("alarm_page", "群体闹钟"), ("images_page", "图片管理")]),
    ("跑团", [("trpg_page", "角色库"), ("trpglog_page", "日志"), ("decks_page", "牌堆"), ("longterm_page", "长期群")]),
    ("群和管理员", [("backup_pool_page", "备用群池"), ("qqlink_page", "QQ 小号与群号组"), ("msgmon_page", "消息监听"), ("admins_page", "QQ 管理员"), ("god_page", "角色")]),
    ("机器人和服务器", [("runtime_page", "运行状态"), ("update_page", "更新"), ("bots_page", "机器人接入"), ("accounts_page", "账号"), ("app_page", "登录的手机"), ("https_page", "HTTPS"), ("remote_page", "远程访问"), ("settings", "外观"), ("manual_page", "使用手册")]),
]
# 「全部」页上不铺开图标的几组，点了才弹出来：tile = 在「玩法」最后占一个图标，row = 最下面一行
TUCKED = {"跑团": "tile", "群和管理员": "row", "机器人和服务器": "row"}
SHORT = {"season_page": "季度", "relations_page": "关系线", "reviews_page": "复盘", "rpg_page": "物品商城", "rpg_attrs_page": "属性", "autoreply_page": "自动回复", "alarm_page": "闹钟", "images_page": "图片"}
OWNER_ONLY = {"runtime_page", "update_page", "setbackup_page", "https_page", "remote_page", "wizard"}


def register(app, login_required):
    def page_url(ep: str, **kw) -> str:
        from changri.admin.common import GLOBAL_ENDPOINTS
        u = url_for(ep, **kw) + ("#look" if ep == "settings" else "")        # 手机上从「外观」进来，直接到挑颜色那一段
        return u[len(request.script_root):] if ep in GLOBAL_ENDPOINTS else u

    # ---------- iPhone 一律要 HTTPS（作者 2026-11-30）：主屏幕、登录、以后的推送都靠它 ----------

    def plain_ios() -> bool:
        """iPhone / iPad 用没加密的地址打开。服务器本机（隧道）不算；iPadOS 的 Safari 自称 Mac，由页面里的脚本补认。"""
        return request.scheme != "https" and request.remote_addr not in LOCAL and bool(re.search(r"iPhone|iPad|iPod", request.headers.get("User-Agent", "")))

    @app.before_request
    def ios_needs_https():
        if request.path in ("/m", "/m/") or (request.path == "/login" and request.args.get("m") == "1"):
            if plain_ios():                                  # 连登录页都不给：密码一个字都不会明文发出去
                return redirect("/ios")
        return None

    @app.route("/ios")
    def ios_page():
        resp = make_response(render_template("mapp_ios.html", port=httpsproxy.ADMIN_HTTPS_PORT))
        resp.headers["Cache-Control"] = "no-store"
        return resp

    @app.route("/ios/status")
    def ios_status():
        """没登录也能问（这时还不能登录）。只说开没开、加密地址是什么。"""
        on = httpsproxy.active() and bool(httpsproxy.subject())
        resp = jsonify(state="on" if on else "wait" if httpsproxy.enabled() else "off", url=f"https://{httpsproxy.subject()}:{httpsproxy.ADMIN_HTTPS_PORT}" if on else "")
        resp.headers["Cache-Control"] = "no-store"
        return resp

    # ---------- iPhone 的系统通知（core/adminpush.py） ----------

    @app.route("/m-sw.js")
    def admin_sw():
        resp = make_response(SW_JS)
        resp.headers["Content-Type"] = "text/javascript; charset=utf-8"
        resp.headers["Cache-Control"] = "no-cache"
        return resp

    @app.route("/m/pushkey")
    @login_required
    def m_pushkey():
        mine = adminpush.mine(webusers.get_user(session["uid"]), request.args.get("e", "")[:600])
        return jsonify(key=adminpush.public_key(), on=bool(mine), ring=bool(mine and mine["ring"]))

    def bots() -> list[dict]:
        from changri.core import quarter_access
        return [{"id": b["id"], "label": b["label"], "online": b["online"], "long": b["long"], "me": b["id"] == current_bot()} for b in appstatus._bots()
                if quarter_access.can_see(b["id"], session["uid"], session.get("owner"))]

    @app.route("/m")
    @login_required
    def m_home():
        return render_template("mapp.html", in_app=NEED_APP in request.headers.get("User-Agent", ""), has_bot=bool(list_bot_ids(False)))

    def setup() -> dict | None:
        """开季前清单（跟网页总览上的是同一份）：没在季度里、或者还在筹备期才给；开了季就收起来。go = App 里有这一页。"""
        if season_core.phase() not in ("none", "prep"):
            return None
        from changri.admin import checklist
        nat = {page_url(ep): go for ep, go in P.NATIVE.items() if ep in app.view_functions}
        try:
            cl = checklist.summary(page_url)
        except Exception:  # noqa: BLE001  清单算不出来不能把首页弄挂
            log.exception("手机首页：开季前清单算不出来")
            return None
        rows = [{"key": x["key"], "t": x["title"], "s": x["hint"], "done": bool(x["done"]), "manual": bool(x.get("manual")), "href": x["href"], "go": "settings" if x["key"] == "settings" else nat.get(x["href"], "")} for x in cl["rows"]]
        return {"rows": rows, "done": cl["done"], "total": cl["total"]}

    @app.route("/m/data")
    @login_required
    def m_data():
        rs = mapp.rooms_open()
        st = appstatus.status()
        return jsonify(today=mapp.today(), setup=setup(), todos=mapp.todos(rs), rooms=rs, groups=mapp.groups(), bots=bots(), latest=st["latest"] if session.get("owner") and not request.environ.get("changri.remote") else "", owner=bool(session.get("owner")),
                       words={w: terms.tr(w) for w in terms.WORDS})

    @app.route("/m/people")
    @login_required
    def m_people():
        return jsonify(people=mapp.people())

    @app.route("/m/person/<int:role_id>")
    @login_required
    def m_person(role_id):
        p = mapp.person(role_id)
        return jsonify(person=p) if p else (jsonify(error="没有这个人"), 404)

    @app.route("/m/goods")
    @login_required
    def m_goods():
        return jsonify(goods=mapp.goods())

    @app.route("/m/fix")
    @login_required
    def m_fix():
        from changri.admin.common import _public_ip_cached
        appstatus.forget()
        d = mapp.diagnose(_public_ip_cached)
        for f in d["fix"]:
            if f.get("page") and request.environ.get("changri.remote") and is_blocked_path(page_url(f["page"])):
                f["text"] += "（要在服务器上打开后台做）"
            elif f.get("page"):
                f["href"] = page_url(f["page"]) + ("#" + f["anchor"] if f.get("anchor") else "")
        return jsonify(d)

    @app.route("/m/all")
    @login_required
    def m_all():
        """「全部」的清单，和给搜索用的：每个页面、手册里的每件事、每一个设置项。"""
        from changri.core import extensions
        from changri.features.manual import admin as manual
        off, owner = extensions.disabled_nav(), session.get("owner")
        if request.environ.get("changri.remote"):          # 从公网打不开的页面不列
            off = off | {ep for _t, items in PAGES for ep, _n in items if is_blocked_path(page_url(ep))}
        groups = [{"title": t, "tuck": TUCKED.get(t, ""), "items": [{"id": ep, "name": n, "short": SHORT.get(ep, n), "href": page_url(ep), "go": P.NATIVE.get(ep, "")} for ep, n in items
                                         if ep not in off and ep in app.view_functions and (owner or ep not in OWNER_ONLY)]} for t, items in PAGES]
        where = {f["key"]: c["id"] for c in manual._cards() for f in c["fields"]}
        tasks = []
        for title, _lede, items in manual.TASKS:
            for q, target, note in items:
                go = f"settings/{where[target[1]]}" if target[0] == "set" else P.NATIVE.get(target[1], "") if target[0] == "page" else ""
                href = "" if go or target[0] != "page" or target[1] in off or (target[1] in OWNER_ONLY and not owner) else page_url(target[1], **target[2])
                if go or href:
                    tasks.append({"q": q, "go": go, "href": href, "more": note[:60]})
        return jsonify(groups=[g for g in groups if g["items"]], tasks=tasks)

    @app.route("/m/find")
    @login_required
    def m_find():
        return jsonify(items=P.find_items())

    @app.route("/m/page/<path:name>")
    @login_required
    def m_page(name):
        kind, _, arg = name.partition("/")
        p = P.PAGES[kind](arg) if kind in P.PAGES else None
        return jsonify(p) if p else (jsonify(error="这一项已经不在了"), 404)

    @app.route("/m/switches")
    @login_required
    def m_switches():
        from changri.admin import quick
        mine = [{"key": f"cfg:{r['key']}", "label": r["label"], "on": bool(r.get("checked")), "desc": r["card"]}
                for r in quick.mine_rows(session.get("uid"), page_url) if r["kind"] == "bool" and r["ok"]]    # 自己挑的「快速开关」放最前面（数字、选项在网页总览上改）
        return jsonify(groups=([{"title": "快速开关", "rows": mine}] if mine else []) +
                       [{"title": t, "rows": [{"key": r["key"], "label": r["label"], "on": r["on"], "desc": r["desc"]} for r in rows if "on" in r]}
                        for t, rows, _fold in quick.groups(page_url) if any("on" in r for r in rows)])

    # ---------- 操作 ----------

    def push(role_id: int, text: str) -> bool:
        from changri.core.qqsend import make_send
        ok, why = loopbridge.run(messaging.push_to_role(role_id, text, make_send()))
        if not ok:
            log.warning("手机首页：发给角色 %s 没成功：%s", role_id, why)
        return ok

    # ---------- 没做成时的引导：标题、步骤、一个能点的按钮（go App 的页面 / href 网页 / act 接着做） ----------

    def guide(title, *steps, **more):
        return {"title": title, "steps": list(steps), **more}

    def unreachable(role):
        """发不到这个人的个人群：没有群，和有群但发不进去，办法不一样。"""
        if not any(g["group_openid"] for g in roles.list_groups(role["id"])):
            return guide(f"{role['name']} 还没有个人群", "建一个群，把机器人和 TA 都拉进去", "点下面拿认群码，发给 TA", "TA 在那个群里发出来，就绑好了", btn="拿认群码", act="bindcode", arg={"role": role["id"]})
        return guide(f"发不进 {role['name']} 的个人群", "看机器人还在不在那个群里，不在就重新拉进去", "让群主点机器人的头像，打开「允许机器人主动在群聊内发言」", "都没问题，过几分钟再发一次")

    NEED_BOT = {"cancel", "remind", "remind_all", "rel", "nag", "deliver", "say", "official"}

    def bot_down():
        b = next((x for x in appstatus._bots() if x["id"] == current_bot()), None)
        return bool(b) and not b["online"]

    def do_bindcode(f):
        r = roles.get_role(int(f["role"]))
        if not r:
            return False, "这个人已经不在了"
        code = roles.npc_bind_code(r["id"])
        return True, "拿到了", guide(f"{r['name']} 的认群码", "把下面这句发给 TA", "TA 在自己的群里（机器人也在）发出来", copy=f"认群 {code}", note="24 小时内有效。")

    ALREADY = "刚提醒过了，10 分钟后能再提醒"

    def claimed(key, send):
        """占住、发；没发出去就放开。还在发的（StillRunning）不放，免得再点一次发两遍。返回 None = 别人刚提醒过。"""
        if not mapp.claim(key):
            return None
        try:
            ok = send()
        except loopbridge.StillRunning:
            raise
        except Exception:
            mapp.unclaim(key)
            raise
        if not ok:
            mapp.unclaim(key)
        return ok

    def remind_room(r):
        """只发到各自的个人群。一个人出错不耽误别人。返回发到的名字；None = 刚提醒过。"""
        kind, ok, slow = terms.tr(r["kind"]), [], None

        def each():
            nonlocal slow
            for i, n in zip(r["wait_ids"], r["wait"]):
                try:
                    if push(i, f"⏰ {kind} R{r['id']}（{' × '.join(r['who'])}）轮到你回了，已经等了 {max(1, round(r['hours']))} 小时。"
                               + (f"群号 {r['group']}" if r["group"] else "")):
                        ok.append(n)
                except loopbridge.StillRunning as e:
                    slow = e
                except Exception:  # noqa: BLE001
                    log.exception("提醒 %s 没成功", n)
            if slow and not ok:
                raise slow
            return ok
        return claimed(f"room:{r['id']}:{'-'.join(map(str, r['wait_ids']))}", each)

    def remind_rel(x, role):
        other = x["b_name"] if x["waiting_on"] == x["a_name"] else x["a_name"]
        return claimed(f"rel:{x['rel_id']}:{x['count']}", lambda: push(role["id"], f"⏰ 你和 {other} 的关系线轮到你了，已经等了 {round(x['hours'])} 小时。发「查看关系线 {other}」接着写。"))

    def do_remind(f):
        """催这一场在等的人。"""
        r = next((x for x in mapp.rooms_open() if x["id"] == int(f["room"])), None)
        if not r:
            return False, "这一场已经结束了"
        if not r["wait"]:
            return False, "已经有人回了，不用提醒"
        ok = remind_room(r)
        if ok is None:
            return False, ALREADY
        if not ok:
            return False, "没发出去", unreachable(roles.get_role(r["wait_ids"][0]))
        mapp.snooze(f"room:{r['id']}:{'-'.join(map(str, r['wait_ids']))}")
        return True, f"已提醒{'、'.join(ok)}"

    def do_rel(f):
        from changri.core import relations
        x = next((x for x in relations.waiting_lines() if x["rel_id"] == int(f["rel"])), None)
        role = roles.get_role_by_name(x["waiting_on"]) if x else None
        if not role:
            return False, "这条关系线已经有人回了"
        ok = remind_rel(x, role)
        if ok is None:
            return False, ALREADY
        if not ok:
            return False, "没发出去", unreachable(role)
        mapp.snooze(f"rel:{x['rel_id']}:{x['count']}")
        return True, f"已提醒{role['name']}"

    def do_remind_all(f):
        """首页的「全部提醒」：只提醒看到的那几张，等的这段时间里有人回了的跳过。各发各的个人群。"""
        from changri.core import relations
        rs = mapp.rooms_open()
        now_ = {t["key"]: t for t in mapp.todos(rs) if t["act"] in ("remind", "rel")}
        keys = [x for x in dict.fromkeys(f["keys"].split(",")) if x][:50]
        sent, bad, dup, gone, slow = [], [], 0, 0, 0
        for key in keys:
            t = now_.get(key)
            r = next((x for x in rs if x["id"] == t["arg"]["room"]), None) if t and t["act"] == "remind" else None
            x = next((x for x in relations.waiting_lines() if x["rel_id"] == t["arg"]["rel"]), None) if t and t["act"] == "rel" else None
            role = roles.get_role_by_name(x["waiting_on"]) if x else None
            if not r and not role:
                gone += 1
                continue
            names = list(r["wait"]) if r else [role["name"]]
            try:
                ok = remind_room(r) if r else ([role["name"]] if (done := remind_rel(x, role)) else done)
            except loopbridge.StillRunning:
                slow += 1
                mapp.snooze(key)
                continue
            except Exception:  # noqa: BLE001  一张出错不耽误别的
                log.exception("全部提醒：%s 没成功", key)
                ok = []
            if ok is None:
                dup += 1
                continue
            sent += ok or []
            bad += [n for n in names if n not in (ok or [])]
            if ok:
                mapp.snooze(key)
        sent, bad = list(dict.fromkeys(sent)), list(dict.fromkeys(bad))
        more = "".join([f"，{slow} 件还在发" if slow else "", f"，{dup} 件刚提醒过" if dup else "", f"，{gone} 件已经不用提醒" if gone else ""])
        msg = (f"已提醒 {len(sent)} 个人" if sent else "没有要提醒的" if not bad and not slow else "没发出去" if bad else "正在发") + more
        return bool(sent or slow or not bad), msg, (
            guide(f"{len(bad)} 个人没收到", "没收到的：" + "、".join(bad), *([msg] if sent or more else []), "没有个人群的，到「玩家」里点开 TA 拿认群码", "有群的，看机器人还在不在群里，让群主打开「允许机器人主动在群聊内发言」") if bad else None)

    def do_nag(f):
        from changri.core import deadlines, sheets
        from changri.core.qqsend import make_send
        which = f["which"]
        if which not in deadlines.NAG_KINDS or deadlines.locked(which):
            return False, "已经截止了", guide("已经过了截止时间", "玩家现在交不了，催了也没用", "到公知二表页打开「截止后重新开放」，再来催", btn="去打开", go=f"relations/{which}")
        w = deadlines.now_wait(which)
        if w:
            return False, f"刚催过，{w} 分钟后能再催"
        ok, bad = loopbridge.run(deadlines.nag_now(which, make_send()), timeout=120)
        mapp.snooze(f"sheet:{which}")
        return bool(ok), f"已催 {len(ok)} 个人交{sheets.KINDS[which]}" + (f"，{len(bad)} 个没发出去" if bad else "") if ok or bad else "都交齐了", (
            guide(f"{len(bad)} 个人没收到", "没收到的：" + "、".join(bad), "让群主点机器人的头像，打开「允许机器人主动在群聊内发言」", "机器人不在群里的，重新拉进去", "弄好以后过 10 分钟再催一次") if bad else None)

    def do_release(f):
        from changri.core import pool
        n = 0
        for pid in {int(x) for x in f["ids"].split(",") if x.isdigit()}:
            g = pool.get(pid)
            if g and g["state"] == "cleaning":
                pool.release(pid, "free")
                n += 1
        return n > 0, f"{n} 个群放回去了" if n else "这几个群已经放回去了"

    def do_end(f):
        """走群里「强结」那一套：通知参与者、发统计、结奖励、清场。"""
        r = rooms_core.get(int(f["room"]))
        if not r or r["status"] != "open":
            return False, "这一场已经结束了"
        from changri.plugins import play
        loopbridge.run(play._finish_room(r["id"], "ended", "（管理员结束）"), timeout=120)
        return True, f"R{r['id']} 结束了"

    def do_extend(f):
        h = int(f["h"])
        if not -48 <= h <= 48 or not mapp.extend(int(f["room"]), h):
            return False, "这一场已经结束了"
        return True, f"限时往后延了 {h} 小时" if h > 0 else "改回来了"

    def do_day(f):
        n = season_core.current_day()
        if not season_core.running() or n is None:
            return False, "现在不是进行中的季度", guide("季度还没在进行", "要先开始一季，到了档期才能换天", btn="去看季度", go="season")
        if int(f["from"]) != n:
            return False, f"已经是 D{n} 了"                    # 打开这一页以后别人已经推进过：不再多推一天
        season_core.set_day(n + 1)
        return True, f"现在是 D{n + 1}"

    def do_deliver(f):
        set_config("lovemail_deliver_now", "1")
        return True, "半分钟内送出"

    def do_say(f):
        text = (f["text"] or "").strip()
        if not text or len(text) > 500:
            return False, "写点什么再发" if not text else f"最多 500 字，现在 {len(text)} 字"
        r = roles.get_role(int(f["role"]))
        if not r:
            return False, "没有这个人"
        ok = push(r["id"], f"📣 管理员：{text}")
        return (True, f"发给 {r['name']} 了") if ok else (False, "没发出去", unreachable(r))

    def do_give(f):
        from changri.core import rpg
        n, r = int(f["n"]), roles.get_role(int(f["role"]))
        if not r or not n or abs(n) > 99999:
            return False, "这个人已经不在了" if not r else "数量写 1 到 99999"
        ok, info = rpg.adjust(r["id"], f["item"], n, "手机后台")
        item = rpg.find_item(f["item"])
        name = item["name"] if item else f["item"]
        return ok, (f"给了 {r['name']} {name}×{n}" if n > 0 else f"收回 {r['name']} 的 {name}×{-n}") if ok else info

    def do_attr(f):
        from changri.core import attrs
        r, v = roles.get_role(int(f["role"])), int(f["v"])
        name = attrs.norm(f["name"])
        if not r or not name or abs(v) > 999999:
            return False, "这个人已经不在了" if not r else "数值太大了，最多 999999"
        ok, info = attrs.set_attrs(r["id"], [(name, v)])
        return ok, f"{r['name']} 的{name}现在是 {attrs.get_attr(r['id'], name)}" if ok else info

    def do_code(f):
        from changri.core import phonecodes
        r = roles.get_role(int(f["role"]))
        return (True, phonecodes.code_for_role(r["id"])) if r else (False, "没有这个人")

    def do_switch(f):
        from changri.admin import quick
        on = f.get("on", f.get("v")) == "1"
        ok = quick.set_switch(f["key"], on)
        return ok, f"「{quick.label(f['key'])}」{'开了' if on else '关了'}" if ok else "没有这个开关"

    def do_official(f):
        from changri.plugins import play
        ids = [int(x) for x in f["roles"].split(",") if x.isdigit()]
        targets = [r for r in (roles.get_role(i) for i in dict.fromkeys(ids)) if r]
        call = f["call"] == "1"
        day = f.get("day", "")
        ok, text, _rid = loopbridge.run(play.launch_official(targets, f["time"].strip(), "" if call else f.get("place", "").strip(), int(day) if day.isdigit() else None, call=call), timeout=180)
        return (True, text) if ok else (False, "没排成", guide("没排成", *[x for x in text.splitlines() if x.strip()], **({"btn": "去备用群池", "go": "pool"} if "群" in text and ("空" in text or "用完" in text or "没有" in text) else {})))

    # ---------- 各页面上的操作 ----------

    def do_set(f):
        x = P.field(f["key"])
        if not x:
            return False, "没有这一项"
        v, why = P.check(x, f["v"])
        if v is None:
            return False, why
        if getattr(g, "multi", False) and x["key"] == "room_notify_max":
            if not v.isdecimal() or len(v) > 9:
                return False, "本季通知数量不合适，请填零或正整数。"
            set_config("season_notify_max", str(int(v)))
        else:
            P.store(x["key"], v)
        x = P.field(x["key"])
        if not x:                                # 刚好被别人删掉的约会小类
            return False, "没有这一项"
        return True, f"{x['label']}：" + (("开" if x["on"] else "关") if x["kind"] == "bool" else x["show"])

    def do_ext(f):
        from changri.core import extensions, leftovers
        c = next((e for e in extensions.OFFICIAL if e["id"] == f["id"]), None)
        if not c:
            return False, "没有这个功能"
        on = f["v"] == "1"
        extensions.set_enabled(c["id"], on)
        if c["id"] == "phone":                   # 跟网页端「功能」一样：小手机网页立刻启停
            from changri.core import outage, phoneserver
            outage.phone_set_by_admin()
            set_config("phone_enabled", "1" if on else "0")
            phoneserver.start()
            if on:
                from changri.platform import service
                service.open_firewall_async()
        left = "" if on else leftovers.note(c["id"])
        return True, f"关了。{left}" if left else ("打开" if on else "关") + "了，马上生效"

    def do_ext_restart(f):
        from changri.core import extensions
        if not session.get("owner"):
            return False, "只有主账号能重启，用主账号登录再来"
        extensions.restart_soon()
        return True, "正在重启，十几秒后好"

    def do_deadline(f):
        from changri.core import deadlines
        if f["key"] not in deadlines.KEYS or not deadlines.set(f["key"], f["v"]):
            return False, "时间没填对，用选择器选一个"
        at = deadlines.get(f["key"])
        return True, f"{deadlines.NAMES[f['key']]} {at[5:]} 截止" if at else f"{deadlines.NAMES[f['key']]}不设截止了"

    def do_reopen(f):
        from changri.core import deadlines
        if f["which"] not in deadlines.KEYS:
            return False, "没有这一项"
        deadlines.set_reopened(f["which"], f["v"] == "1")
        return True, "重新开放了" if f["v"] == "1" else "又锁上了"

    def do_sheet_text(f):
        from changri.core import sheets
        kind, _, rid = f["key"].partition("/")
        ok = kind == "gongzhi" and rid.isdigit() and sheets.set_text(int(rid), kind, f["v"])
        return ok, "改好了" if ok else "TA 还没交公知"

    def do_rel_add(f):
        from changri.core import relations
        from changri.features.relations.admin import tell_both
        a, b = (int(f[k]) if str(f[k]).isdigit() else 0 for k in ("a", "b"))
        ok, msg = relations.admin_add(a, b, f.get("text", ""))
        return ok, msg + "。" + tell_both(a, b) if ok else msg

    def do_rel_del(f):
        from changri.core import relations
        relations.delete_rel(int(f["id"]))
        return True, "删掉了"

    def do_pool_name(f):
        from changri.core import qqpool
        set_config("qqlink_free_name", f["v"].strip()[:30] or qqpool.FREE_NAME_DEFAULT)
        return True, "改好了"

    def do_pool_edit(f):
        from changri.core import pool
        pid, _, k = f["key"].partition("/")
        g = pool.get(int(pid))
        if not g or k not in ("real_gid", "label", "set_name"):
            return False, "这个群已经不在池子里了"
        v = {"real_gid": g["real_gid"] or "", "label": g["label"] or "", "set_name": g["set_name"] or "", k: f["v"].strip()[:40]}
        if k == "real_gid" and v[k] and not v[k].isdigit():
            return False, "群号只有数字"
        pool.update(int(pid), v["real_gid"], v["label"], v["set_name"])
        return True, "改好了"

    def do_pool_on(f):
        from changri.core import pool
        ok, why = pool.set_in_pool(int(f["id"]), f["v"] == "1")
        return ok, ("放进池子了" if f["v"] == "1" else "不再分给新房间") if ok else why

    def do_pool_set(f):
        from changri.core import pool
        ok, skip = pool.set_set(f["name"], f["v"] == "1")
        return True, f"{f['name']}：{ok} 个群{'能用了' if f['v'] == '1' else '暂停了'}" + (f"，{skip} 个动不了（在用，或已是别的用途）" if skip else "")

    def do_pool_del(f):
        from changri.core import pool
        ok, why = pool.delete(int(f["id"]))
        return ok, "删掉了" if ok else why + "，等它空出来再删"

    def _dates(f):
        import re as _re
        d = [f[k].strip() for k in ("start", "end", "supp")]
        return d if all(_re.fullmatch(r"\d{4}-\d\d-\d\d", x) for x in d[:2]) and (not d[2] or _re.fullmatch(r"\d{4}-\d\d-\d\d", d[2])) else None

    def do_season_book(f):
        d = _dates(f)
        return season_core.book(f["name"], *d) if d else (False, "日期没填全")

    def do_season_edit(f):
        d = _dates(f)
        return season_core.update_booking(int(f["id"]), f["name"], *d) if d else (False, "日期没填全")

    def do_season_dates(f):
        d = _dates(f)
        return season_core.update_schedule(*d) if d else (False, "日期没填全")

    def do_season_del(f):
        ok = season_core.delete_booking(int(f["id"]))
        return ok, "预订删掉了" if ok else "只能删还没开始的"

    def do_season_day(f):
        v = f["v"].strip()
        if not season_core.running() or not v.isdigit() or int(v) > 999:
            return False, "填第几天的数字"
        season_core.set_day(int(v))
        return True, f"现在是 D{int(v)}"

    def do_season_start(f):
        ok, msg = season_core.start(f["name"])
        if msg == "NEEDS_WIPE":
            return False, "上一季还没收尾", guide("上一季还没收尾", "上一季的角色和记录还在，直接开会混在一起", "先去收尾，再回来开始")
        return ok, msg.replace("✅ ", "").split("\n")[0]

    def do_season_end(f):
        from changri.core.qqsend import make_send, make_send_image
        from changri.features.season.admin import _ending
        from changri.core.seasonwork import key as workspace_key
        fut = _ending.get(workspace_key())
        if fut is not None and not fut.done():
            return True, "季度已经结束，季末报告还在发"
        try:
            ok, msg = loopbridge.run(season_core.end_and_report(make_send(), make_send_image()), timeout=20)
            return ok, msg.replace("⏹️ ", "").split("\n")[0]
        except loopbridge.StillRunning as e:
            _ending[workspace_key()] = e.future
            return True, "季度结束了，季末报告正在发，人多要几分钟"

    def do_season_wipe(f):
        if season_core.running():
            return False, "季度还在进行，先结束"
        if f["word"].strip() != "收尾":
            return False, "要写「收尾」两个字"
        season_core.wipe()
        return True, "清空了，可以开下一季"

    def do_npc_new(f):
        from changri.core import npc
        ok, msg = npc.create(f["name"])
        if not ok:
            return False, msg
        r = roles.get_role_by_name(f["name"].strip())
        return True, "建好了", guide(f"「{r['name']}」建好了", "把机器人拉进给它用的群", "扮它的人在那个群里发下面这句", "之后就跟玩家一样用", copy=f"认群 {roles.npc_bind_code(r['id'])}", note="24 小时内有效。过期了到 TA 的页面再拿。")

    def do_profile(f):
        from changri.core import charprofile
        rid, _, k = f["key"].partition("/")
        r = roles.get_role(int(rid))
        if not r or k not in ("名字", "简称", "性别", "年龄", "皮相", "签名"):
            return False, "没有这个人"
        v = " ".join(f["v"].split())
        if k == "简称" and not v:
            v = r["name"]                            # 清掉简称 = 改成本名
        msg = charprofile.edit_line(r, f"修改{k} {v}", admin=True)
        return msg.startswith("✅"), msg.lstrip("✅❌⏳ ")

    def do_perm(f):
        from changri.core import godmode
        if f["k"] not in godmode.shown_features():
            return False, "没有这个功能"
        godmode.set_perm(int(f["role"]), f["k"], f["v"] == "1")
        return True, godmode.feature_name(f["k"]) + ("能用了" if f["v"] == "1" else "关了")

    def do_reset(f):
        from changri.core import godmode
        n = godmode.reset_today(int(f["role"]))
        return True, f"清零了 {n} 项" if n else "今天还没用过"

    def do_bindqq(f):
        err = roles.bind_qq(int(f["key"]), f["v"].strip())
        if "认群" in err:
            return False, err, unreachable(roles.get_role(int(f["key"])))
        return not err, err or "绑好了"

    def do_attr_set(f):
        rid, _, k = f["key"].partition("/")
        return do_attr({"role": rid, "name": k, "v": f["v"]})

    def do_mail_del(f):
        from changri.core.db import get_conn
        with get_conn() as c:
            n = c.execute("DELETE FROM lovemails WHERE id=? AND status='pool'", (int(f["id"]),)).rowcount
        return n > 0, "删掉了" if n else "这封已经不在信池里了"

    def do_push_on(f):
        return adminpush.add(webusers.get_user(session["uid"]), f["endpoint"], f["p256dh"], f["auth"], f.get("name", ""))

    def do_push_off(f):
        adminpush.remove(session["uid"], endpoint=f["endpoint"])
        return True, "关掉了，不再发"

    def do_push_ring(f):
        on = f["v"] == "1"
        return adminpush.set_ring(session["uid"], f["endpoint"], on), "会响了，夜里 1–8 点不响" if on else "不响了"

    def do_snooze(f):
        mapp.snooze(f["key"], f.get("on", "1") == "1")
        return True, "明天再提醒你"

    REMOTE_OFF = {"ext", "ext_restart"}         # 跟 remote.py 的 BLOCKED 一样：远程访问开着时，这些只能在服务器本机做
    ACTS = {**{k[3:]: v for k, v in list(locals().items()) if k.startswith("do_")}, **more.ACTS, **shop.ACTS, **myphone.ACTS}

    @app.post("/m/do")
    @login_required
    def m_do():
        fn = ACTS.get(request.form.get("act", ""))
        if not fn:
            return jsonify(ok=False, msg="没有这个操作"), 400
        if request.environ.get("changri.remote") and request.form["act"] in REMOTE_OFF:
            return jsonify(ok=False, msg="这一步只能在服务器上做", help=guide("这一步只能在服务器上做", "服务器开了「远程访问」：为了安全，开关功能和重启不能从外面做", "远程登录那台服务器，用它的浏览器打开后台再操作"))
        if request.form["act"] in NEED_BOT and bot_down():
            return jsonify(ok=False, msg="机器人掉线了", help=guide("机器人掉线了，现在发不出去", "先看看断在哪一步、怎么修", "修好以后再来发一次，刚才这次不会自动补发", btn="看怎么修", go="#fix"))
        more: list = []
        try:
            ok, msg, *more = fn(request.form)
        except BadRequestKeyError:
            ok, msg = False, "这一步缺了点东西，刷新一下再试"
        except loopbridge.StillRunning as e:
            ok, msg = False, str(e)
        except ValueError:
            log.exception("手机首页操作的参数不对：%s", request.form.get("act"))
            ok, msg = False, "填的内容不对"
        except Exception:  # noqa: BLE001
            log.exception("手机首页操作出错：%s", request.form.get("act"))
            ok, msg = False, "没做成"
            more = [guide("没做成，机器人那边出了错", "过一分钟再试一次", "还不行：看报错日志最上面那条", "看不懂就把那条截图，发给帮你装机器人的人", btn="看报错日志", href=url_for("dashboard") + "#errors")]
        appstatus.forget()
        if ok and getattr(g, "multi", False) and request.form["act"] in ("set", "ext", "pool_name"):
            from changri.admin.quarters import context
            msg = "已保存到「" + context()["this_quarter"]["name"] + "」 · " + msg
        return jsonify(ok=bool(ok), msg=msg, **({"help": more[0]} if more and more[0] else {}))
