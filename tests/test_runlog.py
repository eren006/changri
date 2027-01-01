"""运行记录（core/runlog.py）：只留该留的行、号码和密钥在本机先抹掉、关了就不传、作者要了才传。监控后台那边见 test_console_runlog.py。"""
import io
import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
os.environ.setdefault("CHANGRI_DB_PATH", str(Path(tempfile.mkdtemp()) / "runlog.db"))

from changri.core import runlog, usage  # noqa: E402
from changri.core.db import get_config, init_db, set_config  # noqa: E402

init_db()


class Clean(unittest.TestCase):
    def test_masks(self):
        t = runlog.clean("群 987654321 里 QQ 1234567890 发了，openid=ABCDEF0123456789ABCDEF0123456789 激活码 K7MZ2QH9PA "
                         "AppSecret: s3cr3tvalue12 路径 C:\\Users\\小明\\changri\\a.py /home/bob/x")
        for bad in ("987654321", "1234567890", "ABCDEF0123456789ABCDEF01234", "K7MZ2QH9PA", "s3cr3tvalue12", "小明", "bob"):
            self.assertNotIn(bad, t)
        self.assertIn("…4321", t)
        self.assertIn("…7890", t)
        self.assertIn("~", t)
        self.assertIn("_get_authorization_header", runlog.clean("in _get_authorization_header_value_long_name"))
        self.assertLessEqual(len(runlog.clean("字" * 1000)), runlog.LINE_MAX + 1)

    def test_keep(self):
        self.assertFalse(runlog.keep("apscheduler.executors.default", 20, "Running job _runlog_check"))
        self.assertTrue(runlog.keep("apscheduler.executors.default", 40, "Error in _runlog_check"))
        self.assertTrue(runlog.keep("changri.plugins.forum", 20, "论坛新帖播报发到公告群"))
        self.assertTrue(runlog.keep("apscheduler.executors.default", 20, 'Running job "x"'))
        self.assertTrue(runlog.keep("nonebot", 40, "Failed to handle event"))          # 报错谁写的都留
        self.assertFalse(runlog.keep("nonebot", 20, "Event GROUP_AT_MESSAGE_CREATE: 今晚约会吗"))   # 消息原文
        self.assertFalse(runlog.keep("nonebot", 25, "Received message 你好"))
        self.assertTrue(runlog.keep("nonebot", 20, "Event will be handled by Matcher(type='message', module=changri.plugins.play)"))
        self.assertFalse(runlog.keep("someext.plugin", 20, "玩家说了什么"))               # 扩展的普通记录不留

    def test_trace_tail(self):
        runlog._buf.clear()
        runlog.add(time.time(), "ERROR", "changri.core.x", "出错了", "\n".join(f"line {i}" for i in range(30)))
        rows = runlog.lines()
        self.assertEqual(len(rows), 1 + runlog.TRACE_TAIL)
        self.assertIn("line 29", rows[-1])


class _Resp(io.BytesIO):
    status = 200

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class Send(unittest.TestCase):
    def setUp(self):
        set_config("usage_report", "1")
        set_config("runlog_share", "1")
        runlog._last_send[0] = 0
        runlog._buf.clear()
        runlog.add(time.time(), "INFO", "changri.plugins.forum", "播报发到群 123456789")

    def test_quick_check_and_upload_share_guards(self):
        task = runlog.RequestCheck()
        calls = []
        def endpoint(req, timeout):
            calls.append((req.full_url, json.loads(req.data)))
            return _Resp(b'{"ok":true,"want_log":true,"asked":123}')
        with mock.patch("changri.core.updater.offline", return_value=False), \
                mock.patch("urllib.request.urlopen", side_effect=endpoint):
            task.tick()
            self.assertEqual(calls[0], (runlog.DEFAULT_URL + "?check=1", {"install": usage.install_id()}))
            self.assertEqual(calls[1][0], runlog.DEFAULT_URL)
            self.assertNotIn("123456789", str(calls[1]))
            task.tick()
            self.assertEqual(len(calls), 3)
            self.assertTrue(calls[-1][1]["waiting"])
            runlog._last_send[0] = 0
            with runlog._send_lock:
                task.tick()
                self.assertFalse(runlog.send("installer")[0])
            self.assertEqual(len(calls), 4)

    def test_check_revocation_offline_and_timeout(self):
        task = runlog.RequestCheck()
        with mock.patch("urllib.request.urlopen") as url, \
                mock.patch("changri.core.updater.offline", return_value=True) as offline:
            task.tick()
            offline.return_value = False
            for key in ("usage_report", "runlog_share"):
                set_config(key, "0")
                task.tick()
                set_config(key, "1")
            url.assert_not_called()
            url.side_effect = TimeoutError()
            task.tick()
            task.tick()
            self.assertEqual(url.call_count, 1)
            self.assertEqual(task.delay, 60)
            task.next_try = 0
            def revoke(req, timeout):
                set_config("runlog_share", "0")
                return _Resp(b'{"ok":true,"want_log":true,"asked":123}')
            url.side_effect = revoke
            task.tick()
            self.assertEqual(url.call_count, 2)
            self.assertEqual(task.delay, 30)

    def test_upload_retries_only_when_still_requested(self):
        task = runlog.RequestCheck()
        with mock.patch("changri.core.updater.offline", return_value=False), \
                mock.patch("urllib.request.urlopen", side_effect=[
                    _Resp(b'{"ok":true,"want_log":true,"asked":123}'), TimeoutError(),
                    _Resp(b'{"ok":true,"want_log":false}'),
                    _Resp(b'{"ok":true,"want_log":true}')]) as url:
            task.tick()
            self.assertEqual(task.failed, 123)
            task.tick()
            self.assertEqual(json.loads(url.call_args.args[0].data)["failed"], 123)
            task.tick()
            self.assertEqual(url.call_count, 4)
            self.assertIsNone(task.failed)

    def test_backoff_then_retry(self):
        task = runlog.RequestCheck()
        wanted = b'{"ok":true,"want_log":true,"asked":123}'
        with mock.patch("changri.core.updater.offline", return_value=False), \
                mock.patch("urllib.request.urlopen", side_effect=[
                    _Resp(wanted), TimeoutError(), _Resp(wanted), _Resp(wanted), _Resp(b'{"ok":true}')]) as url:
            task.tick()
            task.tick()
            self.assertEqual(url.call_count, 3)
            task.retry_upload = 0
            task.tick()
            self.assertEqual(url.call_count, 5)
            self.assertIsNone(task.failed)
            self.assertGreater(runlog._last_send[0], 0)

    def test_send_and_gap(self):
        got = []
        with mock.patch("urllib.request.urlopen", side_effect=lambda req, timeout: got.append(json.loads(req.data)) or _Resp(b"{}")):
            ok, msg = runlog.send("installer")
            self.assertTrue(ok, msg)
            self.assertFalse(runlog.send("installer")[0])                       # 10 分钟内不再传
        self.assertEqual(got[0]["by"], "installer")
        self.assertNotIn("123456789", json.dumps(got[0], ensure_ascii=False))
        self.assertTrue(get_config("runlog_sent_at"))

    def test_off(self):
        for k in ("runlog_share", "usage_report"):
            set_config(k, "0")
            with mock.patch("urllib.request.urlopen") as u:
                self.assertFalse(runlog.send()[0])
                u.assert_not_called()
            set_config(k, "1")

    def test_ping_reply_asks(self):
        with mock.patch.object(runlog, "send_later") as sl:
            usage._note_reply(_Resp(json.dumps({"ok": True, "want_log": True}).encode()))
            sl.assert_called_once()
            set_config("runlog_share", "0")
            usage._note_reply(_Resp(json.dumps({"ok": True, "want_log": True}).encode()))
            sl.assert_called_once()                                             # 关着：作者要也不传


if __name__ == "__main__":
    unittest.main()
