"""指令半路出错时给发指令的人回一句人话（plugins/crashreply.py）：真走 NoneBot 的事件处理，不带错误原文，一分钟内同一个群只回一次。"""
import asyncio
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
os.environ.setdefault("CHANGRI_DB_PATH", str(Path(tempfile.mkdtemp()) / "crashreply.db"))
os.environ["QQ_BOTS"] = "[]"
os.environ.setdefault("DRIVER", "~fastapi+~httpx+~websockets")

import nonebot  # noqa: E402
from nonebot.adapters.qq import Adapter, Bot as QBot, GroupMessageCreateEvent  # noqa: E402
from nonebot.adapters.qq.config import BotInfo  # noqa: E402

try:
    nonebot.get_driver()
except ValueError:
    nonebot.init(qq_bots=[], command_start={"/", ".", "。", ""}, log_level="CRITICAL")
    nonebot.get_driver().register_adapter(Adapter)
from changri.core.db import init_db  # noqa: E402

init_db()
crash = nonebot.load_plugin("changri.plugins.crashreply").module
from nonebot import on_command  # noqa: E402
from nonebot.message import handle_event  # noqa: E402

SENT: list[str] = []
boom = on_command("崩一下测试")
fine = on_command("好好的测试")


@boom.handle()
async def _boom():
    raise KeyError("role_id")


dupe = on_command("被去重测试")


@dupe.handle()
async def _dupe():
    raise RuntimeError("<ActionFailed: 400, code=40054005, message=消息被去重，请检查请求msgseq>")


@fine.handle()
async def _fine():
    await fine.finish("好了")


class FakeBot(QBot):
    async def send(self, event, message, **kw):
        SENT.append(str(message))


BOT = FakeBot(nonebot.get_adapter(Adapter), "B1", BotInfo(id="B1", token="", secret="x" * 16))
N = 0


def say(text, group="G1"):
    global N
    N += 1
    ev = GroupMessageCreateEvent.model_validate({
        "id": f"e{N}", "content": " " + text, "timestamp": "2026-11-13T00:00:00+08:00",
        "author": {"id": "M0", "member_openid": "M0", "union_openid": "M0", "bot": False},
        "group_id": group, "group_openid": group})
    asyncio.new_event_loop().run_until_complete(handle_event(BOT, ev))


class CrashReply(unittest.TestCase):
    def setUp(self):
        SENT.clear()
        crash._last.clear()

    def test_crash_gets_plain_reply(self):
        say("崩一下测试")
        self.assertEqual(SENT, [crash.TEXT])
        self.assertNotIn("KeyError", SENT[0])
        self.assertNotIn("role_id", SENT[0])

    def test_dup_not_told(self):
        say("被去重测试")                                     # 这条已经回过了，不再说「没办成」
        self.assertEqual(SENT, [])

    def test_once_a_minute_per_group(self):
        say("崩一下测试"); say("崩一下测试")
        self.assertEqual(len(SENT), 1)
        say("崩一下测试", group="G2")                        # 别的群照样回
        self.assertEqual(len(SENT), 2)

    def test_normal_command_untouched(self):
        say("好好的测试")
        self.assertEqual(SENT, ["好了"])

    def test_gap(self):
        self.assertTrue(crash.should_reply(("B1", "G9"), now=1000))
        self.assertFalse(crash.should_reply(("B1", "G9"), now=1030))
        self.assertTrue(crash.should_reply(("B1", "G9"), now=1061))
        self.assertTrue(crash.should_reply(("B2", "G9"), now=1062))     # 另一个机器人分开算


if __name__ == "__main__":
    unittest.main()
