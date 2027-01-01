"""后台的模式圆钮（恋综 / 跑团 / 长期群）、齿轮「设置」页、NPC 挪到角色页。"""
import os
import re
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
os.environ["QQ_BOTS"] = "[]"
os.environ["ADMIN_PASSWORD"] = ""
os.environ["CHANGRI_DB_PATH"] = str(Path(tempfile.mkdtemp()) / "modes.db")

import changri.core.db as db  # noqa: E402
from changri.core import botconf, webusers  # noqa: E402

B = "/b/111111"


def nav(html: str) -> str:
    return html.split('<nav aria-label="主导航">', 1)[1].split("</nav>", 1)[0]


class _Base(unittest.TestCase):
    def setUp(self):
        d = Path(tempfile.mkdtemp())
        self.saved = (db.DB_PATH, db.BOTS_DIR, db.LEGACY_SINGLE, set(db._inited))
        db.DB_PATH, db.BOTS_DIR, db.LEGACY_SINGLE = d / "changri.db", d / "bots", False
        db._inited.clear()
        db.forget_bots()
        from changri.admin import create_app
        self.app = create_app()
        webusers.create_user("boss", "longenough1", "owner")
        botconf.add_account("111111", "a" * 20, "甲号")
        self.c = self.app.test_client()
        self.c.post("/login", data={"username": "boss", "password": "longenough1", "_csrf": self._csrf("/login")})

    def tearDown(self):
        db.DB_PATH, db.BOTS_DIR, db.LEGACY_SINGLE = self.saved[:3]
        db._inited.clear()
        db._inited.update(self.saved[3])
        db.forget_bots()

    def _csrf(self, path):
        return re.search(r'name="_csrf" value="([0-9a-f]+)"', self.c.get(path).get_data(as_text=True)).group(1)

    def page(self, path):
        r = self.c.get(path)
        self.assertEqual(r.status_code, 200, path)
        return r.get_data(as_text=True)

class AdminModes(_Base):
    def test_default_is_love(self):
        html = self.page(B + "/")
        self.assertIn('id="modebtn"', html)
        self.assertIn("现在是「恋综」", html)
        n = nav(html)
        for s in ("角色", "心动信", "备用群池", "论坛"):
            self.assertIn(s, n)
        for s in ("角色库", "牌堆", "不用 @ 也能回", "机器人接入", "远程访问"):   # 跑团、通用、全部机器人共用都不在菜单里
            self.assertNotIn(s, n)
        self.assertNotIn('class="themes"', html)                                 # 外观、退出收进齿轮页
        self.assertIn(f'href="{B}/settings"', html)

    def test_update_in_top_menu(self):
        # 「更新」在菜单最上面那组（总览、使用手册下面），不用先进齿轮设置页；每种模式都在
        for m in ("love", "trpg"):
            self.c.get(B + f"/admin-mode/{m}?back=/")
            n = nav(self.page(B + "/"))
            top = n.split("</div>", 1)[0]
            self.assertIn('href="/update"', top, m)
            self.assertIn("使用手册", top)
            self.assertEqual(n.count('href="/update"'), 1)

    def test_switch_to_trpg_and_back(self):
        r = self.c.get(B + "/admin-mode/trpg?back=/")
        self.assertEqual(r.status_code, 302)
        self.assertTrue(r.headers["Location"].endswith(B + "/trpg"))         # 从总览换：去跑团的第一页
        html = self.page(B + "/")                                              # 总览这类共用页面跟着 cookie
        self.assertIn("现在是「跑团」", html)
        n = nav(html)
        self.assertIn("角色库", n)
        self.assertNotIn("心动信", n)
        self.assertIn("现在是「恋综」", self.page(B + "/god"))                   # 恋综的页面不管 cookie，按恋综显示
        r = self.c.get(B + "/admin-mode/love?back=/settings")                  # 在设置页换：留在设置页
        self.assertTrue(r.headers["Location"].endswith(B + "/settings"))
        self.assertIn("现在是「恋综」", self.page(B + "/settings"))

    def test_cycle_order(self):
        from changri.admin import modes
        self.assertEqual(modes.next_of("love", ["love", "trpg"]), "trpg")
        self.assertEqual(modes.next_of("trpg", ["love", "trpg"]), "love")
        self.assertEqual(modes.next_of("trpg", ["love", "trpg", "longterm"]), "longterm")
        self.assertEqual(modes.next_of("longterm", ["love", "trpg"]), "love")
        self.assertEqual(modes.page_mode("longterm_group"), "longterm")
        self.assertEqual(modes.page_mode("decks_page"), "trpg")
        self.assertEqual(modes.page_mode("settings"), "")
        self.assertEqual(self.c.get(B + "/admin-mode/nope").status_code, 404)

    def test_back_is_not_an_open_redirect(self):
        for bad in ("//evil.example/x", "https://evil.example/"):
            r = self.c.get(B + "/admin-mode/trpg", query_string={"back": bad})
            self.assertNotIn("evil", r.headers["Location"])

    def test_default_mode_setting(self):
        html = self.page(B + "/settings")
        for s in ("这个机器人", "整套长日共用", "QQ 管理员", "机器人接入", "外观", "退出登录", "打开后台时默认是"):
            self.assertIn(s, html)
        self.assertNotIn("哪些功能开着、冷却", html)                             # 「功能」挪到左侧菜单了，设置页不再放
        r = self.c.post(B + "/admin-mode/default", data={"mode": "trpg", "_csrf": self._csrf(B + "/settings")})
        self.assertEqual(r.status_code, 302)
        fresh = self.app.test_client()                                         # 新开浏览器：没有模式 cookie，用默认的
        fresh.post("/login", data={"username": "boss", "password": "longenough1",
                                   "_csrf": re.search(r'name="_csrf" value="([0-9a-f]+)"', fresh.get("/login").get_data(as_text=True)).group(1)})
        self.assertIn("现在是「跑团」", fresh.get(B + "/").get_data(as_text=True))
        self.c.post(B + "/admin-mode/default", data={"mode": "bogus", "_csrf": self._csrf(B + "/settings")})
        from changri.admin import modes
        with db.use_bot("111111"):
            self.assertEqual(modes.default_mode(), "trpg")                     # 乱填的不改

    def test_features_in_menu_every_mode(self):
        """「功能」在左侧菜单最外层，哪个模式都看得到；「更多（未开启）」点了直接到那张卡片（作者 2026-12-26 定）。"""
        for m in ("love", "trpg"):
            self.c.get(B + "/admin-mode/" + m)
            menu = self.page(B + "/").split('aria-label="主导航"', 1)[1].split("</nav>", 1)[0]
            self.assertEqual(menu.count(f'<a href="{B}/extensions?tab=aux" >功能</a>'), 1, m)
        self.c.get(B + "/admin-mode/love")
        menu = self.page(B + "/")
        self.assertIn(f'href="{B}/extensions?tab=aux#x-bottle"', menu)
        self.assertIn('id="x-bottle"', self.page(B + "/extensions?tab=aux"))

    def test_npc_moved_to_roles_page(self):
        god = self.page(B + "/god")
        self.assertIn('class="npc-split"', god)
        self.assertIn("添加 NPC", god)
        season = self.page(B + "/season")
        self.assertNotIn("添加 NPC", season)
        self.assertIn("去「角色」页管 NPC", season)
        r = self.c.post(B + "/season/npc/create", data={"name": "路人甲", "_csrf": self._csrf(B + "/god")})
        self.assertTrue(r.headers["Location"].endswith(B + "/god#npc"))
        self.assertIn("路人甲", self.page(B + "/god"))


if __name__ == "__main__":
    unittest.main()


class StayOnPage(_Base):
    """存完设置、开关功能以后回到刚才那一页（同一个标签），不跳回固定的页面。"""

    def _group(self):
        from changri.admin.common import SECTIONS
        return next(g for g, keys in SECTIONS if keys)

    def test_save_returns_to_same_tab(self):
        tok = self._csrf(B + "/extensions?tab=aux")
        r = self.c.post(f"{B}/settings/{self._group()}", data={"_csrf": tok}, headers={"Referer": f"http://localhost{B}/extensions?tab=aux&open=x"})
        self.assertEqual(r.status_code, 302)
        self.assertTrue(r.headers["Location"].endswith(f"{B}/extensions?tab=aux"), r.headers["Location"])

    def test_foreign_or_other_bot_referrer_ignored(self):
        tok = self._csrf(B + "/extensions")
        for ref in ("http://evil.example/b/111111/extensions?tab=aux", "http://localhost/b/222222/extensions?tab=aux"):
            r = self.c.post(f"{B}/settings/{self._group()}", data={"_csrf": tok}, headers={"Referer": ref})
            self.assertTrue(r.headers["Location"].endswith(f"{B}/extensions"), (ref, r.headers["Location"]))

    def test_dialog_and_app_frame_survive_refresh(self):
        self.assertIn('"#"+d.id', self.page(B + "/extensions"))
        mapp = (Path(__file__).resolve().parent.parent / "src/changri/admin/templates/mapp.html").read_text(encoding="utf-8")
        self.assertIn("'#f/'+encodeURIComponent(u)", mapp)

    def test_redirect_keeps_view_and_month(self):
        """保存后的跳转只写了页名的（小号页的「设置」标签、季度日历翻到的月份），补回刚才正在看的那一块。"""
        for path, at, want in (("/season/autoday", "/season?cal=2027-02&edit=3", "/season?cal=2027-02"),
                               ("/qqlink/skip", "/qqlink?view=settings", "/qqlink?view=settings")):
            tok = self._csrf(B + at)
            r = self.c.post(B + path, data={"_csrf": tok}, headers={"Referer": f"http://localhost{B}{at}"})
            self.assertEqual(r.status_code, 302, path)
            self.assertTrue(r.headers["Location"].split("#")[0].endswith(B + want), r.headers["Location"])
        r = self.c.post(B + "/season/autoday", data={"_csrf": self._csrf(B + "/season")}, headers={"Referer": f"http://evil.example{B}/season?cal=2027-02"})
        self.assertNotIn("cal=", r.headers["Location"])

    def test_back_steps_wait_for_browser(self):
        """手机后台：关小窗、返回只能走 goBack，后面的事用 after 排队；不然新打开的页会被一起退掉，闪一下又回到原来那页。"""
        mapp = (Path(__file__).resolve().parent.parent / "src/changri/admin/templates/mapp.html").read_text(encoding="utf-8")
        self.assertEqual(mapp.count("history.back()"), 1)
        self.assertIn("function open1(n){flush();shut();after(", mapp)


class ConfigSnapshot(_Base):
    """看页面时设置只读一遍；途中改过就重新读，页面看完就作废。"""

    def test_fresh_after_write_and_after_request(self):
        from changri.core import db
        with db.use_bot("111111"):
            db.set_config("snap_t", "1")
            tok = db.snap_begin()
            snap = db._snap.get()
            try:
                self.assertEqual(db.get_config("snap_t"), "1")
                self.assertEqual(db.get_config("snap_none", "x"), "x")
                db.set_config("snap_t", "2")
                self.assertEqual(db.get_config("snap_t"), "2")
                with db.get_conn() as c:
                    c.execute("UPDATE config SET value='3' WHERE key='snap_t'")
                self.assertEqual(db.get_config("snap_t"), "3")
                with db.use_bot("222222"):
                    self.assertEqual(db.get_config("snap_t"), "")
            finally:
                db.snap_end(tok)
            self.assertFalse(snap.live)
            self.assertIsNone(db._snap.get())
