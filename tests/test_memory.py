"""内存：机器 / 进程内存读得出来，快用光时本机提醒，上报带内存，看门进程太大就重启（2026-12-19 几台 2G 的 Windows 内存用光）。"""
import os, sys, tempfile, unittest
from pathlib import Path
from unittest import mock
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
os.environ["QQ_BOTS"] = "[]"
os.environ["CHANGRI_DB_PATH"] = str(Path(tempfile.mkdtemp()) / "memw.db")
from changri.core import errlog, memwatch, usage  # noqa: E402
from changri.core.db import init_db, set_config  # noqa: E402
from changri.platform import meminfo, supervisor  # noqa: E402

TASKLIST = ('"System Idle Process","0","Services","0","8 K"\r\n'
            '"QQ.exe","1200","Console","1","512,000 K"\r\n'
            '"QQ.exe","1300","Console","1","300.000 K"\r\n'
            '"sealdice-core.exe","88","Console","1","81,920 K"\r\n'
            '"python.exe","%d","Console","1","204,800 K"\r\n' % os.getpid())


class MemInfo(unittest.TestCase):
    def test_reads_this_machine(self):
        if not sys.platform.startswith(("linux", "win")):
            self.skipTest("只在 Linux / Windows 上读")
        m = meminfo.machine()
        self.assertGreater(m["total"], 0)
        self.assertGreaterEqual(m["total"], m["avail"])
        self.assertGreater(meminfo.process(), 0)
        self.assertIsNone(meminfo.process(2 ** 22 + 7))          # 没有这个进程

    def test_tasklist_top(self):
        class R:
            stdout = TASKLIST.encode("ascii")
        with mock.patch.object(meminfo, "WIN", True), mock.patch.object(meminfo.subprocess, "run", return_value=R()):
            top = meminfo.top_processes(3)
        self.assertEqual(top, [("QQ", 792), ("长日bot", 200), ("海豹骰", 80)])     # 同名合起来、自己叫「长日bot」、认得的换名字


class LowMemory(unittest.TestCase):
    def setUp(self):
        init_db()
        set_config("error_report_url", "")
        errlog.clear()

    def test_is_low(self):
        self.assertFalse(memwatch.is_low(None))
        self.assertFalse(memwatch.is_low({"total": 2048, "avail": 600}))
        self.assertTrue(memwatch.is_low({"total": 2048, "avail": 100}))
        self.assertTrue(memwatch.is_low({"total": 16000, "avail": 700}))          # 不到 5%
        self.assertTrue(memwatch.is_low({"total": 2048, "avail": 600, "commit_avail": 200}))   # Windows 总额度快没了

    def test_warns_once_locally(self):
        with mock.patch.object(meminfo, "machine", return_value={"total": 2048, "avail": 90}), \
                mock.patch.object(meminfo, "top_processes", return_value=[("QQ", 900), ("长日bot", 180)]):
            self.assertTrue(memwatch.check_once())
            self.assertFalse(memwatch.check_once())                                # 6 小时内只提醒一次
            errlog.note_memory("MemoryError", "Traceback\nMemoryError")            # 已经提醒过，出错那条也不再记
        rows = errlog.read_all()
        self.assertEqual(len(rows), 1)
        self.assertEqual((rows[0]["kind"], rows[0]["reported"], rows[0]["source"]), ("config", 1, errlog.MEM_SOURCE))
        self.assertIn("只剩约 90MB（一共 2048MB）", rows[0]["message"])
        self.assertIn("QQ 900MB、长日bot 180MB", rows[0]["message"])
        self.assertIn("怎么办", rows[0]["message"])

    def test_fine_no_warning(self):
        with mock.patch.object(meminfo, "machine", return_value={"total": 4096, "avail": 2000}):
            self.assertFalse(memwatch.check_once())
        self.assertEqual(errlog.read_all(), [])


class Report(unittest.TestCase):
    def test_payload_has_memory(self):
        with mock.patch.object(meminfo, "machine", return_value={"total": 2048, "avail": 300, "commit_avail": 500}), \
                mock.patch.object(meminfo, "process", return_value=170):
            p = usage.payload(1, 1, 0)
        self.assertEqual((p["mem_total"], p["mem_avail"], p["mem_commit"], p["mem_rss"]), (2048, 300, 500, 170))
        with mock.patch.object(meminfo, "machine", return_value=None), mock.patch.object(meminfo, "process", return_value=None):
            self.assertNotIn("mem_total", usage.payload(1, 1, 0))


class Supervisor(unittest.TestCase):
    def test_restart_reason(self):
        self.assertEqual(supervisor.mem_restart_reason(None, 4), "")
        self.assertEqual(supervisor.mem_restart_reason(300, 4), "")              # 平时的样子
        self.assertEqual(supervisor.mem_restart_reason(900, 14), "")             # 大了，但白天不动
        self.assertIn("半夜", supervisor.mem_restart_reason(900, 4))
        self.assertIn("马上重启", supervisor.mem_restart_reason(1600, 14))


if __name__ == "__main__":
    unittest.main()
