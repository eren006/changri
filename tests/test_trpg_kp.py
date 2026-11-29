"""KP 工具：/st @某人、/rav @某人、/team sc|st|r、/log 续接码。走真正的 NoneBot 事件分发。"""
import asyncio
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
os.environ["CHANGRI_DB_PATH"] = str(Path(tempfile.mkdtemp()) / "kp.db")
os.environ["QQ_BOTS"] = "[]"
os.environ.setdefault("DRIVER", "~fastapi+~httpx+~websockets")

import nonebot  # noqa: E402
from nonebot.adapters.qq import Adapter, Bot as QBot, GroupMessageCreateEvent  # noqa: E402
from nonebot.adapters.qq.config import BotInfo  # noqa: E402

from changri.core import dice, trpg, trpglog  # noqa: E402
from changri.core.db import get_conn, init_db, set_config  # noqa: E402

nonebot.init(qq_bots=[], command_start={"/", ".", "。", ""}, log_level="WARNING")
nonebot.get_driver().register_adapter(Adapter)
init_db()
from changri.core import extensions  # noqa: E402

extensions.load_all()
from nonebot.message import handle_event  # noqa: E402

SENT: list = []


class FakeBot(QBot):
    async def send(self, event, message, **kw):
        SENT.append(message)


class KP(unittest.TestCase):
    def setUp(self):
        with get_conn() as c:
            for t in ("trpg_team_members", "trpg_teams", "trpg_growth_marks", "trpg_log_members", "trpg_log_lines", "trpg_logs",
                      "trpg_attr_history", "trpg_active", "trpg_card_attrs", "trpg_cards", "trpg_identities", "trpg_players",
                      "admins", "config"):
                c.execute(f"DELETE FROM {t}")
            c.execute("INSERT INTO admins(bot_id, member_openid, note, created_ts) VALUES('B1','KP','',0)")
        set_config("dice_card", "0")
        set_config("long_as_image", "0")
        self.bot = FakeBot(nonebot.get_adapter(Adapter), "B1", BotInfo(id="B1", token="", secret="x" * 16))
        for g in ("G1", "G2"):
            trpg.set_mode(g, "trpg")
        self.n = 0

    def say(self, text, member="M1", group="G1", at=()):
        self.n += 1
        people = [{"scope": "single", "bot": False, "is_you": False, "id": o, "member_openid": o, "username": o} for o in at]
        ev = GroupMessageCreateEvent.model_validate({
            "id": f"kp{self.n}", "content": " " + text + "".join(f" <@{o}>" for o in at) + " ", "timestamp": "2026-11-13T00:00:00+08:00",
            "author": {"id": member, "member_openid": member, "union_openid": member, "bot": False},
            "group_id": group, "group_openid": group, "mentions": people})
        SENT.clear()
        asyncio.new_event_loop().run_until_complete(handle_event(self.bot, ev))
        return "\n".join(str(m) for m in SENT)

    def card(self, member):
        pid = trpg.player_for(member, "G1", create=False)
        return trpg.active_card("G1", pid) if pid else None

    def val(self, member, name):
        return trpg.get_attr(self.card(member)["id"], name)

    # ---- /st @某人 ----

    def test_st_other_needs_admin(self):
        self.say("st 生命10", "M1")
        self.say("st 生命12", "M2")
        self.assertIn("需要机器人管理员", self.say("st 生命-3", "M1", at=["M2"]))
        self.assertEqual((self.val("M1", "生命"), self.val("M2", "生命")), (10, 12))      # 谁的都没动
        self.assertIn("需要机器人管理员", self.say("st", "M1", at=["M2"]))

    def test_st_other_by_admin(self):
        self.say("st 生命12 侦查60", "M2")
        self.say("log new 团", "KP")
        out = self.say("st 生命-3", "KP", at=["M2"])
        self.assertIn("12 -3 → 9", out)
        self.assertIsNone(self.card("KP"))                                              # 没给 KP 自己建卡
        hist = trpg.card_history(self.card("M2")["id"])
        self.assertTrue(any(h["source"] == "管理员修改" and h["log_id"] == trpglog.current("G1")["id"] for h in hist))
        self.assertIn("侦查", self.say("st", "KP", at=["M2"]))
        self.assertIn("已删掉", self.say("st del 侦查", "KP", at=["M2"]))
        self.assertIn("不能清空", self.say("st clr", "KP", at=["M2"]))
        self.assertEqual(self.val("M2", "生命"), 9)
        self.assertIn("一次只能", self.say("st 生命-1", "KP", at=["M2", "M3"]))
        self.assertIn("还没有角色卡", self.say("st 生命-1", "KP", at=["M9"]))
        self.assertIsNone(self.card("M9"))

    def test_st_other_shows_target_status(self):
        set_config("dice_status", "1")
        self.say("st 生命10", "KP")
        self.say("st 生命12", "M2")
        self.say("log new 团", "KP")
        self.assertIn("当前：HP 9", self.say("st 生命-3", "KP", at=["M2"]))                # 被 @ 的人的，不是 KP 自己的
        self.assertNotIn("当前：", "".join(l["text"] for l in trpglog.lines(trpglog.current("G1")["id"])))

    def test_rav_and_team_cards_have_no_status(self):
        set_config("dice_status", "1")
        set_config("dice_card", "1")
        self.say("st 力量50 理智60", "M1")
        self.say("st 力量50 理智60", "M2")
        self.say("team 队 add", "M1")
        for out in (self.say("rav 力量", "M1", at=["M2"]), self.say("team 队 sc 1/1", "KP"), self.say("team 队 r d6", "M1")):
            self.assertTrue(out)
            self.assertNotIn("SAN ", out)

    def test_st_at_self_is_own_card(self):
        self.say("st 生命10", "M1")
        self.say("st 生命-1", "M1", at=["M1"])
        self.assertEqual(self.val("M1", "生命"), 9)

    # ---- /rav @某人 ----

    def test_rav_reads_each_card(self):
        self.say("st 力量80 潜行30", "M1")
        self.say("st 力量40 侦查50", "M2")
        with mock.patch("changri.core.dice.random.randint", lambda a, b: 4):
            out = self.say("rav 力量", "M1", at=["M2"])
            self.assertIn("/80", out)
            self.assertIn("/40", out)
            out = self.say("rav 潜行 侦查", "M1", at=["M2"])
            self.assertIn("/30", out)
            self.assertIn("/50", out)
            out = self.say("rav 力量", "KP", at=["M1", "M2"])                              # KP 替两个人掷
            self.assertLess(out.index("/80"), out.index("/40"))
            out = self.say("rav 力量 vs 侦查", "M1", at=["M2"])
            self.assertIn("/50", out)
        self.assertIn("不能和自己", self.say("rav 力量", "M1", at=["M1"]))
        self.assertIn("最多 @ 两个", self.say("rav 力量", "M1", at=["M1", "M2", "M3"]))
        self.assertIn("乙方：被 @ 的这位还没有角色卡", self.say("rav 力量", "M1", at=["M9"]))

    def test_rav_split(self):
        f = dice._oppose_split
        self.assertEqual(f("力量"), ["力量"])
        self.assertEqual(f("力量 60 敏捷 50"), ["力量 60", "敏捷 50"])
        self.assertEqual(f("b 力量 +10 困难 敏捷"), ["b 力量 +10", "困难 敏捷"])
        self.assertEqual(dice._skill_only("b2 困难 力量60+10"), "力量")
        self.assertEqual(dice._skill_only("力量 60"), "力量")
        mine = lambda n: ("甲", 80)                                                      # noqa: E731
        other = lambda n: ("乙", 40)                                                     # noqa: E731
        self.assertIn("/40", dice.coc_oppose("力量 60", mine, other=other))                 # 我写的 60 不算到对方头上
        for bad in ("60", "b", "", "力量 敏捷 体质"):
            self.assertIn("格式", dice.coc_oppose(bad, mine, other=other), bad)

    # ---- /team ----

    def team(self):
        for m in ("M1", "M2", "M3"):
            self.say("team 队 add", m)

    def test_team_sc(self):
        self.say("st 理智60", "M1")
        self.say("st 理智6", "M2")
        self.team()
        self.assertIn("机器人管理员", self.say("team 队 sc 1/1d6", "M1"))
        for bad in ("", "1", "1/1d6 50", "x/y"):
            self.assertIn("格式", self.say(f"team 队 sc {bad}", "KP"), bad)
        self.assertEqual(self.val("M1", "SAN"), 60)
        self.say("log new 团", "KP")
        out = self.say("team 队 sc 6/6", "KP")
        self.assertIn("60 → 54", out)
        self.assertIn("6 → 0", out)
        self.assertIn("永久疯狂", out)
        self.assertIn("智力检定", out)
        self.assertIn("还没有角色卡", out)
        self.assertEqual((self.val("M1", "SAN"), self.val("M2", "SAN")), (54, 0))
        self.assertTrue(any(h["source"] == "理智损失" for h in trpg.card_history(self.card("M1")["id"])))
        self.say("切换规则 dnd", "KP")
        self.assertIn("DND 里没有", self.say("team 队 sc 1/1", "KP"))

    def test_team_sc_dg_breaking_point(self):
        self.say("切换规则 dg")
        self.say("st 理智50 意志10 崩溃点45", "M1")
        self.say("team 队 add", "M1")
        out = self.say("team 队 sc 6/6", "KP")
        self.assertIn("50 → 44", out)
        self.assertIn("崩溃点重设为 44 - 10 = 34", out)
        self.assertEqual(self.val("M1", "崩溃点"), 34)

    def test_team_st_and_roll(self):
        self.say("st 生命10", "M1")
        self.say("st 力量50", "M2")                       # 没有生命，也算不出来：只有 TA 没改
        self.team()
        self.assertIn("机器人管理员", self.say("team 队 st 生命-3", "M1"))
        self.assertIn("要改什么", self.say("team 队 st", "KP"))
        out = self.say("team 队 st 生命-3", "KP")
        self.assertEqual(self.val("M1", "生命"), 7)
        self.assertIn("没改", out)
        self.assertIn("还没有角色卡", out)
        out = self.say("team 队 r 1d6", "M1")               # 掷骰谁都能用，没卡也能掷
        self.assertEqual(out.count("掷了 D6"), 3, out)
        self.assertEqual(self.say("team 队 r 999d6", "M1").count("超出范围"), 1)
        self.assertIn("不支持", self.say("team 队 r 3#d6", "M1"))

    # ---- /log 续接码 ----

    def code(self, **kw):
        out = self.say("log code", **kw)
        self.assertIn("续接码：", out)
        return out.split("续接码：")[1][:8]

    def test_move_log(self):
        self.say("log new 战役", "M1")
        self.say("说 第一句", "M1")
        log = trpglog.current("G1")
        self.assertIn("只有开启这个 log 的人", self.say("log code", "M2"))
        code = self.code(member="M1")
        self.assertNotIn(code, "".join(l["text"] for l in trpglog.lines(log["id"])))         # 码不进 log
        self.assertIn("本来就在这个群", self.say(f"log 续接 {code}", "M1"))
        self.say("log new 占位", "M1", group="G2")
        self.assertIn("没结束的 log「占位」", self.say(f"log 续接 {code}", "M1", group="G2"))
        self.say("log end", "M1", group="G2")
        self.assertIn("已搬到这个群", self.say(f"log 续接 {code.lower()}", "M1", group="G2"))      # 上次没搬成，码还能用
        self.assertIsNone(trpglog.current("G1"))
        now = trpglog.current("G2")
        self.assertEqual((now["id"], now["token"], now["status"]), (log["id"], log["token"], "on"))
        self.say("说 第二句", "M1", group="G2")
        texts = [l["text"] for l in trpglog.lines(log["id"])]
        self.assertTrue(any("第一句" in t for t in texts) and any("第二句" in t for t in texts))
        self.assertIn("不对或者过期", self.say(f"log 续接 {code}", "M1"))                      # 用一次就作废

    def test_move_code_expires_replaced_and_renamed(self):
        log, _ = trpglog.new_log("G1", "战役", "M1")
        old = trpglog.make_move_code(log)
        new = trpglog.make_move_code(log)
        self.assertIsNone(trpglog.use_move_code("G2", old)[0])                              # 新码一发旧码就作废
        with mock.patch("changri.core.trpglog.time.time", lambda: __import__("time").monotonic() + 10**10):
            self.assertIsNone(trpglog.use_move_code("G2", new)[0])
        trpglog.finish("G1")
        trpglog.new_log("G2", "战役", "M2")
        trpglog.finish("G2")
        moved, note = trpglog.use_move_code("G2", new)                                      # 已结束的也能搬
        self.assertEqual((moved["name"], moved["status"], moved["ended_ts"]), ("战役2", "on", None))
        self.assertIn("改叫", note)
        self.assertIsNone(trpglog.use_move_code("G2", "")[0])
        gone = trpglog.make_move_code(moved)
        trpglog.delete(moved["id"])
        self.assertIsNone(trpglog.use_move_code("G1", gone)[0])


if __name__ == "__main__":
    unittest.main()
