"""数据库连接出了 with 就关（core/db._Conn）。Python 3.11 起连接和它自己的语句缓存互相引用，不关的话要等垃圾回收才释放，
2026-12-20 实测后台连开 1500 次，开着的数据库文件从 65 个涨到 340 个，内存也跟着涨。"""
import os, sqlite3, sys, tempfile, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
os.environ["QQ_BOTS"] = "[]"
os.environ["CHANGRI_DB_PATH"] = str(Path(tempfile.mkdtemp()) / "close.db")
from changri.core import db  # noqa: E402


def _open_files() -> int:
    try:
        return len(os.listdir("/proc/self/fd"))
    except OSError:
        return -1


class ClosesAfterWith(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        db.init_db()

    def test_closed_after_with(self):
        with db.get_conn() as c:
            self.assertEqual(c.execute("SELECT 1").fetchone()[0], 1)
        with self.assertRaises(sqlite3.ProgrammingError):
            c.execute("SELECT 1")

    def test_commit_then_close(self):
        with db.get_conn() as c:
            c.execute("INSERT INTO config(key, value) VALUES('t_close', '1') ON CONFLICT(key) DO UPDATE SET value='1'")
        self.assertEqual(db.get_config("t_close"), "1")

    def test_rollback_then_close(self):
        with self.assertRaises(RuntimeError):
            with db.get_conn() as c:
                c.execute("INSERT INTO config(key, value) VALUES('t_rb', '1') ON CONFLICT(key) DO UPDATE SET value='1'")
                raise RuntimeError("x")
        self.assertIn(db.get_config("t_rb", ""), ("", None))
        with self.assertRaises(sqlite3.ProgrammingError):
            c.execute("SELECT 1")

    def test_cursor_numbers_still_readable(self):
        with db.get_conn() as c:
            cur = c.execute("INSERT INTO config(key, value) VALUES('t_cur', '1') ON CONFLICT(key) DO UPDATE SET value='2'")
        self.assertEqual(cur.rowcount, 1)                       # botconf / collect 在 with 外面读 rowcount、lastrowid

    def test_no_pile_up(self):
        if _open_files() < 0:
            self.skipTest("只在 Linux 上数")
        import gc
        gc.disable()                                            # 不靠垃圾回收也不能越积越多
        try:
            before = _open_files()
            for _ in range(300):
                with db.get_conn() as c:
                    c.execute("SELECT 1").fetchone()
            self.assertLess(_open_files() - before, 5)
        finally:
            gc.enable()


if __name__ == "__main__":
    unittest.main()
