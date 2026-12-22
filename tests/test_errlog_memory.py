"""服务器内存用光了（MemoryError）：记成「配置」只在本机后台提醒，不发给作者；6 小时内只记一条。
起因：12-19 一台 Windows 装机在小手机打电话页打开数据库时撞上 MemoryError，被当成「出错」报给了作者。"""
import os, sys, tempfile, time, unittest
from pathlib import Path
from unittest import mock
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
os.environ["QQ_BOTS"] = "[]"
os.environ["CHANGRI_DB_PATH"] = str(Path(tempfile.mkdtemp()) / "mem.db")
from changri.core import adminpush, appstatus, errlog, mapp  # noqa: E402
from changri.core.db import init_db, set_config  # noqa: E402
from changri.platform import meminfo  # noqa: E402

TRACE = r'''Traceback (most recent call last):
  File "C:\x\versions\0.23.24\changri\core\db.py", line 38, in _connect
    conn.execute("PRAGMA journal_mode=WAL")
  File "C:\x\runtime\r#e\Lib\asyncio\selector_events.py", line 1013, in _read_ready__data_received
    data = self._sock.recv(self.max_size)
  [Previous line repeated 3 more times]
MemoryError
'''


def _exc():
    try:
        raise MemoryError()
    except MemoryError as e:  # noqa: PERF203
        return type("X", (), {"type": MemoryError, "value": e, "traceback": e.__traceback__})()


class Msg:
    def __init__(self, text, exc, no=40):
        f = type("F", (), {"path": "/x/flask/app.py"})()
        self.record = {"level": type("L", (), {"no": no})(), "exception": exc, "name": "changri.phone.app", "function": "log_exception",
                       "line": 875, "message": text, "file": f, "extra": {}}


class MemoryErrors(unittest.TestCase):
    def setUp(self):
        init_db()
        set_config("error_report_url", "")
        errlog.clear()

    def test_detect(self):
        self.assertTrue(errlog.is_memory_error(TRACE))
        self.assertTrue(errlog.is_memory_error("", MemoryError()))
        self.assertFalse(errlog.is_memory_error(TRACE.replace("MemoryError", "ValueError: x")))
        self.assertFalse(errlog.is_memory_error("", ValueError("MemoryError")))

    def test_local_plain_text_once(self):
        for _ in range(3):
            errlog._loguru_sink(Msg("Exception on /p/me/precall/call/7 [GET]", _exc()))
        rows = errlog.read_all()
        self.assertEqual([r["kind"] for r in rows], ["config"])      # 不算「出错」，6 小时内只记一条
        self.assertEqual(rows[0]["reported"], 1)                      # 不发给作者
        self.assertEqual(rows[0]["source"], errlog.MEM_SOURCE)
        self.assertIn("怎么办", rows[0]["message"])
        self.assertNotIn("MemoryError", rows[0]["message"])           # 给装的人看的字里没有英文报错
        self.assertIn("MemoryError", rows[0]["trace"])                # 原文留着给作者排查

    def test_other_errors_still_reported(self):
        try:
            raise ValueError("boom")
        except ValueError as e:
            exc = type("X", (), {"type": ValueError, "value": e, "traceback": e.__traceback__})()
        errlog._loguru_sink(Msg("Exception on /p/me [GET]", exc))
        self.assertEqual([r["kind"] for r in errlog.read_all()], ["error"])


class OnThePhone(unittest.TestCase):
    """手机后台也要看得到（安卓 App 和 iPhone 的通知、首页「要你处理」、排查页都从 appstatus 来）。"""
    LOW, FINE = {"total": 2048, "avail": 100}, {"total": 2048, "avail": 900}

    def setUp(self):
        init_db()
        set_config("error_report_url", "")
        errlog.clear()

    def tight(self, ago, machine):
        now = time.time()
        errlog.clear()
        errlog.note_low_memory(now - ago)
        with mock.patch.object(meminfo, "machine", return_value=machine):
            return errlog.memory_tight(now)

    def test_when_it_counts(self):
        self.assertFalse(errlog.memory_tight())
        self.assertTrue(self.tight(60, self.FINE))                    # 刚记过：先算着
        self.assertFalse(self.tight(3600, self.FINE))                 # 松了
        self.assertTrue(self.tight(3600, self.LOW))
        self.assertTrue(self.tight(3600, {"total": 2048, "avail": 200}))   # 刚过线一点，不来回跳
        self.assertTrue(self.tight(3600, None))                       # 看不出来
        self.assertTrue(self.tight(6 * 3600 + 300, self.LOW))         # 两条之间不断
        self.assertFalse(self.tight(7 * 3600, self.LOW))

    def test_pushed_once_then_recovers(self):
        seen, now = {}, time.time()
        adminpush.notes(seen, appstatus.build(), now)
        errlog.note_low_memory()
        st = appstatus.build()
        self.assertEqual([i["key"] for i in st["issues"]], ["mem"])
        out = adminpush.notes(seen, st, now + 120)
        self.assertEqual(len(out), 1)
        self.assertIn("内存不够", out[0][0])
        self.assertEqual(adminpush.notes(seen, st, now + 7200), [])
        errlog.clear()
        self.assertIn("恢复了", adminpush.notes(seen, appstatus.build(), now + 7300)[0][0])

    def test_todo_and_fix_page(self):
        self.assertNotIn("mem", [t["key"] for t in mapp.todos([])])
        errlog.note_low_memory()
        appstatus.forget()
        t = next(t for t in mapp.todos([]) if t["key"] == "mem")
        self.assertEqual(t["act"], "fix")
        d = mapp.diagnose()
        self.assertFalse(d["ok"])
        self.assertIn("服务器内存不够", [s["title"] for s in d["steps"]])
        self.assertIn("无头模式", "".join(f["text"] for f in d["fix"]))
        appstatus.forget()


if __name__ == "__main__":
    unittest.main()
