"""写信综（个性化模块）：寄信、额度、赏金、望远镜、羽毛笔、收尾清空、迁移。"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
os.environ.setdefault("CHANGRI_DB_PATH", str(Path(tempfile.mkdtemp()) / "lt.db"))

from changri.core import letters as L, roles, rpg, season  # noqa: E402
from changri.core.db import get_conn, init_db, set_config  # noqa: E402

LETTER = "【收件人】乙\n【内容】今天的月色很好，你呢？\n【日期】三月初五\n【附件】一片银杏叶"


class Letters(unittest.TestCase):
    def setUp(self):
        init_db()
        with get_conn() as c:
            for t in ("letter_effects", "letters", "blocks", "rpg_inventory", "role_groups", "roles", "config"):
                c.execute(f"DELETE FROM {t}")
        for i, n in enumerate("甲乙丙"):
            roles.create_role(n, "B", f"G{i}", f"M{i}")
        self.r = {n: roles.get_role_by_name(n) for n in "甲乙丙"}

    def send(self, who="甲", text=LETTER):
        p = L.parse(text)
        return L.compose(self.r[who], roles.get_role_by_name(p["to"]), p)

    def coins(self, who):
        return next((x["count"] for x in rpg.inventory(self.r[who]["id"]) if x["name"] == L.COIN), 0)

    def test_parse_and_send(self):
        p = L.parse(LETTER + "\n【署名】无名氏")
        self.assertEqual((p["to"], p["date"], p["sign"]), ("乙", "三月初五", "无名氏"))
        ok, reply, out = self.send()
        self.assertTrue(ok)
        self.assertIn("已寄给「乙」", reply)
        rid, text, code = out["deliver"]
        self.assertIn(f"回信 {code}", text)                       # 按钮发不了时照着手打
        self.assertEqual(rid, self.r["乙"]["id"])
        self.assertIn("寄给 乙 的信", text)                       # 抬头让出图画成信纸
        self.assertIn("一片银杏叶", text)
        self.assertTrue(rpg.find_item("写信币") and rpg.find_item("望远镜") and rpg.find_item("羽毛笔"))   # 自动建好
        self.assertFalse(self.send(text="【收件人】乙")[0])          # 没内容
        self.assertFalse(L.compose(self.r["甲"], self.r["甲"], L.parse("【收件人】甲【内容】x"))[0])

    def test_limit_cooldown_reward(self):
        set_config("wl_daily_limit", "2"); set_config("wl_reward", "3"); set_config("wl_min_chars", "8")
        self.assertIn("写信币 +3", self.send()[1])
        self.assertIn("字数不到 8", self.send(text="【收件人】乙【内容】短")[1])
        self.assertEqual(self.coins("甲"), 3)
        self.assertIn("今天已经寄了 2/2", self.send()[1])
        set_config("wl_daily_limit", "0"); set_config("wl_cooldown_min", "30")
        self.assertIn("冷却", self.send()[1])
        self.assertIn("今天已寄 2", L.status(self.r["甲"]["id"]))

    def test_telescope_copies_next_letter(self):
        L.ensure_items()
        self.assertFalse(L.apply_item(self.r["丙"], self.r["甲"], "telescope")[0])   # 背包里没有
        rpg.adjust(self.r["丙"]["id"], "望远镜", 1)
        self.assertTrue(L.apply_item(self.r["丙"], self.r["甲"], "telescope")[0])
        ok, _, out = self.send()
        self.assertEqual(out["copy"][0], self.r["丙"]["id"])
        self.assertIn("望远镜抄录", out["copy"][1])
        self.assertIsNotNone(out["deliver"])
        self.assertIsNone(self.send()[2]["copy"])                                   # 只管下一封

    def test_quill_holds_and_edits(self):
        L.ensure_items()
        rpg.adjust(self.r["丙"]["id"], "羽毛笔", 1)
        L.apply_item(self.r["丙"], self.r["甲"], "quill")
        ok, reply, out = self.send()
        self.assertTrue(ok)
        self.assertIsNone(out["deliver"])                                          # 被截住了
        self.assertEqual(out["held"][0], self.r["丙"]["id"])
        self.assertIn("羽毛笔修改 1", out["held"][1])
        self.assertIn("1. 甲 → 乙", L.held_list(self.r["丙"]["id"]))
        self.assertFalse(L.quill_edit(self.r["丙"]["id"], 2, "x")[0])
        ok, _, letter = L.quill_edit(self.r["丙"]["id"], 1, "我讨厌月亮。")
        self.assertTrue(ok)
        self.assertEqual(letter[0], self.r["乙"]["id"])
        self.assertIn("我讨厌月亮", letter[1])
        self.assertTrue(L.find_for_reply(self.r["乙"]["id"], letter[2]))         # 改完放行的信也能回
        self.assertIn("没有待修改", L.held_list(self.r["丙"]["id"]))

    def test_quill_skips_letter_to_applier(self):
        L.ensure_items()
        rpg.adjust(self.r["丙"]["id"], "羽毛笔", 1)
        L.apply_item(self.r["丙"], self.r["甲"], "quill")
        out = self.send(text="【收件人】丙【内容】给你的信")[2]
        self.assertIsNotNone(out["deliver"])                                       # 寄给拿羽毛笔的人：不截

    def test_wipe_clears_letters(self):
        self.send()
        season.wipe()
        with get_conn() as c:
            self.assertEqual(c.execute("SELECT COUNT(*) FROM letters").fetchone()[0], 0)

    # ---------- 回信 ----------

    def anon(self, who="甲", to="乙", text="今天的月色很好，你呢？"):
        ok, _, out = self.send(who, f"【收件人】{to}\n【内容】{text}\n【署名】匿名")
        self.assertTrue(ok)
        return out["deliver"][2]

    def test_stats_count_letters_and_replies(self):
        """季末报告、往季存档、我的数量、小手机互动都要算上写信综的信，回信也算一封（以前季末报告写死 0）。"""
        from changri.core import extensions, overview, seasonreport
        code = self.anon()                                                     # 甲 匿名寄给 乙
        self.send("甲", "【收件人】丙【内容】给丙的信")                          # 甲 署本名寄给 丙
        L.reply(self.r["乙"], code, L.parse_reply(code + " 回你")[1])           # 乙 回信给 匿名（其实是甲）
        a, b = self.r["甲"]["id"], self.r["乙"]["id"]
        d = seasonreport.stats(a)                                              # 甲只有信，没有别的互动，也要出报告
        self.assertEqual((d["letter_sent"], d["letter_recv"]), (2, 1))
        self.assertEqual((seasonreport.stats(b)["letter_sent"], seasonreport.stats(b)["letter_recv"]), (1, 1))
        self.assertIn("写信综：寄出 2 封，收到 1 封", seasonreport.build(a))
        extensions.set_enabled("letters", True)
        try:
            mine, totals = overview.my_counts(b)
            self.assertIn(("寄信", 1, 5), mine)                                 # 回信占当天的封数
            self.assertIn(("写信综", 3), totals)
        finally:
            extensions.set_enabled("letters", False)
        self.assertNotIn("寄信", [m[0] for m in overview.my_counts(b)[0]])     # 写信综关着不显示
        people = {p["name"]: p for p in overview.interactions(b)["people"]}
        self.assertNotIn("甲", people)                                          # 匿名信、回匿名信都不算到甲的真名上
        people = {p["name"]: p for p in overview.interactions(a)["people"]}
        self.assertEqual((people["丙"]["lt_sent"], people["丙"]["lt_recv"]), (1, 0))
        self.assertEqual((people["乙"]["lt_sent"], people["乙"]["lt_recv"]), (1, 1))   # 甲知道自己寄给了乙；乙回信署的本名

    def test_reply_to_anonymous_letter(self):
        code = self.anon()
        ok, reply, out = L.reply(self.r["乙"], code, L.parse_reply(code + " 我也在看月亮")[1])
        self.assertTrue(ok, reply)
        self.assertIn("回信已寄给「匿名」", reply)
        self.assertNotIn("甲", reply)                                          # 回执里没有真名
        rid, text, code2 = out["deliver"]
        self.assertEqual(rid, self.r["甲"]["id"])                              # 真的送到写信的人手里
        self.assertIn("✉️ 乙 寄给 匿名 的回信\n", text)                          # 回信抬头（作者 2026-12-02 选的 A）
        self.assertIn("寄来的信里写：\n「今天的月色很好，你呢？」\n" + L.QUOTE_RULE, text)   # 原信开头框在正文上面
        self.assertLess(text.index("今天的月色"), text.index("我也在看月亮"))
        self.assertIn("我也在看月亮", text)
        self.assertIn("—— 乙", text)
        self.assertNotEqual(code, code2)

    def test_codes_are_per_letter(self):
        codes = {self.anon(text=f"第{i}封") for i in range(3)}
        self.assertEqual(len(codes), 3)                                         # 同一个人写的几封，暗号都不一样
        for c in codes:
            self.assertRegex(c, r"^[A-Z2-9]{4}$")

    def test_only_receiver_can_use_code(self):
        code = self.anon()
        self.assertFalse(L.reply(self.r["丙"], code, {"content": "x", "sign": "", "date": "", "attachment": ""})[0])
        self.assertFalse(L.reply(self.r["甲"], code, {"content": "x", "sign": "", "date": "", "attachment": ""})[0])
        self.assertTrue(L.reply(self.r["乙"], code.lower(), {"content": "x", "sign": "", "date": "", "attachment": ""})[0])   # 小写也认
        self.assertFalse(L.reply(self.r["乙"], "", {"content": "x", "sign": "", "date": "", "attachment": ""})[0])

    def test_back_and_forth_keeps_anonymous_sign(self):
        code = self.anon()
        out = L.reply(self.r["乙"], code, L.parse_reply(code + " 你是谁？")[1])[2]
        ok, reply, out2 = L.reply(self.r["甲"], out["deliver"][2], L.parse_reply(out["deliver"][2] + " 不告诉你")[1])
        self.assertTrue(ok, reply)
        rid, text, _ = out2["deliver"]
        self.assertEqual(rid, self.r["乙"]["id"])
        self.assertIn("—— 匿名", text)                                          # 默认沿用自己上一封的署名，不会署上「甲」
        self.assertNotIn("甲", text)
        ok, _, out3 = L.reply(self.r["甲"], out["deliver"][2], L.parse_reply(out["deliver"][2] + " 【内容】算了告诉你【署名】甲")[1])
        self.assertIn("—— 甲", out3["deliver"][1])                              # 自己写了署名就照写的

    def test_reply_counts_as_letter(self):
        set_config("wl_daily_limit", "1")
        code = self.anon()
        self.send("乙", "【收件人】丙【内容】先寄一封")
        ok, reply, _ = L.reply(self.r["乙"], code, L.parse_reply(code + " 回你")[1])
        self.assertFalse(ok)
        self.assertIn("今天已经寄了 1/1", reply)

    def test_reply_respects_block(self):
        from changri.core import blocks
        code = self.anon()
        with get_conn() as c:
            c.execute("INSERT INTO blocks(blocker_id, blocked_id, silent, since_ts) VALUES(?,?,0,0)", (self.r["甲"]["id"], self.r["乙"]["id"]))
        ok, reply, _ = L.reply(self.r["乙"], code, L.parse_reply(code + " 回你")[1])
        self.assertFalse(ok)
        self.assertIn("「匿名」已拒绝", reply)
        self.assertNotIn("甲", reply)
        with get_conn() as c:
            c.execute("UPDATE blocks SET silent=1")
        ok, reply, out = L.reply(self.r["乙"], code, L.parse_reply(code + " 回你")[1])
        self.assertTrue(ok)                                                     # 静默拉黑：看着寄出去了
        self.assertIsNone(out["deliver"])                                       # 其实不送
        self.assertIsNotNone(blocks.get_block(self.r["甲"]["id"], self.r["乙"]["id"]))

    def test_telescope_and_quill_do_not_see_real_name(self):
        L.ensure_items()
        code = self.anon()
        rpg.adjust(self.r["丙"]["id"], "望远镜", 1)
        L.apply_item(self.r["丙"], self.r["乙"], "telescope")
        out = L.reply(self.r["乙"], code, L.parse_reply(code + " 回你")[1])[2]
        self.assertIn("寄给 匿名 的信", out["copy"][1])
        self.assertNotIn("甲", out["copy"][1])
        self.assertNotIn("今天的月色", out["copy"][1])                           # 原信内容只给收信人看
        self.assertNotIn(code, out["copy"][1])
        rpg.adjust(self.r["丙"]["id"], "羽毛笔", 1)
        L.apply_item(self.r["丙"], self.r["乙"], "quill")
        set_config("wl_cooldown_min", "0")
        out = L.reply(self.r["乙"], code, L.parse_reply(code + " 再回你")[1])[2]
        self.assertNotIn("甲", out["held"][1])
        self.assertIn("乙 → 匿名", L.held_list(self.r["丙"]["id"]))

    def test_parse_reply(self):
        self.assertEqual(L.parse_reply("K7Q2 你好 呀")[0], "K7Q2")
        self.assertEqual(L.parse_reply("K7Q2 你好 呀")[1]["content"], "你好 呀")
        code, p = L.parse_reply("#k7q2\n【内容】长信\n【署名】无名")
        self.assertEqual((code, p["content"], p["sign"]), ("k7q2", "长信", "无名"))
        self.assertEqual(L.parse_reply("")[0], "")
        code = self.anon()
        ok, reply, _ = L.reply(self.r["乙"], code, L.parse_reply(code)[1])
        self.assertFalse(ok)
        self.assertIn(f"回信 {code} 你想说的话", reply)

    def test_parse_reply_shorthand_with_attachment(self):
        """老写法「回信 暗号 内容」后面也能接【附件】【署名】（作者 2026-12-02）。"""
        code, p = L.parse_reply("AB3C 我也在看月亮\n【附件】一张照片\n【署名】绫")
        self.assertEqual((code, p["content"], p["attachment"], p["sign"]), ("AB3C", "我也在看月亮", "一张照片", "绫"))
        self.assertEqual(L.parse_reply("AB3C 我【笑】了")[1]["content"], "我【笑】了")
        code, p = L.parse_reply("AB3C\n【内容】好\n【日期】\n【附件】银杏叶\n【署名】")
        self.assertEqual((p["content"], p["attachment"], p["sign"]), ("好", "银杏叶", ""))

    def test_pick_card(self):
        text, btns, plain = L.pick_card(self.r["甲"]["id"])
        self.assertIn("选一个人", text)
        cmds = {label: cmd for label, cmd, _ in btns}
        self.assertEqual(cmds["乙"], "发送信件\n收件人：乙\n内容：\n日期：\n附件：\n署名：")
        self.assertNotIn("甲", cmds)                                            # 不含自己
        self.assertTrue(all(not send for label, _, send in btns if label != "帮助"))   # 点名字只填进输入框
        self.assertIn("可以写给：", plain)
        p = L.parse(cmds["乙"].split("\n", 1)[1].replace("内容：", "内容：你好"))
        self.assertEqual((p["to"], p["content"], p["sign"]), ("乙", "你好", ""))                       # 署名空着就用本名

    def test_cost_for_wish_and_date(self):
        from changri.core import extensions
        self.assertEqual(L.check_cost(self.r["甲"]["id"], "date"), "")                 # 没开写信综：不收
        extensions.set_enabled("letters", True)
        set_config("wl_date_cost", "3")
        self.assertEqual(L.check_cost(self.r["甲"]["id"], "wish"), "")                 # 心愿没设：不收
        self.assertIn("要花 3 个写信币，你只有 0 个", L.check_cost(self.r["甲"]["id"], "date"))
        L.ensure_items()
        rpg.adjust(self.r["甲"]["id"], L.COIN, 5)
        self.assertEqual(L.check_cost(self.r["甲"]["id"], "date"), "")
        self.assertIn("还剩 2 个", L.pay(self.r["甲"]["id"], "date"))
        extensions.set_enabled("letters", False)


if __name__ == "__main__":
    unittest.main()
