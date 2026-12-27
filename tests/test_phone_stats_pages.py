"""小手机「时间线 · 统计」几页按界面重新设计以后：本场统计的关系图、弧长、待回用的数据，和没有数据时的样子。"""
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
os.environ.setdefault("CHANGRI_DB_PATH", str(Path(tempfile.mkdtemp()) / "sp.db"))

from changri.core import arclen, messaging, mystats, overview, phonecodes, pool, roles, rooms, season  # noqa: E402
from changri.core.db import get_conn, init_db, set_config  # noqa: E402
from changri.phone import app as phone_app  # noqa: E402
from changri.phone.app import create_phone_app  # noqa: E402


class StatsPages(unittest.TestCase):
    def setUp(self):
        init_db()
        with get_conn() as c:
            for t in ("room_lines", "room_members", "rooms", "pool_groups", "phone_aliases", "phone_codes", "phone_seen", "messages", "roles", "config"):
                c.execute(f"DELETE FROM {t}")
        set_config("arc_skip_rest", "0")      # 别让半夜跑测试时等待时间被睡觉时间扣掉
        for p in (mock.patch.object(season, "phase", lambda: "playing"), mock.patch.object(season, "current_day", lambda: 1),
                  mock.patch.object(pool, "allocate", lambda rid: True)):
            p.start()
            self.addCleanup(p.stop)
        set_config("phone_enabled", "1")
        for n in "甲乙丙":
            roles.create_role(n, "B1", "G" + n, "M" + n)
        self.a, self.b, self.c = (roles.get_role_by_name(n)["id"] for n in "甲乙丙")
        phone_app._fails.clear()
        self.web = create_phone_app("k" * 32).test_client()

    def _sms(self, frm, to, n=1, sign="", alias=None):
        for _ in range(n):
            messaging.queue_message("sms", frm, to, "", "在吗", sign, alias_id=alias)
        with get_conn() as c:
            c.execute("UPDATE messages SET status='sent'")

    def _line(self, room, role, ago, text="……"):
        with get_conn() as c:
            c.execute("INSERT INTO room_lines(room_id, ts, role_id, name, text, is_rp, chars) VALUES(?,?,?,?,?,1,?)",
                      (room, time.time() - ago, role, "", text, len(text)))
            c.execute("UPDATE room_members SET entered_ts=1 WHERE room_id=? AND role_id=?", (room, role))

    def _get(self, url):
        self.web.get("/p")
        with self.web.session_transaction() as s:
            tok = s.setdefault("csrf", "tok")
        self.web.post("/p", data={"code": phonecodes.code_for_role(self.a), "_csrf": tok})
        r = self.web.get(url)
        self.assertEqual(r.status_code, 200)
        return r.get_data(as_text=True)

    def test_page_counts_people(self):
        self._sms(self.a, self.b, 3); self._sms(self.c, self.a, 2)
        rooms.create("约会", self.b, [self.a], "1000-1100", "花园")
        d = mystats.page(self.a)
        self.assertEqual([(p["name"], p["all"], p["out"], p["in"]) for p in d["people"]], [("乙", 4, 3, 1), ("丙", 2, 0, 2)])
        self.assertEqual((d["fond"]["name"], d["keen"]["name"]), ("乙", "丙"))

    def test_anonymous_is_only_a_number(self):
        """匿名来的只记总数，不把名字露出来；别人回我的化名是露着真名的，不算进去。"""
        with get_conn() as c:
            c.execute("INSERT INTO phone_aliases(owner_id, target_id, alias, created_ts) VALUES(?,?,'黑猫',0)", (self.b, self.a))
            c.execute("INSERT INTO phone_aliases(owner_id, target_id, alias, created_ts) VALUES(?,?,'白鸟',0)", (self.a, self.c))
            theirs, mine = (c.execute("SELECT id FROM phone_aliases WHERE alias=?", (n,)).fetchone()[0] for n in ("黑猫", "白鸟"))
        self._sms(self.b, self.a, 2, "黑猫", theirs); self._sms(self.b, self.a, 1, "神秘人"); self._sms(self.c, self.a, 1, "", mine)
        d = mystats.page(self.a)
        self.assertEqual((d["people"], d["hidden"]), ([], 3))
        html = self._get("/p/me/timeline?view=stats")
        self.assertIn("3 条", html); self.assertNotIn('data-name="乙"', html)

    def test_star_map_page(self):
        self._sms(self.a, self.b, 3); self._sms(self.b, self.a, 2)
        _, _, rid = rooms.create("约会", self.a, [self.b], "1000-1100", "花园")
        self._line(rid, self.a, 60, "风吹过来")
        html = self._get("/p/me/timeline?view=stats")
        self.assertIn("这一季，你身边的人", html); self.assertEqual(html.count('class="st-star '), 2)
        self.assertIn("你们最惦记对方", html); self.assertIn("写得最投入的一场", html)
        self.assertNotIn("【", html[html.index("这一季"):html.index("写得最投入的一场")])        # 不照搬群里发的那段字

    def test_empty_role(self):
        for view, want in (("stats", "故事还没开始"), ("arc", "还没开始计时"), ("inter", "还没有往来"), ("counts", "你今天还能做什么")):
            self.assertIn(want, self._get(f"/p/me/timeline?view={view}"))

    def test_arc_turn_and_late(self):
        """只有超过最长弧长才标「超时」；轮到谁写清楚。"""
        set_config("arc_max_hours", "2")
        _, _, rid = rooms.create("约会", self.a, [self.b], "1000-1100", "花园")
        self._line(rid, self.a, 7200); self._line(rid, self.b, 3600)
        live = arclen.report_data(self.a)["live"][0]
        self.assertEqual((live["mine_turn"], live["late"], live["pct"]), (True, False, 50))
        self.assertIn("等你回", self._get("/p/me/timeline?view=arc"))
        with get_conn() as c:
            c.execute("UPDATE room_lines SET ts=ts-7200")
        self.assertTrue(arclen.report_data(self.a)["live"][0]["late"])
        self.assertIn("st-court mine late", self._get("/p/me/timeline?view=arc"))

    def test_todo_cards_match_group_lines(self):
        _, _, rid = rooms.create("约会", self.a, [self.b], "1000-1100", "花园")
        self._line(rid, self.a, 7200); self._line(rid, self.b, 3600)
        with get_conn() as c:
            g = c.execute("INSERT INTO pool_groups(bot_id, group_openid, real_gid, in_pool, state, added_ts) VALUES('B1','qq:1','1',1,'occupied',0)").lastrowid
            c.execute("UPDATE rooms SET pool_id=?", (g,))
        rows = overview.todo_rows(roles.get_role_by_name("甲"))
        self.assertEqual([r[1] for r in rows], overview.todo_items(roles.get_role_by_name("甲")))
        self.assertEqual((rows[0][2]["place"], rows[0][2]["tag"], rows[0][2]["face"]), ("花园", "轮到你", "乙"))


if __name__ == "__main__":
    unittest.main()
