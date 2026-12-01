"""QQ 自带表情标签换成文字。"""
import base64
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
os.environ.setdefault("CHANGRI_DB_PATH", str(Path(tempfile.mkdtemp()) / "f.db"))

from changri.core import dicecard, qqface  # noqa: E402


def tag(ext):
    return f'<faceType=1,faceId="119",ext="{ext}">'


class TestFace(unittest.TestCase):
    def test_named(self):
        self.assertEqual(qqface.to_text("同学" + tag("eyJ0ZXh0Ijoi5Yu+5byVIn0=") + "！"), "同学[勾引]！")

    def test_bad_ext(self):
        for raw in (b"[]", b'{"text":1}', b"{}", b"\xff", b'{"text":""}'):
            self.assertEqual(qqface.to_text(tag(base64.b64encode(raw).decode())), "[表情]", raw)
        self.assertEqual(qqface.to_text(tag("???")), "[表情]")

    def test_plain_untouched(self):
        for t in ("", "a<b>c", "[勾引]", "<faceType=1>"):
            self.assertEqual(qqface.to_text(t), t)

    def test_markdown(self):
        self.assertEqual(dicecard.md_escape("同学" + tag("eyJ0ZXh0Ijoi5Yu+5byVIn0=")), "同学［勾引］")


if __name__ == "__main__":
    unittest.main()
