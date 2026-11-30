"""匿名（自定义署名）能按名字回、不能冒充别人、在同一个收件人那里不能重复；「我的匿名」一览。"""
import asyncio
import os
import tempfile
import unittest

os.environ["CHANGRI_DB_PATH"] = os.path.join(tempfile.mkdtemp(), "t.db")

from changri.core import aliases, charprofile, formats, messaging, phoneview, roles, sendmsg  # noqa: E402
from changri.core.db import get_conn, init_db, set_config  # noqa: E402


class AnonReply(unittest.TestCase):
    def setUp(self):
        init_db()
        with get_conn() as c:
            for t in ("messages", "phone_aliases", "role_profiles", "role_former_names", "role_groups", "roles", "config", "seasons"):
                c.execute(f"DELETE FROM {t}")
            c.execute("INSERT INTO seasons(name,start_date,end_date,status) VALUES('S','2000-01-01','2099-01-01','running')")
        set_config("sms_cooldown_sec", "0")
        set_config("gift_cooldown_sec", "0")
        for n in "甲乙丙":
            roles.create_role(n, "B1", "P" + n, "M" + n)
        self.a, self.b, self.c = (roles.get_role_by_name(n) for n in "甲乙丙")
        self.out = []

    def send(self, me, to, sign, text="你好", kind="sms"):
        async def fn(bot, gid, body, buttons=None):
            self.out.append((gid, body, [(b.label, b.cmd) for b in buttons or []]))
        fn.buttons_ok = True
        self.fn = fn
        return asyncio.run(sendmsg.send(me, to, kind, "玫瑰" if kind == "gift" else "", text, sign, fn))

    def test_reply_goes_back_without_revealing(self):
        self.assertTrue(self.send(self.a, self.b, "黑猫")[0], self.out)
        gid, body, btns = self.out[-1]
        self.assertEqual((gid, btns), ("P乙", [("回短信", "短信 黑猫 ")]))
        self.assertNotIn("甲", body)
        x = aliases.find_for(self.b["id"], "黑猫")
        ok, text = asyncio.run(aliases.send(self.b, x["id"], "你是谁", self.fn))
        self.assertTrue(ok)
        self.assertIn("黑猫", text)
        self.assertNotIn("甲", text)
        gid, body, btns = self.out[-1]
        self.assertEqual((gid, btns), ("P甲", [("用「黑猫」回", "黑猫短信 乙 ")]))
        self.assertIn("回你的化名「黑猫」", body)
        self.assertTrue(self.send(self.a, self.b, "黑猫", "猜")[0])                   # 自己接着用
        self.assertIsNone(aliases.find_for(self.c["id"], "黑猫"))                     # 丙没收到过，回不了

    def test_second_person_refused_per_target(self):
        self.send(self.a, self.b, "Black猫")
        for s in ("Black猫", "black猫", "ＢＬＡＣＫ猫", "black\u200b猫"):
            ok, why = self.send(self.c, self.b, s)
            self.assertFalse(ok, s)
            self.assertIn("不能再使用", why)
        self.assertFalse(aliases.create(self.c["id"], self.b["id"], "black猫")[0])     # 小手机建化名也一样
        self.assertTrue(self.send(self.c, self.a, "Black猫")[0])                       # 换一个收件人可以
        with get_conn() as c:
            self.assertEqual(c.execute("SELECT COUNT(*) FROM messages WHERE from_role_id=? AND to_role_id=?", (self.c["id"], self.b["id"])).fetchone()[0], 0)

    def test_no_impersonation(self):
        charprofile.set_short(self.c, "小C")
        for s in ("乙", "丙", "小C", "小c", "小Ｃ", "丙\u200b"):
            self.assertFalse(self.send(self.a, self.b, s)[0], s)
        self.assertEqual(self.out, [])
        for s in ("管理员", "a b", "短信王", "黑@猫", "十三个字的匿名名字太长了啊呀"):
            self.assertFalse(self.send(self.a, self.b, s)[0], s)
        self.assertTrue(self.send(self.a, self.b, "甲")[0])                            # 署自己本名 = 不匿名
        self.assertEqual(self.out[-1][2], [("回短信", "短信 甲 ")])
        self.send(self.a, self.b, "Cat")
        self.assertIn("匿名", charprofile.set_short(self.c, "cat"))                    # 反过来：也不能改名叫别人的匿名

    def test_gift_and_limit_and_phone(self):
        self.assertTrue(self.send(self.a, self.b, "黑猫", kind="gift")[0])
        self.assertEqual(self.out[-1][2], [("回短信", "短信 黑猫 ")])
        for s in ("一号", "二号", "三号"):
            self.assertTrue(self.send(self.a, self.b, s)[0])
        self.assertTrue(aliases.create(self.a["id"], self.b["id"], "夜莺")[0])         # 自定义署名不占小手机的 3 个名额
        names = {r["name"] for r in phoneview.inbox(self.b)}
        self.assertTrue({"黑猫", "一号"} <= names)
        self.assertFalse({"甲", "夜莺"} & names)                                       # 没发过的化名收件人看不到

    def test_overview_card(self):
        self.send(self.a, self.b, "黑猫")
        aliases.create(self.c["id"], self.b["id"], "夜莺")
        ov = aliases.overview(self.b["id"])
        self.assertEqual([(x["alias"], x["other"]) for x in ov["received"]], [("黑猫", "")])
        text, btns = formats.anon_card(ov)
        self.assertNotIn("甲", text)
        self.assertEqual([b.cmd for b in btns], ["短信 黑猫 "])
        text, btns = formats.anon_card(aliases.overview(self.a["id"]))
        self.assertIn("黑猫 → 乙", text)
        self.assertEqual(btns[0].cmd, "黑猫短信 乙 ")

    def test_blocked_not_visible(self):
        self.assertTrue(self.send(self.a, self.b, "黑猫")[0])
        with get_conn() as c:
            c.execute("UPDATE messages SET status='failed', error='被拉黑（静默）'")
        self.assertIsNone(aliases.find_for(self.b["id"], "黑猫"))
        self.assertEqual(aliases.overview(self.b["id"])["received"], [])
        self.assertEqual(aliases.threads(self.b["id"]), [])

    def test_chaos_keeps_alias_and_misdelivery_stays_out(self):
        set_config("ext:chaos_letter", "1")
        for k in ("typo", "tail", "redact", "reverse", "torn"):
            set_config("chaos_" + k, "0")
        set_config("chaos_sign", "100"); set_config("chaos_mis", "100")
        ok, why = self.send(self.a, self.b, "黑猫")
        self.assertTrue(ok, why)
        with get_conn() as c:
            m = c.execute("SELECT * FROM messages").fetchone()
        self.assertEqual((m["sign"], m["to_role_id"], m["alias_id"]), ("黑猫", self.c["id"], None))
        self.assertTrue(m["orig_alias"])
        self.assertEqual(self.out[0][2], [])


if __name__ == "__main__":
    unittest.main()
