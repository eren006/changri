"""开始前一天提醒确认关系线、正式开始那天在个人群说一声（core/kickoff.py，作者 2026-12-26 定）。"""
import asyncio
import json
import os
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

os.environ.setdefault("CHANGRI_DB_PATH", str(Path(tempfile.mkdtemp()) / "kickoff.db"))

from changri.core import buttons, deadlines, kickoff, relations, roles, season, undelivered  # noqa: E402
from changri.core.db import get_conn, init_db, set_config  # noqa: E402

START = "2030-01-03"


def run(x):
    return asyncio.run(x)


class KickoffTests(unittest.TestCase):
    def setUp(self):
        init_db()
        with get_conn() as c:
            for t in ("waiting_notices", "rel_details", "relations", "role_groups", "roles", "seasons", "config"):
                c.execute(f"DELETE FROM {t}")
            c.execute("INSERT INTO seasons(name, start_date, end_date, supp_end, npcs, status, started_ts) VALUES('季', ?, '2030-01-10', '2030-01-10', '', 'running', 1)", (START,))
        set_config("game_day", "")
        self.ids = {}
        for i, n in enumerate(["甲", "乙", "丙", "丁", "戊", "己", "庚"]):
            roles.create_role(n, "B1", f"P{i}", f"M{i}")
            self.ids[n] = roles.get_role_by_name(n)["id"]
        self.sent, self.shut = [], set()

        async def send(bot, group, text, buttons=None, md=""):
            if group in self.shut:
                raise RuntimeError("主动消息失败, 无权限")
            self.sent.append((group, text, buttons, md))
        send.buttons_ok = True
        self.send = send

    def line(self, a, b):
        self.assertTrue(relations.add_detail(self.ids[a], self.ids[b], b, "从小认识")[0])

    def nag(self, when):
        self.sent.clear()
        return run(kickoff.rel_nag(self.send, datetime.fromisoformat(when)))

    def test_day_before_only_unconfirmed_once(self):
        self.line("甲", "乙"); self.line("丙", "甲"); self.line("丁", "戊"); relations.confirm(self.ids["丁"], self.ids["戊"])
        for when in ("2030-01-01T15:00", "2030-01-02T11:59", "2030-01-02T23:30", "2030-01-03T10:00"):
            self.assertEqual(self.nag(when), 0, when)
        self.assertEqual(self.nag("2030-01-02T12:00"), 3)                       # 甲、乙、丙；丁戊确认过了
        group, text, btns, md = next(x for x in self.sent if x[0] == "P0")
        self.assertIn("明天就正式开始了，你还有 2 条关系线没确认", text)
        self.assertIn("在等你回：丙", text); self.assertIn("你写完了，等对方：乙", text)
        self.assertEqual([b.cmd for b in btns], ["确认关系线 丙", "查看关系线 丙", "确认关系线 乙", "查看关系线 乙"])
        rows, more = buttons.fitted(btns, btns.per_row)
        self.assertEqual(([len(r) for r in rows], more), ([2, 2], 0))           # 一人一行
        self.assertEqual(self.nag("2030-01-02T13:00"), 0)                       # 每人只一次

    def test_deadline_moves_it(self):
        self.line("甲", "乙"); deadlines.set("rel", "2030-01-01 20:00")
        with mock.patch.object(deadlines, "passed", lambda which, now=None: False):
            self.assertEqual(self.nag("2029-12-31T12:30"), 2)
            self.assertIn("关系线明天 20:00 截止", self.sent[0][1])
            self.assertEqual(self.nag("2030-01-02T12:30"), 0)

    def test_switch_and_closed(self):
        self.line("甲", "乙")
        for key in ("rel_confirm_nag", "rel_enabled"):
            set_config(key, "0"); self.assertEqual(self.nag("2030-01-02T12:30"), 0, key); set_config(key, "1")

    def test_more_than_five_next_batch(self):
        for n in "乙丙丁戊己庚":
            self.line("甲", n)
        now = datetime(2030, 1, 2, 13)
        self.nag("2030-01-02T12:00")
        btns = next(x for x in self.sent if x[0] == "P0")[2]
        self.assertEqual(len(btns), 10)
        for n in "乙丙丁戊":
            relations.confirm(self.ids["甲"], self.ids[n]); self.assertIsNone(kickoff.next_batch(self.ids["甲"], now))
        relations.confirm(self.ids["甲"], self.ids["己"])
        got = kickoff.next_batch(self.ids["甲"], now)
        self.assertEqual(got[2][0].cmd, "确认关系线 庚")
        relations.confirm(self.ids["甲"], self.ids["庚"]); self.assertIsNone(kickoff.next_batch(self.ids["甲"], now))

    def test_long_names_keep_two_per_row(self):
        for name in ("欧阳娜娜", "一个特别长的名字呀", "Alexander"):
            lab = kickoff._confirm_label(name)
            self.assertLessEqual(buttons.width(lab), 12, lab); self.assertTrue(lab.startswith("确认"))

    def test_undelivered_kept_until_confirmed(self):
        self.line("甲", "乙"); self.shut = {"P1"}
        self.nag("2030-01-02T12:00")
        with mock.patch.object(kickoff, "rel_end", lambda: (datetime(2030, 1, 3), False)):
            self.assertEqual(len(undelivered.notices(self.ids["乙"])), 1)
            self.shut = set(); self.sent.clear()
            self.assertEqual(run(undelivered.flush(self.ids["乙"], self.send)), 1)
            self.assertEqual(self.sent[0][2].per_row, 2)
            undelivered.save(self.ids["乙"], "x", "rel"); relations.confirm(self.ids["甲"], self.ids["乙"])
            self.assertEqual(undelivered.notices(self.ids["乙"]), [])

    def test_d0_hello(self):
        go = lambda h: run(kickoff.d0_hello(self.send, datetime(2030, 1, 3, h)))      # noqa: E731
        self.assertEqual(go(10), 0)                                             # 还没进 D0
        set_config("game_day", "0")
        with mock.patch.object(season, "phase", lambda now=None: "playing"):
            self.assertEqual(go(0), 0)                                          # 半夜不吵人
            self.assertEqual(go(9), 7)
            self.assertIn("今天正式开始", self.sent[0][1]); self.assertEqual([b.label for b in self.sent[0][2]], ["约人", "发短信", "看看有谁"])
            roles.create_role("后来的", "B1", "P9", "M9")
            self.assertEqual(go(10), 0)                                         # 每人一次；开始后才建角色的不发
            set_config("game_day", "1"); self.assertEqual(go(11), 0)


if __name__ == "__main__":
    unittest.main()
