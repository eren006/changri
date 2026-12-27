"""前置电话：换季收尾时清空（先存进季度档案）、聊天进复盘（后台、戏录、复盘网页、导出）、超时提醒。"""
import asyncio
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
os.environ["CHANGRI_DB_PATH"] = str(Path(tempfile.mkdtemp()) / "precall.db")

from changri.core import overdue, precall, roles, roomlog, season, seasonarchive, seasonview  # noqa: E402
from changri.core.db import get_config, get_conn, init_db, set_config  # noqa: E402

TABLES = ("precall_msgs", "precall_sessions", "precall_likes", "precall_profiles")


class PrecallSeason(unittest.TestCase):
    def setUp(self):
        init_db()
        with get_conn() as c:
            for t in (*TABLES, "season_archives", "seasons", "room_lines", "room_members", "rooms", "messages", "role_groups", "roles", "config"):
                c.execute(f"DELETE FROM {t}")
        for k, v in {"phone_enabled": "1", "ext:phone": "1", "ext:precall": "1", "ext:overdue": "1", "overdue_quiet": "", "phone_base_url": "https://phone.example"}.items():
            set_config(k, v)
        season.book("春季", "2026-11-10", "2026-11-20")
        season.start(now="2026-11-12")
        for i, n in enumerate("甲乙", 1):
            roles.create_role(n, "B", f"G{i}", f"M{i}")
        self.a, self.b = roles.get_role_by_name("甲")["id"], roles.get_role_by_name("乙")["id"]
        precall.save_profile(self.a, "m", "我是甲")
        precall.save_profile(self.b, "f", "我是乙")
        self.now = int(time.time())
        r = precall.like(self.a, precall.profile(self.b)["pid"], now=self.now - 7200)
        self.assertTrue(r["matched"])
        self.sid = r["session_id"]

    def say(self, who, text, ago=0):
        r = precall.send(who, self.sid, text, now=self.now - ago)
        self.assertTrue(r["ok"], r)

    def end_season(self):
        self.assertTrue(season.end()[0])
        return season.latest_ended()["id"]

    # ---------- 换季 ----------
    def test_wipe_clears_after_archiving(self):
        self.say(self.a, "喂，听得到吗")
        precall.new_round()
        sid = self.end_season()
        self.assertEqual(len(precall.sessions_for(self.a)), 1)                 # 只结束、还没收尾：都还在
        self.say(self.b, "结束以后补的一句")
        pv = season.wipe_preview()
        self.assertEqual((pv["前置电话（聊天已存档）"], pv["前置电话的资料"]), (1, 2))
        season.wipe()
        with get_conn() as c:
            self.assertEqual([c.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in TABLES], [0] * 4)
        self.assertEqual(get_config("precall_round"), "1")
        arc = seasonarchive.get(sid)
        room = next(r for r in arc["rooms"] if r.get("pre"))
        self.assertEqual([x["text"] for x in room["lines"]], ["甲：喂，听得到吗", "乙：结束以后补的一句"])      # 收尾前又存了一次
        self.assertEqual(arc["summary"]["counts"]["rooms"], 0)                 # 不算进约会场数

    # ---------- 复盘 ----------
    def test_admin_review(self):
        self.assertEqual(roomlog.events(kind="room"), [])                      # 接通了没说话的不放
        self.say(self.a, "：在吗（手滑）", 60)
        self.say(self.b, "（我先去吃饭）", 30)
        self.say(self.b, "在的")
        e, = roomlog.events(kind="room")
        self.assertEqual([x["text"] for x in e["lines"]], ["甲：在吗", "乙：在的"])
        self.assertEqual((e["status"], e["nth"], e["who"]), ("open", 0, ["甲", "乙"]))
        self.assertEqual(roomlog.events(role="丙", kind="room"), [])
        self.assertEqual(len(roomlog.events(q="在的", kind="room")), 1)
        self.assertEqual(roomlog.events(q="吃饭", kind="room"), [])
        self.assertIn("乙：在的", precall.review_export(self.sid))
        self.assertEqual(precall.review_export(999), "")

    def test_day_label_follows_game_day(self):
        season.enter_d0()
        with get_conn() as c:
            c.execute("DELETE FROM precall_likes"); c.execute("DELETE FROM precall_sessions")
        self.sid = precall.like(self.a, precall.profile(self.b)["pid"])["session_id"]
        self.say(self.a, "晚上好")
        self.assertEqual(roomlog.events(kind="room")[0]["day_label"], "D0")

    def test_review_web(self):
        self.say(self.a, "喂，听得到吗", 60)
        self.say(self.b, "听得到")
        sid = self.end_season()
        seasonview.publish(sid)
        from changri.phone.app import create_phone_app
        c = create_phone_app("k" * 32).test_client()
        root = "/v/" + seasonview.token_of(sid)
        rid = precall.REVIEW_BASE + self.sid
        page = c.get(f"{root}/room/{rid}").get_data(as_text=True)
        self.assertIn('<div class="rp-content">听得到</div>', page)
        self.assertNotIn("总字数", page)
        self.assertNotIn(f"R{rid}", page)                                      # 不露出内部编号
        self.assertIn(f"前置{self.sid}", c.get(root + "/role/甲").get_data(as_text=True))
        txt = c.get(f"{root}/room/{rid}.txt").get_data(as_text=True)
        self.assertIn("乙：听得到", txt)
        self.assertNotIn(str(rid), txt)
        self.assertTrue(seasonview.all_text_zip(sid))
        set_config("season_view_precall", "0")
        self.assertEqual(c.get(f"{root}/room/{rid}").status_code, 404)

    # ---------- 超时提醒 ----------
    def due(self):
        return [(x["role_id"], x["others"]) for x in overdue.due(self.now)]

    def test_overdue_turns(self):
        self.assertEqual(self.due(), [(self.a, ["乙"])])                       # 没人开口：等选人的那个
        self.say(self.a, "在吗", 5400)
        self.say(self.a, "人呢", 60)                                           # 接着说不重新计
        it, = overdue.due(self.now)
        self.assertEqual((it["role_id"], it["since"]), (self.b, self.now - 5400))
        text = overdue.text_for([it])
        self.assertIn("甲 的前置电话", text)
        self.assertIn("发现 → 前置电话", text)
        self.assertIn("2 处", overdue.text_for([it, it]))
        overdue.mark_sent([it])
        self.assertEqual(self.due(), [])                                       # 同一段等待只提醒一次
        self.say(self.b, "来了")
        self.assertEqual(self.due(), [])

    def test_overdue_off_cases(self):
        self.say(self.a, "在吗", 5400)
        for k, v, back in (("ext:precall", "0", "1"), ("ext:phone", "0", "1"), ("phone_paused", "1", "0"), ("overdue_phone_hours", "0", "1")):
            set_config(k, v)
            self.assertEqual(self.due(), [], k)
            set_config(k, back)
        self.assertEqual(len(self.due()), 1)
        with get_conn() as c:
            c.execute("UPDATE precall_msgs SET created_ts=?", (self.now - 80 * 3600,))
        self.assertEqual(self.due(), [])                                       # 早就不聊了的不翻旧账
        with get_conn() as c:
            c.execute("UPDATE precall_msgs SET created_ts=?", (self.now - 5400,))
        precall.end(self.sid)
        self.assertEqual(self.due(), [])

    def test_overdue_skips_npc_and_used_up(self):
        self.say(self.b, "一句", 6000)
        self.say(self.a, "在吗", 5400)
        set_config("precall_msg_limit", "1")
        self.assertEqual(self.due(), [])                                       # 乙的句数用完了，想回也回不了
        set_config("precall_msg_limit", "0")
        with get_conn() as c:
            c.execute("UPDATE roles SET is_npc=1 WHERE id=?", (self.b,))
        self.assertEqual(self.due(), [])

    def test_push_reaches_personal_group(self):
        self.say(self.a, "在吗", 5400)
        sent = []

        async def send(bot, gid, text, buttons=None):
            sent.append((gid, text))
        self.assertEqual(asyncio.run(overdue.push(send, self.now)), 1)
        self.assertEqual(sent[0][0], "G2")
        self.assertEqual(asyncio.run(overdue.push(send, self.now)), 0)


if __name__ == "__main__":
    unittest.main()
