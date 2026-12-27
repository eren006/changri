"""约会、电话、踩点：时间直接点（core/rooms.suggest_slots、core/datepick.slot_card）。"""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
os.environ.setdefault("CHANGRI_DB_PATH", str(Path(tempfile.mkdtemp()) / "slots.db"))
os.environ["QQ_BOTS"] = "[]"

from changri.core import buttons, datekinds, datepick, extensions, roles, rooms, rpg, storycal  # noqa: E402
from changri.core.db import get_conn, init_db, set_config  # noqa: E402

init_db()


class Slots(unittest.TestCase):
    def setUp(self):
        with get_conn() as c:
            for t in ("room_members", "rooms", "wishes", "time_locks", "roles", "rpg_place_keys", "rpg_places"):
                c.execute(f"DELETE FROM {t}")
            c.execute("DELETE FROM config")
        datekinds.forget()
        datepick._last.clear()
        for n in "甲乙丙":
            roles.create_role(n, "B1", "G" + n, "M" + n)
        self.a, self.b, self.c = (roles.get_role_by_name(n)["id"] for n in "甲乙丙")
        for target, value in (("changri.core.season.phase", "playing"), ("changri.core.season.current_day", 2)):
            p = mock.patch(target, return_value=value)
            p.start()
            self.addCleanup(p.stop)

    def busy(self, who, a, b, day=2):
        with get_conn() as c:
            rid = c.execute("INSERT INTO rooms(kind, creator_id, day, start_hm, end_hm, place, created_ts) VALUES('约会',?,?,?,?,'湖边',0)", (who, day, a, b)).lastrowid
            c.execute("INSERT INTO room_members(room_id, role_id) VALUES(?,?)", (rid, who))

    def card(self, kind="约会", **kw):
        return datepick.slot_card(kind, [self.a, self.b], "乙", "乙", "" if kind == "电话" else "花园", **kw)

    def test_open_day_six_sorted_whole_hours(self):
        for _ in range(30):
            got, more = rooms.suggest_slots([self.a, self.b], 2, "约会")
            self.assertEqual(len(set(got)), 6)
            self.assertTrue(more)
            self.assertEqual(got, sorted(got))
            self.assertTrue(all(x[0] >= "08:00" and x[0].endswith(":00") for x in got), got)       # 白天够就不给凌晨

    def test_every_slot_can_be_booked(self):
        """给出来的每一个都真的约得成。"""
        self.busy(self.b, "09:30", "12:15"); self.busy(self.a, "18:00", "19:00")
        self.busy(self.b, "23:00", "01:30", day=1)
        rooms.save_blocked_hours({2: [14, 15]})
        for kind in ("约会", "电话"):
            for x in rooms.slot_pool([self.a, self.b], 2, kind)[1]:
                a, b = rooms._slot_hm(x)
                self.assertEqual(rooms.parse_hm(f"{a}-{b}".replace(":", "")), (a, b))
                self.assertEqual(rooms.too_short(kind, a, b), "")
                self.assertEqual(rooms.blocked_hit(2, a, b), "")
                self.assertFalse(rooms.conflict(self.a, 2, a, b) or rooms.conflict(self.b, 2, a, b), (kind, a, b))

    def test_length_follows_setting(self):
        self.assertEqual(rooms.slot_pool([self.a], 2, "电话")[1][0], (0, 30))
        set_config("min_minutes_约会", "80")
        self.assertEqual(rooms.slot_pool([self.a], 2, "约会")[1][0], (0, 90))
        self.busy(self.b, "00:00", "10:10"); self.busy(self.b, "11:35", "23:59")       # 只剩 85 分钟：退到刚够的长度
        self.assertEqual(rooms.slot_pool([self.a, self.b], 2, "约会")[1], [(610, 690)])

    def test_sub_kind_limits(self):
        self.assertEqual(datekinds.save(base={"use": 1, "lim": {"hours": "22:00-02:00", "minutes": 60}}), "")
        self.assertEqual(rooms.slot_pool([self.a, self.b], 2, "约会")[0], [(0, 60), (60, 120), (1320, 1380), (1380, 1440)])
        text, btns, _ = self.card()
        self.assertIn(("23:00-00:00", "约会 乙 花园 2300-0000", True), btns)
        self.assertTrue(datepick.time_problem("约会", [self.a, self.b], "1400-1500"))      # 不在开放的钟点：也换成时间按钮

    def test_reroll_gives_others(self):
        first = [b[0] for b in self.card()[1][:6]]
        again = [b[0] for b in self.card()[1][:6]]
        self.assertFalse(set(first) & set(again))

    def test_few_left_no_reroll(self):
        self.busy(self.b, "00:00", "20:00"); self.busy(self.a, "22:00", "23:59")
        _t, btns, _p = self.card()
        self.assertEqual([b[0] for b in btns], ["20:00-21:00", "20:30-21:30", "21:00-22:00", "自己写时间"])

    def test_none_left_does_not_say_who(self):
        self.busy(self.b, "00:00", "23:30")
        text, btns, _ = self.card()
        self.assertEqual(text, rooms.NO_SLOT)
        self.assertNotIn("乙", text)
        self.assertEqual(btns, [("换个人", "约会", True)])

    def test_card_fits_phone(self):
        text, btns, plain = self.card()
        self.assertIn("和 乙 去花园", text)
        rows, more = buttons.fitted([buttons.Btn(x, c, enter=s) for x, c, s in btns], 2)
        self.assertEqual(([len(r) for r in rows], more), ([2, 2, 2, 2], 0))
        self.assertEqual([b.label for r in rows for b in r], [b[0] for b in btns])       # 没有被截短
        self.assertIn("照这样发", plain)

    def test_previous_steps_send_directly(self):
        self.assertIn(("乙", "电话 乙", True), datepick.card("电话", self.a)[1])
        self.assertIn(("乙", "约会 乙 ", False), datepick.card("约会", self.a)[1])         # 没有预设地点：地点还得自己写
        extensions.set_enabled("places", True)
        rpg.save_place("花园")
        self.assertIn(("花园", "约会 乙 花园", True), datepick.place_card(self.a, "乙", "乙")[1])
        self.assertIn(("花园", "约会 乙 花园 1400-1500", False), datepick.place_card(self.a, "乙", "乙", when="1400-1500")[1])
        with mock.patch.object(storycal, "exclusive", return_value=True), mock.patch.object(storycal, "example_time", return_value="3月5日"):                  # 按故事日期约：没有钟点可挑，照旧自己写
            self.assertIn(("花园", "约会 乙 花园 ", False), datepick.place_card(self.a, "乙", "乙")[1])
            self.assertFalse(datepick.can_slot("约会"))

    def test_loose_time_is_not_place(self):
        for text, want in (("咖啡厅 下午", "咖啡厅"), ("咖啡厅 3点", "咖啡厅"), ("咖啡厅 二楼", "咖啡厅 二楼"), ("下午", "下午"), ("D1", "D1")):
            self.assertEqual(datepick.drop_loose_time(text), want)


if __name__ == "__main__":
    unittest.main()
