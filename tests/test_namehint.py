"""名字打错时猜一下（2026-12-10）：猜谁、怎么把整条指令里的名字换掉。"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
os.environ.setdefault("CHANGRI_DB_PATH", str(Path(tempfile.mkdtemp()) / "namehint.db"))

from changri.core import namehint, roles  # noqa: E402
from changri.core.db import get_conn, init_db  # noqa: E402


class Guess(unittest.TestCase):
    def setUp(self):
        init_db()
        with get_conn() as c:
            c.execute("PRAGMA foreign_keys=OFF")
            for t in ("role_profiles", "role_groups", "roles"):
                c.execute(f"DELETE FROM {t}")
        for i, n in enumerate(("李长安", "王小明", "Arthur", "张三", "张四")):
            roles.create_role(n, "B", f"G{i}", f"M{i}")

    def test_one_wrong_char(self):
        self.assertEqual(namehint.guess("李常安"), ["李长安"])
        self.assertEqual(namehint.guess("长安"), ["李长安"])               # 少写了姓
        self.assertEqual(namehint.guess("arthur"), ["Arthur"])            # 大小写
        self.assertEqual(namehint.guess("Artur"), ["Arthur"])

    def test_close_ones_all_listed(self):
        self.assertEqual(namehint.guess("张五"), ["张三", "张四"])

    def test_nothing_alike(self):
        self.assertEqual(namehint.guess("路人"), [])
        self.assertEqual(namehint.guess(""), [])

    def test_short_name_counts(self):
        with get_conn() as c:
            rid = roles.get_role_by_name("王小明")["id"]
            c.execute("INSERT OR REPLACE INTO role_profiles(role_id, short) VALUES(?, '明明')", (rid,))
        self.assertEqual(namehint.guess("名明"), ["王小明"])

    def test_suggest_single(self):
        line, btns, plain = namehint.suggest("约会 1400-1500 咖啡厅 李常安", "李常安")
        self.assertIn("是不是想找「李长安」", line)
        self.assertEqual(btns, [("李长安", "约会 1400-1500 咖啡厅 李长安")])
        self.assertIn("约会 1400-1500 咖啡厅 李长安", plain)

    def test_suggest_only_first_place(self):
        _, btns, _ = namehint.suggest("短信 李常安 李常安你在吗", ["李常安"])
        self.assertEqual(btns[0][1], "短信 李长安 李常安你在吗")               # 内容里的字不动

    def test_suggest_several(self):
        line, btns, _ = namehint.suggest("约会 1400-1500 咖啡厅 李常安/王小名", "李常安、王小名")
        self.assertEqual(btns, [("李长安、王小明", "约会 1400-1500 咖啡厅 李长安/王小明")])
        line, btns, _ = namehint.suggest("约会 1400-1500 咖啡厅 李常安/路人", "李常安、路人")
        self.assertEqual(btns, [])                                       # 有一个猜不出来：只说猜得出的
        self.assertIn("李长安", line)

    def test_suggest_nothing(self):
        self.assertEqual(namehint.suggest("短信 路人 你好", "路人"), ("", [], ""))


if __name__ == "__main__":
    unittest.main()
