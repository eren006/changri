"""收集的通知：开始时告诉玩家、有人交了告诉后台群（core/collectnotice.py）。"""
import asyncio
import os
import tempfile
import time
import unittest
from pathlib import Path

os.environ.setdefault("CHANGRI_DB_PATH", str(Path(tempfile.mkdtemp()) / "collectnotice.db"))

from changri.core import announce, collect, collectnotice as cn, roles, undelivered  # noqa: E402
from changri.core.db import get_conn, init_db, set_config  # noqa: E402

STAFF = "STAFF"


def run(x):
    return asyncio.run(x)


class CollectNoticeTests(unittest.TestCase):
    def setUp(self):
        init_db()
        with get_conn() as c:
            for t in ("waiting_notices", "collect_items", "collections", "role_groups", "roles", "config"):
                c.execute(f"DELETE FROM {t}")
        self.ids = {}
        for i, n in enumerate("甲乙丙"):
            roles.create_role(n, "B1", f"P{i}", f"M{i}")
            self.ids[n] = roles.get_role_by_name(n)["id"]
        announce.set_backstage("B1", STAFF)
        self.sent, self.shut, self.err = [], set(), "主动消息失败, 无权限"

        async def send(bot, group, text, buttons=None, md=""):
            if group in self.shut:
                raise RuntimeError(self.err)
            self.sent.append((group, text, buttons, md))
        send.buttons_ok = True
        self.send, self.now = send, time.time()
        self.players(); self.staff()                       # 装好以后的第一轮：定下从什么时候起算

    def new(self, title="晚间", start=0, end=0, days=1):
        ok, cid = collect.create(title, "说一句", int(start), int(end), days)
        self.assertTrue(ok, cid)
        return int(cid)

    def players(self, now=None):
        self.sent.clear()
        return run(cn.tell_players(self.send, now))

    def staff(self, now=None):
        self.sent.clear()
        return run(cn.tell_staff(self.send, now))

    def test_players_told_once(self):
        with get_conn() as c:
            c.execute("UPDATE roles SET is_npc=1 WHERE name='丙'")
        cid = self.new(end=self.now + 3600)
        self.assertEqual(self.players(), 2)                # NPC 不发
        group, text, btns, _md = self.sent[0]
        self.assertEqual(group, "P0")
        for x in ("「晚间」", "说一句", "截止", "发「收集 内容」"):
            self.assertIn(x, text)
        self.assertEqual((btns[0].cmd, btns[0].enter), ("收集 ", False))
        self.assertEqual(self.players(), 0)
        collect.set_closed(cid, True); collect.set_closed(cid, False)
        self.assertEqual(self.players(), 0)                # 关了再开不重说

    def test_waits_for_start_and_skips_submitted(self):
        self.new("明天的", start=self.now + 3600, end=self.now + 7200)
        self.assertEqual(self.players(), 0)
        cid = self.new("现在的")
        collect.submit(self.ids["甲"], "先交了", cid)
        self.assertEqual(self.players(), 2)

    def test_start_time_reached(self):
        cid = self.new("到点", start=self.now + 3600)
        self.assertEqual(self.players(), 0)
        with get_conn() as c:
            c.execute("UPDATE collections SET start_ts=? WHERE id=?", (int(time.time()) - 5, cid))
        self.assertEqual(self.players(), 3)

    def test_number_when_several(self):
        self.new("一"); cid = self.new("二")
        self.players()
        self.assertTrue(any(f"收集 {cid} 内容" in t for _, t, _, _ in self.sent))

    def test_old_ones_not_told_after_update(self):
        cid = self.new("老的")
        collect.submit(self.ids["甲"], "早就交了", cid)
        with get_conn() as c:
            c.execute("UPDATE collections SET start_ts=start_ts-9999")
            c.execute("DELETE FROM config WHERE key=?", (cn.KEY,))
        self.assertEqual(self.players(), 0)
        self.assertFalse(self.staff())

    def test_switch_off(self):
        set_config("collect_open_notice", "0"); set_config("collect_staff_notice", "0")
        collect.submit(self.ids["甲"], "x", self.new())
        self.assertEqual(self.players(), 0); self.assertFalse(self.staff())
        set_config("collect_open_notice", "1"); set_config("collect_staff_notice", "1")
        self.assertEqual(self.players(), 0); self.assertFalse(self.staff())      # 再打开不翻旧账

    def test_not_delivered(self):
        cid = self.new(); self.shut = {"P1"}
        self.assertEqual(self.players(), 2)
        self.assertEqual(self.sent[-1][0], STAFF)
        self.assertIn("没发到：乙", self.sent[-1][1])
        self.assertEqual(len(undelivered.notices(self.ids["乙"])), 1)
        self.shut = set(); self.sent.clear()
        collect.submit(self.ids["乙"], "自己看到了", cid)
        self.assertEqual(undelivered.notices(self.ids["乙"]), [])                 # 已经交了就不补

    def test_staff_batches(self):
        t, cid = self.now + 10, self.new()
        collect.submit(self.ids["甲"], "秘密内容", cid)
        self.assertTrue(self.staff(t))
        group, text = self.sent[0][:2]
        self.assertEqual(group, STAFF)
        self.assertIn("甲 交了「晚间」", text); self.assertIn("还没交：乙、丙", text); self.assertNotIn("秘密内容", text)
        collect.submit(self.ids["甲"], "改了", cid)
        self.assertFalse(self.staff(t + 9999))                                    # 重交不说
        t += 1; collect.submit(self.ids["乙"], "x", cid)
        self.assertFalse(self.staff(t))                                           # 刚说过，先攒着
        collect.submit(self.ids["丙"], "x", cid)
        self.assertTrue(self.staff(t))                                            # 交齐了马上说
        self.assertIn("乙、丙 交了", self.sent[0][1]); self.assertIn("都交齐了", self.sent[0][1])

    def test_staff_waits_gap(self):
        cid = self.new(); t = self.now
        collect.submit(self.ids["甲"], "x", cid); self.assertTrue(self.staff(t))
        collect.submit(self.ids["乙"], "x", cid)
        self.assertFalse(self.staff(t + 60)); self.assertTrue(self.staff(t + cn.STAFF_GAP + 1))

    def test_no_backstage_never_public(self):
        announce.set_backstage("", ""); announce.set_announce("B1", "ANN")
        collect.submit(self.ids["甲"], "x", self.new())
        self.assertFalse(self.staff()); self.assertEqual(self.sent, [])

    def test_staff_gives_up(self):
        collect.submit(self.ids["甲"], "x", self.new()); self.shut = {STAFF}
        for i in range(cn.STAFF_TRIES):
            self.assertFalse(self.staff(self.now + i * 400))
        self.shut = set()
        self.assertFalse(self.staff(self.now + 9999))

    # ---------- 交的内容大家都能看 ----------

    def test_shared_default_off(self):
        cid = self.new(); tip = collect.submit(self.ids["甲"], "悄悄话", cid)[1]
        self.assertNotIn("看收集", tip)
        self.players(); self.assertNotIn(collect.SHARED_NOTE, self.sent[0][1])
        for text in (collect.shared_text(), collect.shared_text(cid)):
            self.assertNotIn("悄悄话", text)

    def test_shared(self):
        cid = int(collect.create("公开的", "写一句", shared=True)[1])
        self.assertIn("还没有人交", collect.shared_text())
        self.players(); self.assertIn(collect.SHARED_NOTE, self.sent[0][1])
        self.assertIn(collect.SHARED_NOTE, collect.describe_open())
        self.assertIn("发「看收集」", collect.submit(self.ids["甲"], "大家好", cid)[1])
        self.assertIn("甲：大家好", collect.shared_text())
        collect.set_closed(cid, True)
        self.assertIn("甲：大家好", collect.shared_text())             # 结束了还能看
        two = int(collect.create("第二个", "", shared=True)[1])
        self.assertIn(f"{two}. 第二个", collect.shared_text())          # 好几个：先列出来
        self.assertIn("甲：大家好", collect.shared_text(cid))
        collect.unshare(cid)
        self.assertNotIn("大家好", collect.shared_text(cid))

    def test_shared_not_before_start(self):
        cid = int(collect.create("明天", "", int(self.now) + 3600, shared=True)[1])
        self.assertNotIn("明天", collect.shared_text(cid) + collect.shared_text())


if __name__ == "__main__":
    unittest.main()
