"""群号单独一条普通文字（QQ 才会标蓝、能点）：文案、自动批准那一句、「我的待回」的群号、回执拆成两条。"""
import asyncio
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
_tmp = tempfile.mkdtemp()
os.environ["CHANGRI_DB_PATH"] = str(Path(_tmp) / "g.db")

import nonebot  # noqa: E402

nonebot.init()
from changri.core import joinapprove, overview, pool, roles, rooms, season  # noqa: E402
from changri.core.db import get_conn, init_db  # noqa: E402


class JoinGidTests(unittest.TestCase):
    def setUp(self):
        init_db()
        with get_conn() as c:
            for t in ("room_members", "rooms", "pool_groups", "roles", "config"):
                c.execute(f"DELETE FROM {t}")
        for p in (mock.patch.object(season, "phase", lambda: "playing"), mock.patch.object(season, "current_day", lambda: 1),
                  mock.patch.object(pool, "allocate", lambda rid: True)):
            p.start()
            self.addCleanup(p.stop)
        for n in "甲乙":
            roles.create_role(n, "B1", "G" + n, "M" + n)
        self.a, self.b = (roles.get_role_by_name(n) for n in "甲乙")

    def _room(self, slot, gid, label=""):
        ok, info, rid = rooms.create("约会", self.a["id"], [self.b["id"]], slot, "花园")
        self.assertTrue(ok, info)
        with get_conn() as c:
            g = c.execute("INSERT INTO pool_groups(bot_id, group_openid, real_gid, label, in_pool, state, added_ts) VALUES('B1',?,?,?,1,'occupied',0)",
                          ("O" + slot, gid, label)).lastrowid
            c.execute("UPDATE rooms SET pool_id=? WHERE id=?", (g, rid))
        return rooms.get(rid)

    def test_gid_alone_on_last_line(self):
        r = self._room("1000-1100", "123456789", "一号群")
        joinapprove.save(False)
        self.assertEqual(overview.join_line(r), "点下面的蓝色群号 → 加群 → 申请：\n123456789")
        joinapprove.save(True)
        self.assertEqual(overview.join_line(r), "点下面的蓝色群号 → 加群 → 申请（申请后一般会自动通过）：\n123456789")

    def test_no_gid_keeps_old_text(self):
        r = self._room("1000-1100", "")
        self.assertEqual(overview.join_line(r), overview.group_line(r))
        self.assertIn("还没填群号", overview.join_line(r))
        self.assertEqual(overview.join_msg([""]), "")

    def test_todo_gids_only_not_entered(self):
        r1, r2, r3 = self._room("1000-1100", "11111"), self._room("1200-1300", "22222"), self._room("1400-1500", "33333")
        with get_conn() as c:
            c.execute("UPDATE room_members SET entered_ts=1 WHERE room_id=? AND role_id=?", (r2["id"], self.a["id"]))
        self.assertEqual(overview.todo_gids(self.a), ["11111", "33333"])
        self.assertEqual(overview.todo_gids(self.b), ["11111", "22222", "33333"])
        self.assertTrue(overview.join_msg(overview.todo_gids(self.a)).endswith("：\n11111\n33333"))
        with get_conn() as c:
            c.execute("UPDATE rooms SET status='ended' WHERE id=?", (r1["id"],))
            c.execute("UPDATE rooms SET kind='微信' WHERE id=?", (r3["id"],))
        self.assertEqual(overview.todo_gids(self.a), [])

    def test_receipt_split(self):
        from changri.plugins.play.common import finish_with_gid

        class Done(Exception):
            pass

        for gid, n in (("123456", 2), ("", 1)):
            out = []

            class M:
                async def send(self, t):
                    out.append(t)

                async def finish(self, t=None):
                    if t is not None:
                        out.append(t)
                    raise Done

            with self.assertRaises(Done):
                asyncio.run(finish_with_gid(M(), "回执", self._room("1000-1100" if gid else "1600-1700", gid)))
            self.assertEqual(len(out), n, out)
            self.assertIn("回执", str(out[0]))                       # 回执下面挂着「改时间」「取消」
            self.assertNotIn("123456", str(out[0]))
            if gid:
                self.assertTrue(out[1].endswith("\n123456"))


if __name__ == "__main__":
    unittest.main()
