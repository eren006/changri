"""同一批临时房间，检查查库次数、延迟回包和多官骰隔离。"""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
os.environ["QQ_BOTS"] = "[]"
from changri.core import db, rooms, botconf


def seed(bot, count=12):
    with db.get_conn() as c:
        for i in (1, 2):
            c.execute("INSERT INTO roles(name,member_openid,created_ts) VALUES(?,?,1)", (str(i), str(i)))
            c.execute("INSERT INTO person_qq VALUES(?,?,1)", (str(500000+i), str(i)))
        c.execute("INSERT INTO person_qq VALUES('600001','1',1)")
        for i in range(count):
            gid = "qq:" + str(700000+i)
            c.execute("INSERT INTO pool_groups(bot_id,group_openid,added_ts) VALUES(?,?,1)", (bot, gid))
            c.execute("INSERT INTO rooms(kind,status,created_ts,pool_id) VALUES('约会','open',1,?)", (i+1,))
            c.executemany("INSERT INTO room_members(room_id, role_id, entered_ts) VALUES(?,?,?)",
                          [(i+1, r, None if i < 2 else 1) for r in (1, 2)])


class PresenceLoad(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        d = patch.multiple(db, DB_PATH=root/"changri.db", BOTS_DIR=root/"bots",
                           LEGACY_SINGLE=False, _default_bot=None, _inited=set())
        d.start()
        self.addCleanup(d.stop)
        db.init_db()
        for bot in ("111111", "222222"):
            self.assertTrue(botconf.add_account(bot, "a"*20)[0])
            with db.use_bot(bot):
                seed(bot)

    def test_large_group(self):
        with db.use_bot("111111"):
            with patch.object(db, "_connect", wraps=db._connect) as opened:
                waiting = rooms.presence_targets()
                self.assertEqual([r["id"] for r in waiting], [1, 2])
                self.assertEqual(opened.call_count, 1)
                self.assertIsNone(rooms.note_presence(waiting[0], {str(i) for i in range(2000)}))
                self.assertEqual(opened.call_count, 2)
            self.assertEqual(len(rooms.presence_targets("700001")), 1)
            self.assertFalse(rooms.presence_targets("700002"))
            self.assertTrue(rooms.note_presence(waiting[0], {"500001","500002","600001"})["complete"])
            self.assertFalse(rooms.note_presence(waiting[0], {"500001","500002"})["complete"])
        with db.use_bot("222222"):
            self.assertEqual(len(rooms.presence_targets()), 2)

    def test_late_reply(self):
        with db.use_bot("111111"):
            first, second = rooms.presence_targets()
            with db.get_conn() as c:
                c.execute("UPDATE pool_groups SET group_openid='qq:900000' WHERE id=1")
                c.execute("UPDATE rooms SET status='ended' WHERE id=2")
            for room in (first, second):
                self.assertIsNone(rooms.note_presence(room, {"500001","500002"}))
                self.assertFalse(any(m["entered_ts"] for m in rooms.members(room["id"])))
            self.assertEqual(len(rooms.presence_targets()), 1)
