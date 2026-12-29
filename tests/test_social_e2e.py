"""短信、送礼、撤回、礼品店、图鉴、进群不发欢迎语，走真正的 NoneBot 事件分发。"""
import asyncio
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
os.environ.setdefault("CHANGRI_DB_PATH", str(Path(tempfile.mkdtemp()) / "e.db"))
os.environ["QQ_BOTS"] = "[]"
os.environ.setdefault("DRIVER", "~fastapi+~httpx+~websockets")

import nonebot  # noqa: E402
from nonebot.adapters.qq import Adapter, Bot as QBot, GroupAddRobotEvent, GroupMessageCreateEvent  # noqa: E402
from nonebot.adapters.qq.config import BotInfo  # noqa: E402

from changri.core import admins, roles  # noqa: E402
from changri.core.db import get_conn, init_db, set_config  # noqa: E402

try:
    nonebot.get_driver()
except ValueError:
    nonebot.init(qq_bots=[], command_start={"/", ".", "。", ""}, log_level="WARNING")
    nonebot.get_driver().register_adapter(Adapter)
    init_db()
    from changri.core import extensions
    extensions.load_all()

(nonebot.get_plugin_by_module_name("changri.plugins.giftshop") or nonebot.load_plugin("changri.plugins.giftshop"))
(nonebot.get_plugin_by_module_name("changri.plugins.rpg") or nonebot.load_plugin("changri.plugins.rpg"))      # 礼品店是可选扩展，这里要它的指令加载进来（别的测试先初始化过也一样）

from nonebot.message import handle_event  # noqa: E402

SENT: list = []
DELETED: list = []


class FakeBot(QBot):
    n = 0
    fail_delete = False
    fail_codes: list = []
    banned = ""                                                          # QQ 不让发的词

    async def send(self, event, message, **kw):
        SENT.append(str(message))

    async def send_to_group(self, group_openid, message, **kw):
        if FakeBot.banned and FakeBot.banned in str(message):
            from nonebot.adapters.qq.exception import ActionFailed
            from nonebot.drivers import Response
            raise ActionFailed(Response(400, content='{"code": 304003, "message": "消息内容违规"}'.encode()))
        FakeBot.n += 1
        md = getattr(message, "data", {}).get("markdown") if hasattr(message, "data") else None
        # markdown 的 @ 消息记原文：str() 出来换行会变成「\n」两个字符，断言对不上（以前要靠别的测试先让 markdown 失败才过）
        SENT.append(f"[{group_openid}] {md.content if md is not None else message}")
        return SimpleNamespace(id=f"M{FakeBot.n}")

    async def _request(self, request):
        if FakeBot.fail_delete:
            raise RuntimeError("超过时限")
        if FakeBot.fail_codes:                                           # 按顺序吐 QQ 的错误码
            from nonebot.adapters.qq.exception import ActionFailed
            from nonebot.drivers import Response
            code = FakeBot.fail_codes.pop(0)
            raise ActionFailed(Response(400, content=f'{{"code": {code}, "message": "x"}}', request=request))
        DELETED.append(str(request.url))


class SocialE2E(unittest.TestCase):
    def setUp(self):
        init_db()
        with get_conn() as c:
            for t in ("gift_steals", "gift_unlocks", "gift_shop_visits", "gift_shop", "seasons", "entrance", "messages", "blocks", "role_attrs", "role_groups", "roles", "admins", "admin_codes", "config"):
                c.execute(f"DELETE FROM {t}")
        SENT.clear(); DELETED.clear()
        FakeBot.fail_delete = False
        FakeBot.fail_codes = []
        FakeBot.banned = ""
        self.bot = FakeBot(nonebot.get_adapter(Adapter), "B1", BotInfo(id="B1", token="", secret="x" * 16))
        nonebot.get_bots()["B1"] = self.bot
        roles.create_role("甲", "B1", "GA", "MA")
        roles.create_role("乙", "B1", "GB", "MB")
        set_config("sms_cooldown_sec", "0"); set_config("gift_cooldown_sec", "0")
        set_config("qq_buttons", "0")         # 老测试断言的是纯文字；按钮的路径在 test_buttons.py 里测
        self.n = 0
        from types import SimpleNamespace
        from unittest import mock
        from changri.core import phonegate
        self.gate_phase = "playing"                                   # 发短信要季度进行中（QQ 也过小手机那道闸）
        _p = mock.patch.object(phonegate, "season", SimpleNamespace(phase=lambda: self.gate_phase))
        _p.start(); self.addCleanup(_p.stop)

    def tearDown(self):
        nonebot.get_bots().pop("B1", None)

    def test_qq_sms_gate_same_as_phone(self):
        """QQ 里发短信、送礼和小手机一样：暂停通讯、没有进行中的季度、违禁词（含礼物名、落款）都发不出去。"""
        from changri.core import phonegate
        words = phonegate.DB_PATH.parent / "blocklist.txt"
        words.write_text("坏词\n", encoding="utf-8"); self.addCleanup(lambda: words.unlink(missing_ok=True))
        self.assertIn("不能发送的词", self.say("短信 乙 这是坏词")[0])
        self.assertIn("不能发送的词", self.say("送礼 乙 坏词花束")[0])
        set_config("msg_paused", "1")
        self.assertIn("通讯暂时关闭", self.say("短信 乙 你好")[0])
        self.assertIn("通讯暂时关闭", self.say("送礼 乙 花束")[0])
        set_config("msg_paused", "0")
        self.gate_phase = "none"
        self.assertIn("没有进行中的季度", self.say("短信 乙 你好")[0])
        self.gate_phase = "playing"
        self.assertNotIn("不能发送", self.say("短信 乙 你好")[0])

    def test_too_long_only_talks_about_what_was_sent(self):
        """写长了：发短信只说短信、送礼只说礼物名和留言，都写明现在几个字（以前发短信也冒出一句「礼物名最多 30 字」）。"""
        from changri.core import bottle, smskinds
        self.assertEqual(self.say("短信 乙 " + "长" * 263), ["短信太长了，现在 263 字，最多 200 字。删短一点，或者分成几条发。"])
        self.assertEqual(self.say("送礼\n对象：乙\n礼物：花束\n留言：" + "长" * 201), ["留言太长了，现在 201 字，最多 200 字。删短一点再发。"])
        self.assertEqual(self.say("送礼\n对象：乙\n礼物：" + "花" * 31 + "\n留言：1"), ["礼物名太长了，现在 31 字，最多 30 字。删短一点再发。"])
        self.assertTrue(any("[GB]" in o for o in self.say("短信 乙 " + "长" * 200)))          # 刚好 200 字能发
        set_config("allow_custom_sign", "1")
        self.say("黑猫短信 乙 你猜我是谁")
        self.assertEqual(self.say("短信 黑猫 " + "长" * 201, member="MB", group="GB"), ["短信太长了，现在 201 字，最多 200 字。删短一点，或者分成几条发。"])
        self.assertIn("漂流瓶太长了，现在 201 字", bottle._precheck(roles.get_role_by_name("甲")["id"], "长" * 201))
        self.assertEqual(smskinds.save([{"id": 0, "name": "小纸条", "n": "5", "use": 1}]), "")
        self.assertIn("小纸条太长了，现在 201 字", self.say("小纸条 乙 " + "长" * 201)[0])

    def test_group_sms_works_when_phone_paused_or_off(self):
        """只停小手机、或者整个关掉小手机：群里的短信、礼物照常送到（作者 2026-12-25 定）。"""
        from changri.core import extensions, phonegate
        for off in (False, True):
            with self.subTest(phone_off=off):
                set_config("phone_paused", "1")
                if off:
                    extensions.set_enabled("phone", False); set_config("phone_enabled", "0")
                self.assertIn("暂时关闭", phonegate.check_send("甲", "短信", "你好"))       # 小手机那边停着
                self.assertTrue(any("[GB]" in o and "你好呀" in o for o in self.say("短信 乙 你好呀")))
                self.assertTrue(any("[GB]" in o and "花束" in o for o in self.say("送礼 乙 花束")))

    def test_extension_replaced_check_send(self):
        """用户装的扩展把 check_send 换成老写法（不认 phone）：短信、送礼、回匿名照常能发，扩展自己的规则和「只暂停小手机」都照样管用。"""
        from unittest import mock
        from changri.core import aliases, messaging, phonegate
        orig, seen = phonegate.check_send, []

        def old_style(role, field, *texts):
            seen.append(field)
            return "扩展不让发" if "拦我" in texts else orig(role, field, *texts)
        with mock.patch.object(phonegate, "check_send", old_style):
            self.assertTrue(any("[GB]" in o and "你好" in o for o in self.say("短信 乙 你好")))
            self.assertTrue(any("[GB]" in o and "花束" in o for o in self.say("送礼\n对象：乙\n礼物：花束\n留言：1")))
            self.assertEqual(self.say("短信 乙 拦我"), ["扩展不让发"])
            set_config("phone_paused", "1")                       # 只停小手机：群里照常，小手机发的拦住
            self.assertTrue(any("[GB]" in o and "还在" in o for o in self.say("短信 乙 还在")))
            self.assertIn("暂时关闭", phonegate.gate_send("甲", "短信", "你好", phone=True))
            set_config("phone_paused", "0")
            a, b = roles.get_role_by_name("甲"), roles.get_role_by_name("乙")
            ok, why, aid = aliases.claim(b["id"], a["id"], "黑猫")
            self.assertTrue(ok, why)
            messaging.queue_message("sms", b["id"], a["id"], "", "猜我是谁", "黑猫", alias_id=aid)
            self.assertTrue(any("[GB]" in o and "是你吗" in o for o in self.say("短信 黑猫 是你吗")))
        self.assertIn("匿名短信", seen)

    def test_qq_refuses_content(self):
        """QQ 说内容违规：当场告诉发件人换个说法，不说「对方暂时收不到」；不重试、不算次数、不进冷却。匿名回信一样。"""
        from changri.core import messaging
        set_config("sms_cooldown_sec", "60")
        me = roles.get_role_by_name("甲")["id"]
        FakeBot.banned = "怪词"
        out = self.say("短信 乙 这是怪词")
        self.assertIn("QQ 不让发的字", out[0]); self.assertNotIn("重试", "".join(out))
        self.assertEqual((messaging.day_count(me, "sms"), messaging.cooldown_left(me, "sms")), (0, 0))
        n = len(SENT)
        asyncio.run(messaging.retry_pending(None))
        self.assertEqual(len(SENT), n)
        self.assertTrue(any("已送达" in o for o in self.say("短信 乙 换个说法")))
        from changri.core import phoneview
        you = roles.get_role_by_name("乙")["id"]
        seen = lambda: [m["content"] for m in phoneview._mine_or_received(you)]  # noqa: E731
        self.assertNotIn("这是怪词", seen())                              # 说了没发出去，对方的小手机里也不能有
        set_config("sms_cooldown_sec", "0"); set_config("phone_enabled", "1")
        n = messaging.day_count(me, "sms")
        self.assertIn("打开小手机能看到", self.say("短信 乙 又是怪词")[0])      # 小手机开着：那边看得到，算发了
        self.assertIn("又是怪词", seen()); self.assertEqual(messaging.day_count(me, "sms"), n + 1)
        set_config("phone_enabled", "0"); set_config("ext:phone", "0"); set_config("allow_custom_sign", "1")
        self.say("黑猫短信 乙 你猜我是谁")
        self.assertIn("QQ 不让发的字", self.say("短信 黑猫 怪词", member="MB", group="GB")[0])

    def test_auto_day_commands(self):
        """群指令「开启自动天数」：打开的当晚照常加一天（以前把今天记成已推进，当晚被跳过）。"""
        from changri.core import season
        from changri.core.db import get_config
        with get_conn() as c:
            c.execute("INSERT INTO admins(bot_id,member_openid,created_ts) VALUES('B1','MA',1)")
        self.assertIn("已开启", self.say("开启自动天数")[0])
        self.assertEqual(get_config("auto_day"), "1")
        self.assertEqual(get_config("auto_day_last"), season._prev_day(season.today()))
        self.assertIn("已关闭", self.say("关闭自动天数")[0])
        self.assertEqual(get_config("auto_day"), "0")

    def test_profile_edit(self):
        """修改性别/年龄/皮相/签名/简称：单条、多行一起改；默认皮相跟性别走；签名 12 小时冷却；简称不能撞别人的名字。"""
        self.assertIn("皮相：刘亦菲", self.say("我的角色")[0])
        out = self.say("修改性别 男")[0]
        self.assertIn("性别已改为：男", out)
        self.assertIn("皮相：亨利卡维尔", self.say("我的角色")[0])                 # 没自己填过皮相：跟着性别换默认
        self.assertIn("只能填", self.say("修改性别 其他")[0])
        out = self.say("修改年龄 20\n修改皮相 某明星\n修改简称 小甲")[0]
        self.assertIn("年龄已改为：20", out)
        self.assertIn("皮相已改为：某明星", out)
        self.assertIn("简称已设为「小甲」", out)
        self.assertIn("开头", self.say("修改年龄 21\n随便一行")[0])
        self.assertIn("签名已改为", self.say("修改签名 你好世界")[0])
        self.assertIn("12 小时", self.say("修改签名 再改")[0])
        self.assertIn("别人的名字", self.say("修改简称 乙")[0])
        self.assertIn("别人的名字", self.say("修改简称 小甲", member="MB", group="GB")[0])
        self.assertIn("只能是", self.say("修改简称 a b")[0])
        info = self.say("我的角色")[0]
        for w in ("男", "20", "某明星", "小甲", "你好世界"):
            self.assertIn(w, info)
        # 简称能代替本名：乙用简称给甲发短信
        out = self.say("短信 小甲 用简称找你", member="MB", group="GB")
        self.assertTrue(any("[GA]" in o and "用简称找你" in o for o in out), out)
        self.assertEqual(roles.get_role_by_name("小甲")["name"], "甲")
        ok, msg = roles.create_role("小甲", "B1", "GC", "MC")                     # 新角色不能用别人的简称当名字
        self.assertFalse(ok)
        self.assertIn("简称已清除", self.say("修改简称 甲")[0])
        self.assertEqual(roles.get_role_by_name("小甲")["name"], "甲")              # 清掉的简称留成旧名字：照样找到甲，别人也拿不走
        self.assertIn("以前用过", self.say("修改简称 小甲", member="MB", group="GB")[0])

    def test_look_cooldown_and_rename(self):
        """皮相 2 小时只能改一次；修改名字：不能撞别人的本名/简称，改完各处按新名字找得到。"""
        self.assertIn("皮相已改为：某明星", self.say("修改皮相 某明星")[0])
        self.assertIn("2 小时", self.say("修改皮相 另一位")[0])
        with get_conn() as c:
            c.execute("UPDATE role_profiles SET look_ts=look_ts-2*3600")
        self.assertIn("皮相已改为：另一位", self.say("修改皮相 另一位")[0])
        self.assertIn("别人的名字", self.say("修改名字 乙")[0])
        self.assertIn("一样", self.say("修改名字 甲")[0])
        self.assertIn("「甲」改为「阿甲」", self.say("修改名字 阿甲")[0])
        self.assertEqual(roles.get_role_by_name("甲")["name"], "阿甲")             # 旧名字还找得到原来的人（别人拿不走）
        self.assertIn("以前用过", self.say("修改名字 甲", member="MB", group="GB")[0])
        self.assertIn("阿甲", self.say("我的角色")[0])
        out = self.say("短信 阿甲 新名字找得到", member="MB", group="GB")
        self.assertTrue(any("[GA]" in o for o in out), out)

    def test_wrong_name_guessed(self):
        """名字打错：猜是谁，给一句照着发的（这里关了按钮）；带图的不给重发的写法（重发会丢图）。2026-12-10"""
        roles.create_role("李长安", "B1", "GC", "MC")
        out = self.say("短信 李常安 你好")[0]
        self.assertIn("没有叫「李常安」", out)
        self.assertIn("是不是想找「李长安」", out)
        self.assertIn("短信 李长安 你好", out)
        out = self.say("送礼 李常安 一束花")[0]
        self.assertIn("送礼 李长安 一束花", out)
        self.assertEqual(self.say("短信 路人 你好")[0], "没有叫「路人」的角色，也没有叫这个的匿名给你发过消息。")

    def test_admin_adjust_and_grant_in_romance(self):
        """恋综模式也能 /调整 /发放；没注册过的道具直接新建再发（2026-12-10）。"""
        from changri.core import extensions, rpg
        extensions.set_enabled("rpg", True)
        with get_conn() as c:
            for t in ("rpg_inventory", "rpg_item_log", "rpg_items", "rpg_attr_defs", "role_attrs"):
                c.execute(f"DELETE FROM {t}")
            c.execute("INSERT INTO admins(bot_id,member_openid,created_ts) VALUES('B1','ADMIN',1)")
        rpg.seed_defaults(force=True)
        roles.create_role("丙", "B1", "GC", "MC")
        self.assertIn("只有管理员", self.say("调整 乙 金币+5")[0])
        out = self.say("调整 乙 金币+50 苹果+2 HP-10", member="ADMIN", group="ADM")
        reply = out[-1]
        self.assertIn("金币：0 → 50", reply)
        self.assertIn("苹果：0 → 2", reply)
        self.assertIn("新建好了", reply)
        self.assertTrue(any("[GB]" in o and "管理员调整了你的" in o for o in out), out)
        apple = rpg.find_item("苹果")
        self.assertEqual(apple["attr_effects"], "{}")
        self.assertEqual(rpg.held(roles.get_role_by_name("乙")["id"], apple["code"]), 2)
        self.assertIn("苹果：2 → 5", self.say("调整 乙 苹果=5", member="ADMIN", group="ADM")[-1])
        self.assertNotIn("新建", self.say("调整 乙 苹果+1", member="ADMIN", group="ADM")[-1])     # 已经有了，不再新建
        self.assertIn("没什么可扣", self.say("调整 乙 香蕉-1", member="ADMIN", group="ADM")[-1])
        self.assertIsNone(rpg.find_item("香蕉"))
        out = self.say("发放 全员 糖+1", member="ADMIN", group="ADM")[-1]
        self.assertIn("发放给 3 人", out)
        self.assertIn("全部成功", out)
        out = self.say("发放 乙、丙 糖+2", member="ADMIN", group="ADM")[-1]
        self.assertIn("发放给 2 人", out)
        self.assertEqual(rpg.held(roles.get_role_by_name("丙")["id"], rpg.find_item("糖")["code"]), 3)
        self.assertIn("找不到角色", self.say("调整 丁丁 糖+1", member="ADMIN", group="ADM")[-1])

    def test_qq_face_in_sms(self):
        """适配器没认出来的 QQ 表情标签（ext 里有 +）：存的、送到的都是 [勾引]"""
        out = self.say('短信 乙 同学<faceType=1,faceId="119",ext="eyJ0ZXh0Ijoi5Yu+5byVIn0=">')
        self.assertTrue(any("[GB]" in o and "勾引" in o for o in out), out)
        self.assertFalse(any("faceType" in o for o in out), out)
        with get_conn() as c:
            self.assertEqual(c.execute("SELECT content FROM messages ORDER BY id DESC LIMIT 1").fetchone()[0], "同学[勾引]")

    def test_mine_quick_reference(self):
        out = self.say("我的更多")[0]
        self.assertIn("我的图鉴：", out)
        self.assertIn("换绑码", out)

    def test_ping_random_line(self):
        """「/ping 的回复」写好几行：每次随机回一行；空着回「收到。」"""
        set_config("hello_text", "在！\n\n  来了  \n")
        seen = {self.say("ping")[0] for _ in range(40)}
        self.assertEqual(seen, {"在！", "来了"})
        set_config("hello_text", "")
        self.assertEqual(self.say("ping")[0], "收到。")

    def test_look_wall_and_roster(self):
        """「查看皮相墙」「玩家名单」随时看最新的；改档案不往公告群发。"""
        from changri.core import announce
        announce.set_announce("B1", "ANN")
        out = self.say("修改皮相 某明星\n修改年龄 30")
        self.assertFalse(any(o.startswith("[ANN]") for o in out))
        self.say("修改性别 男\n修改简称 小乙", member="MB", group="GB")
        wall = self.say("查看皮相墙")[0]
        self.assertLess(wall.index("男生"), wall.index("乙｜亨利卡维尔"))
        self.assertLess(wall.index("女生"), wall.index("甲｜某明星"))
        self.assertIn("⬜ 甲", wall)
        names = self.say("玩家名单")[0]
        self.assertIn("小乙（全名：乙）", names)
        self.assertIn("女 / 30岁 / 皮相：某明星", names)

    def say(self, text, member="MA", group="GA"):
        self.n += 1
        ev = GroupMessageCreateEvent.model_validate({
            "id": f"e{self.n}", "content": " " + text, "timestamp": "2026-11-13T00:00:00+08:00",
            "author": {"id": member, "member_openid": member, "union_openid": member, "bot": False},
            "group_id": group, "group_openid": group})
        before = len(SENT)
        asyncio.new_event_loop().run_until_complete(handle_event(self.bot, ev))
        return [m for m in SENT[before:]]

    def test_collect_command_answers(self):
        """「收集」以前没加载，群里发了没反应（2026-12-02）。"""
        from changri.core import collect
        out = self.say("收集")
        self.assertEqual(out, [collect.describe_open()])

    def test_collect_shared(self):
        """新建时开了「大家都能看」：群里发「看收集」；这时交的内容过一遍违禁词。"""
        from unittest import mock
        from changri.core import collect
        self.assertIn("现在没有", self.say("看收集")[0])
        cid = int(collect.create("公开的", "", shared=True)[1])
        self.addCleanup(collect.delete, cid)
        with mock.patch("changri.core.phonegate.blocked_hit", return_value=True):
            self.assertIn("不能发送的词", self.say("收集 坏话")[0])
        self.assertIn("看收集", self.say("收集 大家好")[0])
        self.assertIn("大家好", self.say("看收集")[0]); self.assertIn("大家好", self.say(f"看收集 {cid}")[0])
        self.assertIn("写编号", self.say("看收集 随便")[0])

    def test_sms_face_code_becomes_text(self):
        """短信里带 QQ 表情：收信人看到 [爱心]，不是一串 faceType 代码（2026-12-02）。"""
        out = self.say('短信 乙 ><妈妈呀<faceType=1,faceId=&quot;66&quot;,ext=&quot;eyJ0ZXh0Ijoi54ix5b+DIn0=&quot;>')
        got = next(o for o in out if "给你发来一条短信" in o)
        self.assertIn("[爱心]", got)
        self.assertNotIn("faceType", got)

    def test_sms_forms(self):
        out = self.say("短信 乙 你好呀")
        self.assertTrue(any("[GB]" in o and "甲 给你发来一条短信" in o and "你好呀" in o for o in out))
        self.assertTrue(any("已送达「乙」" in o and "撤回" in o for o in out))
        out = self.say("【短信】\n对象：乙\n内容：第一行\n第二行")
        self.assertTrue(any("[GB]" in o and "第一行\n第二行" in o for o in out))
        out = self.say("/短信 乙 带前缀")
        self.assertTrue(any("[GB]" in o and "带前缀" in o for o in out))
        out = self.say("甲短信 乙 署名就是自己")
        self.assertTrue(any("[GB]" in o and "甲 给你发来" in o for o in out))
        self.assertIn("没有叫「丙」", self.say("短信 丙 你好")[0])
        self.assertIn("不能发给自己", self.say("短信 甲 你好")[0])
        self.assertIn("可以写给：乙", self.say("短信")[0])                      # 只发「短信」：选人卡片（这里关了按钮，发的是纯文字版）
        self.assertIn("短信 收信人 内容", self.say("短信 乙")[0])               # 写了一半：用法提示
        self.assertEqual(self.say("我昨天发短信给你了"), [])                     # 聊天里碰巧带了字，不理
        self.assertEqual(self.say("神秘人短信 乙 你好"), [])                      # 没开放自定义署名，不理

    def test_form_with_sign_when_custom_sign_closed(self):
        """照模板竖着写、填了署名，但管理员没开自定义署名：照常用角色名发出，回执里说一声（以前整条不理，玩家以为机器人坏了）。"""
        out = self.say("【短信】\n对象：乙\n内容：照着模板写的\n署名：神秘人")
        delivered = [o for o in out if "[GB]" in o]
        self.assertTrue(delivered and "甲 给你发来一条短信" in delivered[0] and "照着模板写的" in delivered[0])
        self.assertNotIn("神秘人", delivered[0])                                  # 署名没开放：不能借竖着写绕过去
        self.assertTrue(any("已送达「乙」" in o and "没有开放自定义署名" in o for o in out))
        out = self.say("【送礼】\n对象：乙\n礼物：一束花\n署名：神秘人")
        self.assertTrue(any("[GB]" in o and "甲 送了你「一束花」" in o for o in out))
        self.assertTrue(any("没有开放自定义署名" in o for o in out))
        out = self.say("【短信】\n对象：乙\n内容：署名是自己\n署名：甲")              # 署名就是自己的名字：不用提示
        self.assertFalse(any("没有开放自定义署名" in o for o in out))

    def test_custom_sign(self):
        set_config("allow_custom_sign", "1")
        out = self.say("神秘人短信 乙 你猜我是谁")
        self.assertTrue(any("[GB]" in o and "神秘人 给你发来一条短信" in o for o in out))
        out = self.say("送礼 乙 玫瑰\n".replace("\n", ""))
        self.assertTrue(any("[GB]" in o and "甲 送了你「玫瑰」" in o for o in out))

    def test_reply_to_anonymous_by_name(self):
        set_config("allow_custom_sign", "1")
        set_config("sms_cooldown_sec", "0")
        self.say("黑猫短信 乙 你猜我是谁")
        out = self.say("短信 黑猫 猜不到", member="MB", group="GB")
        self.assertTrue(any("[GA]" in o and "猜不到" in o for o in out), out)
        self.assertTrue(any("已送达「黑猫」" in o for o in out), out)
        self.assertFalse(any("甲" in o for o in out if "[GA]" not in o), out)
        self.assertIn("只能回短信", self.say("送礼 黑猫 玫瑰", member="MB", group="GB")[0])
        self.assertIn("不能再署名", self.say("白狗短信 黑猫 汪", member="MB", group="GB")[0])
        self.assertIn("没有叫「灰狼」", self.say("短信 灰狼 在吗", member="MB", group="GB")[0])
        self.assertIn("是别人", self.say("乙短信 乙 我是你")[0])
        self.assertTrue(any("黑猫" in o and "甲" not in o for o in self.say("我的匿名", member="MB", group="GB")))
        self.assertTrue(any("黑猫 → 乙" in o for o in self.say("我的匿名")))
        self.assertIn("只能在你自己的个人群", (self.say("我的匿名", group="GX") or ["只能在你自己的个人群"])[0])
        set_config("allow_custom_sign", "0")                                      # 关了：已经在用的还能接着回，新的不行
        self.assertTrue(any("[GB]" in o and "黑猫" in o for o in self.say("黑猫短信 乙 再猜")))
        self.assertEqual(self.say("灰狼短信 乙 嗷"), [])

    def test_gift_to_many(self):
        """「送礼 乙、丙 巧克力」：每人一份，送几个人扣几次；次数不够一份都不送；冷却只看第一份。2026-12-10"""
        roles.create_role("丙", "B1", "GC", "MC")
        set_config("gift_cooldown_sec", "60"); set_config("gift_daily_limit", "3")
        out = self.say("送礼 乙、丙 巧克力 节日快乐")
        self.assertTrue(any("[GB]" in o and "巧克力" in o for o in out), out)
        self.assertTrue(any("[GC]" in o and "巧克力" in o for o in out), out)
        reply = out[-1]
        self.assertIn("一共送出 2 份", reply)
        self.assertIn("还能送 1 次", reply)
        with get_conn() as c:
            self.assertEqual(c.execute("SELECT COUNT(*) FROM messages WHERE kind='gift'").fetchone()[0], 2)
        set_config("gift_cooldown_sec", "0")
        out = self.say("送礼 乙、丙 巧克力")[0]
        self.assertIn("今天只剩 1 次", out)
        self.assertIn("一份都没送", out)
        with get_conn() as c:
            self.assertEqual(c.execute("SELECT COUNT(*) FROM messages WHERE kind='gift'").fetchone()[0], 2)
        self.assertIn("不能送给自己", self.say("送礼 乙、甲 花")[0])
        self.assertIn("没有叫「丁」", self.say("送礼 乙、丁 花")[0])
        self.assertIn("送几个人就算几次", self.say("送礼 乙")[0])          # 用法里写清楚

    def test_gift_forms_and_album(self):
        self.say("送礼 乙 一束玫瑰 生日快乐")
        self.say("【送礼】\n对象：乙\n礼物：一束玫瑰")
        out = self.say("送礼物 乙 巧克力")
        self.assertTrue(any("巧克力" in o for o in out))
        self.assertIn("送礼 对象 礼物", self.say("送礼 乙")[0])
        album = self.say("我的图鉴", member="MB", group="GB")
        self.assertTrue(any("一束玫瑰 ×2" in o and "巧克力 ×1" in o for o in album))
        self.assertIn("还是空的", self.say("我的图鉴")[0])

    def test_catalog_and_only_preset(self):
        set_config("ext:giftshop", "1")     # 礼品店默认关：扩展开关按机器人判断，没开的机器人不响应它的指令
        self.assertIn("货架上什么都没有", self.say("礼品店")[0])
        set_config("gift_catalog", "玫瑰、巧克力")           # 升级前的老格式：第一次用时搬进礼品店表，编号 1、2
        set_config("gift_shop_bonus_pct", "0")
        self.assertIn("0/2", self.say("我的图鉴")[0])
        self.assertIn("还不在你的图鉴里", self.say("送礼 乙 1")[0])                    # 没收集到的礼品店礼物不能送
        self.assertTrue(any("[GB]" in o for o in self.say("送礼 乙 随便什么")))             # 自定义礼物照常
        first = self.say("礼品店")[0]
        self.assertIn("收入图鉴", first)
        got = 1 if "#001" in first else 2
        self.assertIn("这件已经在你的图鉴里了", self.say("礼品店")[0])                # 冷却中：货架不换
        self.assertIn("1/2", self.say("我的图鉴")[0])
        self.assertTrue(any("[GB]" in o for o in self.say(f"送礼 乙 #{got:03d}")))       # 图鉴里有：写编号就能送，送多少次都行
        self.assertTrue(any("[GB]" in o for o in self.say(f"送礼 乙 {got}")))
        self.assertIn(f"#{got:03d}", self.say(f"图鉴 #{got}")[0])
        self.assertIn("不在你的图鉴里", self.say(f"图鉴 #{3 - got}")[0])
        with get_conn() as c:
            c.execute("UPDATE gift_shop_visits SET refreshed_ts=refreshed_ts-25*3600")     # 冷却过了
        self.assertIn("收入图鉴", self.say("礼品店")[0])
        self.assertIn("所有的 2 件礼物", self.say("礼品店")[0])
        self.assertTrue(any("随便什么" in o for o in self.say("我的礼物", member="MB", group="GB")))
        set_config("gift_only_preset", "1")
        self.assertIn("只能送礼品店里的礼物", self.say("送礼 乙 随便什么")[0])
        self.assertIn("只能送礼品店里的礼物", self.say("送礼 乙 玫瑰")[0])                    # 开了「只能送礼品店」：名字也不行，只认编号
        self.assertIn("没有 #009", self.say("送礼 乙 9")[0])
        self.assertTrue(any("巧克力" in o and "[GB]" in o for o in self.say("送礼 乙 2")))

    def test_steal_gift(self):
        """偷礼物（照老系统）：默认关；开了以后从对方图鉴偷一件自己没有的；默认只抄一份、不被发现；被偷的人个人群收到提醒；冷却。"""
        from changri.core import gifts
        set_config("gift_catalog", "玫瑰、巧克力、怀表")
        self.assertIn("没有开放", self.say("偷礼物 乙")[0])
        set_config("gift_steal_enabled", "1")
        self.assertIn("太少", self.say("偷礼物 乙")[0])                                     # 乙图鉴是空的
        b = roles.get_role_by_name("乙")["id"]; a = roles.get_role_by_name("甲")["id"]
        i1, i2, i3 = (x["id"] for x in gifts.items())
        gifts.unlock(b, i1)
        out = self.say("偷礼物 乙")
        me = next(o for o in out if "[GB]" not in o)
        self.assertIn("偷到了「玫瑰」", me); self.assertIn("只是抄了一份", me); self.assertIn("没人发现", me)
        self.assertTrue(any("[GB]" in o and "有人偷偷抄走了你图鉴里的「玫瑰」" in o for o in out), out)   # 没被发现：不知道是谁
        self.assertTrue(gifts.owns(a, i1) and gifts.owns(b, i1))
        self.assertIn("都有了", self.say("偷礼物 乙")[0])
        gifts.unlock(b, i2)
        set_config("gift_steal_take_pct", "100"); set_config("gift_steal_find_pct", "100")
        out = self.say("偷礼物 乙")
        me = next(o for o in out if "[GB]" not in o)
        self.assertIn("被你拿走了", me); self.assertIn("被发现了", me)
        self.assertTrue(any("[GB]" in o and "你发现「甲」偷走了你图鉴里的「巧克力」" in o for o in out), out)
        self.assertFalse(gifts.owns(b, i2))
        set_config("gift_steal_cooldown_hours", "2")
        gifts.unlock(b, i3)
        self.assertIn("缓过来", self.say("偷礼物 乙")[0])                                   # 冷却
        self.assertIn("偷走了", self.say("偷盗记录", member="MB", group="GB")[0])
        set_config("gift_steal_fail_pct", "100"); set_config("gift_steal_cooldown_hours", "0")
        self.assertTrue(any("失手了" in o for o in self.say("偷礼物 乙")))
        self.assertFalse(gifts.owns(a, i3))

    def test_shop_bonus(self):
        set_config("gift_catalog", "玫瑰、巧克力、怀表")
        set_config("gift_shop_bonus_pct", "100")
        self.assertIn("两件都收入图鉴", self.say("礼品店")[0])
        self.assertIn("2/3", self.say("图鉴")[0])

    def test_daily_limit_and_recall_refund(self):
        set_config("sms_daily_limit", "2")
        self.say("短信 乙 一")
        self.say("短信 乙 二")
        self.assertIn("次数用完了（2/2）", self.say("短信 乙 三")[0])
        self.assertIn("短信 2/2", self.say("我的数量")[0])
        out = self.say("撤回")
        self.assertIn("已撤回发给「乙」的短信", out[0])
        self.assertEqual(len(DELETED), 1)
        self.assertIn("/v2/groups/GB/messages/", DELETED[0])
        self.assertTrue(any("[GB]" in o for o in self.say("短信 乙 三")))         # 次数返还，能重发

    def test_recall_failures(self):
        self.assertIn("没有可以撤回的", self.say("撤回")[0])
        self.say("短信 乙 你好")
        FakeBot.fail_delete = True
        self.assertIn("撤回失败", self.say("撤回")[0])
        FakeBot.fail_delete = False
        self.assertIn("已撤回", self.say("撤回")[0])                              # 失败没有误标成已撤回
        with get_conn() as c:                                                      # 超过 2 分钟不能撤回
            c.execute("UPDATE messages SET delivered_ts=?", (int(time.time()) - 300,))
        self.say("短信 乙 又一条")
        with get_conn() as c:
            c.execute("UPDATE messages SET delivered_ts=? WHERE content='又一条'", (int(time.time()) - 300,))
        out = self.say("撤回")[0]
        self.assertIn("发给「乙」的短信已经超过 2 分钟", out); self.assertIn("请联系管理员帮你撤回", out)
        self.say("短信 乙 刚发的")                                                   # 还有能撤的：照常撤最近一条
        self.assertIn("已撤回", self.say("撤回")[0])
        self.assertIn("请联系管理员帮你撤回", self.say("撤回 乙")[0])
        with get_conn() as c:                                                      # 被静默拉黑的：发件人看到的跟送到了一样
            c.execute("UPDATE messages SET status='failed', error='被拉黑（静默，发件人以为已送达）'")
        self.assertIn("已撤回发给「乙」的短信", self.say("撤回")[0])                  # 2 分钟内：一样撤得掉，不能说「没有可以撤回的」
        self.assertIn("已经超过 2 分钟", self.say("撤回")[0])

    def test_recall_pick_which(self):
        """撤回不再只能撤最近一条：「撤回 对方名」「撤回 序号」撤指定的那条；写错了列出能撤的。"""
        roles.create_role("丙", "B1", "GC", "MC")
        self.say("短信 乙 给乙的")
        self.say("短信 丙 给丙的")
        out = self.say("撤回 乙")[0]
        self.assertIn("已撤回发给「乙」的短信", out)
        self.assertIn("还有 1 条能撤", out)
        self.assertIn("/v2/groups/GB/messages/", DELETED[-1])
        out = self.say("撤回 丁")[0]
        self.assertIn("没找到「丁」", out); self.assertIn("1. 发给「丙」的短信：给丙的", out)
        self.assertIn("已撤回发给「丙」", self.say("撤回 1")[0])
        self.assertIn("没有可以撤回的", self.say("撤回")[0])

    def test_recall_error_codes(self):
        """撤回的 QQ 错误码：已被别人 / 自己撤掉算成功并返还次数；超时说清楚；临时失败重试一次。"""
        set_config("sms_daily_limit", "1")
        for code in (40064009, 40064010):
            with get_conn() as c:
                c.execute("DELETE FROM messages")
            self.say("短信 乙 你好")
            FakeBot.fail_codes = [code]
            self.assertIn("已撤回发给「乙」的短信", self.say("撤回")[0], code)
            self.assertIn("没有可以撤回的", self.say("撤回")[0])                   # 已标成撤回，次数返还
        self.say("短信 乙 再来")
        FakeBot.fail_codes = [40064004]
        out = self.say("撤回")[0]
        self.assertIn("超过 2 分钟", out)
        self.assertNotIn("40064004", out)
        orig = asyncio.sleep
        async def _nosleep(_):
            return None
        asyncio.sleep = _nosleep
        try:
            FakeBot.fail_codes = [50065001]
            self.assertIn("已撤回", self.say("撤回")[0])                           # 第二次成功
            self.assertEqual(len(DELETED), 1)
        finally:
            asyncio.sleep = orig

    def test_bind_nag_tail(self):
        """连了 QQ 小号、没绑 QQ：个人群里回完话补一句提醒（排在回复后面），一天一次；正在绑的那条、别人的群、没连小号都不补。"""
        with get_conn() as c:
            c.execute("DELETE FROM person_qq")
        self.assertFalse(any("还没绑 QQ" in o for o in self.say("我的数量")))       # 没连 QQ 小号：不催
        set_config("qqlink_on", "1")
        out = self.say("我的数量")
        self.assertGreaterEqual(len(out), 2, out)
        self.assertIn("还没绑 QQ", out[-1])
        self.assertIn("复盘里也记不到", out[-1])
        self.assertFalse(any("还没绑 QQ" in o for o in self.say("我的数量")))       # 今天已经提醒过
        with get_conn() as c:
            c.execute("DELETE FROM config WHERE key='bind_nag_tail'")
        self.assertFalse(any("复盘里也记不到" in o for o in self.say("绑定QQ 123456")))
        self.assertFalse(any("还没绑 QQ" in o for o in self.say("我的数量")))       # 绑好了

    def test_format_templates(self):
        self.assertIn("\n短信\n对象：", self.say("格式短信")[0])
        self.assertIn("\n送礼\n对象：", self.say("格式送礼")[0])
        self.assertIn("撤回", self.say("格式撤回")[0])
        self.assertIn("格式短信", self.say("格式")[0])

    def test_no_welcome_on_join(self):
        """被拉进新群不发欢迎语（刚进群没有主动发言权限，发了只会被 QQ 拦下报错）。"""
        ev = GroupAddRobotEvent.model_validate({"id": "x", "timestamp": "2026-11-13T00:00:00+08:00", "group_openid": "NEWG", "op_member_openid": "MA"})
        asyncio.new_event_loop().run_until_complete(handle_event(self.bot, ev))
        self.assertFalse(any("[NEWG]" in o for o in SENT))
        admins.claim(admins.make_code(), "B1", "ADMIN")


if __name__ == "__main__":
    unittest.main()
