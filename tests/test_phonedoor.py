"""扫码认手机：门禁只等于「IP 在名单里」，没有有效的码和门禁时一点不露。"""
import json
import os
import re
import tempfile
import time
import unittest
from unittest import mock
from urllib.parse import parse_qs, unquote

os.environ["CHANGRI_DB_PATH"] = os.path.join(tempfile.mkdtemp(), "t.db")
os.environ["QQ_BOTS"] = "[]"
os.environ["ADMIN_PASSWORD"] = ""
from changri import admin as admin_mod  # noqa: E402
from changri.admin import create_app  # noqa: E402
from changri.admin.remote import AdminGate, LocalProxyFix  # noqa: E402
from changri.core import appstatus, extensions, phonedoor, webusers  # noqa: E402
from changri.core.db import get_conn, init_db, set_config  # noqa: E402

PW, OUT = "longenough1", "203.0.113.7"


class Door(unittest.TestCase):
    def setUp(self):
        init_db()
        with get_conn() as c:
            for t in ("web_users", "app_tokens", "app_door_codes", "config"):
                c.execute(f"DELETE FROM {t}")
        admin_mod._fails.clear()
        webusers.create_user("boss", PW, "owner")
        self.user = webusers.list_users()[0]
        set_config("remote_admin_enabled", "1")
        set_config("remote_admin_ips", "198.51.100.1")
        self.app = create_app()
        self.app.wsgi_app = LocalProxyFix(AdminGate(self.app.wsgi_app))

    def client(self, ip=OUT):
        c = self.app.test_client()
        c.environ_base["REMOTE_ADDR"] = ip
        return c

    def boss(self):
        return webusers.get_user(self.user["id"])

    def door(self, code=None, name="Pixel"):
        r = self.client().post("/app/door", data={"c": code or phonedoor.new_code(self.boss()), "name": name}, headers={"X-Changri-App": "1"})
        return r.get_json()["door"] if r.status_code == 200 else None

    def inside(self, key, ip=OUT):
        c = self.client(ip)
        c.set_cookie("changri_door_5091", key, domain="localhost")
        return c

    def login(self, c):
        t = re.search(r'name="_csrf" value="([^"]+)"', c.get("/login?m=1").get_data(as_text=True)).group(1)
        c.post("/login?m=1", data={"username": "boss", "password": PW, "_csrf": t})

    def test_outside_sees_nothing(self):
        plain = self.client().get("/no-such-page")
        for m, p, kw in (("get", "/app/door", {}), ("get", "/app/door?c=" + "a" * 32, {}), ("post", "/app/door", {"data": {"c": "a" * 32}}), ("post", "/app/door", {}), ("put", "/app/door", {}), ("post", "/app/door", {"data": {"c": "x" * 5000}}),
                         ("get", "/app/door?c=%00%ff", {}), ("get", "/login", {}), ("get", "/app", {}), ("get", "/app.webmanifest", {})):
            r = getattr(self.client(), m)(p, **kw)
            self.assertEqual((r.status_code, r.data, r.headers.get("Set-Cookie"), r.headers.get("Content-Type")), (404, b"Not Found", None, plain.headers["Content-Type"]), (m, p))

    def test_door_opens_but_is_not_a_login(self):
        c = self.inside(self.door())
        self.assertEqual(c.get("/login").status_code, 200)
        self.assertEqual(c.get("/m").status_code, 302)
        self.assertEqual(c.get("/app/status", headers={"Authorization": "Bearer " + self.door()}).status_code, 401)        # 门禁不能当看状态的凭证
        self.login(c)
        self.assertEqual(c.get("/m").status_code, 200)

    def test_dangerous_things_stay_blocked(self):
        c = self.inside(self.door())
        self.login(c)
        for p in ("/accounts", "/update", "/remote", "/bots", "/https"):
            self.assertEqual(c.get(p).status_code, 403, p)
        csrf = re.search(r'CSRF="([^"]+)"', c.get("/m").get_data(as_text=True)).group(1)
        with mock.patch.object(extensions, "restart_soon") as rs:
            self.assertFalse(c.post("/m/do", data={"act": "ext_restart", "_csrf": csrf}).get_json()["ok"])
        self.assertFalse(rs.called)

    def test_code_is_single_use_and_expires(self):
        code = phonedoor.new_code(self.boss())
        self.assertTrue(self.door(code))
        self.assertIsNone(self.door(code))
        old = phonedoor.new_code(self.boss())
        phonedoor.new_code(self.boss())
        self.assertIsNone(self.door(old))                      # 出了新码，旧码作废
        code = phonedoor.new_code(self.boss())
        with mock.patch("changri.core.phonedoor.time.time", return_value=time.time() + phonedoor.CODE_TTL + 2):
            self.assertIsNone(self.door(code))
        with get_conn() as c:
            self.assertNotIn(code, str([tuple(r) for r in c.execute("SELECT * FROM app_door_codes")]))

    def test_preview_does_not_burn_the_code(self):
        code = phonedoor.new_code(self.boss())
        for _ in range(3):
            self.assertEqual(self.client().get(f"/app/door?c={code}").status_code, 200)
        c = self.client()
        r = c.post("/app/door", data={"c": code})
        self.assertEqual((r.status_code, r.headers["Location"]), (303, "/m"))
        ck = r.headers["Set-Cookie"]
        for w in ("HttpOnly", "SameSite=Lax", "Max-Age=31536000", "changri_door_"):
            self.assertIn(w, ck)
        self.assertEqual(c.get("/login").status_code, 200)

    def test_iphone_over_http_is_told_to_turn_on_https(self):
        code = phonedoor.new_code(self.boss())
        ua = {"User-Agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 18_5) Safari/604.1"}
        html = self.client().get(f"/app/door?c={code}", headers=ua).get_data(as_text=True)
        self.assertIn("先开 HTTPS", html)
        self.assertNotIn(code, html)
        self.assertTrue(phonedoor.code_ok(code))
        self.assertIn(code, self.client().get(f"/app/door?c={code}", headers=ua, base_url="https://1.2.3.4").get_data(as_text=True))

    def test_everything_that_revokes(self):
        acts = {"改密码": lambda: webusers.change_password(self.user["id"], PW, "another-pass-2"), "退出其他手机": lambda: webusers.sign_out_everywhere(self.user["id"]), "重置主账号": webusers.reset_owner,
                "收回": lambda: [appstatus.revoke(self.user["id"], d["id"]) for d in appstatus.devices(self.boss())], "停用": lambda: self._disable(), "一年": None}
        for name, act in acts.items():
            self.setUp()
            key, code = self.door(), phonedoor.new_code(self.boss())
            self.assertEqual(self.inside(key).get("/login").status_code, 200)
            if act:
                act()
                self.assertEqual(self.inside(key).get("/login").status_code, 404, name)
                if name not in ("收回",):
                    self.assertFalse(phonedoor.code_ok(code), name)
            else:
                with mock.patch("changri.core.phonedoor.time.time", return_value=time.time() + 366 * 86400):
                    self.assertFalse(phonedoor.passes(f"changri_door_5091={key}"))

    def _disable(self):
        with get_conn() as c:
            c.execute("UPDATE web_users SET disabled=1")

    def test_bad_cookies(self):
        for v in ("x", "a" * 43, "a" * 5000, "' OR 1=1 --" + "a" * 20, ""):
            self.assertFalse(phonedoor.passes(f"changri_door_5091={v}"))
        self.assertFalse(phonedoor.passes("; ".join(f"changri_door_{i}=" + "a" * 43 for i in range(500))))
        t = appstatus.issue(self.boss(), "Pixel")
        self.assertFalse(phonedoor.passes(f"changri_door_5091={t}"))          # 看状态的凭证也不能当门禁

    def test_code_only_on_the_server_itself(self):
        def code_in(html):
            return "认下这台手机" in html
        c = self.client("127.0.0.1")
        self.login(c)
        with mock.patch("changri.admin.common._public_ip_cached", return_value="9.8.7.6"):
            self.assertTrue(code_in(c.get("/app", base_url="http://127.0.0.1:5091", headers={"Host": "127.0.0.1:5091"}).get_data(as_text=True)) or code_in(c.get("/app").get_data(as_text=True)))
        self.assertEqual(c.get("/app").headers["Cache-Control"], "no-store")
        for ip in ("198.51.100.1", OUT):
            d = self.inside(self.door(), ip)
            self.login(d)
            n = self._codes()
            self.assertFalse(code_in(d.get("/app").get_data(as_text=True)), ip)
            self.assertEqual(self._codes(), n)
        via = self.client("127.0.0.1")                          # 经 Caddy 从外面来的，不算本机
        self.login(via)
        self.assertNotIn("认下这台手机", via.get("/app", headers={"X-Forwarded-For": "198.51.100.1", "X-Forwarded-Proto": "https"}).get_data(as_text=True))

    def _codes(self):
        with get_conn() as c:
            return c.execute("SELECT COUNT(*) FROM app_door_codes").fetchone()[0]

    def test_qr_link(self):
        from changri.features.adminapp import admin as page
        c = self.client("127.0.0.1")
        self.login(c)
        got = []
        with mock.patch.object(page.qr, "svg", side_effect=lambda t, *a: got.append(t) or ""), mock.patch("changri.admin.common._public_ip_cached", return_value="9.8.7.6"):
            c.get("/app")
        head, frag = got[0].split("#")
        self.assertEqual(head, "https://system.changri.work/admin-app/")       # 码放在 # 后面：不会发给官网
        q = parse_qs(frag)
        self.assertEqual(unquote(q["u"][0]).split(":")[0], "http")
        self.assertTrue(phonedoor.code_ok(q["c"][0]))

    def test_listed_and_named(self):
        self.door(name="<b>我的\n手机")
        d = appstatus.devices(self.boss())
        self.assertEqual((d[0]["kind"], d[0]["name"]), ("door", "<b>我的 手机"))
        c = self.client("127.0.0.1")
        self.login(c)
        html = c.get("/app").get_data(as_text=True)
        self.assertIn("换网络也能进", html)
        self.assertNotIn("<b>我的", html)

    def test_same_phone_keeps_one(self):
        key = self.door()
        c = self.inside(key)
        new = c.post("/app/door", data={"c": phonedoor.new_code(self.boss()), "name": "Pixel"}, headers={"X-Changri-App": "1"}).get_json()["door"]
        self.assertEqual(len(appstatus.devices(self.boss())), 1)
        self.assertFalse(phonedoor.passes(f"changri_door_5091={key}"))
        self.assertTrue(phonedoor.passes(f"changri_door_5091={new}"))

    def test_ten_each(self):
        for i in range(12):
            self.door(name=str(i))
        appstatus.issue(self.boss(), "a")
        kinds = [d["kind"] for d in appstatus.devices(self.boss())]
        self.assertEqual((kinds.count("door"), kinds.count("alert")), (10, 1))

    def test_gate_off_is_unchanged(self):
        set_config("remote_admin_enabled", "0")
        self.assertEqual(self.client().get("/login").status_code, 200)
        self.assertEqual(json.loads(self.client().get("/app.webmanifest").data)["changri"], "admin")


if __name__ == "__main__":
    unittest.main()
