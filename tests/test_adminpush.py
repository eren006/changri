"""管理员 iPhone 的系统通知：跟安卓一套规则、不刷屏、不泄露、密码改了就停、内容真的能被手机解开。"""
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
from cryptography.hazmat.primitives import serialization  # noqa: E402
from cryptography.hazmat.primitives.asymmetric import ec  # noqa: E402
from changri import admin as admin_mod  # noqa: E402
from changri.admin import create_app  # noqa: E402
from changri.core import adminpush, appstatus, httpsproxy, webpush, webusers  # noqa: E402
from changri.core.db import get_config, get_conn, init_db, set_config  # noqa: E402

PW = "longenough1"
NOON = time.mktime((2026, 12, 1, 12, 0, 0, 0, 0, -1))
PHONE = ec.generate_private_key(ec.SECP256R1())
PUB = webpush.b64u(PHONE.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint))
AUTH = webpush.b64u(b"0123456789abcdef")
EP = "https://web.push.apple.com/Qabc"


def st(*keys, latest="", err=0):
    return {"v": 1, "latest": latest, "err_ts": err, "bots": [], "issues": [{"key": k, "level": "warn" if k in ("errors",) or k.startswith("pool") else "bad", "text": "T" + k} for k in keys]}


class Push(unittest.TestCase):
    def setUp(self):
        init_db()
        with get_conn() as c:
            for t in ("web_users", "app_push", "config", "app_tokens"):
                c.execute(f"DELETE FROM {t}")
        admin_mod._fails.clear()
        webusers.create_user("boss", PW, "owner")
        self.u = webusers.list_users()[0]
        self.sent, self.fail = [], None
        p = mock.patch.object(adminpush, "post", self._post)
        p.start()
        self.addCleanup(p.stop)
        self.app = create_app()
        self.c = self.app.test_client()
        self.c.post("/login?m=1", data={"username": "boss", "password": PW, "_csrf": self.tok("/login?m=1")})
        self.csrf = re.search(r'CSRF="([^"]+)"', self.c.get("/m").get_data(as_text=True)).group(1)

    def _post(self, sub, body, url="/m", ring=False):
        if self.fail:
            raise self.fail
        self.sent.append((sub["endpoint"], body, url, ring))

    def tok(self, path):
        return re.search(r'name="_csrf" value="([^"]+)"', self.c.get(path).get_data(as_text=True)).group(1)

    def me(self):
        return webusers.get_user(self.u["id"])

    def add(self, state=None, ep=EP):
        with mock.patch.object(appstatus, "status", return_value=state or st()):
            r = adminpush.add(self.me(), ep, PUB, AUTH, "iPhone")
        self.sent.clear()
        return r

    def do(self, act, **kw):
        return self.c.post("/m/do", data={"act": act, "_csrf": self.csrf, **kw}).get_json()

    def tick(self, state, t):
        self.sent.clear()
        with mock.patch.object(appstatus, "status", return_value=state):
            adminpush.tick(t)
        return [(b, u) for _k, b, u, _r in self.sent]

    def test_nobody_opened_nothing_happens(self):
        with mock.patch.object(appstatus, "status", side_effect=AssertionError("不该问")):
            self.assertEqual(adminpush.tick(), 0)

    def test_only_real_push_services_and_real_keys(self):
        for ep in ("", "http://web.push.apple.com/x", "https://evil.com/x", "https://web.push.apple.com.evil.com/x", "https://web.push.apple.com" + "@" + "evil.com/", "https://127.0.0.1/", "https://web.push.apple.com:8443/x", EP + "a" * 700):
            self.assertFalse(self.add(ep=ep)[0], ep)
        for k, a in (("", AUTH), (PUB, ""), ("a" * 300, AUTH), (PUB, "xx"), ("!!!", AUTH), (PUB[:-8], AUTH)):
            self.assertFalse(adminpush.add(self.me(), EP, k, a, "x")[0], (k, a))
        self.assertEqual(adminpush.listing(self.me()), [])

    def test_saved_only_when_it_went_through(self):
        for err in (adminpush.Gone(), OSError("x"), ValueError("x")):
            self.fail = err
            self.assertFalse(self.add()[0])
            self.assertEqual(adminpush.listing(self.me()), [])

    def test_same_rules_as_the_android_app(self):
        self.assertTrue(self.add(st("pool:1"))[0])
        t = NOON
        self.assertEqual(self.tick(st("pool:1"), t), [])                                   # 打开时已经在的不翻旧账
        self.assertEqual(self.tick(st("pool:1", "bot:8"), t + 120), [("Tbot:8", "/b/8/m#fix")])
        self.assertEqual(self.tick(st("pool:1", "bot:8"), t + 240), [])
        self.assertEqual(self.tick(st("pool:1"), t + 360)[0][0], "恢复了：Tbot:8")
        for i in range(6):                                                                 # 一小时内反复：一条都不发
            self.assertEqual(self.tick(st("pool:1", "bot:8"), t + 500 + i * 240), [])
            self.assertEqual(self.tick(st("pool:1"), t + 620 + i * 240), [])
        self.assertEqual(len(self.tick(st("pool:1", "bot:8"), t + 5000)), 1)

    def test_errors_and_updates(self):
        self.add(st("errors", err=100))
        self.assertEqual(self.tick(st("errors", err=100), NOON), [])
        self.assertEqual(len(self.tick(st("errors", err=200), NOON + 120)), 1)
        self.assertEqual(self.tick(st("errors", err=300), NOON + 240), [])
        self.assertEqual(len(self.tick(st("errors", err=300), NOON + 2000)), 1)
        self.assertEqual(self.tick(st(latest="0.24"), NOON + 2100), [("有新版本 0.24", "/update")])
        self.assertEqual(self.tick(st(latest="0.24"), NOON + 2200), [])

    def test_network_down_is_retried(self):
        self.add()
        self.fail = OSError("没网")
        self.assertEqual(self.tick(st("bot:8"), NOON), [])
        self.fail = None
        self.assertEqual(len(self.tick(st("bot:8"), NOON + 120)), 1)
        self.assertEqual(self.tick(st("bot:8"), NOON + 240), [])

    def test_gone_is_removed(self):
        self.add()
        self.fail = adminpush.Gone()
        self.tick(st("bot:8"), NOON)
        self.assertEqual(adminpush.listing(self.me()), [])

    def test_quiet_by_default_and_at_night(self):
        self.add()
        self.tick(st("bot:8"), NOON)
        self.assertFalse(self.sent[0][3])
        self.assertTrue(self.do("push_ring", endpoint=EP, v="1")["ok"])
        self.tick(st("bot:8", "qq:8"), NOON + 120)
        self.assertTrue(self.sent[0][3])
        self.tick(st("bot:8", "qq:8", "auth"), NOON + 15 * 3600)                            # 凌晨 3 点
        self.assertFalse(self.sent[0][3])

    def test_stops_with_password_disable_signout(self):
        for act in (lambda: webusers.change_password(self.u["id"], PW, "another-pass-2"), lambda: webusers.sign_out_everywhere(self.u["id"]), lambda: self._sql("UPDATE web_users SET disabled=1"), lambda: webusers.reset_owner()):
            self.setUp()
            self.add()
            act()
            self.assertEqual(self.tick(st("bot:8"), NOON), [])

    def _sql(self, q):
        with get_conn() as c:
            c.execute(q)

    def test_from_the_phone(self):
        with mock.patch.object(appstatus, "status", return_value=st()):
            self.assertTrue(self.do("push_on", endpoint=EP, p256dh=PUB, auth=AUTH, name="iPhone")["ok"])
        k = self.c.get("/m/pushkey?e=" + EP).get_json()
        self.assertEqual((k["on"], k["ring"], len(webpush.b64u_dec(k["key"]))), (True, False, 65))
        self.assertFalse(self.c.get("/m/pushkey?e=https://web.push.apple.com/other").get_json()["on"])
        html = self.c.get("/app").get_data(as_text=True)
        self.assertIn("收通知的 iPhone", html)
        self.assertNotIn("Qabc", html)
        pid = adminpush.listing(self.me())[0]["id"]
        webusers.create_user("helper", PW, "admin")
        h = self.app.test_client()
        t = re.search(r'name="_csrf" value="([^"]+)"', h.get("/login?m=1").get_data(as_text=True)).group(1)
        h.post("/login?m=1", data={"username": "helper", "password": PW, "_csrf": t})
        t = re.search(r'name="_csrf" value="([^"]+)"', h.get("/app").get_data(as_text=True)).group(1)
        self.assertEqual(h.post(f"/app/push/{pid}/delete", data={"_csrf": t}).status_code, 404)        # 动不了别人的
        self.assertFalse(h.get("/m/pushkey?e=" + EP).get_json()["on"])
        self.assertTrue(self.do("push_off", endpoint=EP)["ok"])
        self.assertEqual(adminpush.listing(self.me()), [])
        n = self.app.test_client()
        self.assertEqual(n.get("/m/pushkey").status_code, 302)

    def test_at_most_five(self):
        for i in range(7):
            self.add(ep=EP + str(i))
        self.assertEqual(len(adminpush.listing(self.me())), 5)

    def test_key_is_its_own_and_stays(self):
        a = adminpush.public_key()
        self.assertEqual(adminpush.public_key(), a)
        self.assertNotEqual(webpush.public_key(), a)                    # 不跟玩家小手机共用
        self.assertTrue(get_config("https_admin_vapid").startswith("-----BEGIN"))

    def test_service_worker_touches_nothing_else(self):
        r = self.c.get("/m-sw.js")
        self.assertEqual(r.mimetype, "text/javascript")
        js = r.get_data(as_text=True)
        self.assertNotIn("'fetch'", js)
        self.assertNotIn("caches", js)

    def test_phone_can_read_it_and_nothing_private_goes_out(self):
        """真的加密一条，用手机那边的私钥解开看。"""
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
        mock.patch.stopall()
        got = {}

        class R:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def read(self, n=0):
                return b""

        class O:
            def open(self, req, timeout):
                got.update(url=req.full_url, data=req.data, h={k.lower(): v for k, v in req.header_items()})
                return R()
        with mock.patch("changri.core.adminpush.urllib.request.build_opener", return_value=O()):
            adminpush.post({"endpoint": EP, "p256dh": PUB, "auth": AUTH}, "机器人掉线了" + "x" * 999, "/b/8/m#fix")
        d = got["data"]
        salt, n = d[:16], d[20]
        srv = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), d[21:21 + n])
        ikm = webpush._hkdf(webpush.b64u_dec(AUTH), PHONE.exchange(ec.ECDH(), srv), b"WebPush: info\x00" + webpush.b64u_dec(PUB) + d[21:21 + n], 32)
        plain = AESGCM(webpush._hkdf(salt, ikm, b"Content-Encoding: aes128gcm\x00", 16)).decrypt(webpush._hkdf(salt, ikm, b"Content-Encoding: nonce\x00", 12), d[21 + n:], None)
        m = json.loads(plain.rstrip(b"\x02"))
        self.assertEqual(set(m), {"title", "body", "url", "tag", "ring"})
        self.assertEqual((m["url"], m["ring"], len(m["body"])), ("/b/8/m#fix", False, 300))
        self.assertTrue(got["h"]["authorization"].startswith("vapid t="))
        self.assertTrue(got["h"]["authorization"].endswith("k=" + adminpush.public_key()))
        self.assertNotIn("机器人".encode(), d)

    def test_apple_bad_device_counts_as_gone(self):
        import io
        import urllib.error
        mock.patch.stopall()
        for code, why, exc in ((410, "", adminpush.Gone), (400, '{"reason":"BadDeviceToken"}', adminpush.Gone), (403, '{"reason":"BadJwtToken"}', OSError), (500, "", OSError)):
            o = mock.Mock()
            o.open.side_effect = urllib.error.HTTPError(EP, code, "x", {}, io.BytesIO(why.encode()))
            with mock.patch("changri.core.adminpush.urllib.request.build_opener", return_value=o), self.assertRaises(exc):
                adminpush.post({"endpoint": EP, "p256dh": PUB, "auth": AUTH}, "x")

    def test_qr_uses_https_when_it_is_on(self):
        from changri.features.adminapp.admin import _address
        with self.app.test_request_context("/app", base_url="http://127.0.0.1:5091"), mock.patch.object(httpsproxy, "active", return_value=True), mock.patch.object(httpsproxy, "subject", return_value="203.0.113.9"):
            self.assertEqual(_address(), ("https://203.0.113.9:5443", False))
        set_config("https_active", "0")


if __name__ == "__main__":
    unittest.main()
