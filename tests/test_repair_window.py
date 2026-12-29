import json
import sqlite3
import threading
import unittest
from unittest.mock import patch
from flask import Flask
from test_updater import UpdaterTests as U, RT_OLD, updater, layout
from changri.core import repair, updateguard


class RepairWindow(unittest.TestCase):
    setUp = U.setUp
    sign = U.sign
    release = U.release

    def tearDown(self, cls=U):
        repair.release()
        cls.tearDown(self)

    def prepare(self):
        self.release(files={"RUNTIME":RT_OLD,"changri/VERSION":"0.2.0","changri/__init__.py":"","changri/core/repair.py":""})
        p = self.pub/"latest.json"
        m = json.loads(p.read_text())
        reason = "修复短信"
        m["repair"] = dict(reason=reason, signature=self.sign(updater.repair_message(
            m["version"],RT_OLD,m["app"]["sha256"],reason)))
        p.write_text(json.dumps(m))
        self.bot = self.data/"bots/123456/changri.db"
        with sqlite3.connect(self.bot) as c:
            c.execute("INSERT INTO seasons VALUES('running')")
        return repair.ticket(updater.check(),updateguard.review(self.data))

    def test_manual_only(self):
        token = self.prepare()
        with self.assertRaises(updateguard.SeasonBusy):
            updater.update_now(self.data)
        with self.assertRaises(updateguard.SeasonBusy):
            updater.update_now(self.data,extra={"auto":True},confirm=token)
        with self.assertRaises(updater.UpdateError):
            updater.update_now(self.data,confirm="wrong")
        with sqlite3.connect(self.bot) as c:
            c.executescript("UPDATE seasons SET status='ended'; INSERT INTO config VALUES('season_wiped','0');")
        with self.assertRaises(updater.UpdateError):
            updater.update_now(self.data,confirm=token)
        self.assertEqual(layout.read_current(),"0.1.0")

    def test_locked_then_restore(self):
        token = self.prepare()
        self.assertTrue(repair.enter())
        threading.Timer(.1,repair.leave).start()
        updater.update_now(self.data,confirm=token)
        self.assertFalse(repair.enter())
        with self.assertRaises(sqlite3.OperationalError), sqlite3.connect(self.bot,timeout=0) as c:
            c.execute("UPDATE t SET v='late'")
        repair.release()
        self.assertTrue(repair.arm(self.data))
        pending = updater.read_pending(self.data)
        repair.compare(self.data,pending)
        with sqlite3.connect(self.bot) as c:
            c.execute("UPDATE t SET v='changed'")
        with self.assertRaises(updater.UpdateError):
            repair.compare(self.data,pending)
        updater.rollback_now(self.data)
        self.assertEqual(layout.read_current(),"0.1.0")
        with sqlite3.connect(self.bot) as c:
            self.assertEqual(c.execute("SELECT v FROM t").fetchone(),("before",))
        rescue = next((self.data/"backups").glob("rescue_*"))
        with sqlite3.connect(rescue/"bots/123456/changri.db") as c:
            self.assertEqual(c.execute("SELECT v FROM t").fetchone(),("changed",))

    def test_wait_and_web(self):
        app = Flask(__name__)
        repair.web(app,"/health")
        app.add_url_rule("/health","ok",lambda:"ok")
        app.add_url_rule("/write","write",lambda:"ok",methods=["POST"])
        self.assertTrue(repair.enter())
        with self.assertRaises(updater.UpdateError):
            repair.freeze(0)
        repair.leave()
        repair.freeze()
        client = app.test_client()
        self.assertEqual(client.post("/write").status_code,503)
        self.assertEqual(client.get("/health").status_code,200)
        repair.release()
        self.assertEqual(client.post("/write").status_code,200)

    def test_incomplete_restore_never_reopens(self):
        token = self.prepare()
        updater.update_now(self.data,confirm=token)
        repair.release()
        with sqlite3.connect(self.bot) as c:
            c.execute("UPDATE t SET v='not restored'")
        with patch("changri.platform.backup.restore"), self.assertRaises(updater.UpdateError):
            updater.rollback_now(self.data)
        self.assertTrue(updater.read_pending(self.data)["restoring"])
        with self.assertRaises(updater.UpdateError):
            repair.arm(self.data)
        self.assertEqual(layout.read_current(),"0.2.0")
        updater.rollback_now(self.data)
        self.assertEqual(layout.read_current(),"0.1.0")
        self.assertIsNone(updater.read_pending(self.data))

    def test_backup_changed(self):
        token = self.prepare()
        out = updater.update_now(self.data,confirm=token)
        repair.release()
        from pathlib import Path
        (Path(out["backup"])/"bots/123456/changri.db").unlink()
        with self.assertRaises(updater.UpdateError):
            updater.rollback_now(self.data)
        self.assertEqual(layout.read_current(),"0.2.0")
        self.assertTrue(updater.read_pending(self.data))

del U
