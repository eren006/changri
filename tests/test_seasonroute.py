import asyncio
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ["QQ_BOTS"] = "[]"

from changri.core import db

from changri.core.seasonroute import Candidate, choose


class GroupRoutingTests(unittest.TestCase):
    def setUp(self):
        self.spring = Candidate("", "春日", False, False)
        self.sea = Candidate("second", "海边 假期", False, False)
        self.new = [self.spring, self.sea]

    def test_single_season_keeps_original_usage(self):
        for text in ("设为后台群", "设为公告群", "设为戏群", "设为水群", "背包"):
            self.assertEqual(choose(text, [self.spring]), "")

    def test_new_group_requires_a_unique_name(self):
        for cmd in ("设为后台群", "设为公告群", "设为戏群", "设为水群", "/设后台群", "。设水群"):
            self.assertIsNone(choose(cmd, self.new))
            self.assertEqual(choose(cmd + " 海边 假期", self.new), "second")
            self.assertEqual(choose(cmd + " 春日", self.new), "")
        self.assertIsNone(choose("设为后台群 春", self.new))
        self.assertIsNone(choose("设为后台群 春日", [self.spring, Candidate("x", "春日", False, False)]))
        self.assertIsNone(choose("背包", self.new))
        self.assertEqual(choose("创建新角色 小林\n季度：海边 假期", self.new), "second")
        self.assertEqual(choose("设为备用群 123456\n季度：春日", self.new), "")
        self.assertIsNone(choose("结束季度 春日", self.new))

    def test_owner_wins_and_conflicts_stop(self):
        here = Candidate("second", "海边", True, False)
        for text in ("背包", "短信", "设为后台群", "取消后台群"):
            self.assertEqual(choose(text, [self.spring, here]), "second")
        self.assertIsNone(choose("设为后台群 春日", [self.spring, here]))
        self.assertIsNone(choose("结束季度 春日", [self.spring, here]))
        self.assertIsNone(choose("创建新角色 甲\n季度：春日", [self.spring, here]))
        self.assertIsNone(choose("背包", [Candidate("", "春日", True, False), here]))

    def test_bind_code_is_not_an_identity_fallback(self):
        valid = Candidate("second", "海边", False, True)
        for cmd in ("认群 123456", "/认管理员 123456"):
            self.assertEqual(choose(cmd, [self.spring, valid]), "second")
            self.assertIsNone(choose(cmd, [Candidate("", "春日", False, True), valid]))
            self.assertIsNone(choose(cmd, [Candidate("", "春日", True, False), valid]))

    @unittest.skipUnless(hasattr(db, "workspace_key"), "需要季度独立存储")
    def test_concurrent_claim_and_same_player(self):
        from changri.core import announce, botconf, roles, seasonroute, seasonstore
        with tempfile.TemporaryDirectory() as folder, patch.multiple(
                db, DB_PATH=Path(folder) / "changri.db", BOTS_DIR=Path(folder) / "bots",
                LEGACY_SINGLE=False, _inited=set(), _default_bot=None):
            db.init_db()
            self.assertTrue(botconf.add_account("111111", "a" * 20)[0])
            db.init_db()
            with db.use_bot("111111"):
                key = seasonstore.create_store()
                for name, scope in (("春日", seasonstore.original()), ("海边", seasonstore.use_store(key))):
                    with scope, db.get_conn() as c:
                        c.execute("INSERT INTO seasons(name,start_date,end_date,status) VALUES(?,?,?,'running')",
                                  (name, "2026-01-01", "2026-01-20"))
                    with seasonstore.use_store(key) if name == "海边" else seasonstore.original():
                        # 历史重复记录仍应按个人群隔离，不从注册入口创建。
                        with db.get_conn() as c:
                            c.execute("INSERT INTO roles(name,member_openid,created_ts) VALUES(?,'同一玩家',1)",(name,))
                            c.execute("INSERT INTO role_groups(role_id,bot_id,group_openid,member_openid,kind,created_ts) "
                                      "VALUES(1,'111111',?,'同一玩家','main',1)", (name+"个人群",))

                async def claim():
                    await asyncio.sleep(0)
                    announce.set_backstage("111111", "同一群")

                async def race():
                    return await asyncio.gather(*(seasonroute.dispatch_group(
                        "同一群", "设为后台群 " + name, [key], claim) for name in ("春日", "海边")))

                self.assertEqual(sum(asyncio.run(race())), 1)
                self.assertEqual(seasonroute.resolve("春日个人群", "背包", [key]), "")
                self.assertEqual(seasonroute.resolve("海边个人群", "背包", [key]), key)
                self.assertIsNone(seasonroute.resolve("陌生群", "背包", [key]))
                self.assertIsNone(seasonroute.resolve("", "背包", [key]))
                owner = seasonroute.resolve("同一群", "查看季度", [key])
                self.assertIn(owner, ("", key))
                with seasonstore.use_store(key):
                    self.assertEqual(bool(announce.get_backstage()), owner == key)
                self.assertEqual(bool(announce.get_backstage()), owner == "")

    @unittest.skipUnless(hasattr(db, "workspace_key"), "需要季度独立存储")
    def test_both_inputs_stop_on_conflict(self):
        from changri.core import botconf, qqmanager, qqpool, seasonroute, seasonstore
        from changri.core.qqlink import GroupMsg
        with tempfile.TemporaryDirectory() as folder, patch.multiple(
                db, DB_PATH=Path(folder) / "changri.db", BOTS_DIR=Path(folder) / "bots",
                LEGACY_SINGLE=False, _inited=set(), _default_bot=None):
            db.init_db()
            self.assertTrue(botconf.add_account("111111", "a" * 20)[0])
            db.init_db()
            with db.use_bot("111111"):
                key = seasonstore.create_store()
                with seasonstore.use_store(key), db.get_conn() as c:
                    c.execute("INSERT INTO qq_groups(gid,group_openid,created_ts) VALUES('123456','海边群',1)")
                self.assertEqual(seasonroute.resolve("海边群", "背包", [key]), key)
                self.assertFalse(seasonroute.matches_current("123456", small=True))
                heard = []
                message = GroupMsg("小号", "123456", "玩家", "昵称", "背包", 1, "消息")
                listen = qqmanager._make_handler("111111")
                with patch.object(qqmanager, "_listeners", [lambda *_: heard.append(db.workspace_key())]):
                    asyncio.run(listen(message))
                    self.assertEqual(heard, ["111111:" + key])
                    with db.get_conn() as c:
                        c.execute("INSERT INTO qq_groups(gid,created_ts) VALUES('123456',1)")
                        c.execute("INSERT INTO qq_groups(gid,group_openid,created_ts) VALUES('987654','正常群',1)")
                    asyncio.run(listen(message))
                    self.assertEqual(len(heard), 1)
                    self.assertIsNone(seasonroute.resolve("海边群", "背包", [key]))
                    self.assertEqual(seasonroute.resolve("正常群", "背包", [key]), "")
                    self.assertEqual(qqpool.note_heard("123456", "背包"), "")
                    self.assertEqual(qqpool.note_official("陌生群", "背包"), "")
                    with seasonstore.use_store(key):
                        self.assertFalse(seasonroute.matches_current("海边群", small=False))
                        self.assertFalse(seasonroute.matches_current("123456", small=True))
                        self.assertIn("核对群号", asyncio.run(qqmanager.room_say("111111", "123456", "提醒", [])))

    @unittest.skipUnless(hasattr(db, "workspace_key"), "需要季度独立存储")
    def test_origin_survives_restart_and_blocks_stale_sender(self):
        from changri.core import botconf, messaging, roles, seasonroute, seasonstore, undelivered
        with tempfile.TemporaryDirectory() as folder, patch.multiple(
                db, DB_PATH=Path(folder) / "changri.db", BOTS_DIR=Path(folder) / "bots",
                LEGACY_SINGLE=False, _inited=set(), _default_bot=None):
            db.init_db()
            self.assertTrue(botconf.add_account("111111", "a" * 20)[0])
            db.init_db()
            with db.use_bot("111111"):
                self.assertTrue(roles.create_role("小禾", "111111", "春日个人群", "同一玩家")[0])
                original = messaging.queue_message("sms", 1, 1, "", "老短信")
                key = seasonstore.create_store()
                with seasonstore.use_store(key):
                    with db.get_conn() as c:
                        c.execute("INSERT INTO seasons(name,start_date,end_date,status) VALUES('海边','2026-01-01','2026-01-20','running')")
                    self.assertTrue(roles.create_role("小禾", "111111", "海边个人群", "另一玩家")[0])
                    mid = messaging.queue_message("sms", 1, 1, "", "新短信")
                    self.assertEqual(mid, original)
                    from changri.core import outbound
                    from unittest.mock import Mock, AsyncMock
                    bot = Mock(self_id="111111", send_to_group=AsyncMock())
                    async def verify_queue():
                        await outbound.official(bot, group_openid="海边个人群", message="对")
                        with self.assertRaises(RuntimeError):
                            await outbound.official(bot, group_openid="春日个人群", message="错")
                        bot.send_to_group.assert_awaited_once()
                    asyncio.run(verify_queue())
                    undelivered.save(1, "邀约")
                    origin = seasonroute.message_origin()
                    self.assertEqual(origin.season_id, 1)
                    seasonroute.check_send(origin, "111111", "海边个人群")
                    with self.assertRaises(RuntimeError):
                        seasonroute.check_send(origin, "111111", "春日个人群")
                    with db.get_conn() as c:
                        c.execute("UPDATE seasons SET name='改名' WHERE id=1")
                db._inited.clear()
                db.init_db()
                with self.assertRaises(RuntimeError):
                    seasonroute.check_send(origin, "111111", "春日个人群")
                with db.get_conn() as c:
                    self.assertTrue(seasonroute.can_deliver(c, original, notice=False))
                with seasonstore.use_store(key):
                    with db.get_conn() as c:
                        self.assertTrue(seasonroute.can_deliver(c, mid, notice=False))
                        self.assertTrue(seasonroute.can_deliver(c, 1, notice=True))
                        c.execute("UPDATE seasons SET status='ended'")
                        c.execute("INSERT INTO seasons(name,start_date,end_date,status) VALUES('下一季','2026-02-01','2026-02-20','running')")
                    with db.get_conn() as c:
                        self.assertFalse(seasonroute.can_deliver(c, mid, notice=False))
                        self.assertFalse(seasonroute.can_deliver(c, 1, notice=True))
                    with self.assertRaises(RuntimeError):
                        seasonroute.check_send(origin, "111111", "海边个人群")

    def test_upgrade_from_previous_schema_preserves_running_data(self):
        import sqlite3
        from contextlib import closing
        from changri.storage import migrate as migrations

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "changri.db"
            previous = [(n, f) for n, f in migrations.available() if n <= 65]
            with patch.object(migrations, "available", return_value=previous):
                self.assertEqual(migrations.migrate(path), 65)
            with closing(sqlite3.connect(path)) as c:
                c.executescript("""
                    INSERT INTO seasons(id,name,start_date,end_date,status)
                        VALUES(4,'春日','2026-01-01','2026-01-20','running');
                    INSERT INTO config(key,value) VALUES('game_day','8'),('backstage_group','111111|原后台');
                    INSERT INTO roles(name,member_openid,created_ts) VALUES('小禾','甲',1),('林夏','乙',2);
                    INSERT INTO messages(kind,from_role_id,to_role_id,content,created_ts)
                        VALUES('sms',1,2,'升级前待发送',1);
                    INSERT INTO rooms(kind,creator_id,day,created_ts) VALUES('电话',1,8,1);
                    INSERT INTO waiting_notices(role_id,text,created_ts) VALUES(2,'邀请',1);
                    INSERT INTO phone_codes(role_id,code,created_ts) VALUES(1,'OLDPHONE',1);
                """)
                tables = [r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")]
                before = {t: c.execute(f'SELECT * FROM "{t}"').fetchall() for t in tables}
            for _ in range(2):
                migrations.migrate(path)
                with closing(sqlite3.connect(path)) as c:
                    self.assertEqual(c.execute("SELECT COUNT(*) FROM delivery_origin").fetchone()[0], 0)
                    self.assertEqual(c.execute("PRAGMA foreign_key_check").fetchall(), [])
                    for t, rows in before.items():
                        self.assertEqual(c.execute(f'SELECT * FROM "{t}"').fetchall(), rows, t)
