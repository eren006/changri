"""催没绑 QQ：只在连了 QQ 小号时；回复后面那句每人每天一次；定时 @ 到点才跑、每人最多几天、发不出去不算次数；总览列出没绑的人。"""
import asyncio
import os
import tempfile
import time
import unittest

os.environ["CHANGRI_DB_PATH"] = os.path.join(tempfile.mkdtemp(), "t.db")

from changri.core import bindnag, roles  # noqa: E402
from changri.core.db import get_conn, init_db, set_config  # noqa: E402


def at(hh, mm=0, day=0):
    """今天（往后 day 天）hh:mm 的时间戳。"""
    t = time.localtime()
    return time.mktime((t.tm_year, t.tm_mon, t.tm_mday + day, hh, mm, 0, 0, 0, -1))


class BindNagTest(unittest.TestCase):
    def setUp(self):
        init_db()
        with get_conn() as c:
            for t in ("person_qq", "role_groups", "roles", "config"):
                c.execute(f"DELETE FROM {t}")
        for n in "甲乙丙":
            roles.create_role(n, "B1", "G" + n, "M" + n)
        with get_conn() as c:
            self.a, self.b, self.c = [r["id"] for r in c.execute("SELECT id FROM roles ORDER BY id")]
            c.execute("UPDATE roles SET is_npc=1 WHERE id=?", (self.c,))          # 丙是 NPC，不催
        self.assertEqual(roles.bind_qq(self.b, "123456"), "")                   # 乙绑过了
        set_config("qqlink_on", "1")

    def test_only_with_qq_link(self):
        set_config("qqlink_on", "0")
        self.assertFalse(bindnag.enabled())
        self.assertEqual(bindnag.take_tail(self.a), "")
        set_config("qqlink_on", "1")
        set_config("bind_nag", "0")
        self.assertFalse(bindnag.enabled())

    def test_unbound_skips_npc_and_bound(self):
        self.assertEqual([r["id"] for r in bindnag.unbound()], [self.a])

    def test_tail_once_a_day(self):
        now = at(15)
        text = bindnag.take_tail(self.a, now)
        self.assertIn("复盘里也记不到", text)
        self.assertIn("绑定QQ", text)
        self.assertEqual(bindnag.take_tail(self.a, now + 60), "")
        self.assertTrue(bindnag.take_tail(self.a, at(15, day=1)))              # 第二天再提醒
        self.assertEqual(bindnag.take_tail(self.b, now), "")                   # 绑过的不提醒

    def test_daily_window(self):
        self.assertFalse(bindnag.due_daily(at(19, 59)))
        self.assertTrue(bindnag.due_daily(at(20)))
        self.assertTrue(bindnag.due_daily(at(22, 30)))                          # 重启错过了，3 小时内补
        self.assertFalse(bindnag.due_daily(at(23, 30)))
        set_config("bind_nag_hm", "9:30")
        self.assertTrue(bindnag.due_daily(at(9, 30)))
        set_config("bind_nag_days", "0")
        self.assertFalse(bindnag.due_daily(at(9, 30)))

    def test_daily_push_caps_days(self):
        sent, fail = [], {"on": False}

        async def send(bot_id, group_openid, text, **kw):
            if fail["on"]:
                raise RuntimeError("群里没有机器人")
            sent.append((group_openid, text))
            return "M1"

        fail["on"] = True                                                       # 发不出去：不算次数
        self.assertEqual(asyncio.run(bindnag.push_daily(send, at(20))), 0)
        fail["on"] = False
        for d in range(1, 5):
            asyncio.run(bindnag.push_daily(send, at(20, day=d)))
            asyncio.run(bindnag.push_daily(send, at(21, day=d)))              # 同一天第二轮不重复
        self.assertEqual(len(sent), 3)                                          # 默认最多 3 天
        self.assertTrue(all(g == "G甲" for g, _ in sent))
        self.assertTrue(sent[0][1].startswith("{{AT:M甲:甲}}"))
        self.assertIn("最后一次", sent[-1][1])
        self.assertNotIn("最后一次", sent[0][1])

    def test_admin_hint_wording(self):
        h = lambda *ns: bindnag.admin_hint([{"name": n} for n in ns])
        self.assertEqual(h("甲"), "甲还没有绑定真实 QQ 号，请让 TA 在自己的个人群里发「绑定QQ 自己的QQ号」绑定，不然无法进行复盘。")
        self.assertTrue(h("甲", "乙").startswith("甲和乙还没有绑定真实 QQ 号，请让他们"))
        self.assertTrue(h("甲", "乙", "丙").startswith("甲、乙和丙还没有"))
        self.assertTrue(h(*"一二三四五六七").startswith("一、二、三、四、五 等 7 人还没有"))
        self.assertEqual(h(), "")

    def test_dashboard_lists_unbound(self):
        from changri.admin import common
        import flask
        app = flask.Flask(__name__)
        app.add_url_rule("/qqlink", "qqlink_page")
        with app.test_request_context():
            items = [t for t in common._unbound_todo(flask.url_for)]
        self.assertEqual(len(items), 1)
        self.assertIn("1 个玩家还没绑 QQ", items[0][1])
        self.assertIn("甲", items[0][3])
        set_config("qqlink_on", "0")
        with app.test_request_context():
            self.assertEqual(common._unbound_todo(flask.url_for), [])


if __name__ == "__main__":
    unittest.main()
