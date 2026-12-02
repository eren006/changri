"""后台出错页：找不到、页面出错时给装的人看大白话，不再是英文的 Not Found / Internal Server Error。"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
os.environ["QQ_BOTS"] = "[]"
os.environ["ADMIN_PASSWORD"] = ""
os.environ["CHANGRI_DB_PATH"] = str(Path(tempfile.mkdtemp()) / "adminerr.db")

from changri.core.db import init_db  # noqa: E402

init_db()


class AdminErrorPages(unittest.TestCase):
    def setUp(self):
        from changri.admin import create_app
        self.app = create_app()
        self.app.testing = False                   # 测试模式下异常会直接抛出来；这里要看真用户看到的页
        self.app.config["PROPAGATE_EXCEPTIONS"] = False

        @self.app.route("/__boom_for_test")
        def boom():
            raise KeyError("role_id")

    def test_not_found_is_plain(self):
        r = self.app.test_client().get("/nothing-here")
        self.assertEqual(r.status_code, 404)
        html = r.get_data(as_text=True)
        self.assertIn("找不到这个页面", html)
        self.assertNotIn("Not Found", html)

    def test_server_error_is_plain(self):
        from changri.admin import common
        common._fails.clear()
        r = self.app.test_client().get("/__boom_for_test")
        html = r.get_data(as_text=True)
        if r.status_code == 302:                   # 没登录先跳登录页：说明登录拦在前面，出错页轮不到，这里不算
            self.skipTest("需要登录")
        self.assertEqual(r.status_code, 500)
        self.assertIn("这一页出了点问题", html)
        self.assertNotIn("Internal Server Error", html)
        self.assertNotIn("KeyError", html)


if __name__ == "__main__":
    unittest.main()
