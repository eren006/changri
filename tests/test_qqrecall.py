"""约会群里「回复一条消息 + 撤回」：小号撤掉那条，复盘里的一起删；谁能撤、撤不掉时怎么说。"""
import asyncio
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("CHANGRI_DB_PATH", str(Path(tempfile.mkdtemp()) / "t.db"))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import websockets  # noqa: E402

import test_play_e2e as base  # noqa: E402
from changri.core import qqmanager, qqpool, roles, roomlog, rooms  # noqa: E402
from changri.core.db import get_conn  # noqa: E402
from changri.core.qqlink import QQLink, QQLinkError, parse_group_message  # noqa: E402
from changri.plugins import play  # noqa: E402

GID = "100001"


class FakeLink:
    def __init__(self):
        self.self_id, self.connected, self.online = "9", True, True
        self.last_error = self.last_error_how = self.last_error_raw = ""
        self.src, self.deleted, self.fail = {}, [], None
        self.roles = {"9": "admin", "555555": "member", "666666": "member", "7777777": "owner"}

    async def message_of(self, mid):
        if mid not in self.src:
            raise QQLinkError("消息不存在")
        return {"qq": self.src[mid], "group_id": GID}

    async def member_rows(self, gid):
        return [{"qq": q, "role": r} for q, r in self.roles.items()]

    async def delete_msg(self, mid):
        if self.fail:
            raise self.fail
        self.deleted.append(mid)


class RecallTests(unittest.TestCase):
    def setUp(self):
        self.h = base.PlayE2E("say")
        self.h.setUp()
        qqpool.add_rooms("B1", GID, "A组")
        self.h.say("约会 乙 咖啡厅 1400-1500")
        roles.bind_qq(roles.get_role_by_name("甲")["id"], "555555")
        roles.bind_qq(roles.get_role_by_name("乙")["id"], "666666")
        with get_conn() as c:
            c.execute("INSERT OR REPLACE INTO person_qq(qq, member_openid, created_ts) VALUES('7777777','ADMIN',1)")
        self.link = FakeLink()
        qqmanager._links[("B1", 1)] = self.link
        self.said = []

        async def say(app, gid, text, ats):
            self.said.append(text)
            return ""
        self.orig, qqmanager.room_say = qqmanager.room_say, say
        self.rid = rooms.room_of_group("B1", "qq:" + GID)["id"]
        self.talk("甲：今晚的月色真好看", "555555", "m1")
        self.talk("乙：嗯，风也很舒服", "666666", "m2")
        self.said.clear()

    def tearDown(self):
        qqmanager.room_say = self.orig
        qqmanager._links.pop(("B1", 1), None)
        self.h.tearDown()

    def talk(self, text, qq, mid, reply=""):
        self.link.src[mid] = qq
        asyncio.run(play._on_listened("B1", self.msg(text, qq, mid, reply)))

    @staticmethod
    def msg(text, qq, mid, reply):
        """text 可以是文字，也可以是 QQ 小号程序给的一段段消息。照真的消息解析一遍。"""
        segs = [{"type": "reply", "data": {"id": reply}}] if reply else []
        segs += text if isinstance(text, list) else [{"type": "text", "data": {"text": text}}]
        return parse_group_message({"post_type": "message", "message_type": "group", "self_id": 9, "group_id": GID, "user_id": qq,
                                    "message_id": mid, "time": 1000, "message": segs})

    def texts(self):
        return [x["text"] for x in roomlog.lines(self.rid)]

    def test_admin_recalls_anyone(self):
        self.talk([{"type": "at", "data": {"qq": "666666", "name": "乙 的 昵称"}}, {"type": "text", "data": {"text": " 撤回"}}], "7777777", "c1", "m2")
        self.assertEqual(self.link.deleted, ["m2"])              # 群主发的「撤回」这句小号撤不了，不去撤
        self.assertEqual(self.texts(), ["甲：今晚的月色真好看"])
        self.assertEqual(self.said, [])

    def test_player_own_only(self):
        self.talk("撤回", "555555", "c1", "m2")
        self.assertEqual(self.link.deleted, [])
        self.assertIn("只能撤你自己发的", self.said[-1])
        self.talk("撤回", "555555", "c2", "m1")
        self.assertEqual(self.link.deleted, ["m1", "c2"])        # 连「撤回」这句一起撤
        self.assertEqual(self.texts(), ["乙：嗯，风也很舒服"])

    def test_at_small_account(self):
        """回复自己那条，QQ 自动 @ 了自己，又 @ 小号，再写「撤回」；@ 在后面、中间没空格也认。"""
        at = lambda qq, name: {"type": "at", "data": {"qq": qq, "name": name}}       # noqa: E731
        t = lambda x: {"type": "text", "data": {"text": x}}                          # noqa: E731
        self.talk([at("555555", "甲 甲"), t(" "), at("9", "旁听 小号"), t("撤回")], "555555", "c1", "m1")
        self.talk([t("撤回 "), at("9", "旁听 小号")], "666666", "c2", "m2")
        self.assertEqual(self.link.deleted, ["m1", "c1", "m2", "c2"])
        self.assertEqual((self.texts(), self.said), ([], []))
        self.talk([at("9", "旁听 小号"), t(" 你别撤回")], "666666", "c3", "m1")        # 不是单独两个字：不撤
        self.assertEqual(len(self.link.deleted), 4)

    def test_not_admin_or_target_is_staff(self):
        self.link.roles["9"] = "member"
        self.talk("撤回", "7777777", "c1", "m1")
        self.assertIn("还不是这个群的管理员", self.said[-1])
        self.link.roles.update({"9": "admin", "555555": "admin"})
        self.talk("撤回", "7777777", "c2", "m1")
        self.assertIn("群主或群管理员", self.said[-1])
        self.assertEqual((self.link.deleted, len(self.texts())), ([], 2))        # 没撤成：复盘不动

    def test_qq_refuses(self):
        self.link.fail = QQLinkError("retcode 1200")
        self.talk("撤回", "7777777", "c1", "m1")
        self.assertIn("没撤成", self.said[-1])
        self.assertNotIn("1200", self.said[-1])
        self.assertEqual(len(self.texts()), 2)

    def test_unknown_source_falls_back_to_review(self):
        del self.link.src["m1"]
        self.talk("撤回", "555555", "c1", "m1")
        self.assertIn("m1", self.link.deleted)
        self.talk("撤回", "555555", "c2", "gone")
        self.assertIn("认不出", self.said[-1])

    def test_bare_and_chat(self):
        self.talk("撤回", "555555", "c1")
        self.assertIn("要撤哪一条", self.said[-1])
        n = len(self.said)
        self.talk("撤回了一条消息，笑死", "555555", "c2")          # 闲聊照记
        self.assertEqual((len(self.said), len(self.texts())), (n, 3))

    def test_after_end(self):
        asyncio.run(play._finish_room(self.rid, "ended", ""))
        self.talk("撤回", "555555", "c1", "m1")
        self.assertIn("已经结束", self.said[-1])
        self.talk("撤回", "7777777", "c2", "m1")
        self.assertEqual(self.texts(), ["乙：嗯，风也很舒服"])

    def test_official_bot_does_not_recall_sms(self):
        """官方机器人碰巧也在群里：回复一条消息发「撤回」，它不出声，也不去撤短信；在自己的个人群里照旧。"""
        quoted = {"msg_elements": [{"content": "乙：嗯，风也很舒服"}]}
        self.assertEqual(self.h.say("撤回", group="ROOMX", **quoted), [])
        self.assertTrue(any("没有可以撤回的" in x for x in self.h.say("撤回", **quoted)))
        self.assertTrue(any("没有可以撤回的" in x for x in self.h.say("撤回", group="ROOMX")))


class LinkTests(unittest.IsolatedAsyncioTestCase):
    async def test_calls(self):
        sent = []

        async def handler(ws):
            async for raw in ws:
                q = json.loads(raw)
                sent.append((q["action"], q["params"]))
                await ws.send(json.dumps({"status": "ok", "retcode": 0, "echo": q["echo"],
                                          "data": {"group_id": 5, "sender": {"user_id": 77}} if q["action"] == "get_msg" else None}))
        async with websockets.serve(handler, "127.0.0.1", 0) as server:
            link = QQLink(f"ws://127.0.0.1:{server.sockets[0].getsockname()[1]}")
            task = asyncio.get_running_loop().create_task(link.run())
            for _ in range(100):
                if link.connected:
                    break
                await asyncio.sleep(0.02)
            self.assertEqual(await link.message_of("-12"), {"qq": "77", "group_id": "5"})
            await link.delete_msg("abc")
            link.stop()
            task.cancel()
        self.assertEqual(sent, [("get_msg", {"message_id": -12}), ("delete_msg", {"message_id": "abc"})])


if __name__ == "__main__":
    unittest.main()
