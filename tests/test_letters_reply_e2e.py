"""写信综回信：走真正的 NoneBot 分发，看信下面挂了「回信」按钮、「回信 暗号 内容」送到写匿名信的人那里、回执里没有真名。"""
import asyncio
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
os.environ.setdefault("CHANGRI_DB_PATH", str(Path(tempfile.mkdtemp()) / "lt_reply.db"))
os.environ["QQ_BOTS"] = "[]"
os.environ.setdefault("DRIVER", "~fastapi+~httpx+~websockets")

import nonebot  # noqa: E402
from nonebot.adapters.qq import Adapter, Bot as QBot, GroupMessageCreateEvent  # noqa: E402
from nonebot.adapters.qq.config import BotInfo  # noqa: E402

from changri.core import roles  # noqa: E402
from changri.core.db import get_conn, init_db, set_config  # noqa: E402

try:
    nonebot.get_driver()
except ValueError:
    nonebot.init(qq_bots=[], command_start={"/", ".", "。", ""}, log_level="WARNING")
    nonebot.get_driver().register_adapter(Adapter)
    init_db()
    from changri.core import extensions
    extensions.load_all()
(nonebot.get_plugin_by_module_name("changri.plugins.letters") or nonebot.load_plugin("changri.plugins.letters"))

from nonebot.message import handle_event  # noqa: E402

from changri.plugins import letters as P  # noqa: E402

SENT: list = []
PUSHED: list = []


class FakeBot(QBot):
    async def send(self, event, message, **kw):
        SENT.append(str(message))


async def fake_push(role_id, text, send, at=True, buttons=None):
    PUSHED.append((role_id, text, buttons))
    return True, "G"


class ReplyE2E(unittest.TestCase):
    def setUp(self):
        init_db()
        with get_conn() as c:
            for t in ("letter_effects", "letters", "blocks", "rpg_inventory", "role_groups", "roles", "config"):
                c.execute(f"DELETE FROM {t}")
        set_config("ext:letters", "1")                  # 写信综默认关
        SENT.clear()
        PUSHED.clear()
        self.bot = FakeBot(nonebot.get_adapter(Adapter), "B1", BotInfo(id="B1", token="", secret="x" * 16))
        for i, n in enumerate("甲乙", 1):
            roles.create_role(n, "B1", f"P{i}", f"M{i}")
        self.r = {n: roles.get_role_by_name(n) for n in "甲乙"}
        self.n = 0

    def say(self, text, member="M1", group="P1"):
        self.n += 1
        ev = GroupMessageCreateEvent.model_validate({
            "id": f"e{self.n}", "content": " " + text, "timestamp": "2026-12-01T00:00:00+08:00",
            "author": {"id": member, "member_openid": member, "union_openid": member, "bot": False},
            "group_id": group, "group_openid": group})
        before = len(SENT)
        with mock.patch.object(P.messaging, "push_to_role", fake_push):
            asyncio.new_event_loop().run_until_complete(handle_event(self.bot, ev))
        return SENT[before:]

    def test_reply_button_and_anonymous_reply(self):
        self.assertIn("已寄给「乙」", self.say("发送信件\n【收件人】乙\n【内容】月色真好\n【署名】匿名")[0])
        rid, text, btns = PUSHED[-1]
        self.assertEqual(rid, self.r["乙"]["id"])
        self.assertIn("月色真好", text)                                        # 信是文字，回信按钮挂在同一条下面（作者 2026-12-02）
        self.assertEqual([b.label for b in btns], ["回信"])
        self.assertFalse(btns[0].enter)                                     # 填进输入框，收信人接着写
        code = btns[0].cmd.split()[1]
        self.assertIn(f"回信 {code}", text)
        self.assertNotIn("甲", text)

        self.assertEqual(btns[0].cmd, f"回信 {code}\n【内容】\n【日期】\n【附件】\n【署名】")    # 跟写信一样的格式（作者 2026-12-02）
        reply = self.say(btns[0].cmd.replace("【内容】", "【内容】我也在看"), member="M2", group="P2")[0]
        self.assertIn("回信已寄给「匿名」", reply)
        self.assertNotIn("甲", reply)
        rid, text, btns2 = PUSHED[-1]
        self.assertEqual(rid, self.r["甲"]["id"])
        self.assertIn("我也在看", text)
        self.assertIn("✉️ 乙 寄给 匿名 的回信\n", text)                       # 回信抬头（作者 2026-12-02 选的 A）
        self.assertNotIn("（回信）", text)
        self.assertRegex(text, r"你 (D\d+|\d+月\d+日) 寄来的信里写：\n「月色真好」")   # 回的是哪封：日期 + 原信开头（作者 2026-12-02）
        self.assertNotEqual(btns2[0].cmd, btns[0].cmd)

    def test_bare_command_gives_pick_card(self):
        out = "\n".join(self.say("发送信件"))
        self.assertTrue("写信 · 选一个人" in out or "可以写给：乙" in out, out)
        self.assertNotIn("要写【收件人】", out)

    def test_usage_and_unknown_code(self):
        self.assertIn("回信」按钮", self.say("回信")[0])
        self.assertIn("找不到这封信", self.say("回信 ZZZZ 你好")[0])


if __name__ == "__main__":
    unittest.main()
