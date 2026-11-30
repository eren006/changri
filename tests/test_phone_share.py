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
            for t in ("phone_fans", "phone_cheers", "phone_cheer_notes", "phone_cheer_day", "room_lines", "room_members", "rooms", "phone_share_links", "phone_reads", "phone_codes", "messages", "roles", "config"):
                c.execute(f"DELETE FROM {t}")
        set_config("phone_enabled", "1")
        roles.create_role("甲", "B1", "P0", "M0"); roles.create_role("乙", "B1", "P1", "M1")
        self.a, self.b = roles.get_role_by_name("甲"), roles.get_role_by_name("乙")
        mid = messaging.queue_message("sms", self.b["id"], self.a["id"], "", "悄悄话")
        with get_conn() as c:
            c.execute("UPDATE messages SET status='sent' WHERE id=?", (mid,))
        phone_app._fails.clear(); phone_app._joins.clear()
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
        self.assertIn("生成亲友码", html)
        me.post("/p/me/share", data={"op": "create", "_csrf": "tok"})
        tok = phoneshare.link_token(self.a["id"])
        self.assertTrue(tok)
        self.assertIn(f"/p/s/{tok}", me.get("/p/me/profile").get_data(as_text=True))

        friend = self.client()
        r = friend.get(f"/p/s/{tok}")
        self.assertEqual(r.status_code, 302)
        self.assertTrue(friend.get("/p/me").headers["Location"].endswith("/p/fan/join"))                      # 先写称呼
        friend.post("/p/fan/join", data={"name": "小姨", "_csrf": "tok"})
        inbox = friend.get("/p/me").get_data(as_text=True)
        self.assertIn("亲友只读", inbox); self.assertIn("悄悄话", inbox)
        from changri.core import aliases
        aliases.claim(self.a["id"], self.b["id"], "黑猫")
        self.assertIn("黑猫", me.get("/p/me/new").get_data(as_text=True))                                       # 「我的匿名」本人看得到
        self.assertNotIn("黑猫", friend.get("/p/me/new", follow_redirects=True).get_data(as_text=True))          # 亲友看不到
        friend.get(f"/p/me/{self.b['id']}")
        self.assertEqual([u for u in phoneunread.updates(self.a) if u["kind"] == "r"][0]["count"], 1)   # 亲友看过不算已读
        r = friend.post("/p/me/send", data={"to": str(self.b["id"]), "kind": "sms", "text": "冒充", "_csrf": "tok"}, follow_redirects=True)
        self.assertIn("亲友只读", r.get_data(as_text=True))
        with get_conn() as c:
            self.assertEqual(c.execute("SELECT COUNT(*) FROM messages WHERE content='冒充'").fetchone()[0], 0)
        self.assertIn("亲友只读：这里不能用", friend.get("/p/me/search", follow_redirects=True).get_data(as_text=True))
        prof = friend.get("/p/me/profile").get_data(as_text=True)
        self.assertNotIn("生成亲友码", prof); self.assertNotIn("重置链接", prof); self.assertIn("不看了，退出", prof)

        me.post("/p/me/share", data={"op": "reset", "_csrf": "tok"})                  # 重置：旧链接和已经进来的亲友都失效
        self.assertNotEqual(phoneshare.link_token(self.a["id"]), tok)
        self.assertEqual(friend.get("/p/me").status_code, 302)
        self.assertEqual(self.client().get(f"/p/s/{tok}").status_code, 404)
        me.post("/p/me/share", data={"op": "close", "_csrf": "tok"})
        self.assertEqual(phoneshare.link_token(self.a["id"]), "")

    def test_friend_cannot_see_secret_identities(self):
        """亲友可能也是玩家：化名对话、漂流瓶、舞会、搜索、待回、邀约都进不去，列表里也没有。"""
        from changri.core import aliases
        for k in ("lovemail", "bottle", "relations", "precall", "masquerade"):
            set_config(f"ext:{k}", "1")
        _, _, aid = aliases.create(self.a["id"], self.b["id"], "夜莺")
        mid = messaging.queue_message("sms", self.a["id"], self.b["id"], "", "化名说的话", "夜莺")
        with get_conn() as c:
            c.execute("UPDATE messages SET status='sent', alias_id=? WHERE id=?", (aid, mid))
            c.execute("INSERT INTO lovemails(from_role_id,to_role_id,content,day,created_ts,status) VALUES(?,?,'信里的话','d',1,'sent')", (self.a["id"], self.b["id"]))
        f = self.client(); f.get(f"/p/s/{phoneshare.reset(self.a['id'])}"); f.post("/p/fan/join", data={"name": "小姨", "_csrf": "tok"})
        for u in (f"a/{aid}", "bottles", "ball", "ball/state", "search", "todo", "appoint"):
            r = f.get("/p/me/" + u); self.assertEqual(r.status_code, 302, u)
        for u in ("/p/me", "/p/me/discover", "/p/me/desktop", "/p/me/timeline?view=inter", "/p/me/profile", "/p/me/new", "/p/me/poll"):
            h = f.get(u).get_data(True)
            for w in ("夜莺", "化名说的话"):
                self.assertNotIn(w, h, (u, w))
        self.assertIn("夜莺", self.client(self.a).get("/p/me").get_data(True))               # 本人照常

    def fan(self, code=None, ip="1.1.1.1", join=True):
        c = self.client()
        r = c.post("/p", data={"code": code or phoneshare.code(self.a["id"]), "_csrf": "tok"}, environ_base={"REMOTE_ADDR": ip})
        if r.status_code == 302 and join:
            self.n = getattr(self, "n", 0) + 1
            c.post("/p/fan/join", data={"name": join if isinstance(join, str) else f"亲友{self.n}", "_csrf": "tok"})
        return c, r

    def test_friend_code_login(self):
        self.assertEqual(phoneshare.code(self.a["id"]), "")
        phoneshare.reset(self.a["id"]); code = phoneshare.code(self.a["id"])
        self.assertRegex(code, "^[A-Z2-9]{8}$")
        me = self.client(self.a); self.assertIn(f"{code[:4]}-{code[4:]}", me.get("/p/me/profile").get_data(True))
        for x in (code, code.lower(), f"{code[:4]}-{code[4:]}", f" {code[:4]} {code[4:]} "):
            c, r = self.fan(x); self.assertEqual(r.status_code, 302, x); self.assertIn("亲友只读", c.get("/p/me").get_data(True))
        c, _ = self.fan(code); self.assertNotIn("重置链接", c.get("/p/me/profile").get_data(True))
        self.assertEqual(c.post("/p/me/send", data={"to": self.b["id"], "kind": "sms", "text": "冒充", "_csrf": "tok"}, headers={"X-Requested-With": "x"}).status_code, 403)
        phoneshare.reset(self.a["id"]); self.assertNotIn("fan", c.get("/p/me").headers["Location"])                    # 重置：旧码和已经进来的都失效
        self.assertIn("激活码不对", self.fan(code)[1].get_data(True))
        phoneshare.close(self.a["id"]); self.assertEqual(phoneshare.code(self.a["id"]), "")
        with get_conn() as c2:                                                                              # 老版本开的链接没有码：看的时候补一个
            c2.execute("INSERT INTO phone_share_links(role_id,token,created_ts) VALUES(?,'oldtoken',1)", (self.a["id"],))
        self.assertEqual(len(phoneshare.code(self.a["id"])), 8); self.assertEqual(phoneshare.link_token(self.a["id"]), "oldtoken")

    def test_personal_code_and_owner_list(self):
        from unittest import mock
        from changri.core import phonefans, phonegate
        phoneshare.reset(self.a["id"]); base = phoneshare.code(self.a["id"])
        f, _ = self.fan(join=False)
        self.assertIn("你是「甲」的亲友", f.get("/p/me", follow_redirects=True).get_data(True))
        for bad in ("", "   "):
            self.assertIn("写个称呼", f.post("/p/fan/join", data={"name": bad, "_csrf": "tok"}).get_data(True))
        with mock.patch.object(phonegate, "blocked_hit", return_value="x"):
            self.assertIn("不能用的词", f.post("/p/fan/join", data={"name": "坏", "_csrf": "tok"}).get_data(True))
        h = f.post("/p/fan/join", data={"name": "小姨", "_csrf": "tok"}).get_data(True)
        me = phonefans.fans(self.a["id"])[0]; own = base + me["suffix"]
        self.assertRegex(me["suffix"], "^[A-Z2-9]{3}$"); self.assertIn(f"{own[:4]}-{own[4:8]}-{own[8:]}", h); self.assertNotIn(me["fan"], h)
        with get_conn() as c:
            mid = c.execute("SELECT id FROM messages").fetchone()["id"]
        self.cheer(f, mid, "rose")
        # 换一台手机输专属码：还是同一位，直接进，不用再写
        g, r = self.fan(f"{own[:4]}-{own[4:8]}-{own[8:].lower()}", join=False); self.assertIn("小姨", g.get("/p/me").get_data(True))
        self.assertIn("<span>1</span>", g.get(f"/p/me/{self.b['id']}").get_data(True)); self.assertEqual(len(phonefans.fans(self.a["id"])), 1)
        self.assertIn("激活码不对", self.fan(base + "ZZZ", "3.3.3.3", join=False)[1].get_data(True))                # 后三位不对进不来
        # 同名挡住；本人看得到名单和专属码，亲友、对方看不到
        f2, _ = self.fan(join=False); self.assertIn("已经有一位", f2.post("/p/fan/join", data={"name": "小姨", "_csrf": "tok"}).get_data(True))
        owner = self.client(self.a); prof = owner.get("/p/me/profile").get_data(True); self.assertIn("小姨", prof); self.assertIn(me["suffix"], prof)
        f3, _ = self.fan(join="舅舅"); self.assertNotIn("小姨", f3.get("/p/me/profile").get_data(True))
        self.assertNotIn("小姨", self.client(self.b).get("/p/me/profile").get_data(True))
        # 亲友不能请人、不能看亲友会话；别人的亲友编号拿来也没用
        self.assertEqual(f3.post("/p/me/fans/remove", data={"suffix": me["suffix"], "_csrf": "tok"}, headers={"X-Requested-With": "x"}).status_code, 403)
        self.assertNotIn("小姨", f3.get("/p/me/fans").get_data(True)); self.assertEqual(len(phonefans.fans(self.a["id"])), 2)
        self.client(self.b).post("/p/me/fans/remove", data={"suffix": me["suffix"], "_csrf": "tok"}); self.assertEqual(len(phonefans.fans(self.a["id"])), 2)
        # 重置：旧专属码失效，新亲友码 + 原来的后三位还是 TA
        new = phoneshare.reset(self.a["id"]) and phoneshare.code(self.a["id"])
        self.assertIn("激活码不对", self.fan(own, "4.4.4.4", join=False)[1].get_data(True))
        g, _ = self.fan(new + me["suffix"], join=False); self.assertIn("<span>1</span>", g.get(f"/p/me/{self.b['id']}").get_data(True))
        # 请出去：马上看不了，点过的也没了
        owner.post("/p/me/fans/remove", data={"suffix": me["suffix"], "_csrf": "tok"})
        self.assertTrue(g.get("/p/me").headers["Location"].endswith("/p/fan/join")); self.assertEqual(phonefans.totals(self.a["id"], "msg"), {})
        with mock.patch.object(phonefans, "FANS_MAX", 1):
            self.assertIn("已经满了", self.fan(join=False)[0].post("/p/fan/join", data={"name": "新的", "_csrf": "tok"}).get_data(True))

    def test_fans_conversation_and_unread(self):
        phoneshare.reset(self.a["id"]); f, _ = self.fan(join="小姨")
        with get_conn() as c:
            mid = c.execute("SELECT id FROM messages").fetchone()["id"]
        me = self.client(self.a); me.get(f"/p/me/{self.b['id']}")
        self.assertNotIn("/p/me/fans", me.get("/p/me").get_data(True)); self.assertEqual(me.get("/p/me/poll").get_json()["total"], 0)
        self.cheer(f, mid); self.note(f, mid, "在一起")
        d = me.get("/p/me/poll").get_json(); self.assertEqual((d["total"], d["top"]["url"]), (2, "/p/me/fans"))
        inbox = me.get("/p/me").get_data(True); self.assertIn("小姨 ", inbox); self.assertIn('href="/p/me/fans"', inbox)
        for c in (f, self.client(self.b)):                                                                    # 亲友自己、对方：列表和未读里都没有
            if c is not f:
                self.assertNotIn("/p/me/fans", c.get("/p/me").get_data(True))
            self.assertNotEqual((c.get("/p/me/poll").get_json()["top"] or {}).get("url"), "/p/me/fans")
        h = me.get("/p/me/fans").get_data(True); self.assertIn("点了爱心", h); self.assertIn("在一起", h)
        self.assertEqual(me.get("/p/me/poll").get_json()["total"], 0)                                        # 打开就算读过

    def test_fans_see_each_other_by_default(self):
        phoneshare.reset(self.a["id"]); phoneshare.reset(self.b["id"]); t = f"/p/me/{self.b['id']}"
        with get_conn() as c:
            mid = c.execute("SELECT id FROM messages").fetchone()["id"]
        f, _ = self.fan(join="小姨"); f2, _ = self.fan(join="舅舅"); of, _ = self.fan(phoneshare.code(self.b["id"]), join="乙的朋友")
        self.cheer(f, mid); self.cheer(f, mid, "rose"); self.cheer(f, mid, "rose"); nid = self.note(f, mid, "好甜")[1]["note"]["id"]
        self.assertEqual(self.cheer(f2, mid, "rose")[1], {"ok": True, "msg": "", "heart": 0, "rose": 1, "hearts": 1, "roses": 3})       # 自己的和大家的分开算
        h = f2.get(t).get_data(True)
        for w in ("好甜", "<b>小姨</b>", "小姨、舅舅", "<span>3</span>", "其他亲友看得到"):
            self.assertIn(w, h)
        self.assertIn('data-what="heart" aria-pressed="false"', h); self.assertNotIn("note-del\" aria", h)                             # 别人的评论没有删除按钮
        self.assertIn('class="note-del"', f.get(t).get_data(True)); self.assertFalse(self.note(f2, nid, what="del")[1]["ok"])
        self.note(f, 0, "悄悄留的话", kind="talk")
        for x in (f2.get("/p/me/fans"), f2.get(t), f2.get("/p/me")):                                                                  # 留话不共享
            self.assertNotIn("悄悄留的话", x.get_data(True))
        for x in (self.client(self.b).get(f"/p/me/{self.a['id']}"), of.get(f"/p/me/{self.a['id']}"), of.get("/p/me/fans"), self.client(self.b).get("/p/me/profile")):
            for w in ("好甜", "小姨", "舅舅"):
                self.assertNotIn(w, x.get_data(True))                                                                                 # 对方、对方的亲友照样看不到
        # 本人关掉：马上各看各的；亲友自己动不了这个开关
        me = self.client(self.a); self.assertIn('name="on" value="1" checked', me.get("/p/me/profile").get_data(True))
        self.assertEqual(f2.post("/p/me/share", data={"op": "shared", "on": "0", "_csrf": "tok"}, headers={"X-Requested-With": "x"}).status_code, 403)
        me.post("/p/me/share", data={"op": "shared", "_csrf": "tok"}); self.assertFalse(phoneshare.shared(self.a["id"]))
        h = f2.get(t).get_data(True)
        for w in ("好甜", "小姨"):
            self.assertNotIn(w, h)
        self.assertEqual(self.cheer(f2, mid, "rose")[1]["roses"], 2); self.assertTrue(phoneshare.shared(self.b["id"]))
        phoneshare.reset(self.a["id"]); self.assertFalse(phoneshare.shared(self.a["id"]))                                             # 重置码不会把开关拨回去
        me.post("/p/me/share", data={"op": "shared", "on": "1", "_csrf": "tok"}); self.assertTrue(phoneshare.shared(self.a["id"]))

    def test_friend_leaves_words(self):
        phoneshare.reset(self.a["id"]); f, _ = self.fan(join="小姨"); f2, _ = self.fan(join="舅舅"); me = self.client(self.a)
        self.assertIn("给 甲 留话", f.get("/p/me").get_data(True)); self.assertIn('id="fanTalk"', f.get("/p/me/fans").get_data(True)); self.assertNotIn('id="fanTalk"', me.get("/p/me/fans").get_data(True))
        ok = self.note(f, 0, "今天也要<b>开心</b>", kind="talk")[1]; self.assertTrue(ok["ok"]); self.note(f2, 0, "舅舅来了", kind="talk")
        h = me.get("/p/me/fans").get_data(True)
        for w in ("今天也要&lt;b&gt;开心", "<b>小姨</b>", "舅舅来了"):
            self.assertIn(w, h)
        self.assertIn("今天也要", f.get("/p/me/fans").get_data(True)); self.assertNotIn("舅舅来了", f.get("/p/me/fans").get_data(True))       # 亲友之间看不到
        self.assertNotIn("今天也要", self.client(self.b).get("/p/me/fans").get_data(True))                                                # 对方也看不到
        self.assertFalse(self.note(f, 5, "x", kind="talk")[1]["ok"]); self.assertIn("最多 300", self.note(f, 0, "字" * 301, kind="talk")[1]["msg"])
        self.assertFalse(self.note(f2, ok["note"]["id"], what="del")[1]["ok"]); self.assertTrue(self.note(me, ok["note"]["id"], what="del")[1]["ok"])
        for _ in range(7):
            self.assertTrue(self.note(f, 0, "嗯", kind="talk")[1]["ok"])                                                                 # 不受「同一句最多 5 条」限制

    def test_feed_does_not_unmask_signed_letters(self):
        from changri.core import phonefans
        phoneshare.reset(self.a["id"]); f, _ = self.fan()
        mid = messaging.queue_message("sms", self.b["id"], self.a["id"], "", "猜猜我是谁", "神秘人")
        with get_conn() as c:
            c.execute("UPDATE messages SET status='sent' WHERE id=?", (mid,))
        self.assertTrue(self.cheer(f, mid)[1]["ok"])
        self.assertEqual(phonefans.feed(self.a["id"])[-1]["quote"], "神秘人：猜猜我是谁")

    def test_reminder_text_in_app(self):
        me = self.client(self.a)
        web = me.get("/p/me/profile").get_data(True); app = me.get("/p/me/profile", headers={"User-Agent": "Mozilla ChangriTeamApp/1.3.1 Accent/00c3ff"}).get_data(True)
        self.assertIn('id="pushBox"', web); self.assertIn("网页提醒要 HTTPS", web)
        set_config("phone_https", "1")
        h = me.get("/p/me/profile", base_url="https://localhost").get_data(True)
        self.assertEqual(h.count("function refresh()"), 1); self.assertNotIn("<script", h.split("<title>")[1].split("</title>")[0])      # 以前整段脚本混进了标题
        ha = me.get("/p/me/profile", base_url="https://localhost", headers={"User-Agent": "ChangriTeamApp/1.3.1 Accent/00c3ff"}).get_data(True)
        self.assertNotIn("serviceWorker' in navigator", ha)
        set_config("phone_https", "0")
        self.assertNotIn('id="pushBox"', app); self.assertNotIn("网页提醒要 HTTPS", app); self.assertIn("App 设置", app)

    def test_friend_code_lockout_shared_with_login_code(self):
        phoneshare.reset(self.a["id"])
        for _ in range(phone_app.LOCK_AFTER):
            self.fan("AAAAAAAA", "2.2.2.2")
        self.assertIn("输错太多次", self.fan(None, "2.2.2.2")[1].get_data(True))

    def cheer(self, c, ref, what="heart", kind="msg"):
        r = c.post("/p/fan/cheer", data={"kind": kind, "id": ref, "what": what, "_csrf": "tok"}, headers={"X-Requested-With": "x"})
        return r.status_code, (r.get_json(silent=True) or {})

    def test_hearts_and_roses_only_owner_sees(self):
        from changri.core import phonefans
        phoneshare.reset(self.a["id"]); phoneshare.reset(self.b["id"])
        with get_conn() as c:
            mid = c.execute("SELECT id FROM messages").fetchone()["id"]
        phoneshare.set_shared(self.a["id"], False)
        f, _ = self.fan(); f2, _ = self.fan()
        f.post("/p/fan/name", data={"name": "小姨", "_csrf": "tok"})
        self.assertEqual(self.cheer(f, mid)[1], {"ok": True, "msg": "", "heart": 1, "rose": 0, "hearts": 1, "roses": 0})
        self.cheer(f, mid, "rose"); self.assertEqual(self.cheer(f, mid, "rose")[1]["rose"], 2)
        self.cheer(f2, mid)
        t = f"/p/me/{self.b['id']}"
        me = self.client(self.a).get(t).get_data(True)
        for w in ('class="cheer-got"', "</svg>2", "小姨", "亲友2"):
            self.assertIn(w, me)
        self.assertNotIn('class="cheer"', me)
        feed = self.client(self.a).get("/p/me/fans").get_data(True); self.assertIn("送了 2 朵玫瑰", feed); self.assertIn("乙：悄悄话", feed); self.assertIn(f"{t}#m{mid}", feed)
        # 对话的另一方、另一方的亲友、别的亲友、管理员代看：都看不到
        other = self.client(self.b).get(f"/p/me/{self.a['id']}").get_data(True)
        self.assertIn("悄悄话", other)
        of, _ = self.fan(phoneshare.code(self.b["id"]))
        for h in (other, of.get(f"/p/me/{self.a['id']}").get_data(True), self.client(self.b).get("/p/me/profile").get_data(True), f2.get(t).get_data(True), f2.get("/p/me/profile").get_data(True)):
            for w in ("小姨", 'class="cheer-got"', "<span>2</span>",):
                self.assertNotIn(w, h)
        self.assertIn('<span>2</span>', f.get(t).get_data(True))                                             # 亲友只看到自己点的
        self.assertEqual(self.cheer(f, mid)[1]["heart"], 0)                                                   # 再点一次取消爱心，玫瑰还在
        self.assertEqual(phonefans.summary(self.a["id"]), {"heart": 1, "rose": 2, "notes": 0, "talks": 0, "fans": 2})

    def test_cannot_cheer_what_you_cannot_see(self):
        from changri.core import aliases
        roles.create_role("丙", "B1", "P2", "M2"); d = roles.get_role_by_name("丙")
        phoneshare.reset(self.a["id"]); f, _ = self.fan()
        _, _, aid = aliases.create(self.a["id"], self.b["id"], "夜莺")
        ids = [messaging.queue_message("sms", self.b["id"], d["id"], "", "别人的对话"), messaging.queue_message("sms", self.a["id"], self.b["id"], "", "化名", "夜莺")]
        with get_conn() as c:
            c.execute("UPDATE messages SET status='sent'"); c.execute("UPDATE messages SET alias_id=? WHERE id=?", (aid, ids[1]))
            mine = c.execute("SELECT id FROM messages WHERE content='悄悄话'").fetchone()["id"]
            for rid, who in ((1, self.a), (2, d)):
                c.execute("INSERT INTO rooms(id, kind, status, created_ts) VALUES(?, '约会', 'ended', 1)", (rid,))
                c.execute("INSERT INTO room_members(room_id, role_id) VALUES(?,?)", (rid, who["id"]))
                c.execute("INSERT INTO room_lines(id, room_id, ts, role_id, name, text, is_rp) VALUES(?,?,1,?,?,?,1)", (rid, rid, who["id"], who["name"], f"{who['name']}：戏文"))
        for ref, kind in ((ids[0], "msg"), (ids[1], "msg"), (2, "line"), (9999, "msg"), (mine, "xx"), ("abc", "msg"), (1, "bad")):
            self.assertFalse(self.cheer(f, ref, kind=kind)[1].get("ok"), (ref, kind))
        self.assertTrue(self.cheer(f, 1, "rose", "line")[1]["ok"])                                             # 自己参加的戏录可以
        h = f.get("/p/me/archive/1").get_data(True); self.assertIn('data-kind="line"', h); self.assertIn("<span>1</span>", h)
        self.assertIn("</svg>1", self.client(self.a).get("/p/me/archive/1").get_data(True))
        # 本人、没登录的、没有 csrf 的、没带亲友编号的都点不了
        self.assertEqual(self.cheer(self.client(self.a), mine)[0], 403); self.assertEqual(self.cheer(self.client(), mine)[0], 403)
        self.assertEqual(f.post("/p/fan/cheer", data={"kind": "msg", "id": mine, "what": "heart"}).status_code, 400)
        f.delete_cookie("phone_fan", path="/p"); self.assertEqual(self.cheer(f, mine)[0], 403); f.set_cookie("phone_fan", "a" * 32, path="/p"); self.assertEqual(self.cheer(f, mine)[0], 403)

    def test_rose_limits_and_names(self):
        from unittest import mock
        from changri.core import phonefans, phonegate
        phoneshare.reset(self.a["id"]); f, _ = self.fan()
        with get_conn() as c:
            mid = c.execute("SELECT id FROM messages").fetchone()["id"]
        with mock.patch.object(phonefans, "ROSE_PER_ITEM", 2), mock.patch.object(phonefans, "ROSE_PER_DAY", 3):
            self.assertTrue(self.cheer(f, mid, "rose")[1]["ok"]); self.assertTrue(self.cheer(f, mid, "rose")[1]["ok"])
            self.assertIn("已经送了 2 朵", self.cheer(f, mid, "rose")[1]["msg"])
        with mock.patch.object(phonefans, "ROSE_PER_DAY", 2):
            self.assertIn("送完啦", self.cheer(f, mid, "rose")[1]["msg"])
        with mock.patch.object(phonefans, "ROWS_PER_DAY", 1):
            self.assertIn("太多", self.cheer(self.fan()[0], mid)[1]["msg"])
        with mock.patch.object(phonegate, "blocked_hit", return_value="x"):
            f.post("/p/fan/name", data={"name": "坏词", "_csrf": "tok"})
        self.assertNotIn("坏词", self.client(self.a).get(f"/p/me/{self.b['id']}").get_data(True))
        f.post("/p/fan/name", data={"name": "<b>很长很长很长很长的名字", "_csrf": "tok"})
        h = self.client(self.a).get(f"/p/me/{self.b['id']}").get_data(True); self.assertIn("&lt;b&gt;很长很长很", h); self.assertNotIn("<b>很长很长很", h)
        self.assertEqual(self.client(self.a).post("/p/fan/name", data={"name": "x", "_csrf": "tok"}).status_code, 403)

    def note(self, c, ref, text="写得真好", **kw):
        r = c.post("/p/fan/note", data={"kind": "msg", "id": ref, "text": text, "_csrf": "tok", **kw}, headers={"X-Requested-With": "x"})
        return r.status_code, (r.get_json(silent=True) or {})

    def test_comments_only_owner_sees_folded(self):
        from unittest import mock
        from changri.core import phonefans, phonegate
        phoneshare.reset(self.a["id"]); phoneshare.reset(self.b["id"])
        with get_conn() as c:
            mid = c.execute("SELECT id FROM messages").fetchone()["id"]
        phoneshare.set_shared(self.a["id"], False)
        f, _ = self.fan(); f2, _ = self.fan(); t = f"/p/me/{self.b['id']}"
        f.post("/p/fan/name", data={"name": "小姨", "_csrf": "tok"})
        ok = self.note(f, mid, "<b>好甜</b>")[1]; self.assertTrue(ok["ok"]); nid = ok["note"]["id"]
        h = self.client(self.a).get(t).get_data(True)
        self.assertIn('<details class="note-fold"><summary>1 条评论</summary>', h)                             # 本人那边折着
        self.assertIn("&lt;b&gt;好甜", h); self.assertNotIn("<b>好甜", h); self.assertIn("<b>小姨</b>", h)
        self.assertIn("好甜", self.client(self.a).get("/p/me/fans").get_data(True)); self.assertIn("好甜", f.get(t).get_data(True))
        of, _ = self.fan(phoneshare.code(self.b["id"]))
        for x in (self.client(self.b).get(f"/p/me/{self.a['id']}"), of.get(f"/p/me/{self.a['id']}"), f2.get(t), f2.get("/p/me/profile"), self.client(self.b).get("/p/me/profile")):
            self.assertNotIn("好甜", x.get_data(True))
        # 谁能写、谁能删
        self.assertEqual(self.note(self.client(self.a), mid)[0], 403); self.assertEqual(self.note(self.client(), mid)[0], 403)
        for c in (f2, of, self.client(self.b)):
            self.assertFalse(self.note(c, nid, what="del")[1].get("ok"))
        self.assertEqual(len(phonefans.totals(self.a["id"], "msg")[mid]["notes"]), 1)
        self.assertTrue(self.note(f, nid, what="del")[1]["ok"])
        n2 = self.note(f, mid)[1]["note"]["id"]; self.assertTrue(self.note(self.client(self.a), n2, what="del")[1]["ok"])   # 本人能删
        # 拦得住：违禁词、暂停通讯、太长、空的、条数
        with mock.patch.object(phonegate, "blocked_hit", return_value="x"):
            self.assertIn("不能发的词", self.note(f, mid)[1]["msg"])
        with mock.patch.object(phonegate, "comm_paused", return_value=True):
            self.assertIn("通讯暂时关闭", self.note(f, mid)[1]["msg"])
        self.assertIn("最多", self.note(f, mid, "字" * 61)[1]["msg"]); self.assertFalse(self.note(f, mid, " \u200b ")[1]["ok"])
        self.assertFalse(self.note(f, 9999)[1]["ok"])
        with mock.patch.object(phonefans, "NOTE_PER_ITEM", 1):
            self.assertTrue(self.note(f, mid)[1]["ok"]); self.assertIn("已经写了 1 条", self.note(f, mid)[1]["msg"])
        with mock.patch.object(phonefans, "NOTE_PER_DAY", 1):
            self.assertIn("今天写得太多", self.note(f, mid)[1]["msg"])

    def test_prep_clear_and_wipe(self):
        from changri.core import phonefans, season
        phoneshare.reset(self.a["id"]); f, _ = self.fan()
        with get_conn() as c:
            mid = c.execute("SELECT id FROM messages").fetchone()["id"]
        self.cheer(f, mid); self.note(f, mid); season.clear_prep_records()
        self.assertEqual(phonefans.totals(self.a["id"], "msg"), {})
        with get_conn() as c:
            c.execute("INSERT INTO phone_cheers(role_id,kind,ref_id,fan,heart,ts) VALUES(?,'msg',1,'x',1,1)", (self.a["id"],)); c.execute("DELETE FROM roles")
            self.assertEqual(c.execute("SELECT COUNT(*) FROM phone_cheers").fetchone()[0], 0)

    def test_dispatch_finds_bot_by_friend_code(self):
        from unittest import mock
        from changri.core import phoneserver
        seen = []

        def fake(t):
            seen.append(t)
            return "tok" if len(seen) == 2 else ""
        with mock.patch.object(phoneserver, "use_bot", lambda bid: mock.MagicMock(__enter__=lambda s: None, __exit__=lambda s, *a: None)), \
                mock.patch.object(phonecodes, "role_for_code", lambda t: None), mock.patch.object(phoneshare, "token_for_code", fake):
            self.assertEqual(phoneserver._bot_for_code("ABCD-2345", ["AAA", "BBB"]), "BBB")

    def test_friend_reads_lovemail_relations_precall(self):
        """心动信（已派送的）、关系线、前置电话的通话：亲友能看、不能动，看过不算本人已读；还没派送的信、匿名来信背后是谁都看不到。"""
        from changri.core import precall, relations
        for k in ("lovemail", "relations", "precall", "phone"):
            set_config(f"ext:{k}", "1")
        lo, hi = sorted((self.a["id"], self.b["id"]))
        with get_conn() as c:
            c.execute("DELETE FROM lovemails"); c.execute("DELETE FROM precall_sessions")
            ins = lambda f, t, text, sign, st: c.execute("INSERT INTO lovemails(from_role_id,to_role_id,content,signature,day,created_ts,status,sent_ts) VALUES(?,?,?,?,'0',1,?,5)", (f, t, text, sign, st))  # noqa: E731
            ins(self.a["id"], self.b["id"], "寄出去的信", "", "sent"); ins(self.b["id"], self.a["id"], "收到的匿名信", "雨天的人", "sent")
            ins(self.a["id"], self.b["id"], "还没派送的信", "", "pending")
            sid = c.execute("INSERT INTO precall_sessions(role_lo,role_hi,created_ts) VALUES(?,?,1)", (lo, hi)).lastrowid
            c.execute("INSERT INTO precall_msgs(session_id,from_id,text,created_ts) VALUES(?,?,'电话里说的话',2)", (sid, self.b["id"]))
        self.assertTrue(relations.add_detail(self.b["id"], self.a["id"], "甲", "第一次见面在雨里")[0])
        self.assertTrue(relations.add_item(self.b["id"], self.a["id"], "甲", "chat", "关系线留言")[0])
        me = self.client(self.a); before = me.get("/p/me/poll").get_json()["total"]
        phoneshare.reset(self.a["id"]); f, _ = self.fan(join="小姨")
        got = f.get("/p/me/lovemail").get_data(True); self.assertIn("收到的匿名信", got); self.assertIn("雨天的人", got)
        sent = f.get("/p/me/lovemail?view=sent").get_data(True); self.assertIn("寄出去的信", sent); self.assertNotIn("还没派送的信", sent)
        for h in (got, sent, f.get("/p/me/lovemail?view=write").get_data(True)):
            self.assertNotIn('value="revoke"', h); self.assertNotIn('id="lmSig"', h); self.assertNotIn("还没派送的信", h)
        calls = f.get("/p/me/precall?view=deck").get_data(True); self.assertNotIn(">选人</a>", calls); self.assertNotIn(">我的资料</a>", calls)
        self.assertIn("电话里说的话", f.get(f"/p/me/precall/call/{sid}").get_data(True)); f.get(f"/p/me/precall/call/{sid}/poll?after=0")
        for u, w in (("/p/me/rel", "乙"), ("/p/me/rel/乙?tab=detail", "第一次见面在雨里"), ("/p/me/rel/乙?tab=chat", "关系线留言"), ("/p/me/rel/乙?tab=time", "乙")):
            h = f.get(u).get_data(True); self.assertIn(w, h, u); self.assertNotIn('action="/p/me/rel', h, u)
        self.assertEqual(me.get("/p/me/poll").get_json()["total"], before)                        # 全看一遍，本人的未读一条没少
        for u, d in (("/p/me/lovemail", {"to": "乙", "content": "冒充"}), ("/p/me/rel/乙/chat", {"text": "冒充"}), (f"/p/me/precall/call/{sid}/send", {"text": "冒充"}), (f"/p/me/precall/call/{sid}/end", {}), ("/p/me/precall/swipe", {"to": "x", "confirm": "1"})):
            self.assertEqual(f.post(u, data={**d, "_csrf": "tok"}, headers={"X-Requested-With": "x"}).status_code, 403, u)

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
