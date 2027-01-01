"""万能 NPC：没被邀请，在房间群里说的话也进复盘；括号里的算闲聊；名字自己起；没写名字的是旁白。"""
import os
import re
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
os.environ["QQ_BOTS"] = "[]"
os.environ["CHANGRI_DB_PATH"] = str(Path(tempfile.mkdtemp()) / "x.db")

from changri.core import arclen, npc, pool, qqpool, recapmd, roles, roomlog, rooms  # noqa: E402
from changri.core.db import get_conn, init_db  # noqa: E402
from changri.core.qqlink import GroupMsg  # noqa: E402

init_db()


class UniversalNpc(unittest.TestCase):
    def setUp(self):
        with get_conn() as c:
            for t in ("room_lines", "room_members", "rooms", "pool_groups", "person_qq", "role_groups", "role_profiles", "roles", "qq_groups"):
                c.execute(f"DELETE FROM {t}")
            self.a, self.b, self.u, self.n = (c.execute("INSERT INTO roles(name,member_openid,created_ts,is_npc) VALUES(?,?,1,?)", x).lastrowid
                                              for x in (("小满", "M1", 0), ("小雨", "M2", 0), ("百变", "M3", 1), ("店主了", "M4", 1)))
            c.execute("INSERT INTO role_profiles(role_id, short) VALUES(?, '满')", (self.a,))
            for r, m in ((self.a, "M1"), (self.b, "M2"), (self.u, "M3"), (self.n, "M4")):
                c.execute("INSERT INTO role_groups(role_id,bot_id,group_openid,member_openid,kind,created_ts) VALUES(?,'',?,?,'main',1)", (r, "G" + m, m))
        qqpool.add_rooms("", "100001")
        with get_conn() as c:
            self.pid = pool.is_pool_group("", "qq:100001")["id"]
            self.rid = c.execute("INSERT INTO rooms(kind, creator_id, day, start_hm, end_hm, place, status, created_ts, pool_id) "
                                 "VALUES('约会',?,1,'10:00','11:00','','open',1,?)", (self.a, self.pid)).lastrowid
            for r in (self.a, self.b):
                c.execute("INSERT INTO room_members(room_id, role_id) VALUES(?,?)", (self.rid, r))
        for r, q in ((self.a, "11111"), (self.b, "22222"), (self.u, "33333"), (self.n, "44444")):
            self.assertEqual(roles.bind_qq(r, q), "")
        self.assertTrue(npc.set_universal(self.u, True)[0])

    def say(self, text, qq="33333", ts=1700000000):
        with get_conn() as c:
            before = c.execute("SELECT COALESCE(MAX(id),0) FROM room_lines").fetchone()[0]
        roomlog.record("", GroupMsg("9", "100001", qq, "昵称", text, ts, "1"))
        with get_conn() as c:
            r = c.execute("SELECT * FROM room_lines WHERE id>? ORDER BY id DESC LIMIT 1", (before,)).fetchone()
        return r and (r["name"], roomlog.body_of(r["name"], r["text"]), r["is_rp"])

    def test_names(self):
        for t in ("神秘快递员：开门。", "神秘快递员:开门。", "神秘快递员\n开门。", "神秘快递员：\n开门。", "（敲门）神秘快递员\n开门。（我先吃饭）"):
            self.assertEqual(self.say(t), ("神秘快递员", "开门。", 1), t)
        self.assertEqual(self.say("店主了\n来啦"), ("店主了", "来啦", 1))        # 建过的 NPC 一定当名字

    def test_narration(self):
        for t in ("窗外忽然下起了雨。", "夜深了。\n远处传来钟声。", "夜深了\n远处传来钟声", "有人在门外低声说：别出来", "雨 越下越大"):
            self.assertEqual(self.say(t), ("旁白", t, 1), t)
        self.assertEqual(self.say("旁白：天亮了。"), ("旁白", "天亮了。", 1))
        self.assertEqual(self.say("雨停了。（等我五分钟）"), ("旁白", "雨停了。", 1))

    def test_chat(self):
        for t in ("（等我五分钟）", "(brb)", "[图片]", "……", ".r 1d100", "/帮助"):
            self.assertEqual(self.say(t)[2], 0, t)
        for t in ("小满：我喜欢你", "满\n我喜欢你"):                       # 不能替玩家说话
            self.assertEqual(self.say(t)[2], 0, t)
        self.assertIsNone(self.say("结束约会"))

    def test_others_unchanged(self):
        self.assertEqual(self.say("神秘快递员：开门。", "44444")[2], 0)       # 普通 NPC 没被邀请
        self.assertEqual(self.say("窗外下雨了。", "11111")[2], 0)             # 玩家没写名字
        npc.set_universal(self.u, False)
        self.assertEqual(self.say("窗外下雨了。")[2], 0)

    def test_flag(self):
        self.assertFalse(npc.set_universal(self.a, True)[0])                  # 玩家不能设
        npc.set_flag("百变", False)
        npc.set_flag("百变", True)
        self.assertFalse(npc.universal_by_qq("33333"))                        # 改回玩家再设 NPC：开关重新算

    def test_does_not_touch_players(self):
        self.say("神秘快递员：开门。", ts=1700000000)
        self.assertFalse(rooms.started(self.rid))                             # 玩家还能拒绝
        self.say("小满：谁呀", "11111", 1700000100)
        with get_conn() as c:
            before = arclen.waiting(c, self.rid, {self.u})
        self.say("神秘快递员：你的信。", ts=1700000200)
        with get_conn() as c:
            self.assertEqual(arclen.waiting(c, self.rid, {self.u}), before)
        self.assertTrue(rooms.started(self.rid))

    def test_review(self):
        self.say("小满：谁呀", "11111", 1700000000)
        self.say("神秘快递员\n开门。", ts=1700000100)
        self.say("门开了。", ts=1700000200)
        self.say("（吃饭去）", ts=1700000300)
        t = roomlog.review_text(self.rid)
        self.assertIn("神秘快递员\n开门。\n\n旁白\n门开了。", t)
        self.assertNotIn("吃饭", t)
        self.assertIn("神秘快递员", str(recapmd.parts(self.rid)))
        r = roomlog.backfill_quoted(self.rid, [{"nickname": "x", "text": "神秘快递员：开门。（等等）"}, {"nickname": "x", "text": "门开了。"}])
        self.assertEqual((r["added"], r["skipped"]), (0, 2))

    def test_invited_or_own_player(self):
        with get_conn() as c:
            c.execute("INSERT INTO room_members(room_id, role_id) VALUES(?,?)", (self.rid, self.u))
        self.say("百变：我来了")
        with get_conn() as c:
            self.assertEqual(c.execute("SELECT role_id FROM room_lines ORDER BY id DESC LIMIT 1").fetchone()[0], self.u)
        self.assertEqual(self.say("神秘快递员：开门。")[0], "神秘快递员")
        with get_conn() as c:                                                 # 同一个人也演着这场的玩家：没写名字的不当旁白
            c.execute("UPDATE roles SET member_openid='M1' WHERE id=?", (self.u,))
        self.assertEqual(self.say("哈哈哈", "11111")[2], 0)

    def test_official_group(self):
        with get_conn() as c:
            c.execute("UPDATE pool_groups SET group_openid='OG' WHERE id=?", (self.pid,))
        self.assertTrue(roomlog.record_official("", "OG", "M3", "神秘快递员\n开门。", "e1", 1700000000))
        self.assertTrue(roomlog.record_official("", "OG", "M4", "神秘快递员\n开门。", "e2", 1700000001))
        self.assertEqual([(x["name"], x["is_rp"]) for x in roomlog.lines(self.rid)], [("神秘快递员", 1), ("店主了", 0)])

    def test_edit(self):
        self.say("神秘快递员\n开门。")
        i = roomlog.lines(self.rid)[0]["id"]
        roomlog.edit_line(self.rid, i, "邮差\n开门！")
        x = roomlog.lines(self.rid)[0]
        self.assertEqual((x["name"], x["is_rp"], x["free"]), ("邮差", 1, 1))
        roomlog.edit_line(self.rid, i, "小满：开门！", self.a)
        x = roomlog.lines(self.rid)[0]
        self.assertEqual((x["name"], x["is_rp"], x["free"]), ("小满", 1, 0))

    def test_admin_switch(self):
        os.environ["ADMIN_PASSWORD"] = "longenough1"
        from changri.admin import create_app
        c = create_app().test_client()
        tok = lambda p: re.search(r'name="_csrf" value="([^"]+)"', c.get(p, follow_redirects=True).get_data(as_text=True)).group(1)  # noqa: E731
        c.post("/login", data={"username": "admin", "password": "longenough1", "_csrf": tok("/login")})
        h = c.get("/god").get_data(as_text=True)
        self.assertIn("用来演临时剧情", h)
        c.post("/season/npc/universal", data={"role_id": self.n, "on": "1", "_csrf": tok("/god")})
        self.assertTrue(npc.universal_by_qq("44444"))
        c.post("/season/npc/create", data={"name": "新万能", "universal": "1", "_csrf": tok("/god")})
        c.post("/season/npc/create", data={"name": "新普通", "_csrf": tok("/god")})
        npc.create("群里建的")
        self.assertEqual({x["name"] for x in npc.listing() if x["universal"]}, {"百变", "店主了", "新万能"})
        self.assertIn("还没认群", c.get("/god").get_data(as_text=True))


if __name__ == "__main__":
    unittest.main()
