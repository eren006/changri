"""复盘「某一天」页：这天开的第几个群、群号是多少（已经结束的也在，按全部人算）。"""
import os
import re
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
os.environ["QQ_BOTS"] = "[]"
os.environ["ADMIN_PASSWORD"] = ""
os.environ["CHANGRI_DB_PATH"] = str(Path(tempfile.mkdtemp()) / "x.db")

import changri.core.db as db  # noqa: E402
from changri.core import botconf, roomlog, webusers  # noqa: E402


def seed():
    """D1 开了三个群（一个已结束、一个没填群号）加一场网页微信，D2 又用了一次第一个群，另一个群已经从池里删掉。"""
    with db.get_conn() as c:
        for i, n in enumerate(("林夕", "周野", "沈知", "许棠", "江晚"), 1):
            c.execute("INSERT INTO roles(id, name, member_openid, created_ts) VALUES(?,?,?,1)", (i, n, f"m{i}"))
        for pid, gid in ((1, "700100001"), (2, "700100002"), (3, "")):
            c.execute("INSERT INTO pool_groups(id, bot_id, group_openid, real_gid, added_ts) VALUES(?,?,?,?,1)", (pid, "111111", f"g{pid}", gid))
        rows = [(1, "约会", 1, "ended", 2, 1000, (1, 2), "海边咖啡馆"), (2, "电话", 1, "ended", 1, 2000, (3, 4), ""),
                (3, "微信", 1, "open", None, 2500, (1, 5), ""), (4, "约会", 1, "open", 3, 3000, (1, 5), "旧书店"),
                (5, "约会", 2, "ended", 2, 90000, (3, 5), "天台"), (6, "约会", 2, "ended", 99, 91000, (1, 4), "码头")]
        for rid, kind, day, st, pid, ts, who, place in rows:
            c.execute("INSERT INTO rooms(id, kind, day, start_hm, end_hm, place, status, pool_id, created_ts) VALUES(?,?,?,?,?,?,?,?,?)",
                      (rid, kind, day, "20:00", "21:00", place, st, pid, ts))
            for w in who:
                c.execute("INSERT INTO room_members(room_id, role_id) VALUES(?,?)", (rid, w))


class ReviewDayGroups(unittest.TestCase):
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
        h = self.c.get("/login").get_data(as_text=True)
        self.c.post("/login", data={"username": "boss", "password": "longenough1", "_csrf": re.search(r'name="_csrf" value="([^"]+)"', h).group(1)})
        with db.use_bot("111111"):
            seed()

    def tearDown(self):
        db.DB_PATH, db.BOTS_DIR, db.LEGACY_SINGLE = self.saved[:3]
        db._inited.clear()
        db._inited.update(self.saved[3])
        db.forget_bots()

    def test_numbers_per_day_over_everyone(self):
        with db.use_bot("111111"):
            got = {e["id"]: (e["nth"], e["gid"], e["gone"]) for e in roomlog.events(kind="room")}
            self.assertEqual(got, {1: (1, "700100002", False), 2: (2, "700100001", False), 3: (0, "", False), 4: (3, "", False),
                                   5: (1, "700100002", False), 6: (2, "", True)})
            only = {e["id"]: e["nth"] for e in roomlog.events(role="江晚", kind="room")}
            self.assertEqual(only, {3: 0, 4: 3, 5: 1})                  # 只看一个人：还是全部人里的第几个

    def test_page(self):
        h = self.c.get("/b/111111/reviews/day/D1").get_data(as_text=True)
        self.assertEqual(re.findall(r"第 (\d+) 个群", h), ["1", "2", "3"])
        self.assertIn("700100002", h)
        self.assertIn("还没填群号", h)
        self.assertIn("群已经从群池里删了", self.c.get("/b/111111/reviews/day/D2").get_data(as_text=True))
        self.assertEqual(re.findall(r"第 (\d+) 个群", self.c.get("/b/111111/reviews/day/all").get_data(as_text=True)), ["1", "2", "3", "1", "2"])
        self.assertNotIn("这天开的群", self.c.get("/b/111111/reviews/day/all?tab=msg").get_data(as_text=True))


if __name__ == "__main__":
    unittest.main()
