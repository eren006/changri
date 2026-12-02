"""热闹播报发到哪个群（点歌 / 礼物公开 / 混乱短信，默认戏群，没设就退回另一个），以及「第 N 次记录」的定时汇总模式。"""
import asyncio, os, sys, tempfile, time, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
os.environ.setdefault("CHANGRI_DB_PATH", str(Path(tempfile.mkdtemp()) / "bt.db"))
from changri.core import announce, messaging, milestone, roles, season  # noqa: E402
from changri.core.db import get_conn, init_db, set_config  # noqa: E402


def _clear_groups():
    for k in ("announce_group", "stage_group", "gift_public_target", "letter_public_target", "lovemail_expose_target"):
        set_config(k, "")


class Targets(unittest.TestCase):
    def setUp(self):
        init_db(); _clear_groups()

    def test_default_is_stage_with_fallback(self):
        self.assertEqual(announce.broadcast_targets("gift"), [])
        set_config("announce_group", "B1|ANN")
        self.assertEqual(announce.broadcast_targets("gift"), [("B1", "ANN")])      # 没设戏群：退回公告群
        self.assertEqual(announce.broadcast_targets("song"), [])                   # 点歌、论坛只发戏群，不退回（作者 2026-12-02）
        self.assertEqual(announce.broadcast_targets("forum"), [])
        set_config("stage_group", "B1|STAGE")
        for k in ("gift", "letter", "forum", "lovemail", "song"):
            self.assertEqual(announce.broadcast_targets(k), [("B1", "STAGE")], k)  # 默认戏群
        self.assertEqual(announce.broadcast_label("song"), "戏群")

    def test_announce_and_both(self):
        set_config("announce_group", "B1|ANN"); set_config("stage_group", "B1|STAGE")
        set_config("gift_public_target", "announce")
        self.assertEqual(announce.broadcast_targets("gift"), [("B1", "ANN")])
        set_config("letter_public_target", "both")
        self.assertEqual(announce.broadcast_targets("letter"), [("B1", "STAGE"), ("B1", "ANN")])
        self.assertEqual(announce.broadcast_label("letter"), "戏群和公告群")
        set_config("announce_group", "")
        self.assertEqual(announce.broadcast_targets("gift"), [("B1", "STAGE")])    # 选了公告群但没设：退回戏群
        set_config("gift_public_target", "乱写")
        self.assertEqual(announce.broadcast_mode("gift"), "stage")

    def test_gift_goes_to_stage(self):
        with get_conn() as c:
            for t in ("messages", "role_groups", "roles"):
                c.execute(f"DELETE FROM {t}")
        roles.create_role("甲", "B1", "P0", "M0"); roles.create_role("乙", "B1", "P1", "M1")
        a, b = roles.get_role_by_name("甲"), roles.get_role_by_name("乙")
        set_config("announce_group", "B1|ANN"); set_config("stage_group", "B1|STAGE")
        set_config("gift_public_send", "1"); set_config("gift_public_chance", "100")
        sent = []

        async def send(bot, grp, text):
            sent.append((grp, text)); return "id"
        asyncio.run(messaging.deliver(messaging.queue_message("gift", a["id"], b["id"], "玫瑰", "", ""), send))
        groups = {g for g, t in sent if "玫瑰" in t and "送出了一份礼物" in t}
        self.assertEqual(groups, {"STAGE"})
        set_config("gift_public_target", "both"); sent.clear()
        asyncio.run(messaging.deliver(messaging.queue_message("gift", a["id"], b["id"], "百合", "", ""), send))
        self.assertEqual({g for g, t in sent if "百合" in t and "送出了一份礼物" in t}, {"STAGE", "ANN"})


class Digest(unittest.TestCase):
    def setUp(self):
        init_db(); _clear_groups()
        milestone.reset()
        for k in ("record_mode", "record_digest_times", "record_digest_sent"):
            set_config(k, "")
        set_config("announce_frequency", "1")

    def test_times_parse(self):
        set_config("record_digest_times", "18:00, 12点, 23：30，25:00 乱写")
        self.assertEqual(milestone.digest_times(), [(12, 0), (18, 0), (23, 30)])

    def test_each_mode_unchanged(self):
        self.assertTrue(milestone.bump("短信"))
        self.assertEqual(len(milestone.take()), 1)

    def test_digest_mode_counts_but_does_not_queue(self):
        set_config("record_mode", "digest")
        self.assertEqual(milestone.bump("短信"), "")
        self.assertEqual(milestone.take(), [])
        self.assertEqual(milestone.counts().get("短信"), 1)

    def test_due_digest_once_per_time(self):
        set_config("record_mode", "digest"); set_config("record_digest_times", "18:00")
        orig = season.running
        season.running = lambda: {"id": 1}
        try:
            def at(h, m):
                return time.localtime(time.mktime((2026, 11, 28, h, m, 0, 0, 0, -1)))
            self.assertEqual(milestone.due_digest(at(17, 59)), "")
            text = milestone.due_digest(at(18, 5))
            self.assertIn("截至 18:05 的全服数量", text)
            self.assertIn("短信 0", text)
            self.assertEqual(milestone.due_digest(at(18, 10)), "")          # 同一个时刻只发一次
            set_config("record_digest_sent", "")
            self.assertEqual(milestone.due_digest(at(19, 0)), "")           # 过了 30 分钟不补发
        finally:
            season.running = orig

    def test_record_target(self):
        """数量公告的群：默认公告群，可改戏群 / 都发；选的群没设就不发。四项设置挨着放。"""
        sent = []

        async def send(b, g, t):
            sent.append(g)
        set_config("announce_group", "B1|ANN"); set_config("record_target", "")
        for mode, stage, want in (("", "B1|S", ["ANN"]), ("stage", "B1|S", ["S"]), ("both", "B1|S", ["S", "ANN"]), ("stage", "", [])):
            set_config("record_target", mode); set_config("stage_group", stage); sent.clear()
            milestone.bump("短信"); asyncio.run(milestone.flush(send))
            self.assertEqual(sent, want, mode)
        set_config("record_target", "")
        from changri.admin.common import SETTINGS
        ks = list(SETTINGS); i = ks.index("record_mode")
        self.assertEqual(ks[i:i + 4], ["record_mode", "record_target", "record_digest_times", "announce_frequency"])

    def test_no_digest_without_season(self):
        set_config("record_mode", "digest"); set_config("record_digest_times", "18:00")
        orig = season.running
        season.running = lambda: None
        try:
            self.assertEqual(milestone.due_digest(time.localtime(time.mktime((2026, 11, 28, 18, 1, 0, 0, 0, -1)))), "")
        finally:
            season.running = orig


if __name__ == "__main__":
    unittest.main()
