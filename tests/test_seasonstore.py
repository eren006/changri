"""原季度升级不搬数据。只用测试进程的临时目录。"""
import asyncio
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ["QQ_BOTS"] = "[]"

from changri.core import botconf, db, phonecodes, roles, season, seasonstore


class SeasonStoreTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        overrides = patch.multiple(db, DB_PATH=root / "changri.db", BOTS_DIR=root / "bots",
                                   LEGACY_SINGLE=False, _inited=set(), _default_bot=None)
        overrides.start()
        self.addCleanup(overrides.stop)
        db.init_db()
        self.assertTrue(botconf.add_account("111111", "a" * 20)[0])
        self.assertTrue(botconf.add_account("222222", "b" * 20)[0])
        db.init_db()

    def snapshot(self):
        with db.get_conn() as c:
            self.assertEqual(c.execute("PRAGMA integrity_check").fetchone()[0], "ok")
            self.assertEqual(c.execute("PRAGMA foreign_key_check").fetchall(), [])
            return list(c.iterdump())

    def seed(self):
        with db.get_conn() as c:
            c.executescript("""
                INSERT INTO seasons(id,name,start_date,end_date,status) VALUES
                  (3,'往季','2025-01-01','2025-01-10','ended'),
                  (7,'春日','2026-01-01','2026-01-20','running'),
                  (9,'冬日','2027-01-01','2027-01-20','booked');
                INSERT INTO season_archives(season_id,created_ts) VALUES(3,1);
                INSERT INTO pool_groups(bot_id,group_openid,state,room_id,added_ts)
                    VALUES('111111','qq:123456','occupied',1,1);
            """)
        self.assertTrue(roles.create_role("林夏", "111111", "群甲", "玩家甲")[0])
        self.assertTrue(roles.create_role("沈月", "111111", "群乙", "玩家乙")[0])
        with db.get_conn() as c:
            c.executescript("""
                INSERT INTO rooms(kind,creator_id,day,pool_id,created_ts) VALUES('约会',1,8,1,1);
                INSERT INTO rooms(kind,creator_id,day,created_ts) VALUES('电话',2,8,1);
                INSERT INTO messages(kind,from_role_id,to_role_id,content,created_ts)
                    VALUES('sms',1,2,'明天见',1);
                INSERT INTO rpg_items(code,name,created_ts) VALUES('TEST','贝壳',1);
                INSERT INTO rpg_inventory(role_id,item_code,count) VALUES(1,'TEST',5);
            """)
        db.set_config("game_day", "8")
        db.set_config("alarm_last:1", "2026-01-09")
        db.set_config("season_wiped", "1")
        return phonecodes.code_for_role(1)

    def test_restart_preserves_every_table_and_original_calls(self):
        code = self.seed()
        before = self.snapshot()
        for _ in range(2):
            db._inited.clear()
            db.init_db()
            self.assertEqual(seasonstore.original_season_id(), 7)
            self.assertEqual(season.running()["name"], "春日")
            self.assertEqual(season.current_day(), 8)
            self.assertEqual(phonecodes.code_for_role(1), code)
            self.assertEqual(roles.find_role_for_sender("111111", "群甲", "玩家甲")["name"], "林夏")
            self.assertEqual(before, self.snapshot())
        self.assertFalse((db.workspace_path("111111").parent / "seasons").exists())

    def test_pending_cleanup_and_ambiguous_records(self):
        self.assertIsNone(seasonstore.original_season_id())
        self.seed()
        with db.get_conn() as c:
            c.execute("UPDATE seasons SET status='ended',ended_ts=99 WHERE id=7")
        self.assertIsNone(seasonstore.original_season_id())
        db.set_config("season_wiped", "0")
        self.assertEqual(seasonstore.original_season_id(), 7)
        with db.get_conn() as c:
            c.execute("UPDATE seasons SET status='running' WHERE id IN (7,9)")
        before = self.snapshot()
        with self.assertRaises(ValueError):
            seasonstore.original_season_id()
        self.assertEqual(before, self.snapshot())

    def test_independent_players_and_cleanup(self):
        self.seed()
        before = self.snapshot()
        key = seasonstore.create_store()
        with seasonstore.use_store(key):
            self.assertIsNone(season.running())
            with db.get_conn() as c:
                c.execute("INSERT INTO seasons(name,start_date,end_date) VALUES('海边','2026-01-01','2026-01-20')")
            self.assertTrue(season.start("海边", now="2026-01-01")[0])
            # 模拟升级前已存在的同名同人旧档，不能通过新注册入口造重复玩家。
            with db.get_conn() as c:
                c.execute("INSERT INTO roles(name,member_openid,created_ts) VALUES('林夏','玩家甲',1)")
                c.execute("INSERT INTO role_groups(role_id,bot_id,group_openid,member_openid,kind,created_ts) "
                          "VALUES(1,'111111','群丙','玩家甲','main',1)")
            db.set_config("game_day", "2")
            with db.get_conn() as c:
                for table in ("messages", "rooms", "rpg_inventory", "pool_groups", "phone_codes"):
                    self.assertEqual(c.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0], 0)
        with seasonstore.use_store(key):
            self.assertEqual(season.current_day(), 2)
            self.assertEqual(season.running()["name"], "海边")
            self.assertTrue(season.end()[0])
            season.wipe()
            self.assertEqual(season.role_count(), 0)
        self.assertEqual(before, self.snapshot())

    def test_tasks_and_missing_store_do_not_fall_back(self):
        self.seed()
        key = seasonstore.create_store()

        async def read_day():
            await asyncio.sleep(0)
            return season.current_day()

        async def both():
            first = asyncio.create_task(read_day())
            with seasonstore.use_store(key):
                db.set_config("game_day", "2")
                second = asyncio.create_task(read_day())
            return await asyncio.gather(first, second)

        self.assertEqual(asyncio.run(both()), [8, 2])
        with db.use_bot("222222"), self.assertRaises(FileNotFoundError):
            with seasonstore.use_store(key):
                self.fail()
        with self.assertRaises(ValueError):
            with seasonstore.use_store("../"):
                self.fail()
        with self.assertRaises(RuntimeError):
            with seasonstore.use_store(key), db.use_bot("222222"):
                db.get_conn()
        self.assertEqual(season.current_day(), 8)

    def test_failed_creation_leaves_original_intact(self):
        self.seed()
        before = self.snapshot()
        with patch.object(db, "migrate", side_effect=OSError("空间不足")), self.assertRaises(OSError):
            seasonstore.create_store()
        self.assertEqual(list((db.workspace_path("111111").parent / "seasons").iterdir()), [])
        self.assertEqual(before, self.snapshot())

    def test_prep_and_bookings_do_not_change_on_upgrade(self):
        self.seed()
        db.set_config("game_day", "")
        before = self.snapshot()
        db._inited.clear()
        db.init_db()
        self.assertEqual(seasonstore.original_season_id(), 7)
        self.assertEqual(season.phase(), "prep")
        self.assertEqual([r["name"] for r in season.booked()], ["冬日"])
        self.assertEqual(before, self.snapshot())

    def test_cached_settings_follow_current_season(self):
        from changri.core import terms
        terms.forget()
        self.addCleanup(terms.forget)
        db.set_config(terms.KEY + "约会", "春游")
        key = seasonstore.create_store()
        self.assertEqual(seasonstore.list_keys(), [key])
        with seasonstore.use_store(key):
            db.set_config(terms.KEY + "约会", "看海")
            self.assertEqual(terms.custom()["约会"], "看海")
            with seasonstore.original():
                self.assertEqual(terms.custom()["约会"], "春游")
            self.assertEqual(terms.custom()["约会"], "看海")

    def test_restart_upgrades_extra_and_stops_on_missing_file(self):
        self.seed()
        key = seasonstore.create_store()
        path = seasonstore._path(key)
        with patch.object(db, "migrate", wraps=db.migrate) as migrate:
            db.init_db()
            self.assertIn(path, [call.args[0] for call in migrate.call_args_list])
        path.rename(path.with_suffix(".saved"))
        with self.assertRaises(FileNotFoundError):
            db.init_db()
        self.assertFalse(path.exists())
        self.assertEqual(season.current_day(), 8)
