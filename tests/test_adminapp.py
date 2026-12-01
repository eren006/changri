"""「长日后台」App：只读凭证、状态接口、扫码页。"""
import json
import os
import re
import tempfile
import time
import unittest
from unittest import mock

os.environ["CHANGRI_DB_PATH"] = os.path.join(tempfile.mkdtemp(), "t.db")
os.environ["QQ_BOTS"] = "[]"
os.environ["ADMIN_PASSWORD"] = ""
from changri import admin as admin_mod  # noqa: E402
from changri.admin import create_app  # noqa: E402
from changri.core import appstatus, botconf, errlog, qqmanager, webusers  # noqa: E402
from changri.core.db import get_conn, init_db, set_config  # noqa: E402

UA = {"User-Agent": "Mozilla/5.0 ChangriAdminApp/1.0.0"}
PW = "longenough1"


class App(unittest.TestCase):
    def setUp(self):
        init_db()
        with get_conn() as c:
            for t in ("web_users", "app_tokens", "config"):
                c.execute(f"DELETE FROM {t}")
        admin_mod._fails.clear()
        appstatus.forget()
        webusers.create_user("boss", PW, "owner")
        self.app = create_app()
        self.c = self.app.test_client()
        self.login(self.c, "boss", PW)

    def tok(self, c, path):
        return re.search(r'name="_csrf" value="([^"]+)"', c.get(path, headers=UA).get_data(as_text=True)).group(1)

    def login(self, c, name, pw):
        c.post("/login", data={"username": name, "password": pw, "_csrf": self.tok(c, "/login")})

    def pair(self, c=None, phone="Pixel"):
        c = c or self.c
        html = c.post("/app/pair", data={"_csrf": self.tok(c, "/app"), "phone": phone}, headers=UA)
        self.assertEqual(html.headers["Cache-Control"], "no-store")
        return json.loads(re.search(r"paired#' \+ (\"[^\"]+\")", html.get_data(as_text=True)).group(1))

    def ask(self, token):
        return self.app.test_client().get("/app/status", headers={"Authorization": f"Bearer {token}"})

    def test_pair_and_status(self):
        t = self.pair()
        r = self.ask(t)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.headers["Cache-Control"], "no-store")
        self.assertEqual(r.get_json()["v"], 1)
        self.assertIn("Pixel", self.c.get("/app").get_data(as_text=True))
        with get_conn() as c:
            self.assertNotIn(t, str([tuple(x) for x in c.execute("SELECT * FROM app_tokens")]))      # 只存哈希

    def test_menu_entry_and_download(self):
        home = self.c.get("/", follow_redirects=True).get_data(as_text=True)
        self.assertIn('href="/app"', home)
        web = self.c.get("/app").get_data(as_text=True)
        self.assertIn('href="https://system.changri.work/admin-app/"', web)
        self.assertIn('aria-label="主导航"', web)
        phone = self.c.get("/app", headers={"User-Agent": "Mozilla/5.0 (Linux; Android 14)"}).get_data(as_text=True)
        self.assertIn("下载安卓 App", phone)
        self.assertNotIn('aria-label="主导航"', phone)
        self.assertNotIn("下载安卓 App", self.c.get("/app", headers={"User-Agent": "Mozilla/5.0 (iPhone)"}).get_data(as_text=True))
        self.assertNotIn("下载安卓 App", self.c.get("/app", headers=UA).get_data(as_text=True))

    def test_cookie_is_not_enough_and_token_is_not_login(self):
        self.assertEqual(self.c.get("/app/status").status_code, 401)
        t = self.pair()
        for path in ("/accounts", "/app", "/extensions"):
            self.assertEqual(self.app.test_client().get(path, headers={"Authorization": f"Bearer {t}"}).status_code, 302, path)

    def test_bad_tokens(self):
        for t in ("", "x", "a" * 500, "' OR 1=1 --"):
            self.assertEqual(self.ask(t).status_code, 401)

    def test_only_inside_app(self):
        self.c.post("/app/pair", data={"_csrf": self.tok(self.c, "/app")})
        self.assertEqual(appstatus.devices(webusers.list_users()[0]), [])

    def test_revoked_by(self):
        t = self.pair()
        self.c.post("/app/1/revoke", data={"_csrf": self.tok(self.c, "/app")})
        tid = None
        with get_conn() as c:
            row = c.execute("SELECT id FROM app_tokens").fetchone()
            tid = row["id"] if row else None
        if tid:
            self.c.post(f"/app/{tid}/revoke", data={"_csrf": self.tok(self.c, "/app")})
        self.assertEqual(self.ask(t).status_code, 401)
        t = self.pair()
        self.c.post("/app/sign-out", data={"_csrf": self.tok(self.c, "/app")})
        self.assertEqual(self.ask(t).status_code, 401)
        t = self.pair()
        self.c.post("/accounts/password", data={"old": PW, "new": "another-pass-2", "again": "another-pass-2", "_csrf": self.tok(self.c, "/accounts")})
        self.assertEqual(self.ask(t).status_code, 401)

    def test_disabled_and_deleted_account(self):
        for act in (lambda u: webusers.set_disabled(u, True), lambda u: webusers.delete_user(u, 0)):
            webusers.create_user("helper", PW, "admin")
            uid = next(u["id"] for u in webusers.list_users() if u["username"] == "helper")
            c = self.app.test_client()
            self.login(c, "helper", PW)
            t = self.pair(c)
            self.assertEqual(self.ask(t).status_code, 200)
            act(uid)
            self.assertEqual(self.ask(t).status_code, 401)
            webusers.delete_user(uid, 0)

    def test_cannot_revoke_others(self):
        self.pair()
        with get_conn() as c:
            tid = c.execute("SELECT id FROM app_tokens").fetchone()["id"]
        webusers.create_user("helper", PW, "admin")
        c = self.app.test_client()
        self.login(c, "helper", PW)
        self.assertEqual(c.post(f"/app/{tid}/revoke", data={"_csrf": self.tok(c, "/app")}).status_code, 404)
        self.assertNotIn("Pixel", c.get("/app").get_data(as_text=True))

    def test_at_most_ten(self):
        u = webusers.list_users()[0]
        ts = [appstatus.issue(u, f"p{i}") for i in range(12)]
        self.assertEqual(len(appstatus.devices(u)), 10)
        self.assertIsNone(appstatus.user_for(ts[0]))
        self.assertIsNotNone(appstatus.user_for(ts[-1]))

    def test_issues(self):
        accs = [{"app_id": "1111", "note": "甲台"}, {"app_id": "2222", "note": ""}]
        set_config("heartbeat:1111", str(time.time()))
        with mock.patch.object(botconf, "list_accounts", return_value=accs), mock.patch.object(botconf, "configured_bot_ids", return_value=["1111", "2222"]), \
                mock.patch.object(qqmanager, "_keys", return_value=[("1111", 1)]), mock.patch.object(qqmanager, "alerted", side_effect=lambda a, b: True), \
                mock.patch.object(appstatus, "_pool_empty", return_value=True), \
                mock.patch.object(errlog, "recent", return_value=[{"ts": time.time() - 5, "kind": "error", "message": "秘密内容 12345678"}, {"ts": time.time(), "kind": "notice"},
                                                                  {"ts": time.time() - 90000, "kind": "error"}]):
            s = appstatus.build()
        keys = [i["key"] for i in s["issues"]]
        self.assertEqual(keys, ["qq:1111", "pool:1111", "bot:2222", "qq:2222", "pool:2222", "errors"])
        self.assertEqual([b["online"] for b in s["bots"]], [True, False])
        self.assertIn("1 条报错", s["issues"][-1]["text"])
        self.assertNotIn("秘密", json.dumps(s, ensure_ascii=False))
        self.assertGreater(s["err_ts"], 0)

    def test_bot_down_only_counts_after_half_an_hour(self):
        """频繁上下线不报；满 30 分钟没回来才算出问题，总览也一样。"""
        from changri.admin import common
        accs = [{"app_id": "1111", "note": "甲台"}]
        with mock.patch.object(botconf, "list_accounts", return_value=accs), mock.patch.object(botconf, "configured_bot_ids", return_value=["1111"]), mock.patch.object(common, "configured_bot_ids", return_value=["1111"]):
            for ago, online, bad in ((10, True, False), (200, False, False), (1700, False, False), (1900, False, True)):
                set_config("heartbeat:1111", str(time.time() - ago))
                s = appstatus.build()
                self.assertEqual((s["bots"][0]["online"], "bot:1111" in [i["key"] for i in s["issues"]]), (online, bad), ago)
                with self.app.test_request_context("/"):
                    self.assertEqual(bool(common._dashboard()["offline"]), bad, ago)

    def test_one_check_failing_keeps_the_rest(self):
        with mock.patch.object(errlog, "recent", side_effect=RuntimeError), mock.patch.object(appstatus, "_bots", side_effect=RuntimeError):
            self.assertEqual(appstatus.build()["bots"], [])

    def test_cached(self):
        with mock.patch.object(appstatus, "build", return_value={"v": 1}) as b:
            appstatus.status(); appstatus.status()
            self.assertEqual(b.call_count, 1)

    def test_page_address(self):
        with self.app.test_request_context("/app", base_url="http://1.2.3.4:5091"):
            from changri.features.adminapp.admin import _address
            self.assertEqual(_address(), ("http://1.2.3.4:5091", False))
        with self.app.test_request_context("/app", base_url="https://bot.example.com"):
            self.assertEqual(_address(), ("https://bot.example.com", False))
        with self.app.test_request_context("/app", base_url="http://127.0.0.1:5091"), mock.patch("changri.admin.common._public_ip_cached", return_value="9.8.7.6"):
            self.assertEqual(_address(), ("http://9.8.7.6:5091", True))
        with mock.patch("changri.admin.common._public_ip_cached", return_value=""):
            html = self.c.get("/app").get_data(as_text=True)
        self.assertIn("手动填地址", html)

    def test_needs_login_and_csrf(self):
        c = self.app.test_client()
        self.assertEqual(c.get("/app").status_code, 302)
        self.c.post("/app/pair", data={"_csrf": "bad"}, headers=UA)
        self.assertEqual(appstatus.devices(webusers.list_users()[0]), [])


if __name__ == "__main__":
    unittest.main()
