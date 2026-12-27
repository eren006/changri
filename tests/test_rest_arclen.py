"""睡觉时间不算弧长：后台、群里、小手机、我的待回、手机后台、超时提醒看到的「等了多久」要是同一个数。"""
import os
import sys
import tempfile
import time
import unittest

os.environ["CHANGRI_DB_PATH"] = os.path.join(tempfile.mkdtemp(), "t.db")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from changri.core import arclen, mapp, overdue, overview, pool, roles, rooms  # noqa: E402
from changri.core.db import get_conn, init_db, set_config  # noqa: E402


def at(day, hh, mm=0):
    return int(time.mktime((2026, 12, day, hh, mm, 0, 0, 0, -1)))


class Counted(unittest.TestCase):
    def h(self, start, end, rest=(0, 480)):
        return round(arclen.counted(start, end, rest) / 3600, 2)

    def test_same_day_window(self):
        self.assertEqual(self.h(at(10, 23, 30), at(11, 8, 30)), 1.0)       # 睡前半小时 + 起床后半小时
        self.assertEqual(self.h(at(11, 1), at(11, 3)), 0.0)                # 整段都在睡
        self.assertEqual(self.h(at(11, 7), at(11, 9)), 1.0)
        self.assertEqual(self.h(at(11, 9), at(11, 12)), 3.0)               # 没碰到睡觉时间
        self.assertEqual(self.h(at(10, 12), at(13, 12)), 48.0)             # 隔三晚，扣 24 小时
        self.assertEqual(self.h(at(11, 12), at(11, 9)), 0.0)

    def test_over_midnight(self):
        r = (23 * 60, 7 * 60)
        self.assertEqual(self.h(at(10, 22), at(11, 8), r), 2.0)
        self.assertEqual(self.h(at(11, 2), at(11, 8), r), 1.0)             # 从昨晚那段睡觉时间的中间开始
        self.assertEqual(self.h(at(10, 22), at(10, 23, 30), r), 1.0)

    def test_none(self):
        self.assertEqual(self.h(at(10, 23), at(11, 9), None), 10.0)


class Everywhere(unittest.TestCase):
    def setUp(self):
        init_db()
        with get_conn() as c:
            for t in ("room_lines", "room_members", "rooms", "pool_groups", "roles", "seasons", "config"):
                c.execute(f"DELETE FROM {t}")
        for n in "甲乙":
            roles.create_role(n, "B1", "P" + n, "M" + n)
        with get_conn() as c:
            self.a, self.b = [r["id"] for r in c.execute("SELECT id FROM roles ORDER BY id")]
            c.execute("INSERT INTO seasons(name,start_date,end_date,status) VALUES('S','2000-01-01','2099-01-01','running')")
        pool.register("B1", "POOL", real_gid="990001", set_name="A组")
        pool.set_in_pool(pool.is_pool_group("B1", "POOL")["id"], True)
        set_config("game_day", "1")
        set_config("ext:overdue", "1")
        ok, info, self.rid = rooms.create("约会", self.a, [self.b], "1400-1500", "花园")
        self.assertTrue(ok, info)
        with get_conn() as c:
            c.execute("UPDATE room_members SET entered_ts=1")

    def say(self, who, ts):
        with get_conn() as c:
            c.execute("INSERT INTO room_lines(room_id, ts, role_id, name, text, is_rp, chars) VALUES(?,?,?,'x','x',1,1)", (self.rid, ts, who))

    def test_reply_gap(self):
        self.say(self.a, at(10, 23, 30))
        self.say(self.b, at(11, 8, 30))
        p, = arclen.stats(at(11, 9))["people"]
        self.assertAlmostEqual(p["avg"], 1.0)
        rep = arclen.report(self.b, at(11, 9))
        self.assertIn("总平均：1.0 小时", rep)
        self.assertIn("00:00–08:00 是睡觉时间，不算进去", rep)

    def test_waiting_same_everywhere(self):
        self.say(self.a, at(10, 23, 30))
        now = at(11, 9)                                                    # 钟上 9.5 小时，扣掉睡觉 1.5 小时
        self.assertAlmostEqual(arclen.stats(now)["waits"][0]["hours"], 1.5)
        self.assertEqual(arclen.report_data(self.b, now)["live"][0]["wait"], "1.5 小时")
        self.assertAlmostEqual(mapp.rooms_open(now)[0]["hours"], 1.5)
        me, = [t for t in overview.todo_items(roles.get_role(self.b), now=now) if "轮到你回" in t]
        self.assertIn("说完到现在 1小时30分钟，睡觉时间没算", me)
        other, = [t for t in overview.todo_items(roles.get_role(self.a), now=now) if "你说完了" in t]
        self.assertIn("已经等了 1小时30分钟，睡觉时间没算", other)

    def test_over_limit_uses_counted(self):
        set_config("arc_max_hours", "3")
        self.say(self.a, at(10, 23, 30))
        self.assertFalse(arclen.stats(at(11, 9))["waits"][0]["over"])
        self.assertTrue(arclen.stats(at(11, 11))["waits"][0]["over"])
        set_config("arc_skip_rest", "0")
        self.assertTrue(arclen.stats(at(11, 9))["waits"][0]["over"])

    def test_overdue_waits_after_wakeup(self):
        self.say(self.a, at(10, 23))                                       # 3 小时算超时：睡前 1 小时 + 起床后 2 小时
        self.assertEqual(overdue.due(at(11, 9)), [])
        it, = overdue.due(at(11, 10))
        self.assertAlmostEqual(it["hours"], 3.0)
        set_config("arc_skip_rest", "0")                                   # 关了就按钟算，免打扰照旧
        self.assertEqual(len(overdue.due(at(11, 8))), 1)
        self.assertTrue(overdue.in_quiet(at(11, 7)))

    def test_no_window(self):
        for v in ("", "乱写", "0000-2400"):                                 # 没设、写错、写成一整天：都不扣
            set_config("overdue_quiet", v)
            self.assertIsNone(arclen.skipped_rest())
            self.assertEqual(arclen.rest_text(), "")
        self.say(self.a, at(10, 23, 30))
        self.assertAlmostEqual(arclen.stats(at(11, 9))["waits"][0]["hours"], 9.5)
        self.assertNotIn("睡觉", arclen.report(self.b, at(11, 9)))


if __name__ == "__main__":
    unittest.main()
