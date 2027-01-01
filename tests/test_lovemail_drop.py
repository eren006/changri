"""心动信掉落（曝光）：没设戏群时、后来补设戏群后会不会掉落，以及关着 / 没地方发时后台和回执说清楚。
起因：2026-12-07 有玩家说「没设戏群，纸条一直没掉落，设了也没掉落」——掉落开关默认是关的，设戏群不会自动打开。"""
import asyncio
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
os.environ["CHANGRI_DB_PATH"] = str(Path(tempfile.mkdtemp()) / "drop.db")

from changri.core import announce, errlog, lovemail, roles, season, publicfeed  # noqa: E402
from changri.core.db import get_conn, init_db, set_config  # noqa: E402


def run(coro):
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()


class DropTests(unittest.TestCase):
    def setUp(self):
        init_db()
        errlog.clear()
        with get_conn() as c:
            for t in ("public_feed", "lovemails", "messages", "role_groups", "roles", "config"):
                c.execute(f"DELETE FROM {t}")
        roles.create_role("甲", "B1", "G1", "M1"); roles.create_role("乙", "B1", "G2", "M2")
        self.a, self.b = (roles.get_role_by_name(n)["id"] for n in "甲乙")
        self.sent = []

    def sender(self, fail=()):
        async def send(bot, group, text):
            if group in fail:
                raise RuntimeError("主动消息失败, 无权限")
            self.sent.append((group, text))
        return send

    def drops(self, group=None):
        return [t for g, t in self.sent if "寄给" in t and (group is None or g == group)]

    def test_no_group_then_set_stage_drops_next_time(self):
        set_config("lovemail_expose", "1"); set_config("lovemail_expose_chance", "100")
        lovemail.add_mail(self.a, self.b, "匿名", "第一封")
        res = run(lovemail.deliver_all(self.sender()))
        self.assertEqual((res["success"], res["public"]), (1, 0))                 # 两个群都没设：信照送，没有掉落
        self.assertFalse(self.drops())
        self.assertFalse(any(r["source"] == "心动信掉落" for r in errlog.read_all()))
        self.assertTrue(any("心动信掉落开着" in w for w in season.stage_warnings()))
        self.assertIn("戏群和公告群都没设", lovemail.drop_note(res))

        set_config("stage_group", "B1|STAGE")                                     # 之后补设戏群：下一次派送就掉落
        lovemail.add_mail(self.a, self.b, "匿名", "第二封")
        res = run(lovemail.deliver_all(self.sender()))
        self.assertEqual(res["public"], 1)
        self.assertIn("第二封", self.drops("STAGE")[0])
        self.assertFalse(any("心动信掉落开着" in w for w in season.stage_warnings()))
        self.assertIn("掉落到了戏群", lovemail.drop_note(res))

    def test_switch_off_is_explained(self):
        set_config("stage_group", "B1|STAGE")                                     # 设了戏群，但掉落开关默认关
        lovemail.add_mail(self.a, self.b, "匿名", "x")
        res = run(lovemail.deliver_all(self.sender()))
        self.assertFalse(self.drops())
        self.assertIn("没打开", lovemail.drop_note(res))
        self.assertTrue(any("心动信掉落" in n for n in announce.public_off_notes()))
        set_config("lovemail_expose", "1")
        self.assertFalse(any("心动信掉落" in n for n in announce.public_off_notes()))

    def test_send_failure_is_reported_to_admin(self):
        set_config("lovemail_expose", "1"); set_config("lovemail_expose_chance", "100")
        set_config("stage_group", "B1|STAGE")
        lovemail.add_mail(self.a, self.b, "匿名", "x")
        res = run(lovemail.deliver_all(self.sender(fail=("STAGE",))))
        self.assertEqual((res["success"], res["public"]), (1, 0))
        self.assertIn("戏群没有收到", lovemail.drop_note(res))

        self.assertEqual(publicfeed.recent(), [])

    def test_retry_only_unsent_letters(self):
        set_config("stage_group", "B1|STAGE")
        set_config("lovemail_expose", "1")
        set_config("lovemail_expose_chance", "100")
        for char in "壹贰":
            self.assertTrue(lovemail.add_mail(self.a, self.b, "匿名", char * 460)[0])

        async def fail_second(bot, group, text):
            if group == "G2" and "贰" in text:
                raise RuntimeError("模拟断网")
            await self.sender()(bot, group, text)

        result = run(lovemail.deliver_all(fail_second))
        self.assertEqual((result["success"], result["fail"], result["public"]), (1, 1, 1))
        self.assertEqual([m["content"] for m in lovemail.pool_all()], ["贰" * 460])
        self.assertNotIn("贰", publicfeed.recent()[0]["text"])
        self.assertEqual(run(lovemail.deliver_all(self.sender()))["success"], 1)
        self.assertFalse(lovemail.pool_all())
        for group in ("G2", "STAGE"):
            for char in "壹贰":
                self.assertEqual(sum(char in t for g, t in self.sent if g == group), 1)

    def test_resume_single_long_letter_and_block_duplicate(self):
        set_config("lovemail_max_len", "2000")
        self.assertTrue(lovemail.add_mail(self.a, self.b, "匿名", "风" * 1200)[0])

        async def first_only(bot, group, text):
            if self.sent:
                raise RuntimeError("模拟断网")
            self.assertTrue((await lovemail.deliver_all(self.sender()))["busy"])
            self.assertFalse(lovemail.revoke(self.a, 1)[0])
            await self.sender()(bot, group, text)

        self.assertEqual(run(lovemail.deliver_all(first_only))["fail"], 1)
        self.assertFalse(lovemail.revoke(self.a, 1)[0])
        self.assertEqual(run(lovemail.deliver_all(self.sender()))["success"], 1)
        text = "".join(t for g, t in self.sent if g == "G2")
        self.assertEqual(text.count("亲爱的"), 1)
        self.assertEqual(text.count("风"), 1200)

    def test_wish_and_gift_try_both_and_record_only_success(self):
        from changri.core import messaging, wishes
        from unittest.mock import patch
        for key, value in dict(stage_group="B1|STAGE", announce_group="B1|ANN", wish_public_send="1",
                               gift_public_send="1", gift_public_target="both", gift_public_chance="100").items():
            set_config(key, value)
        gift = dict(to_role_id=self.b, sign="匿名", title="星星")
        with patch.object(wishes, "broadcast_text", return_value="心愿"), patch.object(season, "phase", return_value="playing"):
            for failed in (("STAGE", "ANN"), ("STAGE",)):
                run(wishes.broadcast({}, self.sender(failed)))
                run(messaging._maybe_broadcast(gift, self.sender(failed)))
                self.assertEqual(len(publicfeed.recent()), 0 if len(failed) == 2 else 2)
        self.assertEqual([g for g, _ in self.sent], ["ANN", "ANN"])

    def test_only_report_reached_groups(self):
        set_config("lovemail_expose", "1")
        set_config("lovemail_expose_chance", "100")
        set_config("lovemail_expose_target", "both")
        set_config("stage_group", "B1|STAGE")
        set_config("announce_group", "B1|ANN")
        lovemail.add_mail(self.a, self.b, "匿名", "x")
        res = run(lovemail.deliver_all(self.sender(fail=("ANN",))))
        self.assertEqual(res["public"], 1)
        self.assertIn("掉落到了戏群。公告群没有收到", lovemail.drop_note(res))

    def test_where_text(self):
        self.assertIn("都没设", announce.where_text("lovemail"))
        set_config("announce_group", "B1|ANN")
        self.assertEqual(announce.where_text("lovemail"), "公告群")               # 没设戏群：退回公告群
        set_config("stage_group", "B1|STAGE")
        self.assertEqual(announce.where_text("lovemail"), "戏群")


if __name__ == "__main__":
    unittest.main()
