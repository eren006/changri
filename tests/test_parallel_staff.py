import asyncio
import tempfile
import unittest
from importlib.util import find_spec
from pathlib import Path
from unittest.mock import patch

from tests import test_season_e2e as rig
from changri.core import admins, announce, botconf, db, season, seasonstaff


@unittest.skipUnless(hasattr(db, "workspace_key") and find_spec("changri.core.seasonroute"), "需要季度分流")
class Staff(unittest.TestCase):
    def setUp(self):
        from changri.core import seasonstore
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        settings = patch.multiple(db, DB_PATH=root/"changri.db", BOTS_DIR=root/"bots", LEGACY_SINGLE=False,
                                  _default_bot=None, _inited=set())
        settings.start()
        self.addCleanup(settings.stop)
        db.init_db()
        self.assertTrue(botconf.add_account("111111", "a"*20)[0])
        db.init_db()
        self.bot = rig.FakeBot(rig.nonebot.get_adapter(rig.Adapter), "111111", rig.BotInfo(id="111111",token="",secret="x"*16))
        rig.nonebot.get_bots()["111111"] = self.bot
        self.addCleanup(rig.nonebot.get_bots().pop, "111111")
        self.key = seasonstore.create_store()
        self.addCleanup(seasonstaff._previews.clear)
        for name, scope in (("春日", seasonstore.original()), ("海边",seasonstore.use_store(self.key))):
            with scope:
                for who in ("甲","乙"):
                    admins.claim(admins.make_code(), "111111", who)
                announce.set_backstage("111111", name+"后台")
                db.set_config("stage_group", "111111|" + name + "戏群")
                season.book(name, "2026-01-01","2026-01-20")
                season.start(name, now="2026-01-03")
                db.set_config("game_day","2")

    def say(self, text, group="春日后台", who="甲"):
        from changri.core import seasonroute
        ev = rig.GroupMessageCreateEvent.model_validate({
            "id": f"ev{len(rig.SENT)}", "content":" "+text, "timestamp":"2026-11-13T00:00:00+08:00",
            "author":{"id":who,"member_openid":who,"union_openid":who,"bot":False},
            "group_id":group,"group_openid":group})
        before = len(rig.SENT)
        asyncio.run(seasonroute.dispatch_group(group,text,[self.key],lambda: rig.handle_event(self.bot, ev)))
        return "".join(str(x) for x in rig.SENT[before:])

    def test_staff_and_name(self):
        self.say("结束季度 春日", "春日戏群")
        self.say("结束季度 春日", who="玩家")
        self.say("结束季度 海边")
        self.say("结束季度")
        self.assertTrue(season.running())
        self.say("设置天数 海边 5")
        self.say("设置天数 5")
        self.assertEqual(season.current_day(),2)
        self.assertIn("春日",self.say("设置天数 春日 5"))
        self.assertEqual(season.current_day(),5)
        self.say("关闭自动天数 春日")
        self.assertEqual(db.get_config("auto_day"),"0")
        self.say("开启自动天数 海边")
        self.assertEqual(db.get_config("auto_day"),"0")

    def test_preview_cannot_move_or_replay(self):
        from changri.core import seasonstore
        self.assertIn("已结束",self.say("结束季度 春日"))
        self.assertIn("已结束",self.say("结束季度 海边","海边后台"))
        self.say("收尾 春日 确认")
        self.assertEqual(season.phase(),"ended")
        self.assertIn("收尾 春日 确认",self.say("收尾"))
        self.say("收尾 春日 确认",who="乙")
        self.say("收尾 海边 确认","海边后台")
        self.assertEqual(season.phase(),"ended")
        self.say("收尾")
        with patch.object(seasonstaff,"monotonic", return_value=1e18):
            self.say("收尾 春日 确认")
        self.assertEqual(season.phase(),"ended")
        self.say("收尾")
        self.assertIn("已收尾",self.say("收尾 春日 确认"))
        self.assertEqual(season.phase(),"none")
        self.assertNotIn("已收尾",self.say("收尾 春日 确认"))
        with seasonstore.use_store(self.key):
            self.assertEqual(season.phase(),"ended")
