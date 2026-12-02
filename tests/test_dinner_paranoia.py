"""晚餐小游戏：偏执狂（规则 + 走真正的 NoneBot 分发，重点看问题不泄露）。"""
import asyncio
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
os.environ.setdefault("CHANGRI_DB_PATH", str(Path(tempfile.mkdtemp()) / "paranoia.db"))
os.environ["QQ_BOTS"] = "[]"
os.environ.setdefault("DRIVER", "~fastapi+~httpx+~websockets")

import nonebot  # noqa: E402
from nonebot.adapters.qq import Adapter, Bot as QBot, GroupMessageCreateEvent  # noqa: E402
from nonebot.adapters.qq.config import BotInfo  # noqa: E402
from nonebot.adapters.qq.exception import ActionFailed  # noqa: E402
from nonebot.drivers import Response  # noqa: E402

from changri.core import admins, dinner, dinner_paranoia as P, qqsend, roles  # noqa: E402
from changri.core.db import get_conn, init_db, set_config  # noqa: E402

nonebot.init(qq_bots=[], command_start={"/", ".", "。", ""}, log_level="ERROR")
nonebot.get_driver().register_adapter(Adapter)
init_db()
from changri.core import extensions  # noqa: E402
extensions.load_all()
(nonebot.get_plugin_by_module_name("changri.plugins.dinner") or nonebot.load_plugin("changri.plugins.dinner"))
from changri.plugins import dinner as plug  # noqa: E402
from nonebot.message import handle_event  # noqa: E402

LOG: list = []              # (群, 文字)：回复和主动消息都记
REFUSE: set = set()         # 这些群拒收主动消息


class FakeBot(QBot):
    async def send(self, event, message, **kw):
        LOG.append((event.group_openid, str(message)))

    async def send_to_group(self, group_openid, message, **kw):
        if group_openid in REFUSE:
            raise ActionFailed(Response(400, content='{"code":1,"message":"主动消息失败, 无权限"}'.encode()))
        LOG.append((group_openid, str(message)))


class Paranoia(unittest.TestCase):
    def setUp(self):
        with get_conn() as c:
            for t in ("role_groups", "roles", "config", "admins"):
                c.execute(f"DELETE FROM {t}")
        set_config("ext:dinner", "1")
        LOG.clear()
        REFUSE.clear()
        qqsend._md_off_until.clear()
        self.bot = FakeBot(nonebot.get_adapter(Adapter), "B1", BotInfo(id="B1", token="", secret="x" * 16))
        self.n = 0
        dinner.start(4, "无菜", "B1", "DIN")
        for i, n in enumerate("甲乙丙", 1):
            roles.create_role(n, "B1", f"P{i}", f"M{i}")
            dinner.sit(n, i)
        self.who = {n: i for i, n in enumerate("甲乙丙", 1)}
        for m in (mock.patch.object(nonebot, "get_bots", lambda: {"B1": self.bot}),
                  mock.patch.object(P.random, "shuffle", lambda x: None), mock.patch.object(plug, "note_no_push")):
            m.start()
            self.addCleanup(m.stop)

    def say(self, name, text, own=False, group=None):
        i = self.who[name]
        g = group or (f"P{i}" if own else "DIN")
        self.n += 1
        ev = GroupMessageCreateEvent.model_validate({
            "id": f"e{self.n}", "content": " " + text, "timestamp": "2026-11-19T00:00:00+08:00",
            "author": {"id": f"M{i}", "member_openid": f"M{i}", "union_openid": f"M{i}", "bot": False},
            "group_id": g, "group_openid": g})
        before = len(LOG)
        asyncio.new_event_loop().run_until_complete(handle_event(self.bot, ev))
        return LOG[before:]

    def tick(self, expire=True):
        if expire:
            g = P._raw()
            g["due"] = time.time() - 1
            P._save(g)
        before = len(LOG)
        asyncio.new_event_loop().run_until_complete(plug._paranoia_tick.__wrapped__())
        return LOG[before:]

    def text(self, out, group):
        return "\n".join(t for g, t in out if g == group)

    def begin(self):
        return self.say("甲", "开始偏执狂")

    def test_start_checks_and_shuffle(self):
        self.assertIn("回那个群", P.start("甲", False, "B1", "别的群")[1])
        self.assertIn("甲 → 乙 → 丙 → 甲", self.text(self.begin(), "DIN"))
        self.assertIn("已经有一局", P.start("甲", False, "B1", "DIN")[1])
        dinner.start(4, "无菜", "B1", "DIN")                               # 重开晚餐清掉
        self.assertIsNone(P.active())
        dinner.sit("甲", 1)
        dinner.sit("乙", 2)
        self.assertIn("至少要 3", P.start("甲", False, "B1", "DIN")[1])

    def test_full_lap_question_never_in_group(self):
        self.begin()
        self.assertIn("个人群提问", self.text(self.say("甲", "提问 SECRET1"), "DIN"))   # 在晚餐群提问：拦下
        self.assertEqual(P.active()["phase"], "ask")
        out = self.say("甲", "提问 SECRET1", own=True)
        self.assertIn("SECRET1", self.text(out, "P2"))
        self.assertIn("甲 悄悄问了 乙", self.text(out, "DIN"))
        self.assertIn("还没有人回答", self.text(self.say("丙", "喝酒"), "DIN"))
        out = self.say("乙", "回答 是丙", own=True)                         # 个人群回答，公开到晚餐群
        self.assertIn("是丙", self.text(out, "DIN"))
        self.assertIn("请 乙 去个人群提问 丙", self.text(out, "DIN"))
        out = self.say("丙", "喝酒")                                        # 晚餐群喝酒：问题送到个人群，群里播一句
        self.assertIn("SECRET1", self.text(out, "P3"))
        self.assertIn("丙 喝了一杯酒", self.text(out, "DIN"))
        self.assertIn("已经喝过", self.text(self.say("丙", "喝酒"), "DIN"))
        self.assertIn("不用喝", self.text(self.say("甲", "喝酒"), "DIN"))
        self.say("乙", "提问 SECRET2", own=True)
        self.assertIn("是甲", self.text(self.say("丙", "回答 是甲"), "DIN"))   # 晚餐群回答
        out = self.say("甲", "/喝酒", own=True)                             # 个人群喝酒
        self.assertIn("SECRET2", self.text(out, "P1"))
        self.assertIn("甲 喝了一杯酒", self.text(out, "DIN"))
        self.say("丙", "提问 SECRET3", own=True)
        self.assertIn("一圈问完", self.text(self.say("甲", "回答 不说"), "DIN"))
        out = self.say("乙", "喝酒 第 3 问", own=True)                      # 能喝的都喝了：直接散场
        self.assertIn("偏执狂散场", self.text(out, "DIN"))
        self.assertIn("乙：1 杯", self.text(out, "DIN"))
        self.assertIsNone(P.active())
        self.assertIn("SECRET1", self.text(self.say("丙", "看问题", own=True), "P3"))   # 散场后还能再看
        self.assertNotIn("SECRET", self.text(LOG, "DIN"))

    def test_timeouts_skip_to_next(self):
        self.begin()
        out = self.text(self.tick(), "DIN")                                # 没提问
        self.assertIn("甲 没有提问", out)
        self.assertIn("请 乙 去个人群提问 丙", out)
        self.say("乙", "提问 SECRET", own=True)
        self.assertEqual(self.tick(expire=False), [])
        out = self.text(self.tick(), "DIN")                                # 没回答
        self.assertIn("丙 没有回答", out)
        self.assertIn("第 3 问", out)
        self.assertIn("还没有人回答", self.text(self.say("甲", "喝酒"), "DIN"))   # 没答的不能喝
        self.assertIn("没有能看的", self.text(self.say("丙", "看问题", own=True), "P3"))
        self.assertIn("散场", self.text(self.tick(), "DIN"))               # 一问都没答出来：直接散场
        self.assertNotIn("SECRET", self.text(LOG, "DIN"))

    def test_closing_times_out(self):
        self.begin()
        self.tick()
        self.tick()
        self.say("丙", "提问 SECRET", own=True)
        self.say("甲", "回答 嗯")
        self.assertEqual(P.active()["phase"], "closing")
        self.assertIn("没有人喝酒", self.text(self.tick(), "DIN"))

    def test_common_words_pass_through(self):
        self.assertEqual(self.say("甲", "回答 你"), [])                     # 没开局
        self.begin()
        self.assertEqual(self.say("乙", "提问一下大家"), [])                 # 没轮到的人在晚餐群说这个词：当普通发言
        self.assertEqual(self.say("丙", "回答你刚才的话"), [])
        self.assertEqual(self.say("丙", "看问题的角度不一样"), [])
        self.assertEqual(self.say("甲", "提问 x", group="别的群"), [])
        self.assertIn("轮到 甲", self.text(self.say("乙", "提问 x", own=True), "P2"))

    def test_drink_number_still_goes_to_drinking_game(self):
        self.begin()
        out = self.text(self.say("丙", "喝酒 7"), "DIN")
        self.assertTrue(out)
        self.assertNotIn("回答", out)

    def test_push_refused_falls_back(self):
        self.begin()
        REFUSE.update({"P2", "P3", "DIN"})
        out = self.say("甲", "提问 SECRET", own=True)
        self.assertIn("没推送到 乙", self.text(out, "P1"))
        self.assertIn("SECRET", self.text(self.say("乙", "看问题", own=True), "P2"))
        g = P.active()
        self.assertEqual(g["out"][0]["tries"], 1)
        self.assertEqual(self.tick(), [])                                  # 群里发不出去：停表，不跳人
        self.assertEqual(P.active()["phase"], "answer")
        out = self.text(self.say("乙", "回答 是丙"), "DIN")                 # 借这条回复把欠的一起发出来
        self.assertIn("悄悄问了", out)
        self.assertIn("是丙", out)
        self.assertEqual(P.active()["out"], [])
        out = self.say("丙", "喝酒")
        self.assertIn("没推送到你的个人群", self.text(out, "DIN"))
        self.assertNotIn("SECRET", self.text(LOG, "DIN"))

    def test_overdue_while_down_and_auto_off(self):
        self.begin()
        due = P.active()["due"]
        P.tick(due + 3600)
        self.assertEqual(P.active()["idx"], 0)
        P.tick(due + 3661)
        self.assertEqual(P.active()["idx"], 1)
        set_config("dinner_paranoia_auto", "0")
        P.tick(P.active()["due"] + 1)
        self.assertEqual(P.active()["idx"], 1)

    def test_admin_skip_and_end(self):
        self.begin()
        self.assertIn("只有管理员", self.text(self.say("乙", "偏执狂下一位"), "DIN"))
        with mock.patch.object(admins, "is_admin", lambda *a: True):
            self.assertIn("跳过", self.text(self.say("乙", "偏执狂下一位"), "DIN"))
            self.assertIn("等 乙 提问 丙", self.text(self.say("乙", "偏执狂状态"), "DIN"))
            self.assertIn("散场", self.text(self.say("乙", "结束偏执狂"), "DIN"))
        self.assertIsNone(P.active())
        self.assertEqual(P.game_bot(), "")


if __name__ == "__main__":
    unittest.main()
