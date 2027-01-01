import os
from importlib.util import find_spec
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

os.environ["QQ_BOTS"] = "[]"
from changri.core import db, botconf, qqpool, pool, season, rooms


@unittest.skipUnless(hasattr(db, "workspace_key") and find_spec("changri.core.seasonwork") and find_spec("changri.core.seasonroute"), "需要独立季度")
class ParallelPool(unittest.TestCase):
    def setUp(self):
        from changri.core import seasonstore, seasonwork, seasonpool
        self.scope, self.pool = seasonwork.scope, seasonpool
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        d = patch.multiple(db, DB_PATH=root/"changri.db", BOTS_DIR=root/"bots", LEGACY_SINGLE=False,
                           _default_bot=None, _inited=set())
        d.start()
        self.addCleanup(d.stop)
        db.init_db()
        self.assertTrue(botconf.add_account("111111", "a"*20)[0])
        db.init_db()
        self.key = seasonstore.create_store()
        for k in ("", self.key):
            with self.scope(k), db.get_conn() as c:
                c.execute("INSERT INTO rooms(kind,created_ts) VALUES('约会',1)")
        self.assertEqual(qqpool.add_rooms("111111", "123456", "湖边"), (1, []))

    def test_set_exclusive_clear_then_share(self):
        from changri.core import seasonroute
        self.assertTrue(self.pool.pin("湖边",self.key)[0])
        self.assertIsNone(seasonroute.resolve("123456", "", [self.key], True))
        self.assertIsNone(pool.allocate(1))
        with self.scope(self.key):
            taken = pool.allocate(1)
            self.assertIsNotNone(taken)
            self.assertEqual(seasonroute.resolve("123456","",[self.key],True), self.key)
            rooms.end(1)
            self.assertEqual(pool.get(taken["id"])["state"],"cleaning")
            self.assertFalse(self.pool.pin("湖边",None)[0])
        self.assertIsNone(pool.allocate(1))
        with self.scope(self.key):
            pool.release(taken["id"],"free")
        self.assertIsNone(pool.allocate(1))
        with self.scope(self.key):
            season.wipe()
        self.assertTrue(pool.allocate(1))

    def test_wipe_does_not_release_people_or_other_pins(self):
        self.pool.pin("湖边", self.key)
        with self.scope(self.key):
            pid = pool.allocate(1)["id"]
        season.wipe()
        self.assertEqual(self.pool.assignments()[0]["湖边"],self.key)
        with self.scope(self.key):
            self.assertEqual(pool.get(pid)["state"],"occupied")
            season.wipe()
            self.assertEqual(pool.get(pid)["state"],"cleaning")
        self.assertEqual(self.pool.assignments()[0], {})
        self.assertEqual(pool.get(1)["state"],"cleaning")

    def test_each_season_counts_the_groups_it_can_use(self):
        """小号的群登记在原季度，新季度也能领：显示的数要跟真能领到的一样。"""
        self.assertEqual(qqpool.add_rooms("111111", "123457 123458", "山顶"), (2, []))
        def seen(k):
            with self.scope(k):
                return pool.counts()["free"], pool.counts()["occupied"], pool.counts()["cleaning"]
        self.assertEqual((seen(""), seen(self.key)), ((3, 0, 0), (3, 0, 0)))
        self.pool.pin("湖边", self.key)
        self.assertEqual((seen(""), seen(self.key)), ((2, 0, 0), (3, 0, 0)))
        self.pool.pin("山顶", "")
        self.assertEqual((seen(""), seen(self.key)), ((2, 0, 0), (1, 0, 0)))
        with self.scope(self.key):
            taken = pool.allocate(1)
        self.assertEqual((seen(""), seen(self.key)), ((2, 0, 0), (0, 1, 0)))
        with self.scope(self.key):
            rooms.end(1)
        self.assertEqual((seen(""), seen(self.key)), ((2, 0, 0), (0, 0, 1)))
        with self.scope(self.key):
            pool.release(taken["id"], "free")
        self.assertEqual((seen(""), seen(self.key)), ((2, 0, 0), (1, 0, 0)))
        qqpool.set_enabled("111111", "湖边", False)
        self.assertEqual(seen(self.key), (0, 0, 0))

    def test_only_one_winner(self):
        def take(k):
            with self.scope(k):
                return bool(pool.allocate(1))
        with ThreadPoolExecutor(2) as workers:
            self.assertEqual(sum(workers.map(take, ("",self.key))),1)

    def test_whole_set_applies_to_later_members(self):
        self.pool.pin("湖边","")
        self.assertEqual(qqpool.add_rooms("111111", "123457", "湖边"), (1, []))
        with self.scope(self.key):
            self.assertIsNone(pool.allocate(1))
        self.assertEqual(qqpool.rename_set("111111", "湖边", "远山"), "")
        self.assertEqual(self.pool.assignments()[0], {"远山": ""})
        with self.scope(self.key):
            self.assertIsNone(pool.allocate(1))
        self.assertTrue(pool.allocate(1))

    def test_reject_keeps_set_locked_until_clean(self):
        with self.scope(self.key):
            taken = pool.allocate(1)
            pool.reject(taken["id"], 1)
        self.assertEqual(pool.get(1)["state"], "cleaning")
        self.assertTrue(qqpool.join_set("111111", "123456", "其他"))
        self.assertIsNone(pool.allocate(1))

    def test_shared_limit_at_actual_send(self):
        import asyncio
        from types import SimpleNamespace
        from unittest.mock import AsyncMock
        from changri.core import qqmanager, roomnotify
        db.set_config("room_notify_max", "1")
        self.pool.pin("湖边", self.key)
        qqpool.add_rooms("111111", "123457", "山顶")
        with self.scope(self.key):
            self.assertEqual(pool.allocate(1)["real_gid"], "123456")
        self.assertEqual(pool.allocate(1)["real_gid"], "123457")
        link = SimpleNamespace(connected=True, send_group_text=AsyncMock())
        with patch.object(qqmanager, "_links", {("111111", 1): link}), patch.object(roomnotify, "_next_send", {}):
            with self.scope(self.key):
                self.assertEqual(asyncio.run(qqmanager.room_say("111111","123456","晚风",[])), "")
            self.assertTrue(asyncio.run(qqmanager.room_say("111111","123457","晴天",[])))
            self.assertTrue(asyncio.run(qqmanager.room_say("111111","123456","晴天",[])))
            link.send_group_text.assert_awaited_once_with("123456","晚风",[])
