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
                db.init_db()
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

    def test_new_role_in_a_new_group(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, CHANGRI_HOME=tmp, QQ_BOTS="[]", ADMIN_PASSWORD=""):
            os.environ.pop("CHANGRI_DB_PATH", None)
            from changri.core import admins, announce, db
            with patch.multiple(db, DB_PATH=Path(tmp)/"changri.db", BOTS_DIR=Path(tmp)/"bots", LEGACY_SINGLE=False,
                                _default_bot=None, _inited=set()):
                from changri import app
                from changri.core import botconf, pool, season, seasonroute, seasonstore, seasonplayer, roles
                from nonebot.adapters.qq import GroupMessageCreateEvent
                from nonebot.adapters.qq.config import BotInfo
                bid = "111111"
                db.init_db()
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
                    def names():
                        with seasonstore.use_store(key):
                            return [r[0] for r in db.get_conn().execute("SELECT name FROM roles")]
                    with seasonstore.use_store(key):
                        self.assertTrue(season.book("蓝色大门","2099-01-01","2099-01-03")[0])
                    self.assertIn("「蓝色大门」还没开始",await say("甲群","创建新角色 郑伊","甲","甲"))
                    with seasonstore.use_store(key):
                        self.assertTrue(season.start("蓝色大门")[0])
                    # 只有一个季度在进行：玩家怎么写都能建成
                    for i, text in enumerate(("创建新角色 郑伊{}", "创建新角色 郑伊{} 蓝色大门", "创建新角色 蓝色大门 郑伊{}",
                                              "创建新角色 郑伊{}\n季度：蓝色大门", "蓝色大门创建新角色 郑伊{}", "蓝色大门 创建新角色 郑伊{}")):
                        self.assertIn("来了",await say(f"群{i}",text.format(i),f"人{i}",f"人{i}"),text)
                    self.assertEqual(sorted(names()),["郑伊0","郑伊1","郑伊2","郑伊3","郑伊4","郑伊5"])
                    self.assertEqual(season.role_count(),0)
                    # 没建成时，新群里也要看得到原因
                    self.assertIn("已经有人用了",await say("乙群","创建新角色 郑伊0","乙","乙"))
                    self.assertIn("没写角色名字",await say("乙群","创建新角色 蓝色大门","乙","乙"))
                    self.assertIn("没有叫「蓝门」的季度",await say("新群","创建新角色 小周\n季度：蓝门","乙","乙"))
                    self.assertIn("管理员",await say("乙群","设为公告群","乙","乙"))
                    self.assertEqual("",await say("新群","今天去创建新角色 吧","乙","乙"))
                    self.assertEqual("",await say("新群","背包","乙","乙"))
                    self.assertIn("后台群",await say("新群","结束季度 蓝色大门","乙","乙"))
                    # 不要默认季度：另一季只是预订，也一定要写
                    self.assertTrue(season.book("初雪","2099-02-01","2099-02-03")[0])
                    hint = await say("新群","创建新角色 小周","乙","乙")
                    self.assertIn("创建新角色 小周 蓝色大门",hint)
                    self.assertIn("「初雪」还没开始",hint)
                    self.assertIn("「初雪」还没开始",await say("新群","创建新角色 小周 初雪","乙","乙"))
                    self.assertIn("创建新角色 小周 蓝色大门",await say("群0","创建新角色 小周","人0","人0"))      # 群已经归了蓝色大门也要写
                    self.assertIn("设为公告群 初雪",await say("新群","设为公告群","乙","乙"))
                    self.assertTrue(season.book("晚秋","2099-03-01","2099-03-03")[0])       # 同一份数据里有两个预订
                    self.assertIn("只有管理员",await say("晚秋群","设为公告群 晚秋","乙","乙"))
                    for row in season.booked():
                        season.delete_booking(row["id"])
                    # 两个季度都在进行：不猜，给出能照抄的写法
                    admins.claim(admins.make_code(), bid, "管理")
                    self.assertTrue(season.book("春日","2099-01-01","2099-01-03")[0])
                    self.assertTrue(season.start("春日")[0])
                    hint = await say("新群","创建新角色 小周","乙","乙")
                    self.assertIn("创建新角色 小周 春日",hint)
                    self.assertIn("来了",await say("戊群","春日创建新角色 小钱","己","己"))
                    self.assertIn("蓝色大门",hint)
                    self.assertIn("设为公告群 春日",await say("新群","设为公告群","乙","乙"))
                    self.assertIn("「蓝色大门」的个人群",await say("群0","创建新角色 小周\n季度：春日","乙","乙"))
                    self.assertIn("来了",await say("乙群","创建新角色 小周 春日","乙","乙"))
                    self.assertEqual(season.role_count(),2)
                    # 机器人在群里听过话的老群，能改给另一季用；没建成就还给原来那季
                    with seasonstore.use_store(key):
                        pool.note_group(bid,"老群")
                    self.assertEqual(seasonroute.resolve("老群","",[key]),key)
                    self.assertIn("已经有人用了",await say("老群","创建新角色 小周 春日","戊","戊"))
                    self.assertEqual(seasonroute.resolve("老群","",[key]),key)
                    self.assertIn("来了",await say("老群","创建新角色 小孙 春日","戊","戊"))
                    self.assertEqual(seasonroute.resolve("老群","",[key]),"")
                    # 设公告群：@ 写在后面、季度单独一行都认；机器人待过的群也能设；办不成时说清楚
                    for i, text in enumerate(("设为公告群 春日@平安顺风客服", "设为公告群\n季度：春日 @平安顺风客服", "设为公告群 春日")):
                        with seasonstore.use_store(key):
                            pool.note_group(bid,f"大群{i}")
                        self.assertIn("只有管理员",await say(f"大群{i}",text,"乙","乙"))
                        self.assertEqual(seasonroute.resolve(f"大群{i}","",[key]),key)
                        self.assertIn("设为「春日」的公告群",await say(f"大群{i}",text))
                        self.assertEqual(announce.get_announce(),(bid,f"大群{i}"))
                        self.assertIn("取消公告群 春日\n设为公告群 蓝色大门",await say(f"大群{i}","设为公告群 蓝色大门@平安顺风客服"))
                        self.assertIn("没有叫「蓝门」",await say(f"大群{i}","设为公告群 蓝门"))
                    with seasonstore.use_store(key):
                        pool.note_group(bid,"听过的群")
                        self.assertEqual(len(names()),6)
                    self.assertIn("要写明是哪一个",await say("听过的群","创建新角色 小李","庚","庚"))       # 不能替玩家猜成蓝色大门
                    self.assertIn("要写明是哪一个",await say("听过的群","设为公告群"))
                    self.assertIn("要写明是哪一个",await say("听过的群","设为备用群池"))
                    self.assertIn("「蓝色大门」的个人群",await say("群0","设为公告群 春日"))
                    with seasonstore.use_store(key):
                        code = admins.make_code()
                    pool.note_group(bid,"春日待过的群")
                    self.assertNotIn("没有认成",await say("春日待过的群","认管理员 "+code,"辛","辛"))      # 码认得出是哪一季
                    self.assertEqual(seasonroute.resolve("春日待过的群","",[key]),"")
                    self.assertIn("没有认成",await say("群0","认管理员 000000"),"码不对也要回")
                    self.assertIn("没有认成",await say("新群","认管理员 000000"))
                    self.assertIn("没有执行「开始季度」",await say("新群","开始季度 春日"))
                    with seasonstore.use_store(key):
                        admins.claim(admins.make_code(), bid, "管理")
                    # 设错季度：回执写明是哪一季、顶掉了哪个群；照提示发两条就能改过来
                    self.assertIn("设为「春日」的公告群",await say("春日真公告群","设为公告群 春日"))
                    wrong = await say("设错的群","设为公告群 春日")
                    self.assertIn("「春日」原来的公告群已经换成这里",wrong)
                    self.assertIn("设为公告群 春日",wrong)
                    hint = await say("设错的群","设为公告群 蓝色大门")
                    self.assertIn("取消公告群 春日\n设为公告群 蓝色大门",hint)
                    self.assertIn("「春日」现在没有公告群了",await say("设错的群","取消公告群 春日"))
                    self.assertIn("设为「蓝色大门」的公告群",await say("设错的群","设为公告群 蓝色大门"))
                    self.assertIn("设为「春日」的公告群",await say("春日真公告群","设为公告群 春日"))
                    # 群还属于已经结束的季度
                    season.end()
                    self.assertIn("已经结束的季度",await say("乙群","创建新角色 小吴","丙","丙"))
                    # 不要默认季度：春日结束了没收尾也算一个，不写季度名就不办
                    self.assertIn("创建新角色 小吴 蓝色大门",await say("丁群","创建新角色 小吴","丁","丁"))
                    self.assertIn("已经结束",await say("丁群","创建新角色 小吴 春日","丁","丁"))
                    self.assertIn("要写明是哪一个",await say("设错的群","设为公告群"))
                    self.assertIn("来了",await say("丁群","创建新角色 小吴 蓝色大门","丁","丁"))
                    self.assertIn("设为「春日」的水群",await say("水群","设为水群 春日"))
                    self.assertIn("小吴",names())

                with patch.object(app,"_original_group_send",local), patch.object(bot,"call_api",no_network), \
                        patch.dict(app.nonebot.get_bots(),{bid:bot}):
                    asyncio.run(scenario())

    def test_name_goes_last(self):
        """有好几个季度没收尾：管理季度的指令都把季度名写在最后；没写、写错、写了别的季度都不执行，回一句能照抄的。"""
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, CHANGRI_HOME=tmp, QQ_BOTS="[]", ADMIN_PASSWORD=""):
            os.environ.pop("CHANGRI_DB_PATH", None)
            from changri.core import admins, announce, db
            with patch.multiple(db, DB_PATH=Path(tmp)/"changri.db", BOTS_DIR=Path(tmp)/"bots", LEGACY_SINGLE=False,
                                _default_bot=None, _inited=set()):
                from changri import app
                from changri.core import botconf, npc, pool, season, seasonstore
                from nonebot.adapters.qq import GroupMessageCreateEvent
                from nonebot.adapters.qq.config import BotInfo
                bid = "111111"
                db.init_db()
                self.assertTrue(botconf.add_account(bid, "a"*20)[0])
                db.init_db()
                key = seasonstore.create_store()
                bot = app._QQBot(app.nonebot.get_adapter(app.QQAdapter),bid,BotInfo(id=bid,token="",secret="x"*16))
                sent = []

                async def local(self, group_openid, message, **kw):
                    sent.append(str(message))

                async def no_network(*args, **kwargs):
                    raise AssertionError("不能连接真实账号")

                async def say(group, text):
                    before = len(sent)
                    await bot.handle_event(GroupMessageCreateEvent.model_validate({
                        "id": "m"+str(len(sent)), "content": " "+text, "timestamp":"2026-12-28T00:00:00+08:00",
                        "author":{"id":"管理","member_openid":"管理","union_openid":"管理","bot":False},
                        "group_id":group,"group_openid":group}))
                    return "".join(sent[before:])

                async def scenario():
                    for name, scope in (("春日",seasonstore.original()),("海边",seasonstore.use_store(key))):
                        with scope:
                            admins.claim(admins.make_code(), bid, "管理")
                            self.assertTrue(season.book(name,"2026-12-01","2026-12-30")[0])
                            db.set_config("season_save_reminder","0")
                        self.assertIn(name,await say(name+"后台","设为后台群 "+name))
                    A, B = "春日后台", "海边后台"
                    self.assertIn("开始季度 春日",await say(A,"开始季度"))
                    self.assertIsNone(season.running())
                    self.assertIn("开始了",await say(A,"开始季度 春日@客服"))
                    self.assertIn("开始了",await say(B,"海边开始季度"))
                    # 没写、写错：不执行，照抄的那句内容要保留
                    for text, hint in (("设置天数 D3","设置天数 D3 春日"),("设置天数","设置天数 D3 春日"),("设置天数 D3 海鞭","设置天数 D3 春日"),
                                       ("修改档期 1201-1231 补戏0102","修改档期 1201-1231 补戏0102 春日"),("结束季度","结束季度 春日"),
                                       ("结束季度 春天","结束季度 春日"),("关闭自动天数","关闭自动天数 春日"),("取消后台群","取消后台群 春日"),
                                       ("创建NPC 阿姨","创建NPC 阿姨 春日"),("创建NPC 春日","创建NPC 春日 春日"),("删除NPC 阿姨 确认","删除NPC 阿姨 确认 春日")):
                        back = await say(A,text)
                        self.assertIn("没有执行",back,text)
                        self.assertIn("：\n"+hint+"\n",back,text)
                    self.assertIn("没有叫「海鞭」的季度（现在有：春日、海边）",await say(A,"设置天数 D3 海鞭"))
                    self.assertIn("请到它自己的后台群",await say(A,"设置天数 D3 海边"))
                    self.assertIn("请到它自己的后台群",await say(A,"海边设置天数 D3"))
                    self.assertEqual((season.current_day(),db.get_config("auto_day"),announce.get_backstage(),npc.names()),(0,"1",(bid,A),[]))
                    # 新写法、旧写法都能用
                    for day, text in ((3,"设置天数 D3 春日"),(4,"设置天数 春日 D4"),(5,"设置天数 D5\n季度：春日"),(6,"春日设置天数 D6"),(7,"设置天数 7 春日 @客服")):
                        self.assertIn("现在是",await say(A,text),text)
                        self.assertEqual(season.current_day(),day,text)
                    self.assertIn("✅",await say(A,"修改档期 1201-1231 补戏0102 春日"))
                    self.assertEqual(season.running()["supp_end"][5:],"01-02")
                    self.assertIn("已关闭",await say(A,"关闭自动天数 春日"))
                    self.assertIn("已创建",await say(A,"创建NPC 阿姨 春日"))
                    self.assertIn("删除NPC 阿姨 确认 春日",await say(A,"删除NPC 阿姨 春日"))
                    self.assertIn("已彻底删除",await say(A,"删除NPC 阿姨 确认 春日"))
                    # 机器人只是待过的群，不能建到原来的季度去
                    pool.note_group(bid,"旧群")
                    self.assertIn("没有执行",await say("旧群","创建NPC 阿姨"))
                    self.assertIn("请到它自己的后台群",await say("旧群","创建NPC 阿姨 海边"))
                    self.assertEqual(npc.names(),[])
                    self.assertIn("没有归到",(await say("没来过的群","创建NPC 阿姨 海边")).replace("还没有归到","没有归到"))
                    # 备用群一行写完，组名不能把季度名带进去
                    self.assertIn("设为备用群 123456789 二楼 春日",await say("空群","设为备用群 123456789 二楼"))
                    self.assertIn("已设为",await say("空群","设为备用群 123456789 二楼 海边"))
                    with seasonstore.use_store(key):
                        self.assertEqual(pool.is_pool_group(bid,"空群")["set_name"],"二楼")
                    # 收尾：预览、确认
                    self.assertIn("收尾 确认 春日",await say(A,"结束季度 春日"))
                    self.assertIn("收尾 确认 春日",await say(A,"收尾 春日"))
                    self.assertIn("收尾 确认 春日",await say(A,"收尾 确认"))
                    self.assertIn("复盘网页 关闭 春日",await say(A,"复盘网页 关闭"))
                    self.assertIn("春日",await say(A,"复盘网页 关闭 春日"))
                    self.assertIn("已收尾",await say(A,"收尾 确认 春日"))
                    # 只剩海边：不用写，写了也行；确认还是要先看预览
                    self.assertIn("D3",await say(B,"设置天数 D3"))
                    self.assertIn("D4",await say(B,"设置天数 D4 海边"))
                    self.assertIn("没有执行",await say(B,"结束季度 海鞭"))
                    self.assertIn("已结束",await say(B,"结束季度"))
                    self.assertIn("没有清空",await say(B,"收尾 确认"))
                    self.assertIn("发「收尾 确认」",await say(B,"收尾"))
                    self.assertIn("已收尾",await say(B,"收尾 确认"))

                with patch.object(app,"_original_group_send",local), patch.object(bot,"call_api",no_network), \
                        patch.dict(app.nonebot.get_bots(),{bid:bot}):
                    asyncio.run(scenario())
