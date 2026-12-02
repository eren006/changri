"""按钮、格式消息被 QQ 拒绝后的暂停按机器人分开算：一个机器人没权限，不连累另一个（core/qqsend.py 的 PerBot）。"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
os.environ.setdefault("CHANGRI_DB_PATH", str(Path(tempfile.mkdtemp()) / "qqsend_perbot.db"))

from changri.core import qqsend  # noqa: E402
from changri.core.db import use_bot  # noqa: E402


class PerBotPause(unittest.TestCase):
    def setUp(self):
        qqsend._btn_fails.clear(); qqsend._btn_off_until.clear(); qqsend._md_off_until.clear()

    def test_button_pause_stays_with_its_bot(self):
        with use_bot("紫鸢"):
            for _ in range(qqsend.BTN_FAIL_LIMIT):
                paused = qqsend._btn_rejected()
            self.assertTrue(paused)
            self.assertGreater(qqsend._btn_off_until.now(), 0)
        with use_bot("未央"):
            self.assertEqual(qqsend._btn_off_until.now(), 0)
            self.assertEqual(qqsend._btn_fails.now(), 0)
            self.assertFalse(qqsend._btn_rejected())             # 自己第一次被拒，不暂停

    def test_markdown_pause_stays_with_its_bot(self):
        with use_bot("紫鸢"):
            qqsend._md_off_until.put(9e9)
        with use_bot("未央"):
            self.assertEqual(qqsend._md_off_until.now(), 0)


if __name__ == "__main__":
    unittest.main()
