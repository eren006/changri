import asyncio
import os
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

os.environ["QQ_BOTS"] = "[]"
from changri.core import botconf, db, roomnotify, seasonwork, msgmon, rooms


@unittest.skipUnless(hasattr(db, "workspace_key"), "需要季度独立存储")
class ParallelWork(unittest.TestCase):
    def setUp(self):
        from changri.core import seasonstore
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
        self.second = seasonstore.create_store()

    def test_timer_and_same_id(self):
        seen = []

        @db.per_bot
        async def job():
            seen.append(seasonwork.current_key())
            db.set_config("game_day", "3" if seasonwork.current_key() else "8")
            rooms._missed[(seasonwork.key(), 1)] = seasonwork.key()

        asyncio.run(job())
        self.assertEqual(seen, ["", self.second])
        self.assertEqual(db.get_config("game_day"), "8")
        with seasonwork.scope(self.second):
            self.assertEqual(db.get_config("game_day"), "3")
            self.assertEqual(rooms.pop_missed(1), "111111:" + self.second)
        self.assertEqual(rooms.pop_missed(1), "111111")

    def test_budget_is_atomic_and_survives_restart(self):
        db.set_config("room_notify_max", "5")
        def reserve(k):
            with seasonwork.scope(k):
                return roomnotify.reserve(3)
        with ThreadPoolExecutor(2) as workers:
            self.assertEqual(sum(workers.map(reserve, ["", self.second])), 1)
        db._inited.clear()
        db.init_db()
        with seasonwork.scope(self.second):
            self.assertEqual(len(roomnotify._recent()), 3)
            self.assertTrue(roomnotify.reserve(2))
        self.assertFalse(roomnotify.reserve(1))
