"""手机 App 的登录：保持登录、退出其他手机、改密码让旧登录失效；网页端的登录照旧。"""
import json
import os
import re
import tempfile
import unittest

os.environ["CHANGRI_DB_PATH"] = os.path.join(tempfile.mkdtemp(), "t.db")
os.environ["QQ_BOTS"] = "[]"
os.environ["ADMIN_PASSWORD"] = ""
from changri import admin as admin_mod  # noqa: E402
from changri.admin import create_app  # noqa: E402
from changri.core import webusers  # noqa: E402
from changri.core.db import get_conn, init_db  # noqa: E402

PW = "longenough1"


class Remember(unittest.TestCase):
    def setUp(self):
        init_db()
        with get_conn() as c:
            c.execute("DELETE FROM web_users")
        admin_mod._fails.clear()
        webusers.create_user("boss", PW, "owner")
        self.app = create_app()

    def tok(self, c, path):
        return re.search(r'name="_csrf" value="([^"]+)"', c.get(path).get_data(as_text=True)).group(1)

    def client(self, **extra):
        c = self.app.test_client()
        c.last = c.post("/login?m=1", data={"username": "boss", "password": PW, "_csrf": self.tok(c, "/login"), **extra})
        return c

    def ok(self, c):
        return c.get("/accounts").status_code == 200

    def cookie(self, r):
        return next(x for x in r.headers.getlist("Set-Cookie") if x.startswith("changri_admin="))

    def test_default_is_session_cookie(self):
        self.assertNotIn("Expires", self.cookie(self.client().last))

    def test_remember_sets_expiry(self):
        ck = self.cookie(self.client(remember="1").last)
        self.assertIn("Expires", ck)
        self.assertIn("HttpOnly", ck)

    def web(self):
        c = self.app.test_client()
        c.last = c.post("/login", data={"username": "boss", "password": PW, "remember": "1", "_csrf": self.tok(c, "/login")})
        return c

    def test_web_login_unchanged(self):
        """网页端：没有「保持登录」，改密码、在手机上点退出都不影响它。"""
        c = self.web()
        self.assertNotIn("Expires", self.cookie(c.last))
        self.assertNotIn("remember", self.app.test_client().get("/login").get_data(as_text=True))
        webusers.sign_out_everywhere(webusers.list_users()[0]["id"])
        self.assertTrue(self.ok(c))
        for page in ("/accounts", "/update"):
            h = c.get(page).get_data(as_text=True)
            self.assertNotIn("manifest", h)
            self.assertNotIn('href="/app"', h)

    def test_where_login_lands(self):
        self.assertEqual(self.client().last.headers["Location"], "/m")
        self.assertEqual(self.web().last.headers["Location"], "/")
        c = self.app.test_client()
        self.assertEqual(c.get("/m").headers["Location"], "/login?m=1")
        self.assertEqual(c.post("/login?m=1", data={"username": "boss", "password": "x", "_csrf": "bad"}).headers["Location"], "/login?m=1")
        r = c.post("/login?m=1", data={"username": "boss", "password": "x", "_csrf": self.tok(c, "/login?m=1")}).get_data(as_text=True)
        self.assertIn("保持登录", r)

    def test_sign_out_everywhere(self):
        a, b = self.client(remember="1"), self.client(remember="1")
        a.post("/app/sign-out", data={"_csrf": self.tok(a, "/accounts")})
        self.assertTrue(self.ok(a))
        self.assertFalse(self.ok(b))

    def test_change_password_keeps_only_this_device(self):
        a, b = self.client(), self.client(remember="1")
        a.post("/accounts/password", data={"old": PW, "new": "another-pass-2", "again": "another-pass-2", "_csrf": self.tok(a, "/accounts")})
        self.assertTrue(self.ok(a))
        self.assertFalse(self.ok(b))

    def test_reset_kicks(self):
        a = self.client(remember="1")
        webusers.reset_owner()
        self.assertFalse(self.ok(a))

    def test_wrong_password_change_keeps_everyone(self):
        a, b = self.client(), self.client()
        a.post("/accounts/password", data={"old": "wrong", "new": "another-pass-2", "again": "another-pass-2", "_csrf": self.tok(a, "/accounts")})
        self.assertTrue(self.ok(a) and self.ok(b))

    def test_old_session_without_version_still_works(self):
        """升级前登录的（cookie 里没有版本号）不用重新登录。"""
        c = self.client()
        with c.session_transaction() as s:
            s.pop("ver")
        self.assertTrue(self.ok(c))

    def test_sign_out_needs_login_and_csrf(self):
        c = self.app.test_client()
        c.post("/app/sign-out", data={"_csrf": self.tok(c, "/login")})
        self.assertEqual(webusers.list_users()[0]["session_ver"], 0)

    def test_manifest_and_icons(self):
        c = self.app.test_client()
        m = json.loads(c.get("/app.webmanifest").get_data(as_text=True))
        self.assertEqual((m["changri"], m["display"], m["start_url"]), ("admin", "standalone", "/m"))
        for i in m["icons"] + [{"src": "/static/app/icon-180.png"}]:
            r = c.get(i["src"])
            self.assertEqual((r.status_code, r.mimetype), (200, "image/png"))
            r.close()
        self.assertIn('rel="manifest" href="/app.webmanifest"', c.get("/login?m=1").get_data(as_text=True))


if __name__ == "__main__":
    unittest.main()
