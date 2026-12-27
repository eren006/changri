"""时间线不能重叠：一个时间段只能有一件事——进行中和已结束的约会、还没被摘的心愿都占时间（只有取消的不占）。"""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
_tmp = tempfile.mkdtemp()
os.environ["CHANGRI_DB_PATH"] = str(Path(_tmp) / "t.db")

from changri.core import blocks, db, extensions, pool, roles, rooms, season, storycal, wishes  # noqa: E402
from changri.core.db import get_conn, init_db  # noqa: E402


class OverlapTests(unittest.TestCase):
    def setUp(self):
        init_db()
        with get_conn() as c:
            for t in ("wishes", "room_members", "rooms", "roles"):
                c.execute(f"DELETE FROM {t}")
        for p in (mock.patch.object(season, "phase", lambda: "playing"), mock.patch.object(season, "current_day", lambda: 1),
                  mock.patch.object(pool, "allocate", lambda rid: True)):
            p.start()
            self.addCleanup(p.stop)
        for n in "甲乙丙丁":
            roles.create_role(n, "B1", "G" + n, "M" + n)
        extensions.set_enabled("wishes", True)               # 默认关；关着时挂着的心愿不占时间（test_hidden_off）
        self.a, self.b, self.c, self.d = (roles.get_role_by_name(n)["id"] for n in "甲乙丙丁")

    def test_ended_room_still_occupies(self):
        ok, _, rid = rooms.create("约会", self.b, [self.d], "0800-0900", "花园")
        self.assertTrue(ok)
        rooms.end(rid)
        ok, info, _ = rooms.create("约会", self.b, [self.c], "0830-0930", "湖边")
        self.assertFalse(ok); self.assertIn("撞了", info)
        ok, info, _ = rooms.create("电话", self.c, [self.d], "0800-0900")
        self.assertFalse(ok); self.assertIn("这个时间约不了", info)

    def test_cancelled_room_frees_slot(self):
        ok, _, rid = rooms.create("约会", self.b, [self.d], "0800-0900", "花园")
        rooms.end(rid, "cancelled")
        self.assertTrue(rooms.create("约会", self.b, [self.d], "0800-0900", "花园")[0])

    def test_ended_room_blocks_reschedule_and_join(self):
        _, _, r1 = rooms.create("约会", self.a, [self.b], "1000-1100", "花园")
        rooms.end(r1)
        _, _, r2 = rooms.create("约会", self.a, [self.c], "1200-1300", "花园")
        self.assertFalse(rooms.propose_change(r2, self.a, 1, "10:30", "11:30")[0])
        _, _, r3 = rooms.create("约会", self.c, [self.d], "1000-1100", "湖边")
        self.assertFalse(rooms.request_join(r3, self.b)[0])

    def test_open_wish_occupies_poster(self):
        ok, wid = wishes.post(self.a, "1400-1500", "花园", "散步")
        self.assertTrue(ok)
        self.assertFalse(rooms.create("约会", self.a, [self.b], "1430-1530", "咖啡厅")[0])     # 自己约
        self.assertFalse(wishes.post(self.a, "1430-1530", "湖边", "看书")[0])                 # 再挂一条重叠的
        ok, info, rid = wishes.take(int(wid), self.c)                                       # 摘的时候不算这条心愿自己
        self.assertTrue(ok, info)
        self.assertFalse(rooms.create("约会", self.a, [self.b], "1400-1500", "咖啡厅")[0])     # 摘走后房间接着占

    def test_wish_poster_not_found_by_inviting(self):
        """心愿是匿名的：拿心愿的时间去约、改时间、排官约，挂了心愿的人和没挂的人反应要一样，不然挨个试就能找出是谁。"""
        _, wid = wishes.post(self.a, "1400-1500", "花园", "散步")
        self.assertTrue(rooms.create("约会", self.b, [self.c], "0900-1000", "湖边")[0])
        said = [rooms.create("约会", self.b, [x], "0930-1030", "咖啡厅")[1] for x in (self.a, self.d)]    # 空着的时间里不能缺一段
        self.assertEqual(*map(rooms.cut_hint, said))
        self.assertEqual(rooms.slot_pool([self.b, self.a], 1, "约会"), rooms.slot_pool([self.b, self.d], 1, "约会"))      # 给的时间是随机挑的，比能挑的那一堆
        _, _, rid = rooms.create("约会", self.b, [self.a], "1600-1700", "湖边")
        self.assertTrue(rooms.propose_change(rid, self.b, 1, "14:00", "15:00")[0])
        self.assertEqual(rooms.vote_change(rid, self.a, True)[0], "applied")
        self.assertEqual([w["id"] for w in wishes.clashing(self.a, rooms.get(rid))], [int(wid)])
        ok, info, _ = wishes.take(int(wid), self.d)                                         # 挂的人没空了：不写是谁、几点、什么安排
        self.assertFalse(ok)
        self.assertEqual(info, wishes.stuck_text())
        rooms.end(rid, "cancelled")
        self.assertTrue(wishes.take(int(wid), self.d)[0])                                   # 那场取消了，心愿又能摘

    def test_wish_not_counted_in_cap_seen_by_others(self):
        db.set_config("date_open_cap", "1")
        self.addCleanup(db.set_config, "date_open_cap", "0")
        wishes.post(self.a, "1400-1500", "花园", "散步")
        self.assertTrue(rooms.date_cap_hit(self.a))                                         # 自己再约：算
        self.assertTrue(rooms.create("约会", self.b, [self.a], "1600-1700", "湖边")[0])        # 别人来约：看不出 TA 挂了心愿

    def test_blocked_and_busy_say_the_same(self):
        _, wid = wishes.post(self.a, "1400-1500", "花园", "散步")
        with mock.patch.object(blocks, "get_block", lambda *a: {"silent": 0}):
            self.assertEqual(wishes.take(int(wid), self.b)[1], wishes.stuck_text())

    def test_clash_never_says_what_kind(self):
        """别人的安排只说「约不了」，约会、电话、摘走的心愿看不出区别，也不写几点到几点。"""
        rooms.create("约会", self.a, [self.d], "0900-1000", "花园")
        rooms.create("电话", self.a, [self.d], "1100-1200")
        _, wid = wishes.post(self.a, "1400-1500", "花园", "散步")
        self.assertTrue(wishes.take(int(wid), self.d)[0])
        _, _, rid = rooms.create("约会", self.b, [self.a], "2000-2100", "湖边")
        said = {rooms.cut_hint(rooms.create("约会", self.b, [self.a], t, "湖边")[1]) for t in ("0930-1030", "1130-1230", "1430-1530")}
        self.assertEqual(len(said), 1, said)
        self.assertEqual(said.pop(), "这个时间约不了，换一个吧。")
        why = rooms.propose_change(rid, self.b, 1, "14:30", "15:30")[1]
        self.assertEqual(why, "「甲」这个时间已经有安排了，改不了，换个时间再试吧。")

    def test_own_clash_hidden_in_shared_group(self):
        _, wid = wishes.post(self.a, "1400-1500", "花园", "散步")
        why = rooms.create("约会", self.a, [self.b], "1430-1530", "咖啡厅")[1]
        self.assertIn(f"心愿 #{wid}", why)                                                   # 本人在自己的群里：写清楚是哪条
        self.assertEqual(rooms.hide_own_clash(why), rooms.OWN_CLASH_SHARED)
        self.assertEqual(rooms.hide_own_clash(wishes.post(self.a, "1430-1530", "湖边", "看书")[1]), rooms.OWN_CLASH_SHARED)
        self.assertEqual(rooms.hide_own_clash("不能约自己。"), "不能约自己。")

    def test_withdrawn_wish_frees_slot(self):
        _, wid = wishes.post(self.a, "1400-1500", "花园", "散步")
        wishes.withdraw(int(wid), self.a)
        self.assertTrue(rooms.create("约会", self.a, [self.b], "1400-1500", "咖啡厅")[0])

    def test_admin_withdraw_wish(self):
        """管理员替玩家撤下：只撤还挂着的；撤下后时间空出来、别人摘不了；已经被摘走的撤不了。"""
        _, wid = wishes.post(self.a, "1400-1500", "花园", "散步")
        ok, why = wishes.admin_withdraw(int(wid))
        self.assertTrue(ok, why)
        self.assertEqual(wishes.get(int(wid))["status"], "withdrawn")
        self.assertFalse(wishes.take(int(wid), self.c)[0])
        self.assertTrue(rooms.create("约会", self.a, [self.b], "1400-1500", "咖啡厅")[0])
        self.assertFalse(wishes.admin_withdraw(int(wid))[0])                               # 再撤一次：说已经撤了
        _, w2 = wishes.post(self.c, "1600-1700", "湖边", "看书")
        self.assertTrue(wishes.take(int(w2), self.d)[0])
        ok, why = wishes.admin_withdraw(int(w2))
        self.assertFalse(ok); self.assertIn("摘走", why)
        self.assertEqual(wishes.get(int(w2))["status"], "taken")
        self.assertFalse(wishes.admin_withdraw(99999)[0])

    def test_taker_with_own_wish_cannot_take(self):
        _, mine = wishes.post(self.c, "2000-2100", "花园", "a")
        _, theirs = wishes.post(self.d, "2000-2100", "湖边", "b")
        ok, info, _ = wishes.take(int(theirs), self.c)
        self.assertFalse(ok); self.assertIn("你在", info)
        self.assertEqual(wishes.get(int(mine))["status"], "open")

    def test_take_wish_under_story_calendar(self):
        with mock.patch.object(storycal, "enabled", lambda: True), mock.patch.object(storycal, "day_list", lambda d: [(3, 5), (3, 6)]), \
                mock.patch.object(storycal, "parse_span", lambda t: ((3, 5), (3, 5)) if t == "3月5日" else "x"):
            ok, wid = wishes.post(self.a, "3月5日", "花园", "散步")
            self.assertTrue(ok, wid)
            ok, info, _ = wishes.take(int(wid), self.b)
            self.assertTrue(ok, info)

    def test_old_wishes_not_listed_or_counted(self):
        with get_conn() as c:
            c.execute("INSERT INTO wishes(poster_id, day, start_hm, end_hm, place, content, dkey, created_ts) VALUES(?,0,'10:00','11:00','x','y','',0)", (self.a,))
        self.assertEqual(wishes.list_open(), [])


    def test_wish_taken_twice_at_once(self):
        """小手机和群里同时摘同一条心愿：开房的过程中第二个人来摘，要被拦下；房间没开成时心愿退回去。"""
        ok, wid = wishes.post(self.a, "1600-1700", "花园", "散步")
        self.assertTrue(ok)
        real_create, second = rooms.create, []

        def create_while_other_takes(*a, **k):
            second.append(wishes.take(int(wid), self.d))
            return real_create(*a, **k)
        with mock.patch.object(rooms, "create", create_while_other_takes):
            ok, info, rid = wishes.take(int(wid), self.c)
        self.assertTrue(ok, info)
        self.assertFalse(second[0][0]); self.assertIn("摘走", second[0][1])
        self.assertEqual(wishes.get(int(wid))["taker_id"], self.c)
        ok, wid3 = wishes.post(self.a, "2000-2100", "屋顶", "看星星")
        stale = wishes.get(int(wid3))                                                    # 两边都已经读到「还没被摘」才往下走
        with get_conn() as c:
            c.execute("UPDATE wishes SET status='taken', taker_id=? WHERE id=?", (self.b, int(wid3)))
        with mock.patch.object(wishes, "get", lambda i: stale):
            ok, info, _ = wishes.take(int(wid3), self.d)
        self.assertFalse(ok); self.assertIn("刚刚被别人摘走", info)
        self.assertEqual(wishes.get(int(wid3))["taker_id"], self.b)

        ok, wid2 = wishes.post(self.b, "1800-1900", "湖边", "看书")
        with mock.patch.object(rooms, "create", lambda *a, **k: (False, "没群了", 0)):
            self.assertFalse(wishes.take(int(wid2), self.c)[0])
        self.assertTrue(wishes.is_alive(wishes.get(int(wid2))))                           # 退回去了，别人还能摘
        self.assertTrue(wishes.take(int(wid2), self.d)[0])

if __name__ == "__main__":
    unittest.main()
