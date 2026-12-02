"""电话里写名字、只写冒号都算戏文；其他房间只认名字。"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
os.environ["QQ_BOTS"] = "[]"
os.environ["CHANGRI_DB_PATH"] = str(Path(tempfile.mkdtemp()) / "x.db")

from changri.core import pool, qqpool, roles, roomlog, rooms  # noqa: E402
from changri.core.db import get_conn, init_db  # noqa: E402
from changri.core.qqlink import GroupMsg  # noqa: E402

init_db()


class PhoneColon(unittest.TestCase):
    def setUp(self):
        with get_conn() as c:
            for t in ("room_lines", "room_members", "rooms", "pool_groups", "person_qq", "role_groups", "roles", "qq_groups"):
                c.execute(f"DELETE FROM {t}")
            self.a, self.b, self.out = (c.execute("INSERT INTO roles(name,member_openid,created_ts) VALUES(?,?,1)", x).lastrowid
                                        for x in (("小满", "M1"), ("小雨", "M2"), ("路人", "M3")))
        qqpool.add_rooms("", "100001")
        with get_conn() as c:
            pid = pool.is_pool_group("", "qq:100001")["id"]
            self.rid = c.execute("INSERT INTO rooms(kind, creator_id, day, start_hm, end_hm, place, status, created_ts, pool_id) "
                                 "VALUES('电话',?,1,'10:00','11:00','','open',1,?)", (self.a, pid)).lastrowid
            for r in (self.a, self.b):
                c.execute("INSERT INTO room_members(room_id, role_id) VALUES(?,?)", (self.rid, r))
        roles.bind_qq(self.a, "555555")
        roles.bind_qq(self.out, "666666")

    def kind(self, k):
        with get_conn() as c:
            c.execute("UPDATE rooms SET kind=?", (k,))

    def say(self, text, qq="555555"):
        """从小号那条路记一句，返回 (名字, 存的文字, 是不是戏文, 字数)。"""
        roomlog.record("", GroupMsg("9", "100001", qq, "昵称", text, 1700000000, "1"))
        return self.last()

    def last(self):
        with get_conn() as c:
            r = c.execute("SELECT * FROM room_lines ORDER BY id DESC LIMIT 1").fetchone()
        return r["name"], r["text"], r["is_rp"], r["chars"]

    def test_both_ways_count(self):
        want = ("小满", "小满：在吗", 1, 2)
        for t in ("小满：在吗", "：在吗", ":在吗", "： 在吗", "：在吗（我先去吃饭）"):
            self.assertEqual(self.say(t), want, t)

    def test_precall_too(self):
        self.kind("前置电话")
        self.assertEqual(self.say("：在吗")[2], 1)

    def test_other_rooms_need_name(self):
        for k in ("约会", "官约", "心愿", "微信", "踩点"):
            self.kind(k)
            self.assertEqual(self.say("：在吗"), ("小满", "：在吗", 0, 0), k)
            self.assertEqual(self.say("小满：在吗")[2], 1, k)

    def test_emoticons_are_chat(self):
        for t in (":)", ":D", "：）", ":3", "：", "：（场外）", "在吗"):
            self.assertEqual(self.say(t)[2], 0, t)

    def test_unknown_speaker_is_chat(self):
        self.assertEqual(self.say("：在吗", "999999")[2], 0)      # 没绑 QQ
        self.assertEqual(self.say("：在吗", "666666")[2], 0)      # 绑了，但不在这个房间

    def test_two_roles_here_ambiguous(self):
        with get_conn() as c:
            c.execute("UPDATE roles SET member_openid='M1' WHERE id=?", (self.b,))
        self.assertEqual(self.say("：在吗")[2], 0)
        self.assertEqual(self.say("小雨：在吗")[2], 1)

    def test_official_bot_path(self):
        with get_conn() as c:
            c.execute("UPDATE pool_groups SET group_openid='G1'")
            for r, m in ((self.a, "M1"), (self.out, "M3")):
                c.execute("INSERT INTO role_groups(role_id,bot_id,group_openid,member_openid,kind,created_ts) VALUES(?,'','P'||?,?,'main',1)", (r, m, m))
        self.assertTrue(roomlog.record_official("", "G1", "M1", "：在吗"))
        self.assertEqual(self.last(), ("小满", "小满：在吗", 1, 2))
        roomlog.record_official("", "G1", "M3", "：在吗")
        self.assertEqual(self.last()[2], 0)

    def test_add_and_edit(self):
        roomlog.add_line(self.rid, self.b, "：喂")
        self.assertEqual(self.last(), ("小雨", "小雨：喂", 1, 1))
        lid = roomlog.lines(self.rid)[-1]["id"]
        roomlog.edit_line(self.rid, lid, "：你好", self.a)
        self.assertEqual(self.last(), ("小满", "小满：你好", 1, 2))

    def test_backfill(self):
        self.say("：第一句话")
        items = [{"nickname": "QQ昵称", "text": "：第一句话"}, {"nickname": "小雨", "text": "：第二句话"}, {"nickname": "QQ昵称", "text": "：第三句"}]
        self.assertEqual(roomlog.backfill_quoted(self.rid, items), {"added": 2, "skipped": 1, "empty": 0})
        got = {x["text"]: x["is_rp"] for x in roomlog.lines(self.rid)}
        self.assertEqual(got, {"小满：第一句话": 1, "小雨：第二句话": 1, "：第三句": 0})      # 认不出昵称的还是闲聊
        self.assertEqual(roomlog.backfill_quoted(self.rid, items)["added"], 0)

    def test_format_menu_tip(self):
        from changri.core import formats
        txt = "\n".join(str(x) for x in formats.__dict__.values() if isinstance(x, (list, tuple)))
        self.assertIn("直接冒号开头", txt)

    def test_room_page_placeholder(self):
        src = (Path(roomlog.__file__).parent.parent / "phone/templates/room.html").read_text(encoding="utf-8")
        import jinja2
        line = next(x for x in src.splitlines() if "data-draft" in x)
        show = lambda k: jinja2.Template(line).render(room={"kind": k, "id": 1})  # noqa: E731
        self.assertIn("「：正文」", show("电话"))
        self.assertNotIn("「：正文」", show("约会"))

    def test_invite_tip(self):
        import nonebot
        from nonebot.adapters.qq import Adapter
        try:
            nonebot.get_driver()
        except ValueError:
            nonebot.init(qq_bots=[], driver="~fastapi+~httpx+~websockets", log_level="ERROR")
            nonebot.get_driver().register_adapter(Adapter)
        (nonebot.get_plugin_by_module_name("changri.plugins.play") or nonebot.load_plugin("changri.plugins.play"))
        from changri.plugins.play.common import PHONE_COLON_TIP, _room_text
        self.assertIn(PHONE_COLON_TIP, _room_text(rooms.get(self.rid)))
        self.kind("约会")
        self.assertNotIn(PHONE_COLON_TIP, _room_text(rooms.get(self.rid)))


if __name__ == "__main__":
    unittest.main()
