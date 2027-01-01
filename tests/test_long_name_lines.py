"""名字 13～20 个字的角色：说的话要进复盘；以前存错的由迁移 0057 改回来；补录说清楚哪些存成了闲聊。"""
import importlib.util
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
os.environ["QQ_BOTS"] = "[]"
os.environ["CHANGRI_DB_PATH"] = str(Path(tempfile.mkdtemp()) / "x.db")

from changri.core import pool, qqpool, roles, roomlog  # noqa: E402
from changri.core.db import get_conn, init_db  # noqa: E402
from changri.core.qqlink import GroupMsg  # noqa: E402

init_db()
spec = importlib.util.spec_from_file_location("m56", ROOT / "src/changri/storage/migrations/0057_long_name_lines.py")
m56 = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m56)

LONG = "一个名字特别特别长的角色呀哈"      # 14 个字
FWD = [{"nickname": "昵称甲", "text": "：多少钱来着"}, {"nickname": "昵称乙", "text": "：两万五千八。"}, {"nickname": "昵称乙", "text": "：开玩笑的，八百。"}]


class LongName(unittest.TestCase):
    def setUp(self):
        with get_conn() as c:
            for t in ("room_lines", "room_members", "rooms", "pool_groups", "person_qq", "role_former_names", "role_groups", "roles", "qq_groups"):
                c.execute(f"DELETE FROM {t}")
            self.a, self.b = (c.execute("INSERT INTO roles(name,member_openid,created_ts) VALUES(?,?,1)", x).lastrowid for x in (("小满", "M1"), (LONG, "M2")))
        qqpool.add_rooms("", "100001")
        with get_conn() as c:
            pid = pool.is_pool_group("", "qq:100001")["id"]
            self.rid = c.execute("INSERT INTO rooms(kind, creator_id, day, start_hm, end_hm, place, status, created_ts, pool_id) "
                                 "VALUES('电话',?,1,'10:00','11:00','','open',1,?)", (self.a, pid)).lastrowid
            for r in (self.a, self.b):
                c.execute("INSERT INTO room_members(room_id, role_id) VALUES(?,?)", (self.rid, r))
        roles.bind_qq(self.a, "555555")
        roles.bind_qq(self.b, "666666")

    def say(self, text, qq="666666", ts=1700000000):
        roomlog.record("", GroupMsg("9", "100001", qq, "昵称", text, ts, "1"))

    def raw(self, text, role=None, name="", qq="", msg_id=""):
        with get_conn() as c:
            c.execute("INSERT INTO room_lines(room_id,ts,qq,role_id,name,text,is_rp,chars,msg_id) VALUES(?,1700000000,?,?,?,?,0,0,?)", (self.rid, qq, role, name, text, msg_id))

    def got(self):
        return [(x["name"], x["text"], x["is_rp"], x["chars"]) for x in roomlog.lines(self.rid)]

    def fix(self):
        with get_conn() as c:
            m56.up(c)

    def test_same_limit_as_role_name(self):
        self.assertEqual(roomlog.NAME_LEN, roles.NAME_MAX)
        name = "长" * roles.NAME_MAX
        self.assertEqual(roomlog.parse_rp(name + "：在吗", {name}), (name, "在吗"))

    def test_long_name_counts_and_backfill_skips(self):
        self.say("：多少钱来着", "555555")
        self.say("：两万五千八。")
        self.say(LONG + "\n开玩笑的，八百。")
        self.assertTrue(all(x[2] for x in self.got()))
        self.assertIn("两万五千八", roomlog.review_text(self.rid))
        self.assertEqual(roomlog.backfill_quoted(self.rid, [dict(x) for x in FWD]), {"added": 0, "skipped": 3, "empty": 0, "chat": 0})

    def test_short_replies_kept(self):
        for t in ("：好的", "：再见", "：嗯嗯", "：好的"):
            self.say(t)
        self.assertEqual(len(self.got()), 4)
        self.say("：今天的月色真的很好看呀")
        self.say("：今天的月色真的很好看呀！")
        self.assertEqual(len(self.got()), 5)        # 真的重发还是只留后一条

    def test_backfill_says_chat(self):
        res = roomlog.backfill_quoted(self.rid, [dict(x) for x in FWD] + [{"nickname": "昵称乙", "text": "（我去吃饭）"}])
        self.assertEqual((res["added"], res["chat"]), (4, 3))      # 昵称认不出是谁：都进了闲聊；括号里的本来就是闲聊，不算
        res = roomlog.backfill_quoted(self.rid, [dict(x) for x in FWD])
        self.assertEqual((res["added"], res["skipped"], res["chat"]), (0, 3, 3))

    def test_backfill_knows_speaker(self):
        """漏记的那句，靠同一个昵称的别的话认出是谁。"""
        self.say("：两万五千八。")
        res = roomlog.backfill_quoted(self.rid, [dict(x) for x in FWD])
        self.assertEqual((res["added"], res["skipped"], res["chat"]), (2, 1, 1))       # 「多少钱来着」的昵称对不上谁，还是闲聊
        self.assertIn((LONG, f"{LONG}：开玩笑的，八百。", 1, 8), self.got())

    def test_same_words_dont_identify(self):
        self.say("：嗯", "555555")
        self.say("：嗯")
        res = roomlog.backfill_quoted(self.rid, [{"nickname": "昵称乙", "text": "：嗯"}, {"nickname": "昵称乙", "text": "：好呀"}])
        self.assertEqual(res["chat"], 1)

    def test_hand_fixed_line_not_doubled(self):
        """更新前管理员手动改好的那句：补录进来的重复那条照样清掉。"""
        self.raw(f"{LONG}：两万五千八。", self.b, LONG, "666666", "11")
        with get_conn() as c:
            c.execute("UPDATE room_lines SET is_rp=1, chars=6")
        self.raw("：两万五千八。", None, "昵称乙")
        self.fix()
        self.assertEqual(self.got(), [(LONG, f"{LONG}：两万五千八。", 1, 6)])

    def test_mark_lines(self):
        """后台勾选几条一起改成戏文 / 闲聊。"""
        self.raw(f"{LONG}：两万五千八。（笑死）", self.b, LONG, "666666", "11")
        self.raw("随便写的一句", self.b, LONG, "666666", "12")               # 没写名字，管理员说是就是
        self.raw("（我去吃饭）", self.b, LONG, "666666", "13")               # 整句场外话
        self.raw("：两万五千八。", None, "昵称乙")                            # 补录重复
        self.raw("：没记到的一句", None, "昵称乙")                            # 不知道是谁
        ids = [x["id"] for x in roomlog.lines(self.rid)]
        ok, msg = roomlog.mark_lines(self.rid, ids, True)
        self.assertTrue(ok)
        for part in ("已把 2 条改成戏文", "有 1 条整句都在括号里", "有 1 条不知道是谁说的", "有 1 条是补录重复补进来的"):
            self.assertIn(part, msg)
        self.assertTrue(roomlog.mark_lines(self.rid, ids[4:], True, self.b)[0])
        self.assertEqual(self.got(), [(LONG, f"{LONG}：两万五千八。", 1, 6), (LONG, f"{LONG}：随便写的一句", 1, 6), (LONG, "（我去吃饭）", 0, 0),
                                      ("昵称乙", "：两万五千八。", 0, 0), (LONG, f"{LONG}：没记到的一句", 1, 6)])
        self.assertTrue(roomlog.mark_lines(self.rid, ids[:1], False)[0])
        self.assertEqual(self.got()[0][2:], (0, 0))
        self.assertFalse(roomlog.mark_lines(self.rid, [], True)[0])
        self.assertFalse(roomlog.mark_lines(self.rid + 9, ids, True)[0])      # 别的房间的勾不到
        self.assertFalse(roomlog.mark_lines(self.rid, ids, True, 99999)[0])

    def test_mark_universal_npc(self):
        with get_conn() as c:
            for n, t in (("旁白", "门开了。"), ("快递员", "快递员\n开门。")):
                c.execute("INSERT INTO room_lines(room_id,ts,qq,name,text,is_rp,chars,free) VALUES(?,1700000000,'9',?,?,1,3,1)", (self.rid, n, t))
        ids = [x["id"] for x in roomlog.lines(self.rid)]
        roomlog.mark_lines(self.rid, ids, False)
        roomlog.mark_lines(self.rid, ids, True)
        self.assertEqual(self.got(), [("旁白", "门开了。", 1, 4), ("快递员", "快递员：开门。", 1, 3)])

    def test_repair(self):
        self.raw(f"{LONG}：两万五千八。（笑死）", self.b, LONG, "666666", "11")
        self.raw(f"{LONG}：好", self.b, LONG, "666666", "12")
        self.raw(f"{LONG}：好", self.b, LONG, "666666", "13")          # 真的说了两遍：都留
        self.raw(f"{LONG}：（我去吃饭）", self.b, LONG, "666666", "14")   # 场外话：不动
        self.raw("随便聊聊", self.b, LONG, "666666", "15")
        self.raw(f"{LONG} 你在吗", self.a, "小满", "555555", "16")       # 别人在叫 TA：不动
        self.raw("：两万五千八。", None, "昵称乙")                         # 补录重复补进来的：删
        self.raw("好", None, "昵称乙")                                   # 补录进来的闲聊：不动
        self.raw("：没记到的一句", None, "昵称乙")                         # 只有补录这一条：同一个昵称的别的话对上了 TA
        self.raw("：不知道是谁", None, "昵称丙")                           # 认不出是谁：不动
        self.raw(f"{LONG}：补进来的", None, "昵称乙")                      # 写了名字：算到 TA 头上
        want = [(LONG, f"{LONG}：两万五千八。", 1, 6), (LONG, f"{LONG}：好", 1, 1), (LONG, f"{LONG}：好", 1, 1), (LONG, f"{LONG}：（我去吃饭）", 0, 0),
                (LONG, "随便聊聊", 0, 0), ("小满", f"{LONG} 你在吗", 0, 0), ("昵称乙", "好", 0, 0), (LONG, f"{LONG}：没记到的一句", 1, 6), ("昵称丙", "：不知道是谁", 0, 0), (LONG, f"{LONG}：补进来的", 1, 4)]
        self.fix()
        self.assertEqual(self.got(), want)
        self.assertEqual(roomlog.lines(self.rid)[-1]["role_id"], self.b)
        self.fix()                                                       # 再跑一遍也不变
        self.assertEqual(self.got(), want)

    def test_repair_wechat(self):
        """以前微信里没写名字的话算闲聊，更新后进复盘。"""
        with get_conn() as c:
            c.execute("UPDATE rooms SET kind='微信'")
        self.raw("：你好，钱", self.a, "小满", "555555", "1")
        self.raw("：【转账10000元】", self.b, LONG, "666666", "2")
        self.raw("你太吵了", self.b, LONG, "666666", "3")
        self.raw("（我去吃饭）", self.b, LONG, "666666", "4")
        self.raw("路过", None, "群友abcd", "777", "5")
        self.fix()
        want = [("小满", "小满：你好，钱", 1, 4), (LONG, f"{LONG}：【转账10000元】", 1, 10), (LONG, f"{LONG}：你太吵了", 1, 4), (LONG, "（我去吃饭）", 0, 0), ("群友abcd", "路过", 0, 0)]
        self.assertEqual(self.got(), want)
        self.fix()
        self.assertEqual(self.got(), want)

    def test_repair_after_rename(self):
        self.raw(f"{LONG}：在吗", self.b, LONG, "666666", "11")
        roles.remember_former_name(self.b, LONG)
        with get_conn() as c:
            c.execute("UPDATE roles SET name='小雨' WHERE id=?", (self.b,))
        self.fix()
        self.assertEqual(self.got(), [(LONG, f"{LONG}：在吗", 1, 2)])
        self.assertTrue(roomlog.review_text(self.rid).endswith(f"{LONG}\n在吗"))


if __name__ == "__main__":
    unittest.main()
