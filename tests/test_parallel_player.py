import os
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

os.environ["QQ_BOTS"] = "[]"
from changri.core import db, botconf, admins, roles, season, extra_accounts, seasonplayer


@unittest.skipUnless(hasattr(db, "workspace_key"), "需要季度存储")
class Player(unittest.TestCase):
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
        self.key = seasonstore.create_store()
        self.second = lambda: seasonstore.use_store(self.key)
        for name, ctx in (("春日", seasonstore.original()),("海边", self.second())):
            with ctx:
                season.book(name,"2026-01-01","2026-01-20")
                self.assertTrue(season.start(name,now="2026-01-03")[0])
                admins.claim(admins.make_code(),"111111","管理")

    def add(self, member="甲"):
        return roles.create_role("小林", "111111", "群"+member, member)

    def test_until_wiped(self):
        self.assertTrue(self.add("管理")[0])
        with self.second():
            self.assertEqual(self.add("管理"), (False, seasonplayer.BUSY))
        self.assertTrue(season.end()[0])
        db.init_db()
        with self.second():
            self.assertFalse(self.add("管理")[0])
        season.wipe()
        with self.second():
            self.assertTrue(self.add("管理")[0])

    def test_alias_bind_extra_and_claim(self):
        self.assertTrue(self.add()[0])
        self.assertEqual(roles.bind_qq(1,"123456"),"")
        with self.second():
            self.assertTrue(self.add("乙")[0])
            self.assertEqual(roles.bind_qq(1,"123456",force=True),seasonplayer.BUSY)
            code = extra_accounts.make_code(1)
            self.assertFalse(extra_accounts.use_code(code,"123456","111111","丙")[0])
            self.assertFalse(extra_accounts.use_code(code,"654321","111111","甲")[0])
            self.assertTrue(extra_accounts.use_code(code,"654321","111111","丙")[0])
            code = roles.make_player_code(1)
            self.assertFalse(roles.consume_bind_code(code,"111111","新群","甲")[0])
            self.assertEqual(roles.code_role(code),1)
        self.assertFalse(roles.create_role("另一人","111111","新群","丙")[0])
        self.assertEqual(roles.bind_qq(1,"654321"),seasonplayer.BUSY)

    def test_different_group_ids_same_account(self):
        for member, second in (("甲",False), ("乙",True)):
            t = seasonplayer.identity.set((member,"同一个账号"))
            try:
                if second:
                    with self.second():
                        self.assertFalse(self.add(member)[0])
                else:
                    self.assertTrue(self.add(member)[0])
            finally:
                seasonplayer.identity.reset(t)

    def test_racing(self):
        from changri.core import seasonstore
        def create(extra):
            with self.second() if extra else seasonstore.original():
                return self.add()[0]
        with ThreadPoolExecutor(2) as workers:
            self.assertEqual(sum(workers.map(create,(False,True))),1)

    def test_delete_does_not_shortcut_cleanup(self):
        self.assertTrue(self.add()[0])
        self.assertEqual(roles.bind_qq(1,"123456"),"")
        self.assertTrue(roles.unbind_qq("123456"))
        roles.delete_role(1)
        with self.second():
            self.assertFalse(self.add()[0])
            self.assertTrue(self.add("乙")[0])
            self.assertEqual(roles.bind_qq(1,"123456"),seasonplayer.BUSY)
        season.end()
        season.wipe()
        with self.second():
            self.assertEqual(roles.bind_qq(1,"123456"),"")
