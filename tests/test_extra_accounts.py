"""额外账号（小号）：主号拿码、小号挂上、小号发指令算主号的角色、拿掉、后台显示。走真正的 NoneBot 事件分发。"""
import asyncio
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
os.environ.setdefault("CHANGRI_DB_PATH", str(Path(tempfile.mkdtemp()) / "x.db"))
os.environ["QQ_BOTS"] = "[]"
os.environ.setdefault("DRIVER", "~fastapi+~httpx+~websockets")

import nonebot  # noqa: E402
from nonebot.adapters.qq import Adapter, Bot as QBot, GroupAddRobotEvent, GroupMessageCreateEvent  # noqa: E402
from nonebot.adapters.qq.config import BotInfo  # noqa: E402

from changri.core import admins, roles  # noqa: E402
from changri.core.db import get_conn, init_db, set_config  # noqa: E402

try:
    nonebot.get_driver()
except ValueError:
    nonebot.init(qq_bots=[], command_start={"/", ".", "。", ""}, log_level="WARNING")
    nonebot.get_driver().register_adapter(Adapter)
    init_db()
    from changri.core import extensions
    extensions.load_all()

(nonebot.get_plugin_by_module_name("changri.plugins.giftshop") or nonebot.load_plugin("changri.plugins.giftshop"))      # 礼品店是可选扩展，这里要它的指令加载进来（别的测试先初始化过也一样）

from nonebot.message import handle_event  # noqa: E402

SENT: list = []
DELETED: list = []


class FakeBot(QBot):
    n = 0
    fail_delete = False
    fail_codes: list = []

    async def send(self, event, message, **kw):
        SENT.append(str(message))

    async def send_to_group(self, group_openid, message, **kw):
        FakeBot.n += 1
        md = getattr(message, "data", {}).get("markdown") if hasattr(message, "data") else None
        # markdown 的 @ 消息记原文：str() 出来换行会变成「\n」两个字符，断言对不上（以前要靠别的测试先让 markdown 失败才过）
        SENT.append(f"[{group_openid}] {md.content if md is not None else message}")
        return SimpleNamespace(id=f"M{FakeBot.n}")

    async def _request(self, request):
        if FakeBot.fail_delete:
            raise RuntimeError("超过时限")
        if FakeBot.fail_codes:                                           # 按顺序吐 QQ 的错误码
            from nonebot.adapters.qq.exception import ActionFailed
            from nonebot.drivers import Response
            code = FakeBot.fail_codes.pop(0)
            raise ActionFailed(Response(400, content=f'{{"code": {code}, "message": "x"}}', request=request))
        DELETED.append(str(request.url))


class ExtraAccountE2E(unittest.TestCase):
    def setUp(self):
        init_db()
        with get_conn() as c:
            for t in ("role_extra_accounts", "person_qq", "seasons", "messages", "role_groups", "roles", "admins", "config"):
                c.execute(f"DELETE FROM {t}")
        SENT.clear(); DELETED.clear()
        self.bot = FakeBot(nonebot.get_adapter(Adapter), "B1", BotInfo(id="B1", token="", secret="x" * 16))
        nonebot.get_bots()["B1"] = self.bot
        roles.create_role("甲", "B1", "GA", "MA")
        roles.create_role("乙", "B1", "GB", "MB")
        set_config("qq_buttons", "0")
        self.n = 0

    def tearDown(self):
        nonebot.get_bots().pop("B1", None)

    def say(self, text, member="MA", group="GA"):
        self.n += 1
        ev = GroupMessageCreateEvent.model_validate({
            "id": f"x{self.n}", "content": " " + text, "timestamp": "2026-11-13T00:00:00+08:00",
            "author": {"id": member, "member_openid": member, "union_openid": member, "bot": False},
            "group_id": group, "group_openid": group})
        before = len(SENT)
        asyncio.new_event_loop().run_until_complete(handle_event(self.bot, ev))
        return "\n".join(SENT[before:])

    def _code(self) -> str:
        import re
        out = self.say("额外账号")
        return re.search(r"你的码：([A-Z0-9]{6})", out).group(1)

    def test_link_use_and_remove(self):
        from changri.core import extra_accounts as extra
        self.assertIsNone(roles.find_role_for_sender("B1", "GX", "MX"))
        code = self._code()
        self.assertIn("还差小号的 QQ 号", self.say(f"额外账号 {code}", member="MX", group="GX"))
        self.assertIn("挂好了", self.say(f"额外账号 {code} 123456789", member="MX", group="GX"))
        self.assertEqual(roles.find_role_for_sender("B1", "GX", "MX")["name"], "甲")      # 小号认成甲
        self.assertEqual([r["name"] for r in roles.roles_by_qq("123456789")], ["甲"])     # 真实 QQ 号也认到甲名下
        self.assertIn("不对、过期了", self.say(f"额外账号 {code} 123456789", member="MY", group="GX"))   # 码用一次就作废
        self.assertIn("是「甲」的额外账号", self.say("额外账号", member="MX", group="GX"))
        self.assertIn("QQ 123456789", self.say("额外账号"))                                # 主号查看
        self.assertIn("不能再建角色", roles.create_role("丙", "B1", "GX", "MX")[1])
        self.assertIn("请用主号", self.say("额外账号 删除 123456789", member="MX", group="GX"))
        self.assertIn("拿掉了", self.say("额外账号 删除 123456789"))
        self.assertIsNone(roles.find_role_for_sender("B1", "GX", "MX"))
        self.assertEqual(roles.roles_by_qq("123456789"), [])
        self.assertEqual(extra.list_for(roles.get_role_by_name("甲")["id"]), [])

    def test_code_is_never_all_digits(self):
        """全是数字的码会被当成格式不对，玩家拿到了用不了：重新抽一个。"""
        from unittest import mock
        from changri.core import extra_accounts as extra
        with mock.patch.object(extra.secrets, "choice", side_effect=list("234567" + "23456A")):
            self.assertEqual(extra.make_code(1), "23456A")

    def test_guards(self):
        self.assertIn("回你自己的个人群", self.say("额外账号", group="GB"))                  # 不在自己的个人群里不给码
        code = self._code()
        self.assertIn("自己就有角色", self.say(f"额外账号 {code} 123456789", member="MB", group="GB"))   # 别人的主号挂不上
        self.assertIn("5 到 12 位数字", self.say(f"额外账号 {code} 12a", member="MX", group="GX"))
        roles.bind_qq(roles.get_role_by_name("乙")["id"], "55555")                                                     # 乙认过的 QQ 号
        self.assertIn("认在别人名下", self.say(f"额外账号 {code} 55555", member="MX", group="GX"))
        self.assertIn("挂好了", self.say(f"额外账号 {code} 66666", member="MX", group="GX"))         # 前面没通过时码不作废
        code2 = self._code()
        self.assertIn("本来就是", self.say(f"额外账号 {code2} 77777", member="MX", group="GX"))      # 重挂一次：只改 QQ 号
        from changri.core import extra_accounts as extra
        self.assertEqual([e["qq"] for e in extra.list_for(roles.get_role_by_name("甲")["id"])], ["77777"])

    def test_extra_sends_sms_as_main(self):
        from unittest import mock
        from types import SimpleNamespace
        from changri.core import phonegate
        _p = mock.patch.object(phonegate, "season", SimpleNamespace(phase=lambda: "playing"))
        _p.start(); self.addCleanup(_p.stop)
        set_config("sms_cooldown_sec", "0")
        code = self._code()
        self.say(f"额外账号 {code} 123456789", member="MX", group="GX")
        out = self.say("短信 乙 小号来的", member="MX", group="GX")
        self.assertIn("甲 给你发来一条短信", out)

    def test_admin_page(self):
        """后台角色列表：主号下面一行「└ 额外账号 QQ号」；角色页能拿掉。"""
        import re
        from changri.admin import create_app
        from changri.core import webusers
        code = self._code()
        self.say(f"额外账号 {code} 123456789", member="MX", group="GX")
        with get_conn() as c:
            c.execute("DELETE FROM web_users")
        cl = create_app().test_client()
        webusers.create_user("boss", "longenough1", "owner")
        tok = lambda path: re.search(r'name="_csrf" value="([^"]+)"', cl.get(path).get_data(as_text=True)).group(1)
        cl.post("/login", data={"username": "boss", "password": "longenough1", "_csrf": tok("/login")})
        html = cl.get("/god").get_data(as_text=True)
        self.assertIn("└ 额外账号", html)
        self.assertIn("123456789", html)
        from changri.core import extra_accounts as extra
        rid = roles.get_role_by_name("甲")["id"]
        eid = extra.list_for(roles.get_role_by_name("甲")["id"])[0]["id"]
        html = cl.post(f"/god/{rid}/extra/{eid}/remove", data={"tab": "info", "_csrf": tok(f"/god?role={rid}")}, follow_redirects=True).get_data(as_text=True)
        self.assertIn("已拿掉额外账号 QQ 123456789", html)
        self.assertEqual(extra.list_for(roles.get_role_by_name("甲")["id"]), [])
    def test_admin_code(self):
        """主号用不了：管理员在角色页替玩家生成码（24 小时），新号拿码挂上；重新生成旧码作废；可以作废。"""
        import re
        from changri.admin import create_app
        from changri.core import webusers
        from changri.core import extra_accounts as extra
        self.say("额外账号")                                                   # 先让甲有角色（同 _code 的前置）
        rid = roles.get_role_by_name("甲")["id"]
        with get_conn() as c:
            c.execute("DELETE FROM web_users")
        cl = create_app().test_client()
        webusers.create_user("boss", "longenough1", "owner")
        tok = lambda path: re.search(r'name="_csrf" value="([^"]+)"', cl.get(path).get_data(as_text=True)).group(1)
        cl.post("/login", data={"username": "boss", "password": "longenough1", "_csrf": tok("/login")})
        html = cl.get(f"/god?role={rid}").get_data(as_text=True)
        self.assertIn("帮玩家挂新号", html)
        html = cl.post(f"/god/{rid}/extra/code", data={"tab": "info", "_csrf": tok(f"/god?role={rid}")}, follow_redirects=True).get_data(as_text=True)
        first = extra.admin_code(rid)["code"]
        self.assertIn(f"额外账号 {first} 新号的QQ号", html)
        self.assertGreater(extra.admin_code(rid)["exp"], time.time() + 23 * 3600)
        cl.post(f"/god/{rid}/extra/code", data={"tab": "info", "_csrf": tok(f"/god?role={rid}")})
        second = extra.admin_code(rid)["code"]
        self.assertNotEqual(first, second)
        self.assertIn("找管理员在后台", self.say(f"额外账号 {first} 123456789", member="MX", group="GX"))   # 旧码作废了
        self.assertIn("挂好了", self.say(f"额外账号 {second} 123456789", member="MX", group="GX"))
        self.assertIsNone(extra.admin_code(rid))                               # 用掉了，页面上不再显示
        html = cl.get(f"/god?role={rid}").get_data(as_text=True)              # 前面 POST 的提示这次一起显示了，只看那一行
        self.assertIn("替 TA 生成一个", html)
        self.assertNotIn(f"额外账号 {second} 新号的QQ号", html)
        cl.post(f"/god/{rid}/extra/code", data={"tab": "info", "_csrf": tok(f"/god?role={rid}")})
        third = extra.admin_code(rid)["code"]
        html = cl.post(f"/god/{rid}/extra/code", data={"tab": "info", "cancel": "1", "_csrf": tok(f"/god?role={rid}")}, follow_redirects=True).get_data(as_text=True)
        self.assertIn("码已作废", html)
        self.assertIn("不对、过期了", self.say(f"额外账号 {third} 66666", member="MY", group="GY"))

    def test_at_choice(self):
        """提醒 @ 哪个号：默认主号（QQ 小号群只 @ 主号的 QQ）；管理员改成额外账号后个人群 @ 它、QQ 群 @ 它的 QQ；拿掉后回到主号。"""
        import re
        from changri.admin import create_app
        from changri.core import webusers, messaging
        from changri.core import extra_accounts as extra
        code = self._code()
        rid = roles.get_role_by_name("甲")["id"]
        roles.bind_qq(rid, "11111")
        self.say(f"额外账号 {code} 123456789", member="MX", group="GX")
        self.assertEqual(extra.at_qqs(rid), ["11111"])
        got = []

        async def send(bot_id, gid, body, **kw):
            got.append(body)
            return "m1"
        asyncio.new_event_loop().run_until_complete(messaging.push_to_role_ex(rid, "你好", send))
        self.assertTrue(got[-1].startswith("{{AT:MA:"))
        with get_conn() as c:
            c.execute("DELETE FROM web_users")
        cl = create_app().test_client()
        webusers.create_user("boss", "longenough1", "owner")
        tok = lambda path: re.search(r'name="_csrf" value="([^"]+)"', cl.get(path).get_data(as_text=True)).group(1)
        cl.post("/login", data={"username": "boss", "password": "longenough1", "_csrf": tok("/login")})
        self.assertIn("提醒 @ 哪个号", cl.get(f"/god?role={rid}").get_data(as_text=True))
        eid = extra.list_for(rid)[0]["id"]
        html = cl.post(f"/god/{rid}/extra/at", data={"tab": "info", "extra_id": str(eid), "_csrf": tok(f"/god?role={rid}")}, follow_redirects=True).get_data(as_text=True)
        self.assertIn("以后提醒 @ QQ 123456789", html)
        self.assertEqual(extra.at_qqs(rid), ["123456789"])
        asyncio.new_event_loop().run_until_complete(messaging.push_to_role_ex(rid, "你好", send))
        self.assertTrue(got[-1].startswith("{{AT:MX:"))
        self.assertIn("找到", cl.post(f"/god/{rid}/extra/at", data={"tab": "info", "extra_id": "99999", "_csrf": tok(f"/god?role={rid}")}, follow_redirects=True).get_data(as_text=True))
        extra.remove(rid, "123456789")                                       # 选的号拿掉了：回到主号
        self.assertIsNone(extra.at_choice(rid))
        self.assertEqual(extra.at_qqs(rid), ["11111"])


if __name__ == "__main__":
    unittest.main()
