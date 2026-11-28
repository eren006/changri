"""亲友只读链接：玩家生成/重置/关闭；亲友点开只能看（不能发、看过不算已读、不开放搜索待回）；重置后旧链接失效；
多机器人共用端口时按令牌找到机器人；自己点自己的链接保持完整登录。"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
os.environ.setdefault("CHANGRI_DB_PATH", str(Path(tempfile.mkdtemp()) / "ps.db"))

from changri.core import messaging, phonecodes, phoneshare, phoneunread, roles  # noqa: E402
from changri.core.db import get_conn, init_db, set_config  # noqa: E402
from changri.phone import app as phone_app  # noqa: E402
from changri.phone.app import create_phone_app  # noqa: E402


class PhoneShare(unittest.TestCase):
    def setUp(self):
        init_db()
        with get_conn() as c:
            for t in ("phone_share_links", "phone_reads", "phone_codes", "messages", "roles", "config"):
                c.execute(f"DELETE FROM {t}")
        set_config("phone_enabled", "1")
        roles.create_role("甲", "B1", "P0", "M0"); roles.create_role("乙", "B1", "P1", "M1")
        self.a, self.b = roles.get_role_by_name("甲"), roles.get_role_by_name("乙")
        mid = messaging.queue_message("sms", self.b["id"], self.a["id"], "", "悄悄话")
        with get_conn() as c:
            c.execute("UPDATE messages SET status='sent' WHERE id=?", (mid,))
        phone_app._fails.clear()
        self.app = create_phone_app("k" * 32)

    def client(self, login_as=None):
        c = self.app.test_client()
        c.get("/p")
        with c.session_transaction() as s:
            s["csrf"] = "tok"
        if login_as:
            c.post("/p", data={"code": phonecodes.code_for_role(login_as["id"]), "_csrf": "tok"})
        return c

    def test_owner_manages_and_friend_reads_only(self):
        me = self.client(self.a)
        html = me.get("/p/me/profile").get_data(as_text=True)
        self.assertIn("生成亲友链接", html)
        me.post("/p/me/share", data={"op": "create", "_csrf": "tok"})
        tok = phoneshare.link_token(self.a["id"])
        self.assertTrue(tok)
        self.assertIn(f"/p/s/{tok}", me.get("/p/me/profile").get_data(as_text=True))

        friend = self.client()
        r = friend.get(f"/p/s/{tok}")
        self.assertEqual(r.status_code, 302)
        inbox = friend.get("/p/me").get_data(as_text=True)
        self.assertIn("亲友只读", inbox); self.assertIn("悄悄话", inbox)
        friend.get(f"/p/me/{self.b['id']}")
        self.assertEqual([u for u in phoneunread.updates(self.a) if u["kind"] == "r"][0]["count"], 1)   # 亲友看过不算已读
        r = friend.post("/p/me/send", data={"to": str(self.b["id"]), "kind": "sms", "text": "冒充", "_csrf": "tok"}, follow_redirects=True)
        self.assertIn("亲友只读", r.get_data(as_text=True))
        with get_conn() as c:
            self.assertEqual(c.execute("SELECT COUNT(*) FROM messages WHERE content='冒充'").fetchone()[0], 0)
        self.assertIn("亲友只读：这里不能用", friend.get("/p/me/search", follow_redirects=True).get_data(as_text=True))
        prof = friend.get("/p/me/profile").get_data(as_text=True)
        self.assertNotIn("生成亲友链接", prof); self.assertNotIn("重置链接", prof); self.assertIn("不看了，退出", prof)

        me.post("/p/me/share", data={"op": "reset", "_csrf": "tok"})                  # 重置：旧链接和已经进来的亲友都失效
        self.assertNotEqual(phoneshare.link_token(self.a["id"]), tok)
        self.assertEqual(friend.get("/p/me").status_code, 302)
        self.assertEqual(self.client().get(f"/p/s/{tok}").status_code, 404)
        me.post("/p/me/share", data={"op": "close", "_csrf": "tok"})
        self.assertEqual(phoneshare.link_token(self.a["id"]), "")

    def test_friend_cannot_see_secret_identities(self):
        """亲友可能也是玩家：化名对话、心动信、漂流瓶、舞会、前置电话、关系线都进不去，列表里也没有。"""
        from changri.core import aliases
        for k in ("lovemail", "bottle", "relations", "precall", "masquerade"):
            set_config(f"ext:{k}", "1")
        _, _, aid = aliases.create(self.a["id"], self.b["id"], "夜莺")
        mid = messaging.queue_message("sms", self.a["id"], self.b["id"], "", "化名说的话", "夜莺")
        with get_conn() as c:
            c.execute("UPDATE messages SET status='sent', alias_id=? WHERE id=?", (aid, mid))
            c.execute("INSERT INTO lovemails(from_role_id,to_role_id,content,day,created_ts,status) VALUES(?,?,'信里的话','d',1,'sent')", (self.a["id"], self.b["id"]))
        f = self.client(); f.get(f"/p/s/{phoneshare.reset(self.a['id'])}")
        for u in (f"a/{aid}", "lovemail", "lovemail?view=sent", "bottles", "rel", "precall", "ball", "ball/state"):
            r = f.get("/p/me/" + u); self.assertEqual(r.status_code, 302, u)
        for u in ("/p/me", "/p/me/discover", "/p/me/desktop", "/p/me/timeline?view=inter", "/p/me/profile", "/p/me/new", "/p/me/poll"):
            h = f.get(u).get_data(True)
            for w in ("夜莺", "化名说的话", "信里的话", "心动信 寄"):
                self.assertNotIn(w, h, (u, w))
        self.assertIn("夜莺", self.client(self.a).get("/p/me").get_data(True))               # 本人照常

    def test_own_link_keeps_full_login(self):
        tok = phoneshare.reset(self.a["id"])
        me = self.client(self.a)
        me.get(f"/p/s/{tok}")
        self.assertNotIn("亲友只读", me.get("/p/me").get_data(as_text=True))

    def test_dispatch_finds_bot_by_token(self):
        from unittest import mock
        from changri.core import phoneserver
        tok = phoneshare.reset(self.a["id"])
        with mock.patch.object(phoneserver, "use_bot", lambda bid: mock.MagicMock(__enter__=lambda s: None, __exit__=lambda s, *a: None)), \
                mock.patch.object(phoneshare, "role_for_token", lambda t: self.a if t == tok else None):
            self.assertEqual(phoneserver.pick_bot({"PATH_INFO": f"/p/s/{tok}", "QUERY_STRING": ""}, ["AAA", "BBB"]), "AAA")
        calls = []

        def fake(t):
            calls.append(t)
            return self.a if len(calls) == 2 else None                                  # 第二个机器人才有
        with mock.patch.object(phoneserver, "use_bot", lambda bid: mock.MagicMock(__enter__=lambda s: None, __exit__=lambda s, *a: None)), \
                mock.patch.object(phoneshare, "role_for_token", fake):
            self.assertEqual(phoneserver.pick_bot({"PATH_INFO": "/p/s/xyz", "QUERY_STRING": ""}, ["AAA", "BBB"]), "BBB")


if __name__ == "__main__":
    unittest.main()
