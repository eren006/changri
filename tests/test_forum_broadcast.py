"""论坛新帖播报：全文一条 Markdown 带按钮，只发戏群（作者 2026-12-02）。"""
import asyncio
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
os.environ.setdefault("CHANGRI_DB_PATH", str(Path(tempfile.mkdtemp()) / "forum_bc.db"))
os.environ["QQ_BOTS"] = "[]"
os.environ.setdefault("DRIVER", "~fastapi+~httpx+~websockets")

import nonebot  # noqa: E402
from nonebot.adapters.qq import Adapter  # noqa: E402

from changri.core.db import init_db, set_config  # noqa: E402

try:
    nonebot.get_driver()
except ValueError:
    nonebot.init(qq_bots=[], command_start={"/", ".", "。", ""}, log_level="WARNING")
    nonebot.get_driver().register_adapter(Adapter)
    init_db()
(nonebot.get_plugin_by_module_name("changri.plugins.forum") or nonebot.load_plugin("changri.plugins.forum"))
from changri.plugins import forum as F  # noqa: E402


class ForumBroadcast(unittest.TestCase):
    def setUp(self):
        init_db()
        for k in ("announce_group", "stage_group"):
            set_config(k, "")

    def test_forum_full_post_goes_to_stage(self):
        """论坛新帖：只发戏群，全文一条 Markdown 带按钮（作者 2026-12-02）；没设戏群就不播。"""
        set_config("announce_group", "B1|ANN"); set_config("stage_group", "B1|STAGE")
        sent = []

        async def fake(bot, gid, text, btns, long_md=False, md=""):
            sent.append((gid, text, [b.label for b in btns], long_md, md)); return "mid"
        long = "长" * 600
        with mock.patch.object(nonebot, "get_bots", return_value={"B1": object()}), mock.patch.object(F, "_send_with_buttons", fake):
            asyncio.run(F._tell_announce(*F.new_post_text(1, "卡密", long)))
        self.assertEqual(len(sent), 1)
        gid, text, labels, long_md, md = sent[0]
        self.assertTrue(md.startswith("**📰 论坛新帖 #001**") and "\n***\n" in md and md.endswith(long))   # 排好版：标题加粗、分隔线
        self.assertEqual(gid, "STAGE")
        self.assertTrue(text.endswith(long) and "新帖 #001" in text and long_md)
        self.assertEqual(labels, ["点赞", "回复", "看评论"])
        sent.clear(); set_config("stage_group", "")
        with mock.patch.object(nonebot, "get_bots", return_value={"B1": object()}), mock.patch.object(F, "_send_with_buttons", fake):
            asyncio.run(F._tell_announce(*F.new_post_text(2, "卡密", "短")))
        self.assertEqual(sent, [])                                           # 没设戏群：不退回公告群



if __name__ == "__main__":
    unittest.main()
