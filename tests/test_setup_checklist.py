"""总览的「开季前清单」：自动检查的项跟着数据变、不能手动勾；手动项能勾能取消；全做完收起；「下一季重新检查」只清手动的；没连 QQ 小号不列绑 QQ。"""
import os
import re
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
os.environ["CHANGRI_DB_PATH"] = str(Path(tempfile.mkdtemp()) / "ck.db")
os.environ["QQ_BOTS"] = "[]"
import changri.admin as admin_mod  # noqa: E402

os.environ.pop("ADMIN_PASSWORD", None)
os.environ.pop("FLASK_SECRET_KEY", None)
from changri.admin import create_app  # noqa: E402
from changri.core import roles, webusers  # noqa: E402
from changri.core.db import get_conn, init_db, set_config  # noqa: E402


def token(client, path="/"):
    return re.search(r'name="_csrf" value="([0-9a-f]+)"', client.get(path).get_data(as_text=True)).group(1)


class SetupChecklist(unittest.TestCase):
    def setUp(self):
        init_db()
        with get_conn() as c:
            for t in ("web_users", "config", "admins", "seasons", "pool_groups", "person_qq", "role_groups", "roles"):
                c.execute(f"DELETE FROM {t}")
        admin_mod._fails.clear()
        self.c = create_app().test_client()
        webusers.create_user("boss", "longenough1", "owner")
        self.c.post("/login", data={"username": "boss", "password": "longenough1", "_csrf": token(self.c, "/login")})

    def _items(self):
        from changri.admin import checklist
        app = create_app()
        with app.test_request_context():
            from flask import url_for
            return {x["key"]: x for x in checklist.items(url_for)}

    def head(self):
        html = self.c.get("/").get_data(as_text=True)
        return re.search(r"开季前清单</b><span>([^<]*)", html).group(1), html

    def test_fresh_install(self):
        line, html = self.head()
        self.assertIn("做完 0 / 7 项", line)                                   # 没连 QQ 小号：没有「绑 QQ」那项
        self.assertIn('id="setup" open', html)
        for s in ("设好公告群和后台群", "加 QQ 管理员", "打开官方机器人的两个开关", "备用群池里放好群", "允许任何人加群", "建好季度", "对一遍所有设置",
                  "qq-group-open-settings.png", "/manual#all"):
            self.assertIn(s, html)
        self.assertNotIn("玩家都绑了 QQ", html)

    def test_auto_items_follow_data(self):
        with get_conn() as c:
            c.execute("INSERT INTO admins(member_openid, created_ts) VALUES('M1', 0)")
            c.execute("INSERT INTO seasons(name,start_date,end_date,status) VALUES('S','2000-01-01','2099-01-01','running')")
        set_config("announce_group", "B1|G1")
        it = self._items()
        self.assertFalse(it["announce"]["done"])                               # 只设了公告群：还差后台群
        self.assertIn("还差后台群", it["announce"]["hint"])
        set_config("backstage_group", "B1|G2")
        it = self._items()
        self.assertTrue(it["announce"]["done"])
        self.assertTrue(it["season"]["done"])
        self.assertTrue(it["admins"]["done"])
        self.assertFalse(it["pool"]["done"])
        self.assertEqual(self.c.post("/checklist/announce", data={"_csrf": token(self.c), "on": "1"}).status_code, 404)   # 自动项不能手动勾

    def test_manual_tick_and_reset(self):
        self.c.post("/checklist/pool_join", data={"_csrf": token(self.c), "on": "1"})
        self.c.post("/checklist/settings", data={"_csrf": token(self.c), "on": "1"})
        self.assertIn("做完 2 / 7 项", self.head()[0])
        self.c.post("/checklist/settings", data={"_csrf": token(self.c), "on": "0"})
        self.assertIn("做完 1 / 7 项", self.head()[0])
        self.c.post("/checklist/pool_join", data={})                           # 没有 csrf 不算
        self.c.post("/checklist/reset", data={"_csrf": token(self.c)})
        self.assertIn("做完 0 / 7 项", self.head()[0])

    def test_all_done_folds(self):
        from changri.admin import checklist
        from changri.core import pool
        with get_conn() as c:
            c.execute("INSERT INTO admins(member_openid, created_ts) VALUES('M1', 0)")
            c.execute("INSERT INTO seasons(name,start_date,end_date,status) VALUES('S','2000-01-01','2099-01-01','running')")
        set_config("announce_group", "B1|G1")
        set_config("backstage_group", "B1|G2")
        pool.register("B1", "POOL1", real_gid="990001", set_name="A")
        pool.set_in_pool(pool.is_pool_group("B1", "POOL1")["id"], True)
        for k in checklist.MANUAL:
            checklist.set_tick(k, True)
        line, html = self.head()
        self.assertIn("都做完了（7 项）", line)
        self.assertNotIn('id="setup" open', html)

    def test_bot_perm_links_to_guide(self):
        """官方机器人那项不在清单里重写一遍，只链到「不用 @ 也能回」；那页写清了哪些群要开、QQ 小号的群不用。"""
        it = self._items()["bot_perm"]
        self.assertEqual(it["hint"], "")
        self.assertEqual(it["href"], "/no-at")
        self.assertIn("看要开哪些群", it["go"])
        guide = self.c.get("/no-at").get_data(as_text=True)
        for w in ("后台群", "QQ 小号管的群里没有官方机器人，不用设"):
            self.assertIn(w, guide)

    def test_floating_panel(self):
        html = self.c.get("/no-at").get_data(as_text=True)                   # 别的页面：右下角有浮窗
        self.assertIn('id="ckf"', html)
        self.assertIn("开季前清单 <b>0/7</b>", html)
        self.assertNotIn('id="ckf"', self.c.get("/").get_data(as_text=True))   # 总览上有整张卡片，不再浮
        self.assertIn('class="ckr"', html)                                    # 电脑：侧栏顶上的按钮；手机：顶栏「菜单」旁边的按钮，都不浮在内容上
        self.assertIn('class="ckm"', html)
        from changri.core import extensions
        extensions.set_enabled("longterm", True)
        lt = self.c.get("/longterm")
        self.assertEqual(lt.status_code, 200)
        self.assertNotIn('id="ckf"', lt.get_data(as_text=True))                 # 长期群没有季度，用不上开季清单
        r = self.c.post("/checklist/settings", data={"_csrf": token(self.c), "on": "1", "next": "/no-at"})
        self.assertEqual(r.headers["Location"].split("://")[-1].split("/", 1)[-1], "no-at#ckf")    # 回原来那页，浮窗开着
        r = self.c.post("/checklist/settings", data={"_csrf": token(self.c), "on": "1", "next": "//evil.example/x"})
        self.assertIn("#setup", r.headers["Location"])                         # 别的站不跳
        from changri.admin import checklist
        for k in checklist.MANUAL:
            checklist.set_tick(k, True)
        with get_conn() as c:
            c.execute("INSERT INTO admins(member_openid, created_ts) VALUES('M1', 0)")
            c.execute("INSERT INTO seasons(name,start_date,end_date,status) VALUES('S','2000-01-01','2099-01-01','running')")
        set_config("announce_group", "B1|G1")
        set_config("backstage_group", "B1|G2")
        from changri.core import pool
        pool.register("B1", "POOL1", real_gid="990001", set_name="A")
        pool.set_in_pool(pool.is_pool_group("B1", "POOL1")["id"], True)
        self.assertNotIn('id="ckf"', self.c.get("/no-at").get_data(as_text=True))   # 全做完：浮窗收起

    def test_bind_item_with_qq_link(self):
        set_config("qqlink_on", "1")
        roles.create_role("甲", "B1", "GA", "MA")
        it = self._items()
        self.assertFalse(it["bind"]["done"])
        self.assertIn("甲", it["bind"]["hint"])
        roles.bind_qq(roles.get_role_by_name("甲")["id"], "123456")
        self.assertTrue(self._items()["bind"]["done"])


if __name__ == "__main__":
    unittest.main()
