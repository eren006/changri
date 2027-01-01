"""公知、二表、关系线各自的开关（后台管理页、设置框、快速开关、玩家那边的限制）。"""
import os
import re
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
os.environ["CHANGRI_DB_PATH"] = str(Path(tempfile.mkdtemp()) / "sheetsw.db")
os.environ["QQ_BOTS"] = "[]"
os.environ["ADMIN_PASSWORD"] = ""

from changri.admin import create_app, quick  # noqa: E402
from changri.admin.common import HIDDEN_FIELDS, SETTINGS  # noqa: E402
from changri.core import formats, relations, sheets, webusers  # noqa: E402
from changri.core.db import get_config, get_conn, init_db, set_config  # noqa: E402


class Switches(unittest.TestCase):
    def setUp(self):
        init_db()
        with get_conn() as c:
            for t in ("rel_items", "rel_details", "relations", "roles", "config", "web_users"):
                c.execute(f"DELETE FROM {t}")
            self.a = c.execute("INSERT INTO roles(name,member_openid,created_ts) VALUES('甲','M1',1)").lastrowid
            self.b = c.execute("INSERT INTO roles(name,member_openid,created_ts) VALUES('乙','M2',1)").lastrowid

    def login(self):
        webusers.create_user("boss", "longenough1", "owner")
        c = create_app().test_client()
        tok = lambda p: re.search(r'name="_csrf" value="([^"]+)"', c.get(p).get_data(as_text=True)).group(1)
        c.post("/login", data={"username": "boss", "password": "longenough1", "_csrf": tok("/login")})
        return c, tok

    def test_defaults_on_and_visible_in_settings(self):
        self.assertTrue(relations.enabled())
        self.assertTrue(sheets.enabled("gongzhi") and sheets.enabled("erbiao"))
        for k in ("gongzhi_enabled", "erbiao_enabled", "rel_enabled"):
            self.assertIn(k, SETTINGS)
            self.assertEqual(SETTINGS[k][1], "1")
            self.assertNotIn(k, HIDDEN_FIELDS)
            self.assertEqual(quick.pickable()[k]["kind"], "bool")          # 能点☆加进快速开关

    def test_rel_off_locks_writing_but_keeps_reading(self):
        relations.add_detail(self.a, self.b, "乙", "第一段")
        set_config("rel_enabled", "0")
        ok, msg = relations.add_detail(self.b, self.a, "甲", "回一段")
        self.assertFalse(ok)
        self.assertIn("关系线现在", msg)
        self.assertEqual(len(relations.list_for(self.a)), 1)              # 已有的照样能看
        self.assertFalse(formats._relations())
        set_config("rel_enabled", "1")
        self.assertTrue(relations.add_detail(self.b, self.a, "甲", "回一段")[0])

    def test_sheet_off_hides_format_and_nag(self):
        set_config("erbiao_enabled", "0")
        self.assertFalse(sheets.enabled("erbiao"))
        self.assertTrue(sheets.enabled("gongzhi"))
        names = [n for n, on, _ in formats.ENTRIES if on()]
        self.assertIn("公知", names)
        self.assertNotIn("二表", names)

    def test_admin_page_buttons(self):
        c, tok = self.login()
        html = c.get("/relations?view=sheets").get_data(as_text=True)
        self.assertIn('aria-checked="true" aria-label="收公知"', html)
        self.assertIn('aria-checked="true" aria-label="收二表"', html)
        c.post("/sheets/switch/gongzhi", data={"_csrf": tok("/relations"), "on": "0"})
        self.assertEqual(get_config("gongzhi_enabled"), "0")
        html = c.get("/relations?view=sheets").get_data(as_text=True)
        self.assertIn('aria-checked="false" aria-label="收公知"', html)
        self.assertIn("公知现在关着", html)
        c.post("/sheets/switch/rel", data={"_csrf": tok("/relations"), "on": "0"})
        self.assertEqual(get_config("rel_enabled"), "0")
        self.assertIn("关系线现在关着", c.get("/relations?view=relations").get_data(as_text=True))
        self.assertEqual(c.post("/sheets/switch/xx", data={"_csrf": tok("/relations"), "on": "0"}).status_code, 404)

    def test_dashboard_master_row(self):
        set_config("rel_enabled", "0")
        rows = [r for r in quick._master_rows(lambda ep, **kw: "/") if r["key"] == "ext:relations"]
        self.assertEqual(rows[0]["value"], "公知开、二表开、关系线关")


if __name__ == "__main__":
    unittest.main()
