"""晚餐叫号：顺序、计时、暂停，走真正的 NoneBot 分发看回执和 @。"""
import asyncio
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
os.environ.setdefault("CHANGRI_DB_PATH", str(Path(tempfile.mkdtemp()) / "callnum.db"))
os.environ["QQ_BOTS"] = "[]"
os.environ.setdefault("DRIVER", "~fastapi+~httpx+~websockets")

import nonebot  # noqa: E402
from nonebot.adapters.qq import Adapter, Bot as QBot, GroupMessageCreateEvent  # noqa: E402
from nonebot.adapters.qq.config import BotInfo  # noqa: E402

from changri.core import dinner, dinner_callnum as C, roles  # noqa: E402
from changri.core.db import get_conn, init_db, set_config  # noqa: E402

try:
    nonebot.get_driver()
except ValueError:
    nonebot.init(qq_bots=[], command_start={"/", ".", "。", ""}, log_level="WARNING")
    nonebot.get_driver().register_adapter(Adapter)
    init_db()
    from changri.core import extensions
    extensions.load_all()
(nonebot.get_plugin_by_module_name("changri.plugins.dinner") or nonebot.load_plugin("changri.plugins.dinner"))      # 晚餐默认关，load_all 不加载它

from nonebot.message import handle_event  # noqa: E402

SENT: list = []


PUSHED: list = []
PUSH_ERR: list = []            # 放一个异常进去，主动消息就抛它


class FakeBot(QBot):
    async def send_to_group(self, group_openid, message, **kw):
        if PUSH_ERR:
            raise PUSH_ERR[0]
        PUSHED.append((group_openid, str(message)))

    async def send(self, event, message, **kw):
        SENT.append(message)


def _clean():
    init_db()
    with get_conn() as c:
        for t in ("role_groups", "roles", "config", "admins"):
            c.execute(f"DELETE FROM {t}")


class Order(unittest.TestCase):
    def setUp(self):
        _clean()
        dinner.start(5, "无菜", "B", "G")
        for n, i in (("甲", 1), ("乙", 3), ("丙", 4)):
            dinner.sit(n, i)

    def begin(self, args="座位"):
        ok, r = C.start("甲", False, "B", "G", args)
        self.assertTrue(ok, r)
        C.delivered(r["id"])
        return C.active()["cur"]

    def nxt(self):
        ok, r = C.next_one(C.active()["cur"])
        self.assertTrue(ok, r)
        C.delivered(r["id"])
        return C.active()["cur"]

    def due(self, **kw):
        g = C.active()
        g.update(due=time.time() - 1, **kw)
        C._save(g)
        m = C.tick()
        if m:
            C.delivered(m["id"])
        return m

    def test_parse(self):
        self.assertEqual(C.parse_start("每轮随机 5分钟"), (C.RESHUFFLE, 5))
        self.assertEqual(C.parse_start("随机"), (C.RANDOM, None))
        self.assertEqual(C.parse_start("不限时 座位"), (C.SEAT, 0))
        for bad in ("", "5分钟", "座位 0", "座位 61分钟", "座位 哈哈"):
            self.assertIsNone(C.parse_start(bad), bad)

    def test_start_checks(self):
        self.assertIn("用法", C.start("甲", False, "B", "G", "")[1])
        self.assertIn("入座", C.start("丁", False, "B", "G", "座位")[1])
        self.assertIn("那个群", C.start("甲", False, "B", "X", "座位")[1])
        self.assertTrue(C.start("", True, "B", "G", "座位")[0])
        self.assertIn("已经在叫号", C.start("甲", False, "B", "G", "座位")[1])

    def test_seat_order_wraps_and_newcomer(self):
        self.assertEqual([self.begin()] + [self.nxt() for _ in range(3)], ["甲", "乙", "丙", "甲"])
        dinner.sit("丁", 2)                                  # 还没轮到的座：这一轮就叫
        self.assertEqual([self.nxt(), self.nxt()], ["丁", "乙"])
        dinner.sit("戊", 5)
        self.assertEqual([self.nxt(), self.nxt(), self.nxt()], ["丙", "戊", "甲"])

    def test_seat_newcomer_behind_waits_next_round(self):
        self.begin(); self.nxt()
        dinner.sit("丁", 2)
        self.assertEqual([self.nxt(), self.nxt(), self.nxt()], ["丙", "甲", "丁"])

    def test_seat_change_never_missed_or_twice(self):
        self.begin(); self.nxt()                             # 甲、乙叫过
        dinner.sit("丙", 2)                                  # 丙换到前面，不漏
        dinner.sit("甲", 5)                                  # 甲换到后面，这一轮不再叫
        self.assertEqual([self.nxt(), C.active()["round"]], ["丙", 1])
        self.assertEqual([self.nxt(), self.nxt(), self.nxt()], ["丙", "乙", "甲"])

    def test_random_keeps_order_newcomer_at_tail(self):
        first = [self.begin("随机")] + [self.nxt() for _ in range(2)]
        self.assertEqual(set(first), {"甲", "乙", "丙"})
        dinner.sit("丁", 2)
        self.assertEqual([self.nxt() for _ in range(4)], ["丁"] + first)
        self.assertEqual(self.nxt(), "丁")

    def test_reshuffle_no_repeat_across_rounds(self):
        dinner.sit("丁", 2)
        seq = [self.begin("每轮随机")] + [self.nxt() for _ in range(79)]
        for i in range(0, 80, 4):
            self.assertEqual(len(set(seq[i:i + 4])), 4)
        self.assertTrue(all(a != b for a, b in zip(seq, seq[1:])))
        self.assertGreater(len({tuple(seq[i:i + 4]) for i in range(0, 80, 4)}), 1)

    def test_reshuffle_newcomer_next_round(self):
        self.begin("每轮随机")
        dinner.sit("丁", 2)
        self.nxt(); self.nxt()
        self.assertNotIn("丁", C.active()["called"])
        self.assertIn("丁", [self.nxt() for _ in range(4)])

    def test_timeout_then_pause_after_full_circle(self):
        self.begin()
        self.assertIn("甲超时\n第 1 轮 · 乙，到你了", self.due()["text"])
        self.nxt()                                           # 有人应：重新数
        self.due(); self.due()
        self.assertIn("暂停", self.due()["text"])
        self.assertIsNone(C.tick(time.time() + 9999))
        self.assertIn("暂停", C.next_one(C.active()["cur"])[1])
        self.assertIn("入座", C.resume("路人", False)[1])
        ok, r = C.resume("乙", False)
        self.assertIn("继续叫号\n第 ", r["text"])
        C.delivered(r["id"])
        self.assertGreater(C.active()["due"], time.time())

    def test_limit_sources(self):
        self.begin("座位 5分钟")
        self.assertEqual(C.active()["limit"], 300)
        self.assertIn("只有", C.set_minutes("乙", False, "2")[1])
        self.assertTrue(C.set_minutes("甲", False, "不限时")[0])
        self.assertGreater(C.active()["due"], 0)             # 这一位不变
        self.nxt()
        self.assertEqual((C.active()["limit"], C.active()["due"]), (0, 0))
        self.assertIsNone(C.tick(time.time() + 9999))

    def test_default_follows_backend(self):
        self.begin()
        set_config("dinner_callnum_wait_min", "7")
        self.assertEqual(C.active()["limit"], 180)
        self.nxt()
        self.assertEqual(C.active()["limit"], 420)

    def test_auto_off_stops_clock_and_restarts(self):
        self.begin()
        set_config("dinner_callnum_auto", "0")
        self.assertIsNone(self.due())
        self.assertEqual(C.active()["due"], 0)
        set_config("dinner_callnum_auto", "1")
        self.assertIsNone(C.tick())
        self.assertGreater(C.active()["due"], time.time() + 170)

    def test_downtime_grace(self):
        self.begin()
        g = C.active(); g["due"] = time.time() - 3600; C._save(g)
        self.assertIsNone(C.tick())
        self.assertEqual(C.active()["cur"], "甲")
        self.assertGreater(C.active()["due"], time.time() + 50)

    def test_skip_rights_gap_and_not_idle(self):
        self.begin()
        self.assertIn("只有", C.skip("乙", False)[1])
        self.assertIn("刚叫到 甲", C.skip("", True)[1])
        self.due()
        g = C.active(); g["called_at"] -= 10; C._save(g)
        ok, r = C.skip("", True)
        self.assertIn("跳过乙\n第 1 轮 · 丙", r["text"])
        self.assertEqual(C.active()["idle"], 0)

    def test_cleared_with_dinner(self):
        self.begin()
        dinner.stop()
        self.assertIsNone(C.active())
        from changri.core import season
        self.assertIn("callnum_game", season.SEASON_CONFIG_KEYS)


class E2E(unittest.TestCase):
    def setUp(self):
        _clean()
        set_config("ext:dinner", "1")
        SENT.clear(); PUSHED.clear(); PUSH_ERR.clear()
        self.bot = FakeBot(nonebot.get_adapter(Adapter), "B1", BotInfo(id="B1", token="", secret="x" * 16))
        self.n = 0
        dinner.start(3, "无菜", "B1", "DIN")
        for i, n in enumerate("甲乙丙", 1):
            roles.create_role(n, "B1", f"P{i}", f"M{i}")
            self.say(f"入座 {i}", f"M{i}")

    def say(self, text, member="M1", group="DIN"):
        self.n += 1
        ev = GroupMessageCreateEvent.model_validate({
            "id": f"c{self.n}", "content": " " + text, "timestamp": "2026-11-28T00:00:00+08:00",
            "author": {"id": member, "member_openid": member, "union_openid": member, "bot": False},
            "group_id": group, "group_openid": group})
        before = len(SENT)
        asyncio.new_event_loop().run_until_complete(handle_event(self.bot, ev))
        return [str(m) for m in SENT[before:]]

    def tick(self):
        from unittest import mock
        from changri.core import qqsend
        from changri.plugins import dinner as P
        qqsend._md_off_until.clear()
        g = C.active()
        g["due"] = time.time() - 1
        if g["pending"]:
            g["pending"]["next"] = 0
        C._save(g)
        with mock.patch.object(nonebot, "get_bots", lambda: {"B1": self.bot}), mock.patch.object(P, "note_no_push"):
            asyncio.new_event_loop().run_until_complete(P._callnum_tick.__wrapped__())

    def test_flow(self):
        self.assertEqual(self.say("下一位"), [])              # 没开叫号：当没听见
        self.assertEqual(self.say("跳过"), [])
        out = self.say("开始叫号 座位 5分钟", "M2")
        self.assertIn('<qqbot-at-user id="M1" />', out[0])    # 没发过叫号指令，靠入座时记的
        self.assertIn("每人 5 分钟", out[0])
        self.assertEqual(self.say("下一位客人是谁"), [])       # 台词
        self.assertEqual(self.say("跳过这一段"), [])
        self.assertEqual(self.say("下一位", group="别的群"), [])
        self.assertIn("现在轮到 甲", self.say("下一位", "M3")[0])
        self.assertIn('<qqbot-at-user id="M2" />', self.say("下一位")[0])
        self.assertIn("叫号在晚餐那个群", self.say("结束叫号", "M2", "别的群")[0])
        self.assertIn("只有管理员或发起", self.say("跳过", "M3")[0])
        self.tick()
        self.assertEqual(PUSHED[0][0], "DIN")
        self.assertIn('<qqbot-at-user id="M3" />', PUSHED[0][1])
        self.assertIn("乙超时", PUSHED[0][1])
        self.assertIn("从下一位起每人 2 分钟", self.say("叫号时长 2分钟", "M2")[0])
        self.assertIn("叫号结束", self.say("结束叫号", "M2")[0])
        self.assertIn("没有进行中", self.say("结束叫号", "M2")[0])

    def test_push_refused_waits_then_reply_delivers(self):
        from nonebot.adapters.qq.exception import ActionFailed
        from nonebot.drivers import Response
        self.say("开始叫号 座位")
        PUSH_ERR.append(ActionFailed(Response(400, content='{"code":1,"message":"主动消息失败, 无权限"}'.encode())))
        self.tick(); self.tick()
        self.assertEqual((PUSHED, C.active()["cur"]), ([], "乙"))   # 发不出去就停着，不往后跳
        out = self.say("下一位", "M1")                              # 甲不知道已经超时：补发，不再报错
        self.assertEqual(len(out), 1)
        self.assertIn("甲超时", out[0])
        self.assertIn('<qqbot-at-user id="M2" />', out[0])
        self.assertIsNone(C.active()["pending"])

    def test_dinner_end_says_so(self):
        from changri.core import admins
        from unittest import mock
        self.say("开始叫号 随机")
        with mock.patch.object(admins, "is_admin", lambda *a: True):
            self.assertIn("叫号也一起结束", self.say("结束晚餐")[0])


if __name__ == "__main__":
    unittest.main()
