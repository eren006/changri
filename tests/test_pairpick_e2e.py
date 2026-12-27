"""双选的群指令：走真正的 NoneBot 分发，点按钮（＝在自己的个人群发指令）选人；别的群里选不了；功能关着不响应。"""
import asyncio
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
os.environ.setdefault("CHANGRI_DB_PATH", str(Path(tempfile.mkdtemp()) / "pair_e2e.db"))
os.environ["QQ_BOTS"] = "[]"
os.environ.setdefault("DRIVER", "~fastapi+~httpx+~websockets")

import nonebot  # noqa: E402
from nonebot.adapters.qq import Adapter, Bot as QBot, GroupMessageCreateEvent  # noqa: E402
from nonebot.adapters.qq.config import BotInfo  # noqa: E402

from changri.core import extensions, pairpick, pending, roles  # noqa: E402
from changri.core.db import get_conn, init_db, set_config  # noqa: E402

try:
    nonebot.get_driver()
except ValueError:
    nonebot.init(qq_bots=[], command_start={"/", ".", "。", ""}, log_level="WARNING")
    nonebot.get_driver().register_adapter(Adapter)
    init_db()
    extensions.load_all()
for _m in ("changri.plugins.extgate", "changri.plugins.pairpick"):
    (nonebot.get_plugin_by_module_name(_m) or nonebot.load_plugin(_m))

from nonebot.message import handle_event  # noqa: E402

SENT: list = []


class FakeBot(QBot):
    async def send(self, event, message, **kw):
        SENT.append("".join(str(seg) + str(seg.data) for seg in message) if not isinstance(message, str) else message)


class PairE2E(unittest.TestCase):
    def setUp(self):
        init_db()
        with get_conn() as c:
            for t in ("pair_picks", "pair_members", "pair_rounds", "role_groups", "roles", "config"):
                c.execute(f"DELETE FROM {t}")
        set_config("ext:pairpick", "1")
        SENT.clear()
        self.bot = FakeBot(nonebot.get_adapter(Adapter), "B1", BotInfo(id="B1", token="", secret="x" * 16))
        for i, n in enumerate("甲乙丙", 1):
            roles.create_role(n, "B1", f"P{i}", f"M{i}")
        self.r = {n: roles.get_role_by_name(n) for n in "甲乙丙"}
        self.n = 0

    def say(self, text, member="M1", group="P1"):
        self.n += 1
        ev = GroupMessageCreateEvent.model_validate({
            "id": f"p{self.n}", "content": " " + text, "timestamp": "2026-12-01T00:00:00+08:00",
            "author": {"id": member, "member_openid": member, "union_openid": member, "bot": False},
            "group_id": group, "group_openid": group})
        before = len(SENT)
        asyncio.new_event_loop().run_until_complete(handle_event(self.bot, ev))
        return "\n".join(SENT[before:])

    def test_pick_by_buttons(self):
        self.assertIn("现在没有双选", self.say("/双选"))
        pairpick.start(2, False, True)
        self.assertEqual(len([x for x in pending.collect(self.r["甲"]) if "双选" in x]), 1)
        first = self.say("/双选")
        self.assertIn("第 1 名选谁", first); self.assertIn("双选 乙", first); self.assertIn("谁都不选", first)
        self.assertIn("第 2 名选谁", self.say("/双选 乙"))
        self.assertIn("你已经选过了", self.say("/双选 乙"))
        self.assertIn("你选好了", self.say("/双选 就选这些"))
        self.assertEqual([x for x in pending.collect(self.r["甲"]) if "双选" in x], [])
        self.assertIn("之前选的：乙", self.say("/双选 重新选"))
        self.assertIn("你选好了", self.say("/双选 就选这些"))
        self.say("/双选 甲", "M2", "P2"); self.say("/双选 就选这些", "M2", "P2")
        self.assertIn("没有配成", self.say("/双选 谁都不选", "M3", "P3"))              # 最后一个选完：当场就看到结果，不再补发一条
        with get_conn() as c:
            self.assertEqual({r["role_id"] for r in c.execute("SELECT role_id FROM pair_members WHERE todo='result'")}, {self.r["甲"]["id"], self.r["乙"]["id"]})
        self.assertEqual(len(pairpick.pairs()), 1)

    def test_not_in_other_groups_and_off(self):
        pairpick.start(1, False)
        self.assertNotIn("第 1 名", self.say("/双选 乙", "M1", "大群"))
        self.assertEqual(pairpick.state(self.r["甲"]["id"])["mine"], [])
        set_config("ext:pairpick", "0")
        self.assertEqual(self.say("/双选 乙"), "")
        self.assertEqual(pairpick.state(self.r["甲"]["id"])["mine"], [])


if __name__ == "__main__":
    unittest.main()
