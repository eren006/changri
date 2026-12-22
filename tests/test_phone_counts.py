"""小手机好友列表顶上的「今天的数量」：自己今天各类用了几次 + 全员今天的总数（和 QQ「我的数量」同一份 overview.my_counts）。"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
os.environ.setdefault("CHANGRI_DB_PATH", str(Path(tempfile.mkdtemp()) / "pc.db"))

from changri.core import messaging, overview, phonecodes, roles  # noqa: E402
from changri.core.db import get_conn, init_db, set_config  # noqa: E402
from changri.phone import app as phone_app  # noqa: E402
from changri.phone.app import create_phone_app  # noqa: E402


class PhoneCounts(unittest.TestCase):
    def setUp(self):
        init_db()
        with get_conn() as c:
            for t in ("phone_codes", "phone_seen", "messages", "roles", "role_groups", "config"):
                c.execute(f"DELETE FROM {t}")
        set_config("phone_enabled", "1")
        set_config("sms_daily_limit", "5")
        roles.create_role("甲", "B1", "P0", "M0")
        roles.create_role("乙", "B1", "P1", "M1")
        self.a, self.b = roles.get_role_by_name("甲"), roles.get_role_by_name("乙")
        messaging.queue_message("sms", self.a["id"], self.b["id"], "", "早", "")
        messaging.queue_message("sms", self.b["id"], self.a["id"], "", "早呀", "")
        phone_app._fails.clear()
        self.c = create_phone_app("k" * 32).test_client()

    def _login(self, role):
        self.c.get("/p")
        with self.c.session_transaction() as s:
            tok = s.setdefault("csrf", "tok")
        self.c.post("/p", data={"code": phonecodes.code_for_role(role["id"]), "_csrf": tok})

    def test_my_counts(self):
        mine, totals = overview.my_counts(self.a["id"])
        self.assertIn(("短信", 1, 5), mine)
        self.assertIn(("短信", 2), totals)

    def test_friend_list_shows_counts(self):
        self._login(self.a)
        html = self.c.get("/p/me/new").get_data(as_text=True)
        self.assertIn("今天的数量", html)
        self.assertIn("全员今天", html)
        self.assertIn("好友列表", html)
        self.assertIn("<small>/5</small>", html)
        gift = self.c.get("/p/me/new?gift=玫瑰").get_data(as_text=True)   # 送礼选人时不显示，免得挡住
        self.assertNotIn("今天的数量", gift)
        if os.environ.get("CHANGRI_DUMP_HTML"):
            Path(os.environ["CHANGRI_DUMP_HTML"]).write_text(html, encoding="utf-8")


    def test_timeline_tabs_and_public_ticker(self):
        """时间线多了数量、互动、弧长三个页签；公开播报顶上有「全员今天」。"""
        with get_conn() as c:
            c.execute("UPDATE messages SET status='sent'")
        self._login(self.a)
        html = self.c.get("/p/me/timeline").get_data(as_text=True)
        for label in ("数量", "互动", "弧长", "本场统计"):
            self.assertIn(f">{label}</a>", html)
        html = self.c.get("/p/me/timeline?view=counts").get_data(as_text=True)
        self.assertIn("你今天还能做什么", html); self.assertIn("大家今天都在忙什么", html); self.assertIn("还能 4 次", html)
        html = self.c.get("/p/me/timeline?view=inter").get_data(as_text=True)
        self.assertIn("你找 TA", html); self.assertIn("短信 2 · 礼物 0", html)       # 甲给乙一条、乙给甲一条
        self.assertEqual(self.c.get("/p/me/timeline?view=arc").status_code, 200)
        html = self.c.get("/p/me/public").get_data(as_text=True)
        self.assertIn("pub-ticker", html); self.assertIn("短信 <b>", html)

    def test_interactions_hide_anonymous(self):
        """互动页只算看得见的：别人用别的署名发来的不算到他真名上。"""
        with get_conn() as c:
            c.execute("UPDATE messages SET status='sent'")
        mid = messaging.queue_message("sms", self.b["id"], self.a["id"], "", "猜猜我是谁", "神秘人")
        with get_conn() as c:
            c.execute("UPDATE messages SET status='sent' WHERE id=?", (mid,))
        row = next(r for r in overview.interactions(self.a["id"])["people"] if r["name"] == "乙")
        self.assertEqual(row["sms_recv"], 1)

    def test_search_feature_entries_and_lovemail(self):
        """搜索：功能入口照老系统补全（关键词也能搜到，没开的扩展不出现）；内容搜索也搜心动信（收到的写「匿名来信」）。"""
        import time as _t
        from changri.core.db import get_conn as _gc
        self._login(self.a)
        html = self.c.get("/p/me/search?q=弧长").get_data(as_text=True)
        self.assertIn("时间线与统计", html)
        self.assertIn("公开播报", self.c.get("/p/me/search?q=播报").get_data(as_text=True))
        set_config("ext:rpg", "0")
        self.assertNotIn("背包与属性", self.c.get("/p/me/search?q=金币").get_data(as_text=True))   # rpg 关了就不出现
        set_config("ext:rpg", "1")
        self.assertIn("背包与属性", self.c.get("/p/me/search?q=金币").get_data(as_text=True))
        set_config("ext:lovemail", "1")
        with _gc() as c:
            c.execute("DELETE FROM lovemails")
            now = int(_t.time())
            c.execute("INSERT INTO lovemails(from_role_id,to_role_id,content,day,created_ts,status) VALUES(?,?,?,?,?, 'sent')", (self.b["id"], self.a["id"], "月亮很圆", "d", now))
            c.execute("INSERT INTO lovemails(from_role_id,to_role_id,content,day,created_ts,status) VALUES(?,?,?,?,?, 'pool')", (self.b["id"], self.a["id"], "月亮还没送到", "d", now))
            c.execute("INSERT INTO lovemails(from_role_id,to_role_id,content,day,created_ts,status) VALUES(?,?,?,?,?, 'pool')", (self.a["id"], self.b["id"], "月亮是我写的", "d", now))
        html = self.c.get("/p/me/search?q=月亮").get_data(as_text=True)
        self.assertIn("匿名来信", html); self.assertIn("寄给 乙", html)
        self.assertNotIn("还没送到", html); self.assertNotIn(">乙</", html.split("心动信")[1][:200] if "心动信" in html else "")

    def test_bottle_unread_and_push(self):
        """漂流瓶：捡到的瓶子和对方的回信有红点（打开那个瓶子就消）；推送也会提醒；升级后不把以前的瓶子一口气推出去。"""
        import json as _json
        from unittest import mock
        from changri.core import bottle, phoneunread, webpush
        from changri.core.db import get_config
        set_config("ext:bottle", "1")
        with get_conn() as c:
            for t in ("drift_msgs", "drift_bottles", "phone_reads"):
                c.execute(f"DELETE FROM {t}")
        high = webpush.high_marks(); high.pop("drift")
        set_config("push_cursor", _json.dumps(high))                               # 老版本存的游标里没有漂流瓶
        with mock.patch.object(bottle.random, "choice", lambda xs: xs[0]):
            ok, _, catcher, bid = bottle.throw(self.a, "海那边有人吗")
        self.assertTrue(ok); self.assertEqual(catcher, self.b["id"])
        got = webpush.count_since({**webpush.high_marks(), "drift": 0}, webpush.high_marks())
        self.assertEqual(got.get(self.b["id"]), {"bottle": 1})
        ups = [g for g in phoneunread.updates(self.b) if g["kind"] == "bottle"]
        self.assertEqual((ups[0]["count"], ups[0]["target"]), (1, bid))
        self.assertEqual([g for g in phoneunread.updates(self.a) if g["kind"] == "bottle"], [])   # 自己扔的不算
        self._login(self.b)
        self.assertIn(f"/p/me/bottles/{bid}", self.c.get("/p/me").get_data(as_text=True))
        self.c.get(f"/p/me/bottles/{bid}")
        self.assertEqual([g for g in phoneunread.updates(self.b) if g["kind"] == "bottle"], [])
        bottle.reply(self.b, bid, "有呀")
        ups = [g for g in phoneunread.updates(self.a) if g["kind"] == "bottle"]
        self.assertEqual(ups[0]["count"], 1)
        old = {**webpush.high_marks(), **_json.loads(get_config("push_cursor"))}
        self.assertEqual(old["drift"], webpush.high_marks()["drift"])              # 缺的种类从当前位置算起
        self.assertEqual(webpush.body_of({"bottle": 1}), "你收到了 1 条漂流瓶消息")

    def test_phone_bgm(self):
        """背景音乐：默认有 ♪ 按钮（默认「现代恋综」那首，也能选舞会的曲子）；后台选「不放」就没有。"""
        from changri.core import phonebgm
        self._login(self.a)
        html = self.c.get("/p/me").get_data(as_text=True)
        self.assertIn('id="bgmBtn"', html); self.assertIn("/p/static/phone-bgm/flirty_and_hopeful.m4a", html)
        self.assertTrue(phonebgm.set_track("space"))
        self.assertIn("deep_space_masquerade.m4a", self.c.get("/p/me").get_data(as_text=True))
        self.assertFalse(phonebgm.set_track("乱写"))
        phonebgm.set_track("off")
        self.assertNotIn('id="bgmBtn"', self.c.get("/p/me").get_data(as_text=True))

    def test_lovemail_day_text(self):
        """心动信箱顶上写「D2」，不把内部计数键「S1D2.0」露出来。"""
        from changri.core import lovemail
        self.assertEqual(lovemail.day_text("S1D2.0"), "D2")
        self.assertEqual(lovemail.day_text("S3D-1.2"), "D-1")
        self.assertEqual(lovemail.day_text("2026-11-28"), "11-28")
        self.assertEqual(lovemail.day_text(""), "")

if __name__ == "__main__":
    unittest.main()
