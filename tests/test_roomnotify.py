"""一键通知：QQ 号隔开慢慢发；群太多就一条不发，改到玩家的个人群，一人一条。"""
import asyncio
import os
import re
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
os.environ["QQ_BOTS"] = "[]"
os.environ["ADMIN_PASSWORD"] = ""
os.environ["CHANGRI_DB_PATH"] = str(Path(tempfile.mkdtemp()) / "rn.db")

from changri.core import npc, roles, roomnotify as rn  # noqa: E402
from changri.core.db import get_conn, init_db, set_config  # noqa: E402


class Base(unittest.TestCase):
    def setUp(self):
        init_db()
        with get_conn() as c:
            for t in ("room_lines", "room_members", "rooms", "pool_groups", "role_groups", "roles", "config"):
                c.execute(f"DELETE FROM {t}")
        rn._running.clear()
        for i, n in enumerate("甲乙丙"):
            roles.create_role(n, "B", f"G{i}", f"M{i}")
        self.id = {n: roles.get_role_by_name(n)["id"] for n in "甲乙丙"}
        self.qq, self.bot, self.naps, self.err = [], [], [], ""

        async def nap(s):
            self.naps.append(s)
        p = mock.patch.object(rn.asyncio, "sleep", nap)
        p.start()
        self.addCleanup(p.stop)

    async def say(self, b, gid, text, qqs):
        self.qq.append(gid)
        return self.err

    async def send(self, b, g, text, **k):
        self.bot.append((g, text))

    def room(self, gid, *who, official=False):
        with get_conn() as c:
            pid = c.execute("INSERT INTO pool_groups(bot_id, group_openid, real_gid, state, in_pool, added_ts) VALUES('B',?,?,'occupied',1,0)",
                            (f"O{gid}" if official else f"qq:{gid}", gid)).lastrowid
            rid = c.execute("INSERT INTO rooms(kind,creator_id,day,start_hm,end_hm,status,pool_id,created_ts) VALUES('约会',?,1,'1400','1500','open',?,?)",
                            (self.id[who[0]], pid, int(time.time()) - 5 * 3600)).lastrowid
            for n in who:
                c.execute("INSERT INTO room_members(room_id, role_id) VALUES(?,?)", (rid, self.id[n]))
        return rid

    def go(self):
        return asyncio.run(rn.notify(rn.candidates(2, "idle"), "快回", "B", self.send, self.say))


class Notify(Base):
    def test_tick_shared_across_seasons_and_bots(self):
        used = set()
        with mock.patch.object(rn, "peers", side_effect=[{"a","b"}, {"b","a"}, {"a"}, {"c"}, {"a"}]):
            self.assertTrue(rn.claim_tick(used))
            self.assertFalse(rn.claim_tick(used))
            self.assertFalse(rn.claim_tick(used))
            self.assertTrue(rn.claim_tick(used))
            self.assertTrue(rn.claim_tick(set()))


    def test_few_go_slowly_in_group(self):
        for i in range(5):
            self.room(f"10{i}", "甲", "乙")
        self.assertIn("在 5 个房间群里", self.go())
        self.assertEqual(len(self.qq), 5)
        self.assertEqual(self.bot, [])
        self.assertEqual(len(self.naps), 4)                      # 第一个不用等
        self.assertTrue(all(8 <= x <= 15 for x in self.naps))

    def test_too_many_go_personal_one_each(self):
        rids = [self.room(f"10{i}", "甲", "乙") for i in range(6)]
        msg = self.go()
        self.assertEqual(self.qq, [])                            # QQ 号一条都不发
        self.assertEqual(sorted(g for g, _ in self.bot), ["G0", "G1"])
        t = dict(self.bot)["G0"]
        self.assertIn("有 6 个房间等你去看一看", t)
        self.assertIn(f"R{rids[0]} 约会，和 乙，群号 100", t)
        self.assertIn("快回", t)
        self.assertIn("提醒了 2 人", msg)

    def test_repeat_clicks_count_together(self):
        for i in range(3):
            self.room(f"10{i}", "甲")
        self.go()
        self.go()
        self.assertEqual(len(self.qq), 3)                        # 第二次加起来 6 个，超过 5
        self.assertEqual(len(self.bot), 1)

    def test_zero_always_personal(self):
        set_config("room_notify_max", "0")
        self.room("100", "甲")
        self.go()
        self.assertEqual((self.qq, len(self.bot)), ([], 1))

    def test_offline_falls_back_and_hides_raw_error(self):
        self.err = "timeout code=11298"
        self.room("100", "甲", "乙")
        msg = self.go()
        self.assertEqual(len(self.bot), 2)
        self.assertNotIn("11298", msg)
        self.assertIn("房间群里没发出去", msg)

    def test_official_groups_not_counted(self):
        for i in range(8):
            self.room(f"20{i}", "甲", official=True)
        self.room("100", "甲")
        self.assertIn("在 9 个房间群里", self.go())
        self.assertEqual(self.qq, ["100"])

    def test_room_ended_while_waiting(self):
        a, b = self.room("100", "甲"), self.room("101", "乙")
        items = rn.candidates(2, "idle")
        with get_conn() as c:
            c.execute("UPDATE rooms SET status='ended' WHERE id=?", (b,))
        msg = asyncio.run(rn.notify(items, "快回", "B", self.send, self.say))
        self.assertEqual(self.qq, ["100"])
        self.assertIn("1 个房间已经结束", msg)

    def test_who_was_missed(self):
        set_config("room_notify_max", "0")
        npc.create("阿林")
        self.id["阿林"] = roles.get_role_by_name("阿林")["id"]
        self.room("100", "甲", "丙", "阿林")
        with get_conn() as c:
            c.execute("DELETE FROM role_groups WHERE role_id=?", (self.id["丙"],))
        msg = self.go()
        self.assertIn("没提醒到：丙。", msg)                       # NPC 没有个人群，不算漏

    def test_claim_once_and_result_kept(self):
        self.room("100", "甲")
        items = rn.candidates(2, "idle")
        from changri.core.db import current_bot
        self.assertTrue(rn.claim(items))
        self.assertFalse(rn.claim(items))
        self.assertEqual(rn.progress(), (0, 1))
        msg = asyncio.run(rn.run(items, "快回", current_bot(), self.send, self.say))
        self.assertIsNone(rn.progress())
        self.assertEqual(rn.last()["text"], msg)
        self.assertTrue(rn.claim(items))


class Page(Base):
    def test_click_and_see_result(self):
        import changri.core.db as db
        from changri.admin import create_app
        from changri.core import botconf, qqmanager, webusers
        d = Path(tempfile.mkdtemp())
        saved = (db.DB_PATH, db.BOTS_DIR, db.LEGACY_SINGLE, set(db._inited))

        def back():
            db.DB_PATH, db.BOTS_DIR, db.LEGACY_SINGLE = saved[:3]
            db._inited.clear()
            db._inited.update(saved[3])
            db.forget_bots()
        self.addCleanup(back)
        db.DB_PATH, db.BOTS_DIR, db.LEGACY_SINGLE = d / "changri.db", d / "bots", False
        db._inited.clear()
        db.forget_bots()
        c = create_app().test_client()
        webusers.create_user("boss", "longenough1", "owner")
        botconf.add_account("111111", "a" * 20, "甲号")

        def tok(h):
            return re.search(r'name="_csrf" value="([^"]+)"', h).group(1)
        c.post("/login", data={"username": "boss", "password": "longenough1", "_csrf": tok(c.get("/login").get_data(as_text=True))})
        c.get("/b/111111/")
        with db.use_bot("111111"):
            roles.create_role("甲", "111111", "G0", "M0")
            self.id = {"甲": roles.get_role_by_name("甲")["id"]}
            self.room("100", "甲")
            self.room("101", "甲")
        h = c.get("/b/111111/").get_data(as_text=True)
        self.assertEqual(h.count("这里的「结束」只改状态"), 1)
        with mock.patch.object(qqmanager, "room_say", self.say):
            h = c.post("/b/111111/rooms/notify", data={"_csrf": tok(h), "hours": "2", "mode": "idle", "text": "快回"}, follow_redirects=True).get_data(as_text=True)
        self.assertEqual(len(self.qq), 2)
        self.assertIn("通知发完了：在 2 个房间群里说过了", h)
        self.assertIn("上次一键通知", h)


if __name__ == "__main__":
    unittest.main()
