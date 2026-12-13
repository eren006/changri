"""短信公开掉落：每条送到的短信都按概率掉到群里，跟出没出岔子无关；出了岔子的掉出去的是改过的那版（作者 2026-12-07 定）。"""
import asyncio
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
os.environ.setdefault("CHANGRI_DB_PATH", str(Path(tempfile.mkdtemp()) / "sms_drop.db"))

from changri.core import announce, extensions, publicfeed, roles, sendmsg  # noqa: E402
from changri.core.db import get_conn, init_db, set_config  # noqa: E402


class Sent(list):
    async def __call__(self, bot, gid, text, *a, **k):
        self.append((gid, text))
        return "mid"


def run(coro):
    return asyncio.new_event_loop().run_until_complete(coro)


class SmsDrop(unittest.TestCase):
    def setUp(self):
        from types import SimpleNamespace
        from unittest import mock
        from changri.core import phonegate
        _p = mock.patch.object(phonegate, "season", SimpleNamespace(phase=lambda: "playing"))
        _p.start(); self.addCleanup(_p.stop)
        init_db()
        with get_conn() as c:
            for t in ("messages", "chaos_letters", "public_feed", "role_groups", "roles", "config"):
                c.execute(f"DELETE FROM {t}")
        for i, n in enumerate("甲乙丙"):
            roles.create_role(n, "B", f"G{i}", f"M{i}")
        self.r = {n: roles.get_role_by_name(n) for n in "甲乙丙"}
        set_config("sms_cooldown_sec", "0")
        set_config(announce.STAGE, "B|STAGE")
        extensions.set_enabled("chaos_letter", False)

    def drops(self, sent):
        return [t for g, t in sent if g == "STAGE"]

    def test_default_off(self):
        sent = Sent()
        ok, _ = run(sendmsg.send(self.r["甲"], self.r["乙"], "sms", "", "测试", "", sent))
        self.assertTrue(ok)
        self.assertEqual(self.drops(sent), [])

    def test_plain_sms_drops_without_chaos(self):
        """混乱短信没开、短信原样送到，也照样按概率掉落（以前只有出了岔子才播）。"""
        set_config("letter_public_send", "1"); set_config("letter_public_chance", "100")
        sent = Sent()
        ok, _ = run(sendmsg.send(self.r["甲"], self.r["乙"], "sms", "", "测试", "", sent))
        self.assertTrue(ok)
        d = self.drops(sent)
        self.assertEqual(len(d), 1, sent)
        self.assertIn("甲 发给 乙", d[0]); self.assertIn("「测试」", d[0])
        self.assertIn("测试", publicfeed.recent()[-1]["text"])                     # 小手机公开播报里也有

    def test_chance_zero(self):
        set_config("letter_public_send", "1"); set_config("letter_public_chance", "0")
        sent = Sent()
        run(sendmsg.send(self.r["甲"], self.r["乙"], "sms", "", "测试", "", sent))
        self.assertEqual(self.drops(sent), [])

    def test_chaos_drops_changed_version(self):
        """出了岔子的：掉出去的是改过的那版，不是原文；写原本发给谁（不说漏误投）。"""
        extensions.set_enabled("chaos_letter", True)
        for k in ("chaos_typo", "chaos_lose", "chaos_blackout", "chaos_reverse", "chaos_sign"):
            set_config(k, "0")
        set_config("chaos_mis", "100"); set_config("chaos_torn", "100")
        set_config("letter_public_send", "1"); set_config("letter_public_chance", "100")
        sent = Sent()
        ok, _ = run(sendmsg.send(self.r["甲"], self.r["乙"], "sms", "", "今天的月色很好呀你呢", "", sent))
        self.assertTrue(ok)
        d = self.drops(sent)
        self.assertEqual(len(d), 1, sent)
        self.assertIn("甲 发给 乙", d[0])
        self.assertIn("后半截被撕走了", d[0])
        self.assertNotIn("今天的月色很好呀你呢", d[0])

    def test_reply_to_alias_shows_alias(self):
        """回给化名的短信掉落时，收件人写化名，不写化名背后是谁。"""
        from changri.core import aliases, messaging
        set_config("allow_custom_sign", "1")
        ok, why, aid = aliases.claim(self.r["甲"]["id"], self.r["乙"]["id"], "夜莺")
        self.assertTrue(ok, why)
        set_config("letter_public_send", "1"); set_config("letter_public_chance", "100")
        mid = messaging.queue_message("sms", self.r["乙"]["id"], self.r["甲"]["id"], "", "你是谁", "乙（回你的化名「夜莺」）", alias_id=aid)
        sent = Sent()
        self.assertTrue(run(messaging.deliver(mid, sent)))
        run(sendmsg.after_delivered(mid, sent))
        d = self.drops(sent)
        self.assertEqual(len(d), 1, sent)
        self.assertIn("发给 夜莺", d[0]); self.assertNotIn("发给 甲", d[0])


    def test_hide_receiver(self):
        """后台开了「掉落时不写收信人」：只写「发给 某人」，寄信人照写；默认关着照旧写名字。"""
        set_config("letter_public_send", "1"); set_config("letter_public_chance", "100")
        set_config("letter_hide_receiver", "1")
        sent = Sent()
        ok, _ = run(sendmsg.send(self.r["甲"], self.r["乙"], "sms", "", "测试", "", sent))
        self.assertTrue(ok)
        d = self.drops(sent)
        self.assertEqual(len(d), 1, sent)
        self.assertIn("甲 发给 某人", d[0]); self.assertNotIn("乙", d[0])
        self.assertNotIn("乙", publicfeed.recent()[-1]["text"])

    def test_hide_sender(self):
        """寄信人选了匿名：写「有人 发给 乙」。"""
        set_config("letter_public_send", "1"); set_config("letter_public_chance", "100")
        set_config("letter_hide_sender", "1")
        sent = Sent()
        run(sendmsg.send(self.r["甲"], self.r["乙"], "sms", "", "测试", "", sent))
        d = self.drops(sent)
        self.assertEqual(len(d), 1, sent)
        self.assertIn("有人 发给 乙", d[0]); self.assertNotIn("甲", d[0])


if __name__ == "__main__":
    unittest.main()
