"""页面尺寸照 docs/界面规矩.md 来：旧页面里规矩外的尺寸只能变少，新页面一处都不许有。"""
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
import check_ui  # noqa: E402


class UiRules(unittest.TestCase):
    def test_not_worse(self):
        bad = check_ui.worse(check_ui.counts(), check_ui.left())
        self.assertEqual(bad, [], "用了规矩外的尺寸。看是哪几处：python tools/check_ui.py 文件名；该用哪个数见 docs/界面规矩.md")

    def test_scan(self):
        p = Path(tempfile.mkdtemp()) / "a.html"
        p.write_text("<style>.a{padding:10px 24px;margin:-11px 1px;gap:16px}\n.b{font:600 13px/20px x;border-radius:999px}\n"
                     ".c{border-radius:10px} /* 规矩外：跟图案对齐 */\n/* .d{gap:6px} */.e{border-radius:9px;font-size:14px}</style>", encoding="utf-8")
        self.assertEqual([x[:2] for x in check_ui.scan(p)], [(1, "间距"), (2, "字号"), (4, "圆角")])


if __name__ == "__main__":
    unittest.main()
