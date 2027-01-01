"""硬盘快满提前提醒、满了不当成出错报给作者（2026-12-29 一台 Windows 装机硬盘满了，一分多钟存不进东西）。"""
import os
import sqlite3
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

os.environ["QQ_BOTS"] = "[]"
os.environ["ADMIN_PASSWORD"] = ""
os.environ["CHANGRI_DB_PATH"] = str(Path(tempfile.mkdtemp()) / "disk.db")
import nonebot  # noqa: E402

nonebot.init(qq_bots=[], log_level="ERROR")
from changri.admin import create_app  # noqa: E402
from changri.core import adminpush, appstatus, diskwatch, errlog, mapp  # noqa: E402
from changri.core.db import get_global_conn, init_db, set_config  # noqa: E402

OK, LOW, FULL = ({"total": 100_000, "free": f} for f in (50_000, 1500, 10))


def disk(d):
    return mock.patch.object(diskwatch, "space", return_value=d)


def raised(e):
    try:
        raise e
    except type(e) as x:
        return type("X", (), {"type": type(x), "value": x, "traceback": x.__traceback__})()


class Msg:
    def __init__(self, text, exc=None, no=40):
        self.record = {"level": type("L", (), {"no": no})(), "exception": exc, "name": "changri.core.db", "function": "f", "line": 1,
                       "message": text, "file": type("F", (), {"path": "/x/changri/core/db.py"})(), "extra": {}}


class Base(unittest.TestCase):
    def setUp(self):
        init_db()
        set_config("error_report_url", "")
        errlog.clear()
        appstatus.forget()
        diskwatch._last = ""
        self.addCleanup(appstatus.forget)


class Level(Base):
    def test_reads_real_disk(self):
        d = diskwatch.usage_of(tempfile.gettempdir())
        self.assertGreater(d["total"], 0)
        self.assertIsNone(diskwatch.usage_of("/没有/这个地方"))

    def test_lines(self):
        self.assertEqual([diskwatch.level(d) for d in (None, OK, LOW, FULL)], ["", "", "low", "full"])
        self.assertEqual(diskwatch.level({"total": 10_000, "free": 1500}), "")            # 小硬盘按十分之一算
        self.assertEqual(diskwatch.level({"total": 100_000, "free": 2500}), "")
        self.assertEqual(diskwatch.level({"total": 100_000, "free": 2500}, "low"), "low")  # 刚腾出一点，不来回跳
        self.assertEqual(diskwatch.level({"total": 100_000, "free": 4000}, "low"), "")
        self.assertEqual(diskwatch.level({"total": 100_000, "free": 400}, "full"), "full")


class Log(Base):
    def test_early_warning_once(self):
        with disk(OK):
            self.assertFalse(diskwatch.check_once())
        with disk(LOW):
            self.assertTrue(diskwatch.check_once())
            self.assertFalse(diskwatch.check_once())
        with disk(FULL):
            self.assertTrue(diskwatch.check_once())            # 从快满到真满再说一次
        rows = errlog.read_all()
        self.assertEqual([(r["kind"], r["reported"]) for r in rows], [("config", 1)] * 2)
        self.assertIn("只剩 1.5GB", rows[0]["message"])
        for r in rows:
            self.assertLess(len(r["message"]), 600)            # 没被截断
        self.assertIn("补录", rows[1]["message"])

    def test_errors_not_reported(self):
        with disk(FULL):
            errlog._loguru_sink(Msg("Job failed", raised(sqlite3.OperationalError("disk I/O error"))))
            errlog._loguru_sink(Msg("[房间] 记录到场出错：database or disk is full", no=30))
            errlog._loguru_sink(Msg("x", raised(OSError(28, "No space left on device"))))
        rows = errlog.read_all()
        self.assertEqual([(r["kind"], r["source"]) for r in rows], [("config", "硬盘满了")])
        self.assertNotIn("disk", rows[0]["message"])
        self.assertIn("disk I/O error", rows[0]["trace"])

    def test_io_error_with_space_is_reported(self):
        with disk(OK):
            errlog._loguru_sink(Msg("Job failed", raised(sqlite3.OperationalError("disk I/O error"))))
        self.assertEqual([r["kind"] for r in errlog.read_all()], ["error"])

    def test_full_for_a_moment(self):
        with disk(LOW):
            errlog._loguru_sink(Msg("Job failed", raised(sqlite3.OperationalError("database or disk is full"))))
        self.assertIn("刚才满过", errlog.read_all()[0]["message"])

    def test_log_survives_full_disk(self):
        errlog.record("error", "a", "旧的")
        with mock.patch.object(Path, "write_text", side_effect=OSError(28, "No space left on device")):
            errlog.record("error", "b", "新的")
        self.assertEqual([r["message"] for r in errlog.read_all()], ["旧的"])


class Shown(Base):
    def test_phone(self):
        with disk(LOW):
            self.assertEqual([(i["key"], i["level"]) for i in appstatus.build()["issues"]], [("disk", "warn")])
            t = next(t for t in mapp.todos([]) if t["key"] == "disk")
            self.assertEqual(t["act"], "fix")
            d = mapp.diagnose()
            self.assertIn("硬盘快满了", [s["title"] for s in d["steps"]])
            self.assertEqual(d["note"], "")
        appstatus.forget()
        with disk(FULL):
            self.assertEqual([(i["key"], i["level"]) for i in appstatus.build()["issues"]], [("diskfull", "bad")])
            self.assertIn("记不下来", mapp.diagnose()["note"])

    def test_push_not_repeated_when_seen_cannot_be_saved(self):
        with get_global_conn() as c:
            cols = [r["name"] for r in c.execute("PRAGMA table_info(web_users)") if r["notnull"] and r["dflt_value"] is None and not r["pk"]]
            uid = c.execute(f"INSERT INTO web_users({','.join(cols)}) VALUES({','.join('?' * len(cols))})", ["1"] * len(cols)).lastrowid
            c.execute("UPDATE web_users SET role='owner' WHERE id=?", (uid,))
            c.execute("INSERT INTO app_push(user_id, ver, endpoint, p256dh, auth, name, seen, created_ts) SELECT id, session_ver, 'e', 'p', 'a', 'n', '{\"started\": true}', 1 FROM web_users WHERE id=?", (uid,))
            c.execute("CREATE TRIGGER full BEFORE UPDATE ON app_push BEGIN SELECT no_such(); END")
        sent, now = [], time.time()
        with disk(FULL), mock.patch.object(adminpush, "post", side_effect=lambda r, text, *a: sent.append(text)):
            adminpush.tick(now)
            adminpush.tick(now + 120)
            self.assertEqual(len(sent), 1)
            with get_global_conn() as c:
                c.execute("DROP TRIGGER full")
            adminpush.tick(now + 240)
        self.assertEqual(len(sent), 1)
        self.assertEqual(adminpush._unsaved, {})
        with get_global_conn() as c:
            self.assertIn("diskfull", c.execute("SELECT seen FROM app_push").fetchone()[0])
            c.execute("DELETE FROM app_push")
            c.execute("DELETE FROM web_users")

    def test_overview(self):
        app = create_app()
        with app.test_request_context("/"):
            from changri.admin import common
            with disk(LOW):
                t = common._dashboard()["todo"][0]
            self.assertEqual((t[0], t[2]), ("warn", ""))
            self.assertIn("只剩 1.5GB", t[3])
            with disk(OK):
                diskwatch._last = ""
                self.assertFalse([t for t in common._dashboard()["todo"] if "盘" in t[1]])


if __name__ == "__main__":
    unittest.main()
