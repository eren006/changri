"""关系线的额外名额：和 NPC 的线不占名额；管理员在名额之外加线。"""
import asyncio
import os
import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
os.environ["CHANGRI_DB_PATH"] = str(Path(tempfile.mkdtemp()) / "relextra.db")
os.environ["QQ_BOTS"] = "[]"
os.environ["ADMIN_PASSWORD"] = ""

from changri.admin import create_app  # noqa: E402
from changri.core import messaging, phonecodes, relations, webpush, webusers  # noqa: E402
from changri.core.db import get_config, get_conn, init_db, set_config  # noqa: E402
from changri.phone.app import create_phone_app  # noqa: E402


class Extra(unittest.TestCase):
    def setUp(self):
        init_db()
        with get_conn() as c:
            for t in ("rel_items", "rel_details", "relations", "roles", "config", "web_users"):
                c.execute(f"DELETE FROM {t}")
            self.id = {n: c.execute("INSERT INTO roles(name,member_openid,created_ts,is_npc) VALUES(?,?,1,?)", (n, "M" + n, int(n.startswith("店")))).lastrowid
                       for n in ("甲", "乙", "丙", "丁", "店长", "店员")}
        set_config("max_relationships_per_user", "1")

    def pull(self, a, b):
        return relations.add_detail(self.id[a], self.id[b], b, "一段内容")

    def test_npc_lines_do_not_count(self):
        for p in ("甲", "乙", "丙"):
            self.assertTrue(self.pull("店长", p)[0])               # NPC 跟每个人都能拉
        self.assertTrue(self.pull("甲", "店员")[0])                # 玩家找 NPC 也不占
        self.assertTrue(self.pull("甲", "乙")[0])
        self.assertFalse(self.pull("甲", "丙")[0])                 # 玩家之间照旧
        self.assertIsNone(relations.start(self.id["甲"], self.id["丙"], "丙")[0])     # 小手机走的这条也一样
        self.assertEqual(relations.quota_used(relations.list_for(self.id["甲"])), (1, 1, 2))

    def test_npc_switch_off_counts(self):
        set_config("rel_npc_free", "0")
        self.assertTrue(self.pull("店长", "甲")[0])
        self.assertFalse(self.pull("店长", "乙")[0])

    def test_total_limit_ignores_free_lines(self):
        set_config("max_relationships_per_user", "9")
        set_config("max_relationships_total", "1")
        self.pull("店长", "甲")
        self.assertTrue(relations.admin_add(self.id["甲"], self.id["丁"])[0])
        self.assertTrue(self.pull("乙", "甲")[0])
        self.assertIn("已经满了", self.pull("丙", "甲")[1])

    def test_admin_add_past_quota_then_write(self):
        self.pull("甲", "乙")
        ok, _ = relations.admin_add(self.id["甲"], self.id["丙"], " 两家是世交。 ")
        self.assertTrue(ok)
        self.assertFalse(relations.admin_add(self.id["丙"], self.id["甲"])[0])          # 已经有了
        self.assertFalse(relations.admin_add(self.id["甲"], self.id["甲"])[0])
        self.assertFalse(relations.admin_add(self.id["甲"], 99999)[0])
        self.assertFalse(relations.admin_add(self.id["甲"], self.id["丁"], "字" * 501)[0])
        rel = relations.get_rel(self.id["甲"], self.id["丙"])
        self.assertEqual((rel["extra"], rel["opening"], rel["confirmed"]), (1, "两家是世交。", 0))
        self.assertTrue(self.pull("丙", "甲")[0])                                      # 接着写，不看名额
        self.assertTrue(self.pull("丙", "丁")[0])                                      # 也没占掉丙的名额

    def test_tell_both(self):
        relations.admin_add(self.id["甲"], self.id["丙"], "两家是世交。")
        got = []

        async def fake(rid, text, send, buttons=None, md="", **_):
            got.append((rid, text, [b.cmd for b in buttons]))
            return rid == self.id["甲"], ""
        with mock.patch.object(messaging, "push_to_role", fake):
            missed = asyncio.run(relations.tell_added(self.id["甲"], self.id["丙"], None))
            self.assertEqual(missed, ["丙"])
            self.assertIn("两家是世交。", got[0][1])
            self.assertEqual(got[0][2][0], "拉线 丙 ")
            set_config("rel_enabled", "0")
            got.clear()
            asyncio.run(relations.tell_added(self.id["甲"], self.id["丙"], None))
            self.assertNotIn("拉线", "".join(got[0][2]) + got[0][1])                    # 关着时不叫人去写

    def test_phone_push_counts_both(self):
        old = webpush.high_marks()
        relations.admin_add(self.id["甲"], self.id["丙"])
        n = webpush.count_since(old, webpush.high_marks())
        self.assertEqual((n[self.id["甲"]], n[self.id["丙"]]), ({"rel_line": 1}, {"rel_line": 1}))

    def test_admin_pages(self):
        webusers.create_user("boss", "longenough1", "owner")
        c = create_app().test_client()
        tok = lambda p: re.search(r'name="_csrf" value="([^"]+)"', c.get(p).get_data(as_text=True)).group(1)  # noqa: E731
        c.post("/login", data={"username": "boss", "password": "longenough1", "_csrf": tok("/login")})
        page = "/relations?view=relations"
        r = c.post("/relations/add", data={"_csrf": tok(page), "a": self.id["甲"], "b": self.id["丙"], "text": "两家是世交。"}, follow_redirects=True)
        html = r.get_data(as_text=True)
        self.assertIn("加好了：甲 和 丙", html)
        self.assertIn("管理员加的 · 不占名额", html)
        self.assertIn("不占名额 1 条", html)
        rid = relations.get_rel(self.id["甲"], self.id["丙"])["id"]
        self.assertEqual(c.get(f"/relations/{rid}/view").get_json()["opening"], "两家是世交。")
        self.assertIn("先选好两个人", c.post("/relations/add", data={"_csrf": tok(page), "a": "", "b": ""}, follow_redirects=True).get_data(as_text=True))
        c.post("/sheets/switch/npc_free", data={"_csrf": tok(page), "on": "0"})
        self.assertEqual(get_config("rel_npc_free", "1"), "0")

        # 手机后台：同一件事
        d = c.get("/m/page/relations/rel").get_json()
        self.assertEqual(d["dock"]["form"]["act"], "rel_add")
        self.assertIn("管理员加的", str(d["groups"]))
        self.assertIn("两家是世交。", str(c.get(f"/m/page/rel/{rid}").get_json()["chat"]))
        r = c.post("/m/do", data={"_csrf": tok(page), "act": "rel_add", "a": self.id["乙"], "b": self.id["丁"], "text": ""}).get_json()
        self.assertTrue(r["ok"], r)
        self.assertEqual(relations.get_rel(self.id["乙"], self.id["丁"])["extra"], 1)

    def test_player_phone(self):
        relations.admin_add(self.id["甲"], self.id["丙"], "两家是世交。")
        set_config("phone_enabled", "1")
        c = create_phone_app("k" * 32).test_client()
        c.get("/p")
        with c.session_transaction() as s:
            tok = s.setdefault("csrf", "tok")
        c.post("/p", data={"code": phonecodes.code_for_role(self.id["甲"]), "_csrf": tok})
        html = c.get("/p/me/rel").get_data(as_text=True)
        self.assertIn("管理员加的", html)
        self.assertIn("不占名额 1 条", html)
        self.assertIn("已用 0/1", html)
        html = c.get("/p/me/rel/丙?tab=detail").get_data(as_text=True)
        self.assertIn("管理员写的开头", html)
        self.assertIn("两家是世交。", html)


if __name__ == "__main__":
    unittest.main()
