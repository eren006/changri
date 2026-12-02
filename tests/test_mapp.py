"""手机首页 /m：数据、待办、操作。"""
import os
import re
import tempfile
import time
import unittest
from unittest import mock

os.environ["CHANGRI_DB_PATH"] = os.path.join(tempfile.mkdtemp(), "t.db")
os.environ["QQ_BOTS"] = "[]"
os.environ["ADMIN_PASSWORD"] = ""
from changri.admin import create_app  # noqa: E402
from changri.core import attrs, mapp, messaging, pool, roles, rooms, rpg, webusers  # noqa: E402
from changri.core.db import get_config, get_conn, init_db, set_config  # noqa: E402

PW = "longenough1"
sent: list = []


async def fake_push(rid, text, *_a, **_k):
    sent.append((rid, text))
    return True, ""


class Mapp(unittest.TestCase):
    def setUp(self):
        mapp._claims.clear()
        init_db()
        from changri.core import db
        conn = db.get_conn()
        conn.execute("PRAGMA foreign_keys=OFF")
        for (t,) in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall():
            if t in ("web_users", "config", "roles", "rooms", "room_lines", "role_groups", "pool_groups", "seasons", "lovemails", "items", "inventory") or t.startswith("room_"):
                conn.execute(f"DELETE FROM {t}")
        conn.commit()
        conn.close()
        with get_conn() as c:
            c.execute("INSERT INTO seasons(name,start_date,end_date,status) VALUES('长夏','2000-01-01','2099-01-01','running')")
        set_config("game_day", "3")
        sent.clear()
        webusers.create_user("boss", PW, "owner")
        for i in range(2):
            pool.register("b", f"Q{i}", real_gid=f"20{i}", set_name="A")
            pool.set_in_pool(pool.is_pool_group("b", f"Q{i}")["id"], True)
        self.a = self.role("小满", "1")
        self.b = self.role("阿川", "2")
        self.app = create_app()
        self.c = self.app.test_client()
        self.csrf = re.search(r'name="_csrf" value="([^"]+)"', self.c.get("/login?m=1").get_data(as_text=True)).group(1)
        self.c.post("/login?m=1", data={"username": "boss", "password": PW, "_csrf": self.csrf})
        self.csrf = re.search(r'CSRF="([^"]+)"', self.c.get("/m").get_data(as_text=True)).group(1)

    def role(self, name, n):
        roles.create_role(name, "b", f"G{n}", f"M{n}")
        return roles.get_role_by_name(name)["id"]

    def do(self, act, **kw):
        with mock.patch.object(messaging, "push_to_role", fake_push), mock.patch("changri.core.qqsend.make_send", return_value=None):
            return self.c.post("/m/do", data={"act": act, "_csrf": self.csrf, **kw}).get_json()

    def room(self, hours=0):
        ok, rid, *rest = rooms.create("约会", self.a, [self.b], "2000-2100", "海边")
        self.assertTrue(ok, rid)
        rid = rest[0]
        with get_conn() as c:
            c.execute("UPDATE rooms SET created_ts=? WHERE id=?", (int(time.time() - hours * 3600), rid))
            if hours > 1:
                c.execute("INSERT INTO room_lines(room_id,ts,qq,role_id,name,text,is_rp,chars) VALUES(?,?,'1',?,'小满','x',1,1)", (rid, int(time.time() - (hours - 1) * 3600), self.a))
        return rid

    def test_page_script_parses(self):
        # 0.23.10 首页脚本少了一个括号，整页白屏：有 node 就把每页的内联脚本拿去检查语法
        import shutil
        import subprocess
        node = shutil.which("node")
        if not node:
            self.skipTest("没装 node")
        d = tempfile.mkdtemp()
        n = 0
        for p in ("/m", "/m/all", "/m/fix", "/m/switches", "/m/goods", "/m/data"):
            html = self.c.get(p).get_data(as_text=True)
            for js in re.findall(r"<script(?![^>]*src)[^>]*>(.*?)</script>", html, re.S):
                f = os.path.join(d, f"s{n}.js")
                n += 1
                with open(f, "w", encoding="utf-8") as fh:
                    fh.write(js)
                r = subprocess.run([node, "--check", f], capture_output=True, text=True)
                self.assertEqual(r.returncode, 0, f"{p} 的脚本有语法错误：{r.stderr[-400:]}")
        self.assertGreater(n, 0)

    def test_every_page_needs_login(self):
        c = self.app.test_client()
        for p in ("/m", "/m/data", "/m/people", "/m/person/1", "/m/goods", "/m/fix", "/m/all", "/m/switches"):
            self.assertEqual(c.get(p).headers.get("Location"), "/login?m=1", p)
        self.assertEqual(c.post("/m/do", data={"act": "day"}).status_code, 302)

    def test_csrf(self):
        self.csrf = "bad"
        with mock.patch.object(messaging, "push_to_role", fake_push):
            self.c.post("/m/do", data={"act": "say", "role": self.a, "text": "嗨", "_csrf": "bad"})
        self.assertEqual(sent, [])

    def test_pages_answer(self):
        self.room(3)
        for p in ("data", "people", f"person/{self.a}", "goods", "all", "switches"):
            self.assertEqual(self.c.get(f"/m/{p}").status_code, 200, p)
        self.assertEqual(self.c.get("/m/person/9999").status_code, 404)
        with mock.patch("changri.admin.common._public_ip_cached", return_value=""):
            self.assertEqual(self.c.get("/m/fix").status_code, 200)

    def test_every_listed_page_opens(self):
        for g in self.c.get("/m/all").get_json()["groups"]:
            for i in g["items"]:
                self.assertEqual(self.c.get(i["href"]).status_code, 200, i)

    def test_remind_only_once(self):
        mapp._claims.clear()
        rid = self.room(20)
        self.assertTrue(self.do("remind", room=rid)["ok"])
        again = self.do("remind", room=rid)
        self.assertFalse(again["ok"])
        self.assertIn("刚提醒过", again["msg"])
        self.assertEqual(len(sent), 1)

    def test_failed_remind_can_retry(self):
        mapp._claims.clear()
        rid = self.room(20)

        async def no(*_a, **_k):
            return False, "x"
        with mock.patch.object(messaging, "push_to_role", no), mock.patch("changri.core.qqsend.make_send", return_value=None):
            self.assertFalse(self.c.post("/m/do", data={"act": "remind", "_csrf": self.csrf, "room": rid}).get_json()["ok"])
        self.assertTrue(self.do("remind", room=rid)["ok"])

    def rooms3(self):
        from changri.core import pool
        out = []
        for i in range(2):
            pool.register("B1", f"GW{i}", real_gid=f"77000{i}", set_name="A组")
            pool.set_in_pool(pool.is_pool_group("B1", f"GW{i}")["id"], True)
            x = roles.create_role(f"等{i}", "B1", f"PW{i}", f"MW{i}")
            y = roles.create_role(f"被{i}", "B1", f"PX{i}", f"MX{i}")
            x, y = roles.get_role_by_name(f"等{i}")["id"], roles.get_role_by_name(f"被{i}")["id"]
            ok, _t, rid, *_r = rooms.create("约会", x, [y], "2000-2100", "海边")
            self.assertTrue(ok, _t)
            with get_conn() as c:
                c.execute("UPDATE rooms SET created_ts=created_ts-72000 WHERE id=?", (rid,))
            out.append(rid)
        return out

    def keys(self):
        return [t["key"] for t in self.c.get("/m/data").get_json()["todos"] if t["act"] == "remind"]

    def test_remind_all(self):
        self.room(20)
        self.rooms3()
        ks = self.keys()
        self.assertEqual(len(ks), 3)
        n = sum(len(k.split(":")[2].split("-")) for k in ks)
        self.assertTrue(self.do("remind", room=ks[0].split(":")[1])["ok"])          # 有一张刚单独提醒过：跳过
        first = len(sent)
        r = self.do("remind_all", keys=",".join(ks + ks + ["room:999:1", "bot:x"]))
        self.assertTrue(r["ok"], r)
        self.assertEqual(len(sent), n)
        self.assertIn(f"已提醒 {n - first} 个人", r["msg"])
        self.assertIn("不用提醒", r["msg"])
        self.assertEqual(self.keys(), [])
        self.assertEqual(len(set(s[0] for s in sent)), n)                             # 各发各的，没有重复
        self.do("remind_all", keys=",".join(ks))
        self.assertEqual(len(sent), n)

    def test_remind_all_one_fails_others_go(self):
        self.rooms3()
        ks, got = self.keys(), []

        async def flaky(role_id, *_a, **_k):
            if roles.get_role(role_id)["name"].endswith("0"):
                raise RuntimeError("x")
            got.append(role_id)
            return True, ""
        with mock.patch.object(messaging, "push_to_role", flaky), mock.patch("changri.core.qqsend.make_send", return_value=None):
            r = self.c.post("/m/do", data={"act": "remind_all", "_csrf": self.csrf, "keys": ",".join(ks)}).get_json()
        self.assertTrue(r["ok"] and got)
        self.assertIn("0", r["help"]["steps"][0])
        self.assertEqual(len(self.keys()), 1)                                         # 没发出去的那张还在，能再试
        self.assertTrue(self.do("remind_all", keys=self.keys()[0])["ok"])

    def test_failed_remind_stays_on_home(self):
        rid = self.room(20)

        async def no(*_a, **_k):
            return False, "x"
        with mock.patch.object(messaging, "push_to_role", no), mock.patch("changri.core.qqsend.make_send", return_value=None):
            self.assertFalse(self.c.post("/m/do", data={"act": "remind", "_csrf": self.csrf, "room": rid}).get_json()["ok"])
        self.assertEqual(len(self.keys()), 1)

    def test_claim_expires_and_is_atomic(self):
        import threading
        mapp._claims.clear()
        got = []
        ts = [threading.Thread(target=lambda: got.append(mapp.claim("k", 1000))) for _ in range(20)]
        [x.start() for x in ts]
        [x.join() for x in ts]
        self.assertEqual(sum(got), 1)
        self.assertTrue(mapp.claim("k", 1000 + mapp.REMIND_GAP))

    def test_web_card_keeps_what_app_changed(self):
        """网页开着设置卡片，App 改了另一项，网页再保存：App 改的还在。"""
        import html as H
        import json
        import re
        from changri.core.db import get_config, set_config
        set_config("sms_daily_limit", "5")
        set_config("sms_cooldown_sec", "10")
        page = self.c.get("/extensions", follow_redirects=True).get_data(as_text=True)
        was = next(x for x in (json.loads(H.unescape(m)) for m in re.findall(r'name="_was" value="([^"]*)"', page)) if "sms_daily_limit" in x)
        self.assertEqual(was["sms_daily_limit"], "5")
        act = H.unescape(next(a for a, body in re.findall(r'<form method="post" action="([^"]+/settings/[^"]+|/settings/[^"]+)">(.*?)</form>', page, re.S) if 'name="sms_daily_limit"' in body))
        set_config("sms_daily_limit", "9")                       # App 改的
        self.c.post(act, data={**was, "sms_cooldown_sec": "30", "_was": json.dumps(was), "_csrf": self.csrf})
        self.assertEqual((get_config("sms_daily_limit"), get_config("sms_cooldown_sec")), ("9", "30"))
        self.c.post(act, data={"sms_daily_limit": "4", "_csrf": self.csrf})      # 没带 _was（旧页面）：照旧全存
        self.assertEqual(get_config("sms_daily_limit"), "4")

    def test_remind_then_gone_from_todos(self):
        rid = self.room(20)
        todo = next(t for t in self.c.get("/m/data").get_json()["todos"] if t["act"] == "remind")
        self.assertIn("阿川", todo["title"])
        self.assertTrue(self.do("remind", room=rid)["ok"])
        self.assertEqual([s[0] for s in sent], [self.b])
        self.assertFalse([t for t in self.c.get("/m/data").get_json()["todos"] if t["act"] == "remind"])

    def test_snooze(self):
        self.room(20)
        k = next(t for t in mapp.todos(mapp.rooms_open()) if t["act"] == "remind")["key"]
        self.do("snooze", key=k)
        self.assertNotIn(k, [t["key"] for t in mapp.todos(mapp.rooms_open())])

    def test_extend_moves_the_limit(self):
        set_config("room_expire_enabled", "1")
        rid = self.room(25)
        self.assertEqual([r["id"] for r in rooms.expired()], [rid])
        self.assertTrue(self.do("extend", room=rid, h=6)["ok"])
        self.assertEqual(rooms.expired(), [])
        self.do("extend", room=rid, h=-6)
        self.assertEqual([r["id"] for r in rooms.expired()], [rid])
        self.assertFalse(self.do("extend", room=rid, h=999)["ok"])

    def test_give_and_undo(self):
        rpg.save_item("TEA", "热茶")
        self.assertTrue(self.do("give", role=self.a, item="TEA", n=2)["ok"])
        self.assertTrue(self.do("give", role=self.a, item="TEA", n=-2)["ok"])
        for n in ("0", "100000"):
            self.assertFalse(self.do("give", role=self.a, item="TEA", n=n)["ok"])
        self.assertFalse(self.do("give", role=self.a, item="没有", n=1)["ok"])
        self.assertFalse(self.do("give", role=999, item="TEA", n=1)["ok"])
        self.assertFalse(self.do("give", role=self.a, item="TEA", n="abc")["ok"])

    def test_attr(self):
        attrs.set_attrs(self.a, [("体力", 60)])
        self.assertTrue(self.do("attr", role=self.a, name="体力", v=55)["ok"])
        self.assertEqual(attrs.get_attr(self.a, "体力"), 55)

    def test_say(self):
        self.assertTrue(self.do("say", role=self.a, text="明天改时间")["ok"])
        self.assertIn("明天改时间", sent[0][1])
        for t in ("", "  ", "长" * 501):
            self.assertFalse(self.do("say", role=self.a, text=t)["ok"])

    def test_day_only_once(self):
        self.assertTrue(self.do("day", **{"from": 3})["ok"])
        self.assertFalse(self.do("day", **{"from": 3})["ok"])
        self.assertEqual(get_config("game_day"), "4")

    def test_release_only_cleaning(self):
        ids = []
        for i in range(2):
            pool.register("b", f"P{i}", real_gid=f"10{i}", set_name="A")
            ids.append(pool.is_pool_group("b", f"P{i}")["id"])
        with get_conn() as c:
            c.execute("UPDATE pool_groups SET state='cleaning' WHERE id=?", (ids[0],))
            c.execute("UPDATE pool_groups SET state='occupied' WHERE id=?", (ids[1],))
        self.do("release", ids=f"{ids[0]},{ids[1]},x")
        self.assertEqual([pool.get(i)["state"] for i in ids], ["free", "occupied"])

    def test_unknown_and_missing(self):
        self.assertFalse(self.do("drop")["ok"])
        self.assertIn("缺", self.do("give")["msg"])
        self.assertFalse(self.do("switch", key="没有这个", on=1)["ok"])

    # ---------- iPhone 一律要 HTTPS ----------

    def ios(self, ua="iPhone; CPU iPhone OS 18_5", ip="203.0.113.7", scheme="http"):
        c = self.app.test_client()
        c.environ_base.update(REMOTE_ADDR=ip, HTTP_USER_AGENT=f"Mozilla/5.0 ({ua}) Safari/604.1")
        return lambda p, **k: c.open(p, base_url=f"{scheme}://1.2.3.4", **k)

    def test_iphone_needs_https(self):
        for ua in ("iPhone; CPU iPhone OS 18_5", "iPad; CPU OS 12_0"):
            go = self.ios(ua)
            for p in ("/m", "/login?m=1"):
                self.assertEqual(go(p).headers.get("Location"), "/ios", p)
            r = go("/login?m=1", method="POST", data={"username": "boss", "password": PW, "_csrf": "x"})
            self.assertNotEqual(r.headers.get("Location"), "/m")          # 明文登录进不去
        self.assertEqual(self.ios(scheme="https")("/login?m=1").status_code, 200)
        self.assertEqual(self.ios(ip="127.0.0.1")("/login?m=1").status_code, 200)
        self.assertEqual(self.ios("Linux; Android 14")("/login?m=1").status_code, 200)
        self.assertEqual(self.ios()("/login").status_code, 200)           # 网页端的登录不管
        self.assertEqual(self.ios()("/ios").status_code, 200)

    def test_iphone_tip_on_the_web_side_only_for_iphone(self):
        tip = "ios-tip.js"
        for p in ("/login", "/accounts", "/update"):
            for ua, want in (("iPhone; CPU iPhone OS 18_5", True), ("Linux; Android 14", False), ("Macintosh; Intel Mac OS X", False), ("Linux; Android 14) ChangriAdminApp/1.0.2 (x", False)):
                c = self.app.test_client() if p == "/login" else self.c
                self.assertEqual(tip in c.get(p, headers={"User-Agent": f"Mozilla/5.0 ({ua}) Safari"}).get_data(as_text=True), want, (p, ua))
        for p in ("/m", "/login?m=1", "/app"):
            self.assertNotIn(tip, self.c.get(p, headers={"User-Agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 18_5)"}, base_url="https://1.2.3.4").get_data(as_text=True))
        r = self.c.get("/static/app/ios-tip.js")
        self.assertEqual(r.status_code, 200)
        r.close()

    def test_iphone_status_says_only_what_it_must(self):
        from changri.core import httpsproxy
        go = self.ios()
        for en, ac, sub, want in ((0, 0, "9.8.7.6", {"state": "off", "url": ""}), (1, 0, "9.8.7.6", {"state": "wait", "url": ""}), (1, 1, "9.8.7.6", {"state": "on", "url": "https://9.8.7.6:5443"}), (1, 1, "", {"state": "wait", "url": ""})):
            with mock.patch.object(httpsproxy, "enabled", return_value=bool(en)), mock.patch.object(httpsproxy, "active", return_value=bool(ac)), mock.patch.object(httpsproxy, "subject", return_value=sub):
                self.assertEqual(go("/ios/status").get_json(), want)

    # ---------- 页面 ----------

    def page(self, name):
        r = self.c.get(f"/m/page/{name}")
        return r.get_json() if r.status_code == 200 else None

    def rows(self, name):
        return [r for g in self.page(name)["groups"] for r in g["rows"]]

    def test_every_setting_is_reachable(self):
        """后台「功能与设置」里的每一项，App 里都要有，一项不能少；分组里写的键都真的存在。"""
        from changri.features.manual import admin as manual
        from changri.features.mapp import pages
        with self.app.test_request_context("/"):
            cards = manual._cards()
        shown = {c["go"] for t in ("on", "off") for g in self.page(f"settings/{t}")["groups"] for c in g.get("cards", []) + [{"go": "settings/" + r["arg"]["id"]} for r in g["rows"]]}
        self.assertEqual({f"settings/{c['id']}" for c in cards} - shown, set())
        every = {f["key"] for c in cards for f in c["fields"]}
        for c in cards:
            got = [r["arg"]["key"] if r.get("act") == "set" else r["edit"]["key"] for r in self.rows(f"settings/{c['id']}") if r.get("act") == "set" or "edit" in r]
            self.assertEqual(sorted(got), sorted(f["key"] for f in c["fields"]), c["id"])
        listed = {k for gs in pages.SECTS.values() for _t, ks in gs for k in ks.split()}
        self.assertEqual((listed | set(pages.NEEDS) | set(pages.NEEDS.values())) - every, set())
        self.assertEqual(set(pages.SECTS) - {c["id"] for c in cards}, set())

    def test_labels_fit_one_line(self):
        from changri.features.mapp import pages
        with self.app.test_request_context("/"):
            for x in pages.find_items():
                self.assertLessEqual(len(x["q"]), 14, x["q"])

    def test_every_page_opens(self):
        self.room(20)
        seen, todo = set(), ["settings", "settings/off", "relations", "relations/erbiao", "relations/rel", "pool", "season", "lovemail", "official", f"person/{self.a}"]
        while todo:
            n = todo.pop()
            if n in seen:
                continue
            seen.add(n)
            p = self.page(n)
            self.assertTrue(p and p["title"], n)
            for r in [r for g in p["groups"] for k in ("rows", "people", "tags", "cards", "nums") for r in g.get(k, [])]:
                if r.get("go"):
                    todo.append(r["go"])
                if r.get("href"):
                    self.assertEqual(self.c.get(r["href"]).status_code, 200, r["href"])
        self.assertGreater(len(seen), 20)
        for bad in ("nope", "settings/nope", "person/999", "person/x", "rel/1", "sheet/gongzhi/1", "sheet/x/y", "group/9", "mails/9"):
            self.assertIsNone(self.page(bad), bad)

    def test_set_checks_value(self):
        from changri.features.mapp import pages
        for k, good, bad in (("chaos_typo", "35", "101"), ("chaos_typo", "0", "-1"), ("sms_daily_limit", "5", "五"), ("lovemail_delivery_time", "21:30", "25:00"), ("window_sms", "22:00-02:00", "10:00-10:00"),
                             ("gift_public_target", "announce", "xx"), ("sighting_seen_mode", "匿名", "乱写"), ("arc_max_hours", "1.5", "1.5.5")):
            self.assertTrue(self.do("set", key=k, v=good)["ok"], k)
            self.assertEqual(get_config(k), good)
            self.assertFalse(self.do("set", key=k, v=bad)["ok"], (k, bad))
            self.assertEqual(get_config(k), good)
        self.assertTrue(self.do("set", key="window_sms", v="")["ok"])
        self.assertTrue(self.do("set", key="overdue_quiet", v="23:00-07:00")["ok"])
        self.assertEqual(get_config("overdue_quiet"), "2300-0700")
        self.assertTrue(self.do("set", key="announce_frequency_sms", v="")["ok"])
        for k in ("admin_secret", "web_users", "lovemail_enabled", "ext:phone"):
            self.assertFalse(self.do("set", key=k, v="1")["ok"], k)
        with self.app.test_request_context("/"):
            for x in pages.find_items():                      # 每一项的现值都能原样存回去
                f = pages.field(x["row"]["arg"]["key"] if "sw" in x["row"] else x["row"]["edit"]["key"])
                self.assertIsNotNone(pages.check(f, f["value"])[0], f["key"])

    def test_ext_needs_owner(self):
        self.assertTrue(self.do("ext", id="wishes", v="1")["ok"])
        self.assertIsNone(self.page("settings/wishes")["dock"])            # 官方扩展马上生效，不用重启
        set_config("ext_pending_restart", "1")                              # 用户扩展才要重启
        self.assertTrue(self.page("settings/wishes")["dock"])
        with get_conn() as c:
            c.execute("UPDATE web_users SET role='admin'")
        self.assertFalse(self.do("ext", id="wishes", v="0")["ok"])
        self.assertFalse(self.do("ext_restart")["ok"])
        self.assertIsNone(self.page("settings/wishes")["dock"])

    def test_remote_access_cannot_be_bypassed(self):
        """「远程访问」开着时，从公网来的不能开关功能、重启，网址换成 /m/do 也不行。"""
        from changri.admin.remote import AdminGate
        from changri.core import extensions
        set_config("remote_admin_enabled", "1")
        set_config("remote_admin_ips", "9.9.9.9")
        self.app.wsgi_app = AdminGate(self.app.wsgi_app)
        was = extensions.is_enabled("wishes")
        set_config("ext_pending_restart", "1")                              # 有要重启的改动（用户扩展）：公网来的也看不到「重启并生效」
        for ip, ok in (("9.9.9.9", False), ("127.0.0.1", True)):
            self.c.environ_base["REMOTE_ADDR"] = ip
            with mock.patch.object(extensions, "restart_soon") as rs:
                self.assertEqual(self.do("ext_restart")["ok"], ok, ip)
                self.assertEqual(rs.called, ok)
            self.assertEqual(self.do("ext", id="wishes", v="0" if was else "1")["ok"], ok, ip)
            self.assertEqual(extensions.is_enabled("wishes") != was, ok)
            self.assertEqual(bool(self.page("settings/wishes")["dock"]), ok)
            names = [i["name"] for g in self.c.get("/m/all").get_json()["groups"] for i in g["items"]]
            for n in ("更新", "账号", "机器人接入", "HTTPS", "远程访问"):
                self.assertEqual(n in names, ok, (ip, n))
            self.assertTrue(self.do("say", role=self.a, text="嗨")["ok"])          # 平常的操作照常
        self.c.environ_base["REMOTE_ADDR"] = "8.8.8.8"
        self.assertEqual(self.c.get("/m/data").status_code, 404)

    def test_failures_come_with_a_way_out(self):
        """没做成的，都要告诉人下一步：步骤，能点的给按钮，按钮去的地方真的存在。"""
        async def no(*_a, **_k):
            return False, "main:err"
        with mock.patch.object(messaging, "push_to_role", no), mock.patch("changri.core.qqsend.make_send", return_value=None):
            r = self.c.post("/m/do", data={"act": "say", "role": self.a, "text": "嗨", "_csrf": self.csrf}).get_json()
        self.assertFalse(r["ok"])
        self.assertIn("主动在群聊内发言", "".join(r["help"]["steps"]))
        with get_conn() as c:
            c.execute("UPDATE role_groups SET group_openid=NULL WHERE role_id=?", (self.a,))
        with mock.patch.object(messaging, "push_to_role", no), mock.patch("changri.core.qqsend.make_send", return_value=None):
            h = self.c.post("/m/do", data={"act": "say", "role": self.a, "text": "嗨", "_csrf": self.csrf}).get_json()["help"]
        self.assertEqual(h["act"], "bindcode")
        self.assertRegex(self.do(h["act"], **h["arg"])["help"]["copy"], r"^认群 \S+$")
        r = self.do("npc_new", name="管家")
        self.assertRegex(r["help"]["copy"], r"^认群 \S+$")                       # 认群码不能闪一下就没了
        with mock.patch("changri.core.mapp.rooms_open", side_effect=RuntimeError):
            h = self.do("remind", room=1)["help"]
        self.assertEqual(self.c.get(h["href"].split("#")[0], follow_redirects=True).status_code, 200)
        with get_conn() as c:
            c.execute("DELETE FROM seasons")
        h = self.do("day", **{"from": 3})["help"]
        self.assertTrue(self.page(h["go"]))

    def test_offline_bot_is_said_up_front(self):
        from changri.core import appstatus
        with mock.patch.object(appstatus, "_bots", return_value=[{"id": "", "label": "甲", "online": False}]):
            for act in ("deliver", "say", "remind", "rel", "nag", "official"):
                r = self.do(act)
                self.assertEqual((r["ok"], r["help"]["go"]), (False, "#fix"), act)
        self.assertNotEqual(get_config("lovemail_deliver_now", "0"), "1")

    def test_deadline_and_sheet(self):
        from changri.core import sheets
        self.assertTrue(self.do("deadline", key="gongzhi", v="2099-01-01 20:00")["ok"])
        self.assertFalse(self.do("deadline", key="gongzhi", v="明天")["ok"])
        self.assertFalse(self.do("deadline", key="x", v="")["ok"])
        self.assertIn("2", self.page("relations/gongzhi")["dock"]["t"])
        sheets.submit(self.a, "gongzhi", "原来的")
        self.assertTrue(self.do("sheet_text", key=f"gongzhi/{self.a}", v="改过的")["ok"])
        self.assertEqual(self.page(f"sheet/gongzhi/{self.a}")["text"], "改过的")
        self.assertEqual(self.page("relations/gongzhi")["progress"]["n"], 1)

    def test_relation_lines(self):
        from changri.core import relations
        relations.add_detail(self.a, self.b, "阿川", "第一段")
        rid = relations.get_rel(self.a, self.b)["id"]
        self.assertEqual(len(self.page(f"rel/{rid}")["chat"]), 1)
        self.assertEqual(self.page(f"rel/{rid}")["dock"]["t"], "提醒 阿川")
        self.assertTrue(self.do("rel_del", id=rid)["ok"])
        self.assertIsNone(self.page(f"rel/{rid}"))

    def test_pool_page(self):
        g = pool.all_groups()[0]
        self.assertFalse(self.do("pool_edit", key=f"{g['id']}/real_gid", v="abc")["ok"])
        self.assertTrue(self.do("pool_edit", key=f"{g['id']}/set_name", v="B组")["ok"])
        self.assertEqual((pool.get(g["id"])["set_name"], pool.get(g["id"])["real_gid"]), ("B组", g["real_gid"]))
        self.assertFalse(self.do("pool_edit", key=f"{g['id']}/state", v="free")["ok"])
        self.assertTrue(self.do("pool_on", id=g["id"], v="0")["ok"])
        self.assertTrue(self.do("pool_del", id=g["id"])["ok"])

    def test_season_page(self):
        d = {"name": "下季", "start": "2099-02-01", "end": "2099-02-20", "supp": ""}
        self.assertTrue(self.do("season_book", **d)["ok"])
        self.assertFalse(self.do("season_book", **{**d, "name": "x", "start": "乱"})["ok"])
        self.assertTrue(self.do("season_day", v="7")["ok"])
        self.assertEqual(self.page("season")["head"]["big"], "D7")
        self.assertFalse(self.do("season_wipe", word="收尾")["ok"])          # 还在进行中
        with get_conn() as c:
            c.execute("UPDATE seasons SET status='ended', ended_ts=1 WHERE name='长夏'")
        set_config("season_wiped", "0")
        self.assertEqual(self.page("season")["dock"]["t"], "收尾")
        self.assertFalse(self.do("season_wipe", word="好")["ok"])
        self.assertTrue(roles.get_role(self.a))
        self.assertFalse(self.do("season_start", name="下季")["ok"])          # 没收尾不能开
        self.assertTrue(self.do("season_wipe", word="收尾")["ok"])
        self.assertIn("下季", self.page("season")["dock"]["t"])

    def test_person_edits(self):
        self.assertTrue(self.do("profile", key=f"{self.a}/年龄", v="20")["ok"])
        self.assertFalse(self.do("profile", key=f"{self.a}/年龄", v="很大")["ok"])
        self.assertFalse(self.do("profile", key=f"{self.a}/密码", v="1")["ok"])
        self.assertTrue(self.do("profile", key=f"{self.a}/简称", v="满")["ok"])
        self.assertTrue(self.do("profile", key=f"{self.a}/简称", v="")["ok"])
        self.assertTrue(self.do("perm", role=self.a, k="sms", v="0")["ok"])
        self.assertFalse(next(r for r in self.rows(f"person/{self.a}") if r.get("arg", {}).get("k") == "sms")["sw"])
        self.assertFalse(self.do("perm", role=self.a, k="x", v="0")["ok"])

    def test_names_are_not_html(self):
        """数据只走 JSON，页面模板里不直接写角色名。"""
        self.role("<b>坏", "9")
        self.assertNotIn("<b>坏", self.c.get("/m").get_data(as_text=True))


if __name__ == "__main__":
    unittest.main()
