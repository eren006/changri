"""管理员手机的违禁词：加词、停用、恢复；改了马上对小手机和 QQ 生效；涉及未成年的停不了；玩家和亲友进不去。"""
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
os.environ.setdefault("CHANGRI_DB_PATH", str(Path(tempfile.mkdtemp()) / "pw.db"))

from changri.core import phonecodes, phonegate as g, roles  # noqa: E402
from changri.core.db import get_conn, init_db, set_config  # noqa: E402
from changri.phone.app import create_phone_app  # noqa: E402


class Words(unittest.TestCase):
    def setUp(self):
        init_db()
        with get_conn() as c:
            for t in ("phone_codes", "roles", "config"):
                c.execute(f"DELETE FROM {t}")
        f = g.DB_PATH.parent / "blocklist.txt"
        f.write_text("坏词\n萝莉\nsb\n", encoding="utf-8"); self.addCleanup(lambda: f.unlink(missing_ok=True))
        self.hit = lambda s: g.blocked_hit("甲", "t", s)

    def test_rules(self):
        self.assertTrue(self.hit("这是坏 词"))
        self.assertEqual(g.toggle_word("坏词", False), ""); self.assertIsNone(self.hit("坏词")); self.assertEqual(g.word_lists()["off"], ["坏词"])
        self.assertEqual(g.toggle_word("坏词", True), ""); self.assertTrue(self.hit("坏词"))
        self.assertIn("未成年", g.toggle_word("萝莉", False)); set_config("blocklist_off", '["萝莉"]'); self.assertTrue(self.hit("萝莉"))
        ok, bad = g.add_words("香蕉 苹果派，ABC\n我 坏词 " + "长" * 30)
        self.assertEqual(ok, ["香蕉", "苹果派", "abc"]); self.assertEqual(len(bad), 3)
        self.assertTrue(self.hit("吃香。蕉")); self.assertTrue(self.hit("say ABC!")); self.assertIsNone(self.hit("abcd"))
        g.toggle_word("香蕉", False); self.assertIsNone(self.hit("香蕉")); self.assertNotIn("香蕉", g.word_lists()["extra"])
        g.toggle_word("坏词", False); self.assertEqual(g.add_words("坏词")[0], ["坏词"]); self.assertTrue(self.hit("坏词"))   # 再加一次 = 恢复
        set_config("blocklist_extra", "{坏了"); self.assertTrue(self.hit("坏词"))                                          # 存坏了也照旧拦自带的
        self.assertIn("没有这个词", g.toggle_word("不存在", False))

    def test_page(self):
        set_config("phone_enabled", "1"); roles.create_role("甲", "B1", "P0", "M0")
        app = create_phone_app("k" * 32)

        def client():
            c = app.test_client(); c.get("/p")
            with c.session_transaction() as s:
                s["csrf"] = "tok"
            return c
        me = client(); me.post("/p", data={"code": phonecodes.code_for_role(roles.get_role_by_name("甲")["id"]), "_csrf": "tok"})
        self.assertEqual(me.get("/p/admin/words").status_code, 404)                        # 玩家进不去、改不了
        self.assertEqual(me.post("/p/admin/words/set", data={"word": "坏词", "on": "0", "_csrf": "tok"}).status_code, 404)
        self.assertTrue(self.hit("坏词"))
        a = client(); set_config("phone_admin:t", str(int(time.time()) + 60)); a.get("/p/admin/enter/t")
        with a.session_transaction() as s:
            s["csrf"] = "tok"
        self.assertIn("/p/admin/words", a.get("/p/admin").get_data(True))
        h = a.post("/p/admin/words/add", data={"words": "<b>香蕉", "_csrf": "tok"}, follow_redirects=True).get_data(True)
        self.assertNotIn("<b>香蕉", h); self.assertTrue(self.hit("b香蕉"))
        h = a.post("/p/admin/words/set", data={"word": "坏词", "on": "0", "_csrf": "tok"}, follow_redirects=True).get_data(True)
        self.assertIn("已停用 · 1", h); self.assertIsNone(self.hit("坏词"))
        self.assertIn("🔒 萝莉", h)
        self.assertEqual(a.post("/p/admin/words/set", data={"word": "坏词", "on": "1"}).status_code, 400)


if __name__ == "__main__":
    unittest.main()
