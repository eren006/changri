"""晚餐小游戏：我有你没有（规则 + 走真正的 NoneBot 分发看回执和 @），顺带送甜点的个人群限制。"""
import asyncio
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
os.environ.setdefault("CHANGRI_DB_PATH", str(Path(tempfile.mkdtemp()) / "ihave.db"))
os.environ["QQ_BOTS"] = "[]"
os.environ.setdefault("DRIVER", "~fastapi+~httpx+~websockets")

import nonebot  # noqa: E402
from nonebot.adapters.qq import Adapter, Bot as QBot, GroupMessageCreateEvent  # noqa: E402
from nonebot.adapters.qq.config import BotInfo  # noqa: E402

from changri.core import dinner, dinner_ihave as I, roles  # noqa: E402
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


class IHaveRules(unittest.TestCase):
    def setUp(self):
        _clean()
        dinner.start(4, "无菜", "B", "G")
        for i, n in enumerate(["甲", "乙", "丙"], 1):
            dinner.sit(n, i)

    def test_start_checks(self):
        self.assertIn("入座", I.start("丁", False, "B", "G")[1])
        self.assertIn("那个群", I.start("甲", False, "B", "别的群")[1])
        self.assertTrue(I.start("丁", True, "B", "G")[0])               # 管理员没入座也能开
        self.assertIn("已经有一局", I.start("甲", False, "B", "G")[1])
        self.assertEqual(I.active()["fingers"], {"甲": 10, "乙": 10, "丙": 10})

    def test_round_flow_edit_vote_and_make_up(self):
        I.start("甲", False, "B", "G")
        self.assertIn("轮到 甲", I.speak("乙", "我去过冰岛")[1])
        self.assertIn("还没发言", I.vote("乙", True))
        self.assertTrue(I.speak("甲", "我去过冰岛")[0])
        self.assertIn("（改了）", I.speak("甲", "我去过南极")[1])
        self.assertIn("出题", I.vote("甲", True))
        self.assertEqual(I.vote("乙", False), "")
        self.assertEqual(I.vote("乙", True), "")                          # 下一轮前能改，以最后一次为准
        self.assertIn("只有管理员", I.next_round("乙", False)[1])
        ok, r = I.next_round("甲", False)                                # 出题的人自己能「下一轮」
        self.assertTrue(ok)
        self.assertIn("折一根（1 人）\n乙", r["text"])
        self.assertIn("丙 第 1 轮 未选择", r["text"])
        self.assertEqual([n for n, _ in r["at"]], ["丙", "乙"])           # @ 没表态的 + 下一个出题人
        g = I.active()
        self.assertEqual((g["fingers"]["乙"], g["fingers"]["丙"]), (9, 10))
        self.assertIn("没有要补", I.make_up("甲", True)[1])
        self.assertIn("你出题", I.make_up("甲", True, 1)[1])
        self.assertEqual(I.make_up("丙", True), (True, "📝 丙 补上第 1 轮：折，还剩 9 根。"))
        self.assertFalse(I.make_up("丙", True)[0])                       # 只能补一次
        self.assertIn("已经选过", I.make_up("丙", True, 1)[1])
        self.assertEqual(I.active()["fingers"]["丙"], 9)

    def test_out_at_zero_and_skipped_as_speaker(self):
        I.start("甲", False, "B", "G")
        g = I.active(); g["fingers"]["乙"] = 1; I._save(g)
        I.speak("甲", "我养过猫")
        I.vote("乙", True)
        I.vote("丙", False)
        ok, r = I.next_round("", True)
        self.assertIn("离场：乙", r["text"])
        self.assertIn("第 2 轮轮到 丙", r["text"])                           # 乙出局，不再出题
        self.assertIn("出局", I.vote("乙", True))

    def test_ends_after_everyone_spoke_with_final_stats(self):
        set_config("dinner_ihave_auto", "0")                             # 关了自动：最后一题结算就直接公布，不留补选时间
        I.start("甲", False, "B", "G")
        for sp in ("甲", "乙"):
            I.speak(sp, "我做过一件事")
            ok, r = I.next_round(sp, False)
            self.assertFalse(r["ended"])
        I.speak("丙", "我也做过")
        I.vote("甲", True)
        ok, r = I.next_round("丙", False)
        self.assertTrue(r["ended"])
        self.assertIn("所有人都出完题", r["text"])
        self.assertIn("9 根｜甲", r["text"])
        self.assertIn("一直没补的（按没折算）", r["text"])
        self.assertIn("乙 第 1、3 轮 未选择", r["text"])
        self.assertIsNone(I.active())

    def test_no_speech_is_skipped_and_status_hides_choice(self):
        I.start("甲", False, "B", "G")
        ok, r = I.next_round("", True)
        self.assertIn("没发言", r["text"])
        I.speak("乙", "我爬过山")
        I.vote("甲", True)
        st = I.status()
        self.assertIn("已表态（1）：甲", st)
        self.assertIn("还没表态（1）：丙", st)

    def test_dinner_end_clears_and_admin_end(self):
        I.start("甲", False, "B", "G")
        self.assertIn("提前结束", I.end()[1])
        I.start("甲", False, "B", "G")
        dinner.stop()
        self.assertIsNone(I.active())


class IHaveTimer(unittest.TestCase):
    """到点结算、提醒、补折、收尾。tick 传时间，不真等。"""

    def setUp(self):
        _clean()
        dinner.start(4, "无菜", "B", "G")
        for i, n in enumerate(["甲", "乙", "丙"], 1):
            dinner.sit(n, i)
        I.start("甲", False, "B", "G")

    def due(self):
        return I.tick(I.active()["due"] + 1)

    def go(self):
        """到点，并当作发成功了。"""
        msg = self.due()
        self.assertIsNotNone(msg)
        I.delivered(msg["id"])
        return msg

    def set(self, **kw):
        g = I.active()
        g.update(kw)
        I._save(g)

    def test_timeout_settles_lists_owed_every_round(self):
        I.speak("甲", "去过冰岛")
        self.assertIsNone(I.tick(I.active()["due"] - 5))
        I.vote("乙", True)
        self.assertIsNone(I.settle_if_ready())
        m = self.go()
        self.assertIn("去过冰岛」—— 甲", m["text"])
        self.assertIn("丙 第 1 轮 未选择", m["text"])
        self.assertIn("补折 1 折", m["text"])
        self.assertEqual([n for n, _ in m["at"]], ["丙", "乙"])
        I.speak("乙", "去过南极")
        m = self.go()
        self.assertIn("甲 第 2 轮 未选择", m["text"])
        self.assertIn("丙 第 1、2 轮 未选择", m["text"])                   # 欠着的旧轮次一直列
        self.assertIn("写清楚", I.make_up("丙", True)[1])
        self.assertTrue(I.make_up("丙", True, 1)[0])
        self.assertEqual(I.active()["fingers"]["丙"], 9)
        self.assertFalse(I.make_up("丙", True, 1)[0])                     # 同一轮不重复扣
        self.assertEqual(I.active()["fingers"]["丙"], 9)
        self.assertIn("还没结算", I.make_up("丙", True, 3)[1])
        self.assertIn("没有题目", I.make_up("丙", True, 9)[1])

    def test_change_topic_does_not_restart_clock(self):
        I.speak("甲", "一")
        due = I.active()["due"]
        I.speak("甲", "二")
        self.assertEqual(I.active()["due"], due)

    def test_all_voted_settles_now(self):
        I.speak("甲", "去过冰岛")
        I.vote("乙", False)
        self.assertIsNone(I.settle_if_ready())
        I.vote("丙", False)
        m = I.settle_if_ready()
        self.assertIn("没人折", m["text"])
        self.assertNotIn("未选择", m["text"])

    def test_speaker_silent_reminded_then_skipped(self):
        m = self.go()
        self.assertIn("等 甲 出题", m["text"])
        self.assertEqual([n for n, _ in m["at"]], ["甲"])
        m = self.go()
        self.assertIn("跳过", m["text"])
        self.assertNotIn("未选择", m["text"])
        self.assertEqual(I._speaker(I.active()), "乙")

    def last_round(self):
        self.set(idx=2, round=3)
        I.speak("丙", "最后一题")
        I.vote("甲", True)
        return self.go()

    def test_closing_window_then_final(self):
        m = self.last_round()
        self.assertFalse(m["ended"])
        self.assertIn("再留 3 分钟补选", m["text"])
        self.assertIn("题都出完", I.vote("乙", True))
        self.assertIn("题都出完", I.status())
        m = self.go()
        self.assertTrue(m["ended"])
        self.assertIn("乙 第 3 轮 未选择", m["text"])
        self.assertIn("已经结束", I.make_up("乙", True, 3)[1])
        self.assertTrue(I.over_in("G"))
        self.assertTrue(I.start("甲", False, "B", "G")[0])                # 结束了能再开

    def test_closing_ends_once_all_made_up(self):
        self.last_round()
        I.make_up("乙", True, 3)
        m = I.settle_if_ready()
        self.assertTrue(m["ended"])
        self.assertIn("9 根｜甲、乙", m["text"])

    def test_make_up_to_zero(self):
        h = {"1": {"speaker": "甲", "said": "x", "missing": ["乙", "丙"]}}
        self.set(hist=h, idx=1, round=2, fingers={"甲": 5, "乙": 1, "丙": 1})
        self.assertIn("出局", I.make_up("乙", True, 1)[1])
        m = I.settle_if_ready()                                           # 正轮到 TA 出题：跳过
        self.assertIn("已经出局", m["text"])
        self.assertNotIn("乙 第", m["text"])                              # 出局的不再欠
        self.assertIn("出局", I.make_up("乙", True, 1)[1])
        I.make_up("丙", True, 1)
        m = I.settle_if_ready()
        self.assertTrue(m["ended"])
        self.assertIn("只剩 甲", m["text"])

    def test_auto_off_never_fires(self):
        set_config("dinner_ihave_auto", "0")
        I.speak("甲", "x")
        self.assertIsNone(self.due())
        I.vote("乙", True)
        I.vote("丙", True)
        self.assertIsNone(I.settle_if_ready())

    def test_overdue_while_down_gets_grace(self):
        I.speak("甲", "x")
        late = I.active()["due"] + 3600
        self.assertIsNone(I.tick(late))
        self.assertIsNone(I.tick(late + 50))
        self.assertIsNotNone(I.tick(late + 61))

    def test_unsent_pauses_clock_and_retries(self):
        I.speak("甲", "x")
        m = self.due()
        self.assertIsNone(I.unsent("G"))                                  # 正在发，不重复补发
        I.undelivered(m["id"])
        self.assertIsNone(I.unsent("别的群"))
        self.assertIsNone(I.tick(I.active()["pending"]["next"] - 1))
        again = I.tick(I.active()["pending"]["next"] + 1)
        self.assertEqual(again["id"], m["id"])
        self.assertEqual(I.active()["round"], 2)                          # 没发出去不接着往下走
        I.undelivered("别的")
        I.delivered(m["id"])
        self.assertIsNone(I.active()["pending"])

    def test_final_unsent_still_retried(self):
        self.last_round()
        m = self.due()
        I.undelivered(m["id"])
        self.assertIsNone(I.active())
        self.assertEqual(I.tick(I.unsent_game()["pending"]["next"] + 1)["text"], m["text"])

    def test_old_save_upgrades(self):
        g = I.active()
        for k in ("hist", "phase", "due", "reminded", "pending"):
            g.pop(k)
        g.update(prev={"round": 1, "missing": ["丙"]}, round=2, idx=1)
        I._save(g)
        self.assertIsNone(I.tick())
        self.assertIn("hist", I._raw())
        self.assertTrue(I.make_up("丙", True)[0])

    def test_parse(self):
        for t, want in {"": (None, True), "3 折": (3, True), "3 不折": (3, False), "第3轮不折": (3, False), "３ 折手指": (3, True),
                        "不折": (None, False), "3": (3, True), "三": None, "3 随便": None}.items():
            self.assertEqual(I.parse_make_up(t), want, t)
        self.assertEqual(I.parse_make_up("3", False), (3, False))
        self.assertIsNone(I.parse_make_up("3 折", False))


class IHaveE2E(unittest.TestCase):
    def setUp(self):
        _clean()
        set_config("ext:dinner", "1")
        SENT.clear()
        PUSHED.clear()
        PUSH_ERR.clear()
        self.bot = FakeBot(nonebot.get_adapter(Adapter), "B1", BotInfo(id="B1", token="", secret="x" * 16))
        roles.create_role("甲", "B1", "P1", "M1")
        roles.create_role("乙", "B1", "P2", "M2")
        roles.create_role("丙", "B1", "P3", "M3")
        self.n = 0
        dinner.start(3, "无菜", "B1", "DIN")
        for i, n in enumerate(["甲", "乙", "丙"], 1):
            dinner.sit(n, i)

    def say(self, text, member="M1", group="DIN"):
        self.n += 1
        ev = GroupMessageCreateEvent.model_validate({
            "id": f"e{self.n}", "content": " " + text, "timestamp": "2026-11-19T00:00:00+08:00",
            "author": {"id": member, "member_openid": member, "union_openid": member, "bot": False},
            "group_id": group, "group_openid": group})
        before = len(SENT)
        asyncio.new_event_loop().run_until_complete(handle_event(self.bot, ev))
        return [str(m) for m in SENT[before:]]

    def test_silent_votes_and_at_on_next_round(self):
        self.assertEqual(self.say("发言 随便说说"), [])                      # 没开局：「发言」当没听见
        self.assertIn("开局", self.say("开始我有你没有", "M2")[0])
        self.assertEqual(self.say("发言 我去过冰岛", group="别的群"), [])     # 别的群里不算指令
        self.assertEqual(self.say("不折腾了", "M2", group="别的群"), [])
        self.assertIn("🗣️ 甲：我去过冰岛", self.say("发言 我去过冰岛")[0])
        self.assertEqual(self.say("折手指", "M2"), [])                        # 表态不回执
        self.assertIn("出题", self.say("折手指", "M1")[0])                   # 出错照样说
        out = self.say("下一轮")
        self.assertEqual(len(out), 1)
        self.assertIn('<qqbot-at-user id="M2" />', out[0])                  # 下一个出题人：在晚餐群发过指令，真 @
        self.assertIn("@丙", out[0])                                         # 没在这个群发过指令：写名字
        self.assertIn("丙 第 1 轮 未选择", out[0])
        self.assertIn("还剩 9 根", self.say("补折", "M3")[0])
        self.assertEqual(I.active()["fingers"]["丙"], 9)
        self.assertIn("第 2 轮", self.say("我有你没有状态", "M3")[0])
        self.assertIn("只有管理员能用", self.say("结束我有你没有", "M2")[0])

    def tick(self):
        from unittest import mock
        from changri.core import db, qqsend
        from changri.plugins import dinner as P
        qqsend._md_off_until.clear()
        g = I._raw()
        g["due"] = 0 if g.get("pending") else __import__("time").time() - 1
        if g.get("pending"):
            g["pending"]["next"] = 0
        I._save(g)
        with mock.patch.object(nonebot, "get_bots", lambda: {"B1": self.bot}), mock.patch.object(P, "note_no_push"):
            asyncio.new_event_loop().run_until_complete(P._ihave_tick.__wrapped__())

    def test_all_voted_and_timeout_through_nonebot(self):
        self.say("开始我有你没有")
        self.say("发言 [x](y)")
        self.say("折手指", "M2")
        out = self.say("不折", "M3")                                      # 最后一个表态：当场结算
        self.assertIn("第 2 轮轮到 乙", out[0])
        self.say("发言 我养过猫", "M2")
        self.tick()
        self.assertEqual(PUSHED[0][0], "DIN")
        self.assertIn('<qqbot-at-user id="M1" />', PUSHED[0][1])
        self.assertIn("丙 第 2 轮 未选择", PUSHED[0][1])
        self.assertIn("还剩 9 根", self.say("补折 2 折", "M3")[0])
        self.assertIn("用法", self.say("补折 哈哈", "M1")[0])
        self.assertEqual(self.say("补折 2 折", "M3", group="别的群"), [])

    def test_push_refused_is_delivered_by_next_reply(self):
        from nonebot.adapters.qq.exception import ActionFailed
        from nonebot.drivers import Response
        self.say("开始我有你没有")
        self.say("发言 我养过猫")
        PUSH_ERR.append(ActionFailed(Response(400, content='{"code":1,"message":"主动消息失败, 无权限"}'.encode())))
        self.tick()
        self.assertEqual(PUSHED, [])
        out = self.say("折手指", "M2")                                    # 借这条回复把结算补发出来
        self.assertIn("乙 第 1 轮 未选择", out[0])
        self.assertIn("补折 1 折", out[1])                                 # 表态晚了一步：告诉 TA 怎么补
        self.assertIsNone(I.active()["pending"])
        PUSH_ERR.clear()
        self.tick()                                                       # 计时接着走：提醒出题
        self.assertIn("等 乙 出题", PUSHED[0][1])

    def test_bot_offline_waits(self):
        from unittest import mock
        from changri.plugins import dinner as P
        self.say("开始我有你没有")
        with mock.patch.object(nonebot, "get_bots", lambda: {}):
            asyncio.new_event_loop().run_until_complete(P._ihave_tick.__wrapped__())
        self.assertIsNone(I.active()["pending"])

    def test_make_up_after_game_over_says_so(self):
        self.say("开始我有你没有")
        I.end()
        self.assertIn("已经结束", self.say("补折 1 折", "M2")[0])
        self.assertEqual(self.say("发言 随便", "M2"), [])

    def test_dessert_commands_only_in_own_group(self):
        self.assertIn("个人群", self.say("领取甜点")[0])                     # 在晚餐群发：拒绝
        self.assertIn("领到了三道甜点", self.say("领取甜点", group="P1")[0])
        self.assertIn("个人群", self.say("我的甜点", group="P2")[0])         # 别人的个人群也不行


if __name__ == "__main__":
    unittest.main()
