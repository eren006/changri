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

    def test_escaped_quotes_and_brackets(self):
        """引号、尖括号转义过的也认（2026-12-02 线上：短信里显示成 faceType=1,faceId="66",ext=...）。"""
        ext = "eyJ0ZXh0Ijoi54ix5b+DIn0="
        self.assertEqual(qqface.to_text(f'><妈妈呀<faceType=1,faceId="66",ext="{ext}">'), "><妈妈呀[爱心]")
        self.assertEqual(qqface.to_text(f"a<faceType=1,faceId=&quot;66&quot;,ext=&quot;{ext}&quot;>b"), "a[爱心]b")
        self.assertEqual(qqface.to_text(f"&lt;faceType=1,faceId=&quot;66&quot;,ext=&quot;{ext}&quot;&gt;"), "[爱心]")
        self.assertEqual(qqface.to_text('x<faceType=1,faceId="5">y'), "x[表情]y")

    def test_sms_render_never_shows_code(self):
        from changri.core import messaging
        out = messaging.render("sms", "甲", "", 'hi<faceType=1,faceId="66",ext="eyJ0ZXh0Ijoi54ix5b+DIn0=">')
        self.assertNotIn("faceType", out)
        self.assertIn("[爱心]", out)

    def test_markdown(self):
        self.assertEqual(dicecard.md_escape("同学" + tag("eyJ0ZXh0Ijoi5Yu+5byVIn0=")), "同学［勾引］")


if __name__ == "__main__":
    unittest.main()
