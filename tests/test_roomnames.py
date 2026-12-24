"""房间群的群名没改成：记下来、小号恢复后自动补、后台能一键重改、开房时马上告诉后台群。"""
import asyncio
import os
import re
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
os.environ["CHANGRI_DB_PATH"] = str(Path(tempfile.mkdtemp()) / "roomnames.db")
os.environ["QQ_BOTS"] = "[]"
os.environ["ADMIN_PASSWORD"] = ""

import nonebot  # noqa: E402

from changri.core.db import get_conn, init_db  # noqa: E402

init_db()
nonebot.init()
nonebot.load_plugin("nonebot_plugin_apscheduler")
nonebot.load_plugin("changri.plugins.play")

from changri.admin import create_app  # noqa: E402
from changri.core import announce, errlog, pool, qqmanager, qqpool, roomnames, webusers  # noqa: E402
from changri.plugins.play import common  # noqa: E402

ROOM = "约会 D3 19:00-21:00 咖啡馆 甲、乙"


class RoomNames(unittest.TestCase):
    def setUp(self):
        init_db()
        with get_conn() as c:
            for t in ("room_members", "rooms", "pool_groups", "qq_groups", "qq_links", "roles", "config", "web_users"):
                c.execute(f"DELETE FROM {t}")
            a, b = (c.execute("INSERT INTO roles(name,member_openid,created_ts) VALUES(?,?,1)", (n, n)).lastrowid for n in "甲乙")
        roomnames._retry.clear()
        qqpool.add_link("小号", "ws://127.0.0.1:3001")
        qqpool.add_rooms("", "100001\n100002", "A组")
        self.pid = pool.is_pool_group("", "qq:100001")["id"]
        with get_conn() as c:
            self.rid = c.execute("INSERT INTO rooms(kind,creator_id,day,start_hm,end_hm,place,status,created_ts,pool_id) VALUES('约会',?,3,'19:00','21:00','咖啡馆','open',1,?)", (a, self.pid)).lastrowid
            for r in (a, b):
                c.execute("INSERT INTO room_members(room_id,role_id) VALUES(?,?)", (self.rid, r))
            c.execute("UPDATE pool_groups SET state='occupied', room_id=? WHERE id=?", (self.rid, self.pid))
        self.up, self.err, self.calls = False, "没改成：不是管理员", []

        async def rename(app_id, gid, name):
            self.calls.append((gid, name))
            return "" if self.up and not self.err else (self.err if self.up else "QQ 号现在没有连上")
        self._patch(qqmanager, "rename", rename)
        self._patch(qqmanager, "link_status", lambda *a: {"connected": self.up, "online": self.up})

    def _patch(self, obj, name, new):
        self.addCleanup(setattr, obj, name, getattr(obj, name))
        setattr(obj, name, new)

    def _open(self):
        asyncio.run(common._announce_in_room(self.rid))

    def _retry(self, now=1000):
        return asyncio.run(roomnames.retry_owed("", now))

    def test_fixed_once_link_is_back(self):
        self._open()
        self.assertEqual(roomnames.owed(), ["100001"])
        self.calls.clear()
        self.assertEqual(self._retry(), 0)
        self.assertEqual(self.calls, [])                          # 还掉着线：不去试
        self.up, self.err = True, ""
        self.assertEqual(self._retry(1030), 1)
        self.assertEqual(self.calls, [("100001", ROOM)])
        self.assertEqual(roomnames.owed(), [])
        self.assertEqual(self._retry(1060), 0)
        self.assertEqual(len(self.calls), 1)                      # 补好了就不再改

    def test_room_ended_meanwhile_gets_free_name(self):
        self._open()
        pool.release(self.pid)
        self.up, self.err = True, ""
        self.calls.clear()
        self._retry()
        self.assertEqual(self.calls, [("100001", "长日备用")])

    def test_not_admin_backs_off(self):
        self.up = True
        self._open()
        self.calls.clear()
        for t in range(1000, 1000 + 3600, 30):
            self._retry(t)
        self.assertLess(len(self.calls), 13)                      # 一小时不超过十来次，不是每 30 秒一次
        self.assertEqual(roomnames.owed(), ["100001"])

    def test_group_moved_or_removed_is_dropped(self):
        self._open()
        qqpool.remove_group("100001")
        self.up, self.err = True, ""
        self.calls.clear()
        self._retry()
        self.assertEqual((self.calls, roomnames.owed()), ([], []))

    def test_room_ends_while_renaming(self):
        self._open()
        self.up, self.err = True, ""
        self.calls.clear()

        async def rename(app_id, gid, name):
            self.calls.append(name)
            if len(self.calls) == 1:
                pool.release(self.pid)
            return ""
        qqmanager.rename = rename
        self._retry()
        self.assertEqual(self.calls, [ROOM, "长日备用"])

    def test_broken_connection_does_not_stop_room(self):
        async def boom(*a):
            raise RuntimeError("closed")
        qqmanager.rename = boom
        self._open()
        self.assertEqual(roomnames.owed(), ["100001"])

    def test_staff_told_at_once(self):
        sent = []

        async def to_group(bot, gid, text):
            sent.append((gid, text))
            return True
        self._patch(common, "_to_group", to_group)
        notes = []
        self._patch(errlog, "note_setup", lambda *a, **k: notes.append(a))
        self._open()
        self.assertEqual(sent, [])                                # 没设后台群：不退回公告群，只记在本机后台
        self.assertEqual(len(notes), 1)
        announce.set_backstage("", "STAFF")
        self._open()
        self.assertEqual(sent[0][0], "STAFF")
        self.assertIn("重新扫码登录", sent[0][1])
        self.up = True
        self._open()
        self.assertIn("设为这个群的管理员", sent[1][1])
        self.err = "没改成：QQ 号没有回应（这个号要是群主或管理员才能改群名）"
        self._open()
        self.assertIn("重新扫码登录", sent[2][1])                  # 程序说连着、其实不回应：按掉线说
        self.err = ""
        self._open()
        self.assertEqual((len(sent), len(notes)), (3, 1))         # 改成了不打扰

    def test_admin_button(self):
        webusers.create_user("boss9", "longenough1", "owner")
        c = create_app().test_client()
        tok = lambda p: re.search(r'name="_csrf" value="([^"]+)"', c.get(p).get_data(as_text=True)).group(1)  # noqa: E731
        c.post("/login", data={"username": "boss9", "password": "longenough1", "_csrf": tok("/login")})
        press = lambda: c.post("/qqlink/names/redo", data={"_csrf": tok("/qqlink?view=settings")}, follow_redirects=True).get_data(as_text=True)  # noqa: E731
        html = press()                                            # 掉线时点：记下来，等恢复
        self.assertIn("还有 1 个没改成：100001", html)
        self.assertIn("有 1 个群的群名还没改成", html)
        self.assertEqual(self.calls, [])
        self.up, self.err = True, ""
        html = press()
        self.assertIn("改好了 1 个群的群名", html)
        self.assertNotIn("群名还没改成", html)
        self.assertEqual(self.calls, [("100001", ROOM)])          # 空闲的 100002 不碰
        pool.release(self.pid, "free")
        self.assertIn("现在没有正在用的群", press())


if __name__ == "__main__":
    unittest.main()
