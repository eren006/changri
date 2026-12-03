"""给装的人、玩家看的出错提示不带程序原话（英文错误名、QQ 原话）：原话只进日志。"""
import os
import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
os.environ.setdefault("CHANGRI_DB_PATH", str(Path(tempfile.mkdtemp()) / "plain_errors.db"))

from changri.core import botconf  # noqa: E402
from changri.platform import doctor  # noqa: E402

ENGLISH = re.compile(r"[A-Za-z]{4,}")


class BotconfTests(unittest.TestCase):
    def test_network_error_has_no_english_name(self):
        with mock.patch.object(botconf, "_http", side_effect=ConnectionResetError("Connection reset by peer")):
            res = botconf.test_credentials("123", "abc")
        self.assertEqual(res["step"], "network")
        self.assertNotRegex(res["message"], ENGLISH)

    def test_second_step_network_error(self):
        calls = iter([(200, '{"access_token": "t"}')])

        def fake(url, **kw):
            try:
                return next(calls)
            except StopIteration:
                raise TimeoutError("timed out") from None
        with mock.patch.object(botconf, "_http", side_effect=fake):
            res = botconf.test_credentials("123", "abc")
        self.assertEqual(res["step"], "network")
        self.assertNotRegex(res["message"], ENGLISH)


class DoctorTests(unittest.TestCase):
    def test_failed_checks_have_no_english_name(self):
        with mock.patch.object(doctor.config, "apply_timezone", side_effect=KeyError("Asia/Nowhere")), \
             mock.patch.object(doctor, "_reach", return_value=True):
            rows = doctor.checks()
        time_row = next(r for r in rows if r[1] == "时间")
        self.assertNotIn("KeyError", time_row[2])
        self.assertIn("查不出来", time_row[2])


class SourceTests(unittest.TestCase):
    """给人看的几处不再把异常原文拼进去（防以后改回去）。"""

    def test_no_raw_exception_text(self):
        src = Path(__file__).resolve().parent.parent / "src" / "changri"
        for rel in ("core/entrance.py", "plugins/social.py", "features/play/phone.py", "features/season/admin.py",
                    "features/paidan/admin.py", "core/botconf.py", "platform/doctor.py"):
            text = (src / rel).read_text(encoding="utf-8")
            for line in text.splitlines():
                if re.search(r"(send|finish|flash|return|message\"?:).*(\{str\(e\)|\{e\}|type\(e\)\.__name__)", line) and "logging" not in line and "logger" not in line:
                    self.fail(f"{rel}: {line.strip()}")


if __name__ == "__main__":
    unittest.main()
