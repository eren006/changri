"""关机时调度器取消正在跑的定时任务（Error running job xxx + CancelledError）：不进报错日志；别的定时任务出错照记。"""
import asyncio, logging, os, sys, tempfile, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
os.environ["QQ_BOTS"] = "[]"
os.environ["CHANGRI_DB_PATH"] = str(Path(tempfile.mkdtemp()) / "cancel.db")
from changri.core import errlog  # noqa: E402
from changri.core.db import init_db  # noqa: E402

MSG = "Error running job sighting_tick"


def _exc(e):
    try:
        raise e
    except BaseException as x:  # noqa: BLE001
        return type(x), x, x.__traceback__


class Msg:
    def __init__(self, text, exc_info=None, src="apscheduler.executors.default:_run_job_error:103"):
        exc = type("E", (), {"type": exc_info[0], "value": exc_info[1], "traceback": exc_info[2]})() if exc_info else None
        self.record = {"level": type("L", (), {"no": 40})(), "exception": exc, "name": "apscheduler.executors.default",
                       "function": "_run_job_error", "line": 103, "message": text, "extra": {"std_src": src}}


class ShutdownCancel(unittest.TestCase):
    def setUp(self):
        init_db()
        errlog.clear()

    def test_cancel_dropped(self):
        errlog._loguru_sink(Msg(MSG, _exc(asyncio.CancelledError())))
        self.assertEqual(errlog.read_all(), [])

    def test_trace_text_only(self):
        trace = "Traceback (most recent call last):\n  File \"x\", line 35, in callback\n    events = f.result()\nasyncio.exceptions.CancelledError\n"
        self.assertTrue(errlog.is_shutdown_cancel("apscheduler.executors.default:_run_job_error:103", trace))
        self.assertTrue(errlog.is_shutdown_cancel("apscheduler.executors.default", "CancelledError"))

    def test_real_job_error_kept(self):
        errlog._loguru_sink(Msg(MSG, _exc(ValueError("坏了"))))
        self.assertEqual(len(errlog.read_all()), 1)

    def test_cancel_elsewhere_kept(self):
        # 不是调度器报的取消（长日bot 自己的代码）照记
        errlog._loguru_sink(Msg("出错了", _exc(asyncio.CancelledError()), src="changri.plugins.x:f:1"))
        self.assertEqual(len(errlog.read_all()), 1)

    def test_bridge_quiet(self):
        seen = []
        from loguru import logger
        hid = logger.add(lambda m: seen.append(m.record["level"].name), level="DEBUG")
        try:
            rec = logging.LogRecord("apscheduler.executors.default", logging.ERROR, __file__, 103, MSG, None,
                                    _exc(asyncio.CancelledError()))
            errlog._StdBridge().emit(rec)
        finally:
            logger.remove(hid)
        self.assertEqual(seen, ["DEBUG"])


if __name__ == "__main__":
    unittest.main()
