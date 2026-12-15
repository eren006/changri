"""后台「查看」弹窗里删关系线的某一段（内容 / 闲谈 / 时间点）。"""
import os
import re
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
os.environ["CHANGRI_DB_PATH"] = str(Path(tempfile.mkdtemp()) / "reltrim.db")
os.environ["QQ_BOTS"] = "[]"
os.environ["ADMIN_PASSWORD"] = ""

from changri.admin import create_app  # noqa: E402
from changri.core import relations, webusers  # noqa: E402
from changri.core.db import get_conn, init_db, set_config  # noqa: E402


class Trim(unittest.TestCase):
    def setUp(self):
        init_db()
        with get_conn() as c:
            for t in ("rel_items", "rel_details", "relations", "roles", "config", "web_users"):
                c.execute(f"DELETE FROM {t}")
            self.a = c.execute("INSERT INTO roles(name,member_openid,created_ts) VALUES('甲','M1',1)").lastrowid
            self.b = c.execute("INSERT INTO roles(name,member_openid,created_ts) VALUES('乙','M2',1)").lastrowid
        relations.add_detail(self.a, self.b, "乙", "第一段")
        relations.add_detail(self.b, self.a, "甲", "第二段")
        relations.add_item(self.a, self.b, "乙", "chat", "在吗")
        relations.add_item(self.b, self.a, "甲", "time", "那天下雨", "三月")
        self.rid = relations.get_rel(self.a, self.b)["id"]
        webusers.create_user("boss", "longenough1", "owner")
        self.c = create_app().test_client()
        self.c.post("/login", data={"username": "boss", "password": "longenough1", "_csrf": self.tok("/login")})

    def tok(self, p):
        return re.search(r'name="_csrf" value="([^"]+)"', self.c.get(p).get_data(as_text=True)).group(1)

    def test_view_lists_all_parts_with_ids(self):
        d = self.c.get(f"/relations/{self.rid}/view").get_json()
        self.assertEqual([x["text"] for x in d["details"]], ["第一段", "第二段"])
        self.assertTrue(all(x["id"] for x in d["details"]))
        self.assertEqual(d["chats"][0]["text"], "在吗")
        self.assertEqual((d["times"][0]["label"], d["times"][0]["from"]), ("三月", "乙"))

    def test_delete_each_kind(self):
        d = self.c.get(f"/relations/{self.rid}/view").get_json()
        t = self.tok("/relations?view=relations")
        r = self.c.post(f"/relations/part/detail/{d['details'][0]['id']}/delete", data={"_csrf": t})
        self.assertTrue(r.get_json()["ok"])
        self.assertEqual([x["text"] for x in relations.details(self.rid)], ["第二段"])
        self.assertTrue(self.c.post(f"/relations/part/chat/{d['chats'][0]['id']}/delete", data={"_csrf": t}).get_json()["ok"])
        self.assertTrue(self.c.post(f"/relations/part/time/{d['times'][0]['id']}/delete", data={"_csrf": t}).get_json()["ok"])
        self.assertEqual(relations.items(self.rid, "chat") + relations.items(self.rid, "time"), [])
        self.assertIsNotNone(relations.get_rel(self.a, self.b))                       # 线本身还在

    def test_kind_must_match_and_missing(self):
        d = self.c.get(f"/relations/{self.rid}/view").get_json()
        t = self.tok("/relations?view=relations")
        self.assertEqual(self.c.post(f"/relations/part/time/{d['chats'][0]['id']}/delete", data={"_csrf": t}).status_code, 404)
        self.assertEqual(len(relations.items(self.rid, "chat")), 1)                    # 类型对不上不删
        self.assertEqual(self.c.post("/relations/part/detail/99999/delete", data={"_csrf": t}).status_code, 404)
        self.assertEqual(self.c.post("/relations/part/other/1/delete", data={"_csrf": t}).status_code, 404)

    def test_works_after_deadline(self):
        set_config("rel_deadline", "2000-01-01 00:00")
        self.assertTrue(relations.closed_note())                                      # 玩家这时删不了
        did = relations.details(self.rid)[0]["id"]
        self.assertTrue(relations.admin_delete_part("detail", did))

    def test_needs_csrf_and_login(self):
        did = relations.details(self.rid)[0]["id"]
        self.c.post(f"/relations/part/detail/{did}/delete", data={})
        self.assertEqual(len(relations.details(self.rid)), 2)


if __name__ == "__main__":
    unittest.main()
