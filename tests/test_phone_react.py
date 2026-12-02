"""小手机：玩家互相贴小表情（短信、点歌、公开播报）。"""
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
os.environ["CHANGRI_DB_PATH"] = str(Path(tempfile.mkdtemp()) / "react.db")

from changri.core import phonecodes, phonereact, publicfeed, roles  # noqa: E402
from changri.core.db import GLOBAL_CONFIG_PREFIXES, get_conn, init_db, set_config  # noqa: E402
from changri.phone import app as phone_app  # noqa: E402
from changri.phone.app import create_phone_app  # noqa: E402


class PhoneReact(unittest.TestCase):
    def setUp(self):
        init_db()
        with get_conn() as c:
            for t in ("phone_codes", "phone_seen", "messages", "roles", "role_groups", "config", "phone_reacts", "public_feed", "song_requests"):
                c.execute(f"DELETE FROM {t}")
        set_config("phone_enabled", "1")
        for i, n in enumerate("甲乙丙"):
            roles.create_role(n, "B1", f"P{i}", f"M{i}")
        self.a, self.b, self.x = (roles.get_role_by_name(n) for n in "甲乙丙")
        now = int(time.time())
        with get_conn() as c:
            self.mid = c.execute("INSERT INTO messages(kind, from_role_id, to_role_id, content, created_ts, status) VALUES('sms',?,?,?,?,'sent')",
                                 (self.a["id"], self.b["id"], "今晚见", now)).lastrowid
            self.sid = c.execute("INSERT INTO song_requests(from_id, to_name, title, announced, ts) VALUES(?,?,?,1,?)",
                                 (self.a["id"], "乙", "晴天", now)).lastrowid
        publicfeed.record("gift", "甲 送给 乙 一束玫瑰")
        with get_conn() as c:
            self.pid = c.execute("SELECT MAX(id) FROM public_feed").fetchone()[0]
        phone_app._fails.clear()
        self.app = create_phone_app("k" * 32)
        self.c = self.app.test_client()

    # ---------- 规则 ----------
    def test_put_replace_take_back(self):
        a, mid = self.a["id"], self.mid
        self.assertEqual(phonereact.toggle(a, "msg", mid, "❤️"), (True, "贴上了"))
        self.assertEqual(phonereact.summary(a, [("msg", mid)])[f"msg:{mid}"]["mine"], "❤️")
        phonereact.toggle(a, "msg", mid, "🌹")                         # 换一个：替换，不是再加一个
        o = phonereact.summary(a, [("msg", mid)])[f"msg:{mid}"]
        self.assertEqual(o["chips"], [{"e": "🌹", "n": 1, "mine": True}])
        self.assertEqual(phonereact.toggle(a, "msg", mid, "🌹"), (True, "收回了"))
        self.assertEqual(phonereact.summary(a, [("msg", mid)]), {})

    def test_only_six_emojis_no_laugh(self):
        self.assertEqual(phonereact.EMOJIS, ["❤️", "👍", "🥰", "😭", "😮", "🌹"])
        ok, msg = phonereact.toggle(self.a["id"], "msg", self.mid, "😂")
        self.assertFalse(ok)
        self.assertNotIn("emoji", msg)

    def test_sms_only_for_the_two(self):
        self.assertFalse(phonereact.toggle(self.x["id"], "msg", self.mid, "❤️")[0])   # 第三个人贴不了别人的短信
        self.assertTrue(phonereact.toggle(self.b["id"], "msg", self.mid, "❤️")[0])
        o = phonereact.summary(self.a["id"], [("msg", self.mid)])[f"msg:{self.mid}"]
        self.assertEqual(o["who"], "")                                                 # 短信不写名字
        self.assertFalse(o["chips"][0]["mine"])

    def test_public_shows_names(self):
        phonereact.toggle(self.b["id"], "pub", self.pid, "👍")
        phonereact.toggle(self.x["id"], "pub", self.pid, "👍")
        phonereact.toggle(self.a["id"], "song", self.sid, "🥰")
        s = phonereact.summary(self.a["id"], [("pub", self.pid), ("song", self.sid)])
        self.assertEqual(s[f"pub:{self.pid}"]["chips"], [{"e": "👍", "n": 2, "mine": False}])
        self.assertEqual(s[f"pub:{self.pid}"]["who"], "乙 👍、丙 👍")
        self.assertEqual(s[f"song:{self.sid}"]["who"], "你 🥰")

    def test_gone_item(self):
        self.assertFalse(phonereact.toggle(self.a["id"], "pub", 99999, "👍")[0])
        self.assertFalse(phonereact.toggle(self.a["id"], "nope", self.pid, "👍")[0])

    def test_switch_off_and_per_bot(self):
        self.assertFalse("phone_react".startswith(GLOBAL_CONFIG_PREFIXES))             # 存在机器人自己的库里，各管各的
        set_config("phone_react", "0")
        self.assertFalse(phonereact.toggle(self.a["id"], "msg", self.mid, "❤️")[0])
        self.login()
        self.assertNotIn('class="rx', self.c.get(f"/p/me/{self.b['id']}").get_data(as_text=True))

    def test_setting_is_a_switch(self):
        from changri.admin.common import SECTIONS
        label = dict(SECTIONS)["短信"]["phone_react"][0]
        self.assertIn("（1 开 / 0 关", label)

    def test_new_season_clears(self):
        from changri.core import season
        phonereact.toggle(self.a["id"], "msg", self.mid, "❤️")
        phonereact.toggle(self.a["id"], "pub", self.pid, "❤️")
        season.clear_prep_records()                                    # 筹备期进 D0：短信清了，短信上的表情也清
        with get_conn() as c:
            self.assertEqual([r[0] for r in c.execute("SELECT kind FROM phone_reacts")], ["pub"])

    # ---------- 页面 ----------
    def csrf(self, path="/p"):
        self.c.get(path)
        with self.c.session_transaction() as s:
            return s.setdefault("csrf", "tok")

    def login(self, role=None):
        tok = self.csrf()
        self.c.post("/p", data={"code": phonecodes.code_for_role((role or self.a)["id"]), "_csrf": tok})
        return tok

    def test_thread_page_and_post(self):
        tok = self.login()
        html = self.c.get(f"/p/me/{self.b['id']}").get_data(as_text=True)
        self.assertIn(f'class="rx" data-kind="msg" data-id="{self.mid}"', html)
        self.assertIn('aria-label="贴个表情"', html)
        r = self.c.post("/p/me/react", data={"_csrf": tok, "kind": "msg", "id": self.mid, "emoji": "🥰"}, headers={"X-Requested-With": "fetch"})
        d = r.get_json()
        self.assertTrue(d["ok"])
        self.assertIn('class="rx-chip on" data-e="🥰"', d["html"])
        # 对方打开同一段对话就看得到
        self.c = self.app.test_client()
        self.login(self.b)
        html = self.c.get(f"/p/me/{self.a['id']}").get_data(as_text=True)
        self.assertIn('class="rx-chip" data-e="🥰"', html)

    def test_public_and_song_pages(self):
        phonereact.toggle(self.b["id"], "pub", self.pid, "😮")
        phonereact.toggle(self.b["id"], "song", self.sid, "❤️")
        self.login()
        html = self.c.get("/p/me/public").get_data(as_text=True)
        self.assertIn(f'data-kind="pub" data-id="{self.pid}"', html)
        self.assertIn(f'data-kind="song" data-id="{self.sid}"', html)
        self.assertIn("乙 😮", html)
        self.c = self.app.test_client()
        self.login(self.b)                                             # 点歌台会话（点给乙的）
        html = self.c.get("/p/me/sys/song").get_data(as_text=True)
        self.assertIn(f'data-kind="song" data-id="{self.sid}"', html)

    def test_paused_and_bad_emoji_plain_chinese(self):
        tok = self.login()
        r = self.c.post("/p/me/react", data={"_csrf": tok, "kind": "msg", "id": self.mid, "emoji": "x"})
        self.assertEqual(r.status_code, 400)
        self.assertEqual(r.get_json()["msg"], "这个表情贴不了，换一个试试")


if __name__ == "__main__":
    unittest.main()
