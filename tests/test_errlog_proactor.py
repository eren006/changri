"""Windows Proactor 关连接时的 WinError 10054（_call_connection_lost）：不进报错日志，窗口里降成调试信息；别的异常照记。"""
import logging, os, sys, tempfile, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
os.environ["QQ_BOTS"] = "[]"
os.environ["CHANGRI_DB_PATH"] = str(Path(tempfile.mkdtemp()) / "pr.db")
from changri.core import errlog  # noqa: E402
from changri.core.db import init_db  # noqa: E402

MSG = "Exception in callback _ProactorBasePipeTransport._call_connection_lost(None)\nhandle: <Handle _ProactorBasePipeTransport._call_connection_lost(None)>"


def _exc(e):
    try:
        raise e
    except BaseException as x:  # noqa: BLE001
        return type(x), x, x.__traceback__


class Msg:
    def __init__(self, text, exc_info=None):
        exc = type("E", (), {"type": exc_info[0], "value": exc_info[1], "traceback": exc_info[2]})() if exc_info else None
        self.record = {"level": type("L", (), {"no": 40})(), "exception": exc, "name": "asyncio", "function": "default_exception_handler",
                       "line": 1833, "message": text, "extra": {}}


class Proactor(unittest.TestCase):
    def setUp(self):
        init_db()
        errlog.clear()

    def test_connreset_dropped(self):
        errlog._loguru_sink(Msg(MSG, _exc(ConnectionResetError(10054, "远程主机强迫关闭了一个现有的连接。"))))
        errlog._loguru_sink(Msg(MSG, _exc(ConnectionAbortedError(10053, "aborted"))))
        self.assertEqual(errlog.read_all(), [])

    def test_websockets_invalid_state_dropped(self):
        # websockets 在 Windows 上连接断开时 connection_lost 被叫两次：InvalidStateError: invalid state（11-19 线上报过）
        import asyncio
        errlog._loguru_sink(Msg(MSG, _exc(asyncio.InvalidStateError("invalid state"))))
        trace = ('Traceback (most recent call last):\n  File "proactor_events.py", line 158, in _call_connection_lost\n'
                 '  File "websockets/asyncio/connection.py", line 1042, in connection_lost\n'
                 'asyncio.exceptions.InvalidStateError: invalid state\n')
        self.assertTrue(errlog.is_proactor_noise(MSG, trace))                     # 旧格式只有 trace 文本也认
        self.assertEqual(errlog.read_all(), [])

    def test_invalid_state_elsewhere_kept(self):
        import asyncio
        errlog._loguru_sink(Msg("Exception in callback foo()", _exc(asyncio.InvalidStateError("invalid state"))))
        self.assertEqual(len(errlog.read_all()), 1)                              # 不在关连接那里：照记

    def test_other_errors_kept(self):
        errlog._loguru_sink(Msg(MSG, _exc(ValueError("真出错了"))))                         # 同一个位置但不是断连
        errlog._loguru_sink(Msg("Exception in callback foo()", _exc(ConnectionResetError())))   # 断连：短暂的毛病，也不记（errlog.is_transient）
        rows = errlog.read_all()
        self.assertEqual(len(rows), 1)                                                          # 只留下「真出错了」那条
        self.assertIn("ValueError", rows[0]["trace"])

    def test_accept_side_winerror_dropped(self):
        # 接连接时对方已经走了：WinError 64，有时只露出 OSError(22, ..., None, 64)；10054 的其他报法也认
        errlog._loguru_sink(Msg("Task exception was never retrieved\nOSError(22, '指定的网络名不再可用。', None, 64, None)"))
        errlog._loguru_sink(Msg("Error on reading from the event loop self pipe\nConnectionResetError: [WinError 10054] 远程主机强迫关闭了一个现有的连接。"))
        self.assertEqual(errlog.read_all(), [])

    def test_accept_failed_kept(self):
        # 「Accept failed on a socket」是监听被关了、端口从此不接人，不是噪音（作者 2026-12-18）
        errlog._loguru_sink(Msg("Accept failed on a socket\nOSError: [WinError 64] 指定的网络名不再可用。"))
        self.assertEqual(len(errlog.read_all()), 1)

    def test_winerror_from_own_code_kept(self):
        m = Msg("连 QQ 时出错：[WinError 64] 指定的网络名不再可用。")
        m.record.update(name="changri.core.qqsend", function="send")       # 不是 asyncio 自己报的：照记
        errlog._loguru_sink(m)
        self.assertEqual(len(errlog.read_all()), 1)

    def test_bridge_downgrades(self):
        seen = []
        from loguru import logger
        hid = logger.add(lambda m: seen.append(m.record["level"].name), level=0)
        try:
            rec = logging.LogRecord("asyncio", logging.ERROR, __file__, 1, MSG, None, _exc(ConnectionResetError(10054, "x")))
            errlog._StdBridge().emit(rec)
        finally:
            logger.remove(hid)
        self.assertEqual(seen, ["DEBUG"])


if __name__ == "__main__":
    unittest.main()
