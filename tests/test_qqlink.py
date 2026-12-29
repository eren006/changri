import asyncio
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

import websockets  # noqa: E402

from changri.core.qqlink import QQLink, QQLinkError, explain_connect_error, parse_group_message, segments_to_text  # noqa: E402


def gev(text="你好", group=111, user=222, **kw):
    return {"post_type": "message", "message_type": "group", "self_id": 999, "group_id": group, "user_id": user,
            "message_id": 7, "time": 1700000000, "sender": {"nickname": "小明", "card": ""},
            "message": [{"type": "text", "data": {"text": text}}], **kw}


class JoinTests(unittest.TestCase):
    def test_group_increase_notice_calls_hook(self):
        got = []
        link = QQLink("ws://x", on_group_join=lambda g, u: got.append((g, u)))
        asyncio.run(link._handle(json.dumps({"post_type": "notice", "notice_type": "group_increase", "group_id": 111, "user_id": 222, "self_id": 9})))
        asyncio.run(link._handle(json.dumps({"post_type": "notice", "notice_type": "group_decrease", "group_id": 111, "user_id": 222, "self_id": 9})))
        self.assertEqual(got, [("111", "222")])


class SendTests(unittest.IsolatedAsyncioTestCase):
    async def test_send_group_text_with_at(self):
        sent = []

        async def handler(ws):
            async for raw in ws:
                req = json.loads(raw)
                sent.append(req)
                await ws.send(json.dumps({"status": "ok", "retcode": 0, "data": {"message_id": 1}, "echo": req["echo"]}))

        server = await websockets.serve(handler, "127.0.0.1", 0)
        port = server.sockets[0].getsockname()[1]
        link = QQLink(f"ws://127.0.0.1:{port}")
        task = asyncio.get_running_loop().create_task(link.run())
        try:
            for _ in range(100):
                if link.connected:
                    break
                await asyncio.sleep(0.02)
            await link.send_group_text("111111", "人齐了", ["555", "666"])
        finally:
            link.stop()
            task.cancel()
            server.close()
            await server.wait_closed()
        p = sent[0]
        self.assertEqual((p["action"], p["params"]["group_id"]), ("send_group_msg", 111111))
        segs = p["params"]["message"]
        self.assertEqual([x["data"].get("qq") for x in segs if x["type"] == "at"], ["555", "666"])
        self.assertEqual(segs[-1]["data"]["text"], "人齐了")


class ParseTests(unittest.TestCase):
    def test_group_message(self):
        m = parse_group_message(gev())
        self.assertEqual((m.group_id, m.user_id, m.nickname, m.text, m.self_id), ("111", "222", "小明", "你好", "999"))

    def test_card_preferred_and_not_group(self):
        ev = gev()
        ev["sender"]["card"] = "群名片"
        self.assertEqual(parse_group_message(ev).nickname, "群名片")
        self.assertIsNone(parse_group_message({"post_type": "meta_event"}))
        self.assertIsNone(parse_group_message({**gev(), "message_type": "private"}))

    def test_segments(self):
        seg = [{"type": "reply", "data": {}}, {"type": "at", "data": {"qq": "1"}}, {"type": "text", "data": {"text": " 看"}},
               {"type": "image", "data": {}}, {"type": "face", "data": {}}]
        self.assertEqual(segments_to_text(seg), "@1 看[图片][表情]")
        self.assertEqual(segments_to_text("纯字符串"), "纯字符串")


class LinkTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.sent, self.client_ws = [], None

        async def handler(ws):
            self.client_ws = ws
            await ws.send(json.dumps(gev("第一条")))
            async for raw in ws:
                req = json.loads(raw)
                self.sent.append(req)
                if req["action"] == "set_group_name" and req["params"]["group_name"] == "不行":
                    await ws.send(json.dumps({"status": "failed", "retcode": 100, "wording": "没有权限", "echo": req["echo"]}))
                else:
                    await ws.send(json.dumps({"status": "ok", "retcode": 0, "data": [{"group_id": 111}], "echo": req["echo"]}))

        self.server = await websockets.serve(handler, "127.0.0.1", 0)
        self.port = self.server.sockets[0].getsockname()[1]
        self.got = []
        self.link = QQLink(f"ws://127.0.0.1:{self.port}", on_group_message=self.got.append)
        self.task = asyncio.create_task(self.link.run())
        for _ in range(100):
            if self.got:
                break
            await asyncio.sleep(0.02)

    async def asyncTearDown(self):
        self.link.stop()
        self.task.cancel()
        self.server.close()
        await self.server.wait_closed()

    async def test_receive_and_self_id(self):
        self.assertTrue(self.link.connected)
        self.assertEqual((self.got[0].text, self.link.self_id), ("第一条", "999"))

    async def test_rename_and_errors(self):
        await self.link.set_group_name("111", "新群名")
        self.assertEqual(self.sent[0], {"action": "set_group_name", "params": {"group_id": 111, "group_name": "新群名"}, "echo": "1"})
        with self.assertRaises(QQLinkError) as cm:
            await self.link.set_group_name("111", "不行")
        self.assertIn("没有权限", str(cm.exception))
        with self.assertRaises(QQLinkError):
            await self.link.set_group_name("111", "  ")
        self.assertEqual((await self.link.group_list())[0]["group_id"], 111)

    async def test_only_allowed_actions(self):
        with self.assertRaises(QQLinkError):
            await self.link.call("set_group_kick", {"group_id": 1, "user_id": 2})
        self.assertEqual(self.sent, [])

    async def test_reconnect(self):
        await self.client_ws.close()
        for _ in range(200):
            if len(self.got) >= 2:
                break
            await asyncio.sleep(0.05)
        self.assertEqual(len(self.got), 2)               # 断开后自动重连，又收到一条


class MemberListTests(unittest.IsolatedAsyncioTestCase):
    """查群成员：接口说失败、或者没给数据，都要报错，不能当成「群里没人」（会把还有玩家的群放回池）。"""

    async def _ask(self, resp):
        async def handler(ws):
            async for raw in ws:
                req = json.loads(raw)
                await ws.send(json.dumps({**resp, "echo": req["echo"]}))

        server = await websockets.serve(handler, "127.0.0.1", 0)
        link = QQLink(f"ws://127.0.0.1:{server.sockets[0].getsockname()[1]}")
        task = asyncio.get_running_loop().create_task(link.run())
        try:
            for _ in range(100):
                if link.connected:
                    break
                await asyncio.sleep(0.02)
            return await (link.member_rows("111") if getattr(self, "_rows", False) else link.member_list("111"))
        finally:
            link.stop()
            task.cancel()
            server.close()
            await server.wait_closed()

    async def test_ok(self):
        self.assertEqual(await self._ask({"status": "ok", "retcode": 0, "data": [{"user_id": 5}, {"user_id": 6}]}), ["5", "6"])

    async def test_rows_keep_role(self):
        self._rows = True
        got = await self._ask({"status": "ok", "retcode": 0, "data": [{"user_id": 5, "role": "owner"}, {"user_id": 6}]})
        self.assertEqual(got, [{"qq": "5", "role": "owner"}, {"qq": "6", "role": "member"}])

    async def test_failed_without_retcode_raises(self):
        with self.assertRaises(QQLinkError):
            await self._ask({"status": "failed", "data": None})

    async def test_bad_retcode_raises(self):
        with self.assertRaises(QQLinkError):
            await self._ask({"status": "ok", "retcode": 100, "data": []})

    async def test_no_data_raises(self):
        with self.assertRaises(QQLinkError):
            await self._ask({"status": "ok", "retcode": 0, "data": None})


class GroupMembersTests(unittest.IsolatedAsyncioTestCase):
    """qqmanager.group_members：空名单、连接异常都返回 None（问不到），有号能问到就用它的。"""

    async def test_empty_and_errors_are_unknown(self):
        from changri.core import qqmanager

        class L:
            connected = True

            def __init__(self, result):
                self.result = result

            self_id = ""

            async def member_rows(self, gid):
                if isinstance(self.result, Exception):
                    raise self.result
                return [r if isinstance(r, dict) else {"qq": r, "role": "member"} for r in self.result]

        keys = [("B", 1), ("B", 2)]
        old_keys, old_owner = qqmanager._keys, qqmanager.qqpool.owner_of
        qqmanager._keys = lambda app: keys
        qqmanager.qqpool.owner_of = lambda gid: 0
        try:
            for a, b, want in ((L([]), L(RuntimeError("closed")), None),
                               (L(ConnectionError("x")), L(["7"]), {"7"}),
                               (L([]), L(["8"]), {"8"})):
                qqmanager._links.update({keys[0]: a, keys[1]: b})
                self.assertEqual(await qqmanager.group_members("B", "111"), want)
            me = L([{"qq": "1", "role": "member"}, {"qq": "2", "role": "owner"}, {"qq": "3", "role": "admin"}, {"qq": "4", "role": "member"}])
            me.self_id = "1"                                                 # 我们自己的 QQ 号
            qqmanager._links.update({keys[0]: me, keys[1]: L([])})
            self.assertEqual(await qqmanager.group_others("B", "111"), {"4"})   # 群主、管理员、自己的号都不算
            qqmanager._links.update({keys[0]: L([{"qq": "1", "role": "member"}]), keys[1]: L([])})
            qqmanager._links[keys[0]].self_id = "1"
            self.assertEqual(await qqmanager.group_others("B", "111"), set())   # 只剩自己：群是空的（不是问不到）
        finally:
            qqmanager._keys, qqmanager.qqpool.owner_of = old_keys, old_owner
            for k in keys:
                qqmanager._links.pop(k, None)


class CallbackCallsBackTests(unittest.IsolatedAsyncioTestCase):
    """回调里再调这个号的接口（进群后查群成员、群里回话）：收消息的循环不能被回调占着，否则返回收不到、白等 10 秒超时。"""

    async def test_join_hook_can_query_members(self):
        async def handler(ws):
            await ws.send(json.dumps({"post_type": "notice", "notice_type": "group_increase", "group_id": 123, "user_id": 456, "self_id": 1}))
            async for raw in ws:
                req = json.loads(raw)
                await ws.send(json.dumps({"status": "ok", "retcode": 0, "echo": req["echo"], "data": [{"user_id": 456, "role": "member"}]}))

        server = await websockets.serve(handler, "127.0.0.1", 0)
        port = server.sockets[0].getsockname()[1]
        done: asyncio.Future = asyncio.get_running_loop().create_future()

        async def on_join(gid, uid):
            try:
                done.set_result(await link.member_rows(gid))
            except Exception as e:  # noqa: BLE001
                done.set_exception(e)

        link = QQLink(f"ws://127.0.0.1:{port}", on_group_join=on_join)
        task = asyncio.get_running_loop().create_task(link.run())
        try:
            rows = await asyncio.wait_for(done, 3)          # 修之前要等满 10 秒然后「QQ 号没有回应」
        finally:
            link.stop()
            task.cancel()
            server.close()
            await server.wait_closed()
        self.assertEqual(rows, [{"qq": "456", "role": "member"}])

    async def test_bad_events_do_not_drop_connection_and_order_kept(self):
        """格式不对的事件（不是对象、time 不是数字、sender 不是对象、消息段里混着字符串）不断线；正常的消息照顺序到。"""
        connects = []

        async def handler(ws):
            connects.append(1)
            for raw in ("[1, 2]", "42", json.dumps(gev(text="一", time="昨天", sender="??")),
                        json.dumps(gev(text="二", message=["坏段", {"type": "text", "data": {"text": "二"}}, {"type": "reply", "data": "x"}])),
                        json.dumps(gev(text="三"))):
                await ws.send(raw)
            await ws.wait_closed()                           # 一直开着，直到测试关掉

        server = await websockets.serve(handler, "127.0.0.1", 0)
        port = server.sockets[0].getsockname()[1]
        got = []
        link = QQLink(f"ws://127.0.0.1:{port}", on_group_message=lambda m: got.append(m.text))
        task = asyncio.get_running_loop().create_task(link.run())
        try:
            for _ in range(150):
                if len(got) >= 3:
                    break
                await asyncio.sleep(0.02)
        finally:
            link.stop()
            task.cancel()
            server.close()
            await server.wait_closed()
        self.assertEqual(got, ["一", "二", "三"])
        self.assertEqual(len(connects), 1)
        self.assertEqual(link.last_error, "")



class ConnectErrorTextTests(unittest.TestCase):
    """连不上的原因要是中文大白话，不能把英文报错原样给管理员看（作者 2026-12-14）。"""

    def check(self, e, url="ws://127.0.0.1:3001"):
        what, how = explain_connect_error(e, url)
        for text in (what, how):
            for bad in ("Error", "Errno", "refused", "Connect call", "Invalid", "status"):
                self.assertNotIn(bad, text)
        self.assertTrue(what and how)
        return what, how

    def test_refused_local_and_remote(self):
        e = ConnectionRefusedError(111, "Connect call failed ('127.0.0.1', 3001)")
        what, how = self.check(e)
        self.assertIn("没有小号程序在等着连接", what)
        self.assertIn("正向 WebSocket", how)
        self.assertIn("不能写 127.0.0.1", how)
        _, how2 = self.check(e, "ws://10.0.0.5:3001")
        self.assertIn("安全组", how2)

    def test_bad_address(self):
        self.assertIn("格式不对", self.check(websockets.exceptions.InvalidURI("127.0.0.1:3001", "scheme isn't ws or wss"), "127.0.0.1:3001")[0])
        self.assertIn("格式不对", self.check(ValueError("Port out of range 0-65535"), "ws://127.0.0.1:99999")[0])

    def test_timeout_and_dns(self):
        import socket
        self.assertIn("没有回应", self.check(TimeoutError())[0])
        self.assertIn("找不到", self.check(socket.gaierror(-2, "Name or service not known"), "ws://qq-box:3001")[0])

    def test_token_and_wrong_port(self):
        from websockets.datastructures import Headers
        from websockets.http11 import Response
        self.assertIn("口令不对", self.check(websockets.exceptions.InvalidStatus(Response(401, "Unauthorized", Headers())))[0])
        self.assertIn("不是小号的 WebSocket", self.check(websockets.exceptions.InvalidMessage("did not receive a valid HTTP response"))[0])

    def test_closed_reset_and_unknown(self):
        from websockets.frames import Close
        c = Close(1008, "token wrong")
        self.assertIn("断开", self.check(websockets.exceptions.ConnectionClosedError(c, c, True))[0])
        self.assertIn("wss://", self.check(ConnectionResetError(), "wss://127.0.0.1:3001")[1])
        self.assertIn("认不出来", self.check(RuntimeError("something odd"))[0])

    def test_refused_link_shows_chinese_and_keeps_raw(self):
        async def go():
            link = QQLink("ws://127.0.0.1:1")
            task = asyncio.ensure_future(link.run())
            for _ in range(100):
                if link.last_error:
                    break
                await asyncio.sleep(0.02)
            link.stop()
            task.cancel()
            return link
        link = asyncio.run(go())
        self.assertEqual(link.last_error, "这个地址上没有小号程序在等着连接")
        self.assertIn("ConnectionRefusedError", link.last_error_raw)
class StopFromOtherThreadTests(unittest.IsolatedAsyncioTestCase):
    """后台网页（Flask 的线程，没有事件循环）里删 QQ 号连接时会调 stop_link：
    以前在那个线程里 ensure_future 直接报「There is no current event loop in thread 'WSGI_2'」，连接也没停。"""

    async def test_stop_link_from_thread_without_loop(self):
        from changri.core import qqmanager
        closed = asyncio.Event()

        async def handler(ws):
            try:
                async for _ in ws:
                    pass
            finally:
                closed.set()

        server = await websockets.serve(handler, "127.0.0.1", 0)
        port = server.sockets[0].getsockname()[1]
        link = QQLink(f"ws://127.0.0.1:{port}")
        task = asyncio.get_running_loop().create_task(link.run())
        key = ("stoptest", 9)
        qqmanager._links[key], qqmanager._tasks[key] = link, task
        try:
            for _ in range(1000):
                if link.connected:
                    break
                await asyncio.sleep(0.02)
            self.assertTrue(link.connected)
            errors = []

            def from_web():
                try:
                    qqmanager.stop_link(*key)
                except Exception as e:
                    errors.append(e)
            await asyncio.to_thread(from_web)
            self.assertEqual(errors, [])
            await asyncio.wait_for(closed.wait(), 30)            # 服务器那头看到连接被关了
            await asyncio.wait({task}, timeout=30)
            self.assertTrue(task.done())                        # 收消息的任务也停了：被取消，或者先看到连接关了自己结束，都算（谁先谁后看电脑忙不忙）
            self.assertNotIn(key, qqmanager._links)
            self.assertNotIn(key, qqmanager._tasks)
        finally:
            task.cancel()
            server.close()
            await server.wait_closed()

    def test_stop_without_running_loop_is_quiet(self):
        link = QQLink("ws://x")
        link.stop()                                             # 还没连过：什么也不用做，也不报错
        self.assertTrue(link._stop)


if __name__ == "__main__":
    unittest.main()
