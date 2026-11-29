"""自动批准入群：只批备用群、按归属分给小号或官方机器人、不重复批、订阅失败退回。"""
import asyncio
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
os.environ["QQ_BOTS"] = "[]"
os.environ["ADMIN_PASSWORD"] = ""
os.environ["CHANGRI_DB_PATH"] = str(Path(tempfile.mkdtemp()) / "x.db")
os.environ.setdefault("DRIVER", "~fastapi+~httpx+~websockets")
import nonebot  # noqa: E402
from nonebot.adapters.qq import Adapter  # noqa: E402
from nonebot.adapters.qq.config import Intents  # noqa: E402
from nonebot.adapters.qq.exception import ActionFailed  # noqa: E402
from nonebot.adapters.qq.models import Dispatch  # noqa: E402

import changri.core.db as db  # noqa: E402
from changri.core import botconf, joinapprove, pool, qq_compat, qqmanager, qqpool  # noqa: E402
from changri.core.db import set_config, use_bot  # noqa: E402
from changri.core.qqlink import QQLink, QQLinkError  # noqa: E402

AUTHS = []


async def _fake_auth(self, bot, ws, shard):
    AUTHS.append(Intents(c2c_group_at_messages=True).to_int())
    if isinstance(bot.result, BaseException):
        raise bot.result
    return bot.result

_real_auth, Adapter._authenticate = Adapter._authenticate, _fake_auth      # 补丁包在它外面
qq_compat.apply()

try:
    nonebot.get_driver()
except ValueError:
    nonebot.init(qq_bots=[], command_start={"/", ""}, log_level="ERROR")
    nonebot.get_driver().register_adapter(Adapter)
plugin = nonebot.load_plugin("changri.plugins.joinapprove").module
botsync = nonebot.load_plugin("changri.plugins.botsync").module

A = "111111"
REQ = {"member_openid": "M1", "join_request_id": "J1", "username": "小明"}


class FakeBot:
    def __init__(self, result=None):
        self.self_id, self.sent, self.result = A, [], result
        self.adapter = SimpleNamespace(get_api_base=lambda: nonebot.drivers.URL("https://api.sgroup.qq.com/"))

    async def _request(self, req):
        self.sent.append((req.method, req.url.path, req.json))
        if isinstance(self.result, BaseException):
            raise self.result
        return self.result


def failed():
    return ActionFailed(nonebot.drivers.Response(403, content=b"{}"))


class Base(unittest.TestCase):
    def setUp(self):
        d = Path(tempfile.mkdtemp())
        self.saved = (db.DB_PATH, db.BOTS_DIR, db.LEGACY_SINGLE, set(db._inited))
        db.DB_PATH, db.BOTS_DIR, db.LEGACY_SINGLE = d / "changri.db", d / "bots", False
        db._inited.clear()
        db.forget_bots()
        db.init_db()
        botconf.add_account(A, "a" * 20, "甲号")
        for x in (joinapprove._done, joinapprove._skip, joinapprove._cursor, qq_compat.intent_blocked, AUTHS, botsync._join_on):
            x.clear()
        self.ctx = use_bot(A)
        self.ctx.__enter__()
        self.lid, _ = qqpool.add_link("小号", "ws://127.0.0.1:3001")
        qqpool.join_set(A, "500001", "A组", self.lid)
        pool.register(A, "OPEN1", real_gid="500002")
        set_config("join_approve", "1")

    def tearDown(self):
        self.ctx.__exit__(None, None, None)
        qqmanager._links.clear()
        db.DB_PATH, db.BOTS_DIR, db.LEGACY_SINGLE = self.saved[:3]
        db._inited.clear()
        db._inited.update(self.saved[3])
        db.forget_bots()


class Rules(Base):
    def test_default_off(self):
        set_config("join_approve", "0")
        self.assertFalse(joinapprove.allowed(A, "OPEN1"))
        self.assertFalse(joinapprove.allowed_qq(A, "500001"))

    def test_dual_defaults_on_official_only_off(self):
        set_config("join_approve", "")
        self.assertTrue(joinapprove.enabled())                # setUp 连了小号
        qqpool.update_link(self.lid, "小号", "ws://127.0.0.1:3001", None, False)
        self.assertFalse(joinapprove.enabled())               # 小号停用 = 纯官方
        joinapprove.save(True)
        self.assertTrue(joinapprove.enabled())
        qqpool.update_link(self.lid, "小号", "ws://127.0.0.1:3001", None, True)
        joinapprove.save(False)
        self.assertFalse(joinapprove.enabled())               # 手动关过的不会自己开回来

    def test_page_switch(self):
        from changri.admin import create_app
        from changri.core import webusers
        webusers.create_user("tester", "longenough1", "owner")
        c = create_app().test_client()
        with c.session_transaction() as s:
            s["uid"], s["csrf"] = webusers.list_users()[0]["id"], "tok"
        box = 'name="join_approve" value="1" checked'
        set_config("join_approve", "")
        page = lambda: c.get(f"/b/{A}/qqlink?view=settings").get_data(as_text=True)  # noqa: E731
        self.assertIn(box, page())
        c.post(f"/b/{A}/qqlink/join-approve", data={"_csrf": "tok"})
        self.assertNotIn(box, page())
        c.post(f"/b/{A}/qqlink/join-approve", data={"_csrf": "tok", "join_approve": "1"})
        self.assertIn(box, page())

    def test_only_room_pool(self):
        self.assertTrue(joinapprove.allowed(A, "OPEN1"))
        self.assertTrue(joinapprove.allowed_qq(A, "500001"))
        self.assertFalse(joinapprove.allowed(A, "个人群"))
        self.assertFalse(joinapprove.allowed_qq(A, "999"))

    def test_moved_group_not_ours(self):
        with db.get_conn() as c:
            c.execute("UPDATE pool_groups SET moved=1")
        self.assertFalse(joinapprove.allowed(A, "OPEN1"))
        self.assertFalse(joinapprove.allowed_qq(A, "500001"))

    def test_skip_reasons(self):
        self.assertEqual(joinapprove.skip_reason(REQ), "")
        for extra in ({"risk_tips": "可疑"}, {"bot": True}, {"auto_approved": {"strategy_id": "s"}}, {"join_request_id": ""}):
            self.assertTrue(joinapprove.skip_reason({**REQ, **extra}), extra)

    def test_poll_rotates_within_limit(self):
        for i in range(30):
            pool.register(A, f"G{i:02}", real_gid=str(600000 + i))
        a, b = joinapprove.groups_to_poll(A), joinapprove.groups_to_poll(A)
        self.assertEqual((len(a), len(b)), (20, 20))
        self.assertEqual(len(set(a) | set(b)), 31)


class Official(Base):
    def test_event_parsed_and_approved_once(self):
        p = Dispatch.model_validate({"op": 0, "s": 1, "t": "GROUP_JOIN_REQUEST", "id": "E", "d": {
            "group_openid": "OPEN1", **REQ, "apply_source": "self_apply", "verify_info": {"method": "verify_message"}}})
        ev = Adapter.payload_to_event(p)
        self.assertEqual((ev.get_event_name(), ev.get_type()), ("GROUP_JOIN_REQUEST", "notice"))
        bot = FakeBot()
        asyncio.run(plugin._on_request(bot, ev))
        asyncio.run(plugin._on_request(bot, ev))
        self.assertEqual(bot.sent, [("POST", "/v2/groups/OPEN1/approval_join_request/M1", {"op": "approve", "join_request_id": "J1"})])

    def test_failure_can_retry(self):
        bot = FakeBot(failed())
        self.assertFalse(asyncio.run(plugin.approve(bot, "OPEN1", REQ)))
        bot.result = None
        self.assertTrue(asyncio.run(plugin.approve(bot, "OPEN1", REQ)))

    def test_poll_approves_and_backs_off(self):
        bot = FakeBot({"list": [REQ, {**REQ, "member_openid": "M2", "risk_tips": "可疑"}]})
        with mock.patch.object(nonebot, "get_bots", return_value={A: bot}):
            asyncio.run(plugin._poll())
            self.assertEqual([s[0] for s in bot.sent], ["GET", "POST"])
            bot.result, bot.sent[:] = failed(), []
            asyncio.run(plugin._poll())
            asyncio.run(plugin._poll())
            self.assertEqual(len(bot.sent), 1)            # 不是管理员：歇 10 分钟


class Small(Base):
    def run_req(self, gid="500001", err=None, link_id=None):
        got = []

        class Link:
            connected = True

            async def approve_join(self, flag):
                got.append(flag)
                if err:
                    raise err
        lid = link_id or self.lid
        qqmanager._links[(A, lid)] = Link()
        asyncio.run(qqmanager._make_request_handler(A, lid)(gid, "222", "F1"))
        return got

    def test_approve_once(self):
        self.assertEqual(self.run_req(), ["F1"])
        self.assertEqual(self.run_req(), [])

    def test_retry_after_error(self):
        self.run_req(err=QQLinkError("不是管理员"))
        self.assertEqual(self.run_req(), ["F1"])

    def test_not_ours(self):
        self.assertEqual(self.run_req(gid="999"), [])
        self.assertEqual(self.run_req(gid="500002"), [])         # 归官方机器人
        self.assertEqual(self.run_req(link_id=self.lid + 1), [])  # 归另一个小号

    def test_link_only_add_requests(self):
        got = []
        link = QQLink("ws://x", on_group_request=lambda *a: got.append(a))
        ev = {"post_type": "request", "request_type": "group", "sub_type": "add", "group_id": 1, "user_id": 2, "flag": "F"}
        for e in (ev, {**ev, "sub_type": "invite"}, {**ev, "request_type": "friend"}):
            asyncio.run(link._handle(json.dumps(e)))
        self.assertEqual(got, [("1", "2", "F")])

    def test_link_call(self):
        link = QQLink("ws://x")
        with mock.patch.object(link, "call", mock.AsyncMock()) as c:
            asyncio.run(link.approve_join("F"))
        c.assert_awaited_once_with("set_group_add_request", {"flag": "F", "sub_type": "add", "approve": True})


class Intent(Base):
    BASE = Intents(c2c_group_at_messages=True).to_int()

    def auth(self, result=True, ready=False):
        bot = SimpleNamespace(self_id=A, ready=ready, result=result)
        return asyncio.run(Adapter._authenticate(None, bot, None, (0, 1)))

    def test_on_and_off(self):
        self.auth()
        set_config("join_approve", "0")
        self.auth()
        self.assertEqual(AUTHS, [self.BASE | 1 << 24, self.BASE])
        self.assertEqual(Intents(c2c_group_at_messages=True).to_int(), self.BASE)

    def test_rejected_falls_back(self):
        for bad in (None, RuntimeError("4014")):
            qq_compat.intent_blocked.clear()
            AUTHS.clear()
            try:
                self.auth(bad)
            except RuntimeError:
                pass
            self.assertTrue(self.auth())
            self.assertEqual(AUTHS, [self.BASE | 1 << 24, self.BASE])

    def test_cancel_is_not_rejection(self):
        with self.assertRaises(asyncio.CancelledError):
            self.auth(asyncio.CancelledError())
        self.assertFalse(qq_compat.intent_blocked)

    def test_resume_untouched(self):
        self.auth(None, ready=True)
        self.assertFalse(qq_compat.intent_blocked)

    def test_toggle_reconnects_once(self):
        with mock.patch.object(botsync, "_started", {A: "a" * 20}), mock.patch.object(botsync, "_stop") as stop, \
                mock.patch.object(botsync, "_start") as start, mock.patch("changri.core.phoneserver.ensure"), \
                mock.patch.object(nonebot, "get_adapter"):
            asyncio.run(botsync._sync())
            stop.assert_not_called()
            set_config("join_approve", "0")
            qq_compat.intent_blocked.add(A)
            asyncio.run(botsync._sync())
            asyncio.run(botsync._sync())
            stop.assert_called_once()
            start.assert_called_once()
            self.assertFalse(qq_compat.intent_blocked)


if __name__ == "__main__":
    unittest.main()
