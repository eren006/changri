"""圣诞主题：小手机和后台两边的素材一致；小手机能选、文件都取得到、只在圣诞里加载；字看得清；有底色（App 状态栏靠它）。"""
import os
import re
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
os.environ.setdefault("CHANGRI_DB_PATH", str(Path(tempfile.mkdtemp()) / "xm.db"))

import changri  # noqa: E402
from changri.admin import create_app  # noqa: E402
from changri.core import phonecodes, roles, webusers  # noqa: E402
from changri.core.db import get_conn, init_db, set_config  # noqa: E402
from changri.phone.app import create_phone_app  # noqa: E402
from changri.phone.themes import PHONE_COPY, PHONE_THEMES, contrast  # noqa: E402

PKG = Path(changri.__file__).parent
ADMIN, PHONE = PKG / "admin/static/xmas", PKG / "phone/static/themes/xmas"


class Xmas(unittest.TestCase):
    def test_two_copies_same(self):
        names = sorted(p.name for p in ADMIN.iterdir())
        self.assertEqual(names, sorted(p.name for p in PHONE.iterdir()))
        for n in names:
            self.assertEqual((ADMIN / n).read_bytes(), (PHONE / n).read_bytes(), n)

    def test_readable(self):
        t = PHONE_THEMES["xmas"]
        self.assertEqual(set(PHONE_THEMES), set(PHONE_COPY))
        for mode in ("light", "dark"):
            bg, theirs, text, muted = t[mode]
            self.assertGreaterEqual(contrast(bg, text), 7); self.assertGreaterEqual(contrast(theirs, text), 7)
            self.assertGreaterEqual(contrast(bg, muted), 4.5)
        for bg in ("#b3262f", "#8f1c26"):
            self.assertGreaterEqual(contrast(bg, "#fff8ea"), 4.5)

    def test_phone(self):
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
        html = c.get("/p/me/profile").get_data(as_text=True)
        self.assertIn('value="xmas"', html); self.assertNotIn("themes/xmas", html)         # 没选的时候不加载它的东西
        c.post(re.search(r'action="([^"]*skin[^"]*)"', html)[1], data={"skin": "xmas", "_csrf": "tok"})
        html = c.get("/p/me/profile").get_data(as_text=True)
        self.assertIn('data-visual="xmas"', html); self.assertIn("themes/xmas/snow.js", html)
        for u in set(re.findall(r"/p/static/themes/xmas/[\w.-]+", html)):
            r = c.get(u); self.assertEqual(r.status_code, 200, u); r.close()
        self.assertRegex(html, r"linear-gradient\(170deg[^;]*\) #f5eedd; position")

    def test_bar_stays_sticky(self):
        """外观里不能给 .phone 的所有子元素统一加 position：会盖掉顶栏的 sticky，往下翻顶栏跟着滚走（0.23.0 的专属配色、粉紫雾面犯过）。"""
        skin = (PKG / "phone/templates/_phone_skin.html").read_text(encoding="utf-8")
        self.assertNotRegex(skin, r"\.phone\s*>\s*\*\s*\{[^}]*position")

    def test_admin(self):
        init_db()
        c = create_app().test_client()
        if not webusers.count():
            webusers.create_user("xmastester", "longenough1", "owner")
        c.set_cookie("admin_theme", "xmas")
        html = c.get("/login").get_data(as_text=True)
        self.assertIn('data-theme="xmas"', html); self.assertIn('id="snow"', html); self.assertIn("xmas/snow.js", html)
        for u in set(re.findall(r"/static/xmas/[\w.-]+", html)):
            r = c.get(u); self.assertEqual(r.status_code, 200, u); r.close()
        c.set_cookie("admin_theme", "sakura")
        self.assertNotIn("xmas/snow.js", c.get("/login").get_data(as_text=True))


if __name__ == "__main__":
    unittest.main()
