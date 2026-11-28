"""1.3 以前的团专属 App 打开小手机：有新版时页顶提示；网页、新 App、没新版、主页连不上都不提示；不会被刷着往外问。"""
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
os.environ.setdefault("CHANGRI_DB_PATH", str(Path(tempfile.mkdtemp()) / "au.db"))

from changri.core import appupdate as au, phonecodes, roles  # noqa: E402
from changri.core.db import get_conn, init_db, set_config  # noqa: E402
from changri.phone.app import create_phone_app  # noqa: E402

OLD = "Mozilla/5.0 ChangriTeamApp/1.2.0 Accent/00c3ff"
FOUND = {"found": {"key": "k" * 30, "ver": "1.3.0"}}


class AppUpdate(unittest.TestCase):
    def setUp(self):
        au._cache.clear(); au._last[0] = 0

    def test_versions(self):
        self.assertEqual(au.old_app(OLD), ((1, 2, 0), "00c3ff"))
        self.assertEqual(au.old_app("x ChangriTeamApp/1.0.0"), ((1, 0, 0), ""))
        for ua in ("", "Mozilla/5.0", "ChangriTeamApp/1.3.0 Accent/00c3ff", "ChangriTeamApp/1.10.0", "ChangriTeamApp/2.0"):
            self.assertIsNone(au.old_app(ua), ua)

    def test_clean(self):
        self.assertEqual(au.clean(FOUND)["url"], f"{au.BASE}/api/app/{'k' * 30}/")
        for bad in ({}, None, {"found": None}, {"found": {"key": "短", "ver": "1.3.0"}}, {"found": {"key": "k" * 30, "ver": "javascript:1"}}, {"found": {"key": "../" + "k" * 30, "ver": "1.3"}}):
            self.assertIsNone(au.clean(bad))

    def wait(self, n):
        for _ in range(100):
            if self.ask.call_count >= n and all(v[1] is not None for v in au._cache.values()):
                return
            time.sleep(.01)

    def test_banner_on_page(self):
        init_db()
        with get_conn() as c:
            for t in ("phone_codes", "roles", "config"):
                c.execute(f"DELETE FROM {t}")
        set_config("phone_enabled", "1")
        roles.create_role("甲", "B1", "P0", "M0")
        c = create_phone_app("k" * 32).test_client(); c.get("/p")
        with c.session_transaction() as s:
            s["csrf"] = "tok"
        c.post("/p", data={"code": phonecodes.code_for_role(roles.get_role_by_name("甲")["id"]), "_csrf": "tok"})
        get = lambda ua: c.get("/p/me", headers={"User-Agent": ua}, base_url="http://localhost").get_data(as_text=True)  # noqa: E731
        with mock.patch.object(au, "_ask", return_value=au.clean(FOUND)) as self.ask:
            self.assertNotIn("有新版 App", get("Mozilla/5.0")); self.ask.assert_not_called()     # 网页不问
            get(OLD); self.wait(1)
            html = get(OLD)
            self.assertIn("有新版 App 1.3.0", html); self.assertIn(f"{au.BASE}/api/app/{'k' * 30}/", html)
            self.assertNotIn("有新版 App", get("Mozilla/5.0 ChangriTeamApp/1.3.0 Accent/00c3ff"))
            for i in range(20):
                au.banner(f"ChangriTeamApp/1.2.0 Accent/{i:06x}", 5092)
            self.assertEqual(self.ask.call_count, 1)                                              # 换着花样来也不会一直往外问

    def test_offline(self):
        with mock.patch.object(au, "_ask", side_effect=OSError) as ask:
            self.assertIsNone(au.banner(OLD, 5092)); time.sleep(.1)
            self.assertIsNone(au.banner(OLD, 5092)); self.assertEqual(ask.call_count, 1)


if __name__ == "__main__":
    unittest.main()
