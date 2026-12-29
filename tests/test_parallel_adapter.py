"""走生产环境的处理入口和 QQ 适配器，截住最后一步网络发送。"""
import asyncio
from importlib.util import find_spec
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch


@unittest.skipUnless(all(find_spec("changri.core."+m) for m in
                         ("seasonstore","seasonroute","seasonstaff","seasonplayer","seasonpool","seasonwork")),
                     "需要完整季度保护")
class Adapter(unittest.TestCase):
    def test_two_backstages(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, CHANGRI_HOME=tmp, QQ_BOTS="[]", ADMIN_PASSWORD=""):
            os.environ.pop("CHANGRI_DB_PATH", None)
            from changri.core import db
            with patch.multiple(db, DB_PATH=Path(tmp)/"changri.db", BOTS_DIR=Path(tmp)/"bots", LEGACY_SINGLE=False,
                                _default_bot=None, _inited=set()):
                from changri import app
                from changri.core import admins, botconf, season, seasonstore, seasonplayer, roles
                from nonebot.adapters.qq import GroupMessageCreateEvent
                from nonebot.adapters.qq.config import BotInfo
                bid = "111111"
                self.assertTrue(botconf.add_account(bid, "a"*20)[0])
                db.init_db()
                key = seasonstore.create_store()
                bot = app._QQBot(app.nonebot.get_adapter(app.QQAdapter),bid,BotInfo(id=bid,token="",secret="x"*16))
                sent = []

                async def local(self, group_openid, message, **kw):
                    sent.append((db.workspace_key(), group_openid, str(message)))

                async def no_network(*args, **kwargs):
                    raise AssertionError("不能连接真实账号")

                async def say(group, text, who="管理", union="管理"):
                    before = len(sent)
                    event = GroupMessageCreateEvent.model_validate({
                        "id": "m"+str(len(sent)), "content": " "+text, "timestamp":"2026-12-28T00:00:00+08:00",
                        "author":{"id":who,"member_openid":who,"union_openid":union,"bot":False},
                        "group_id":group,"group_openid":group})
                    await bot.handle_event(event)
                    return "".join(msg for _,_,msg in sent[before:])

                async def scenario():
                    for name, scope in (("春日",seasonstore.original()),("海边",seasonstore.use_store(key))):
                        with scope:
                            admins.claim(admins.make_code(), bid, "管理")
                            self.assertTrue(season.book(name,"2026-12-01","2026-12-30")[0])
                            db.set_config("season_save_reminder","0")
                        self.assertIn(name,await say(name+"后台", "设为后台群 "+name))
                        self.assertIn(name,await say(name+"后台", "开始季度 "+name))
                    await say("春日个人群","创建新角色 小林\n季度：春日","甲","玩家")
                    self.assertEqual(season.role_count(),1)
                    denied = await say("海边个人群","创建新角色 小林\n季度：海边","乙","玩家")
                    self.assertIn(seasonplayer.BUSY,denied)
                    with seasonstore.use_store(key):
                        self.assertEqual(season.role_count(),0)
                    await say("春日后台","结束季度 海边")
                    self.assertIsNotNone(season.running())
                    self.assertIn("已结束",await say("春日后台","结束季度 春日"))
                    self.assertIn("确认",await say("春日后台","收尾"))
                    self.assertIn("已收尾",await say("春日后台","收尾 春日 确认"))
                    self.assertIsNone(roles.get_role_by_name("小林"))
                    await say("海边个人群","创建新角色 小林\n季度：海边","乙","玩家")
                    with seasonstore.use_store(key):
                        self.assertEqual(season.role_count(),1)
                        self.assertEqual(season.running()["name"],"海边")
                    for workspace, group, msg in sent:
                        if group == "海边后台":
                            self.assertEqual(workspace, bid+":"+key)
                        if group == "春日后台":
                            self.assertEqual(workspace,bid)

                with patch.object(app,"_original_group_send",local), patch.object(bot,"call_api",no_network), \
                        patch.dict(app.nonebot.get_bots(),{bid:bot}):
                    asyncio.run(scenario())
