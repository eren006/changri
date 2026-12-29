import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
os.environ["QQ_BOTS"] = "[]"
from changri.core import db, rooms


class ExpiryLoad(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path = Path(tmp.name) / "changri.db"
        state = patch.multiple(db, DB_PATH=path, LEGACY_SINGLE=True)
        state.start()
        self.addCleanup(state.stop)
        db.init_db()
        with db.get_conn() as c:
            c.execute("INSERT INTO rooms(kind,status,created_ts) VALUES('约会','open',100)")

    def test_setting_changes_and_boundaries(self):
        end = 100 + 24 * 3600
        for enabled in ("0", "1", "0"):
            db.set_config("room_expire_enabled", enabled)
            with patch.object(db, "_connect", wraps=db._connect) as opens:
                self.assertEqual(len(rooms.expiring_soon(end)), int(enabled))
                self.assertEqual(len(rooms.expired(end+1)), int(enabled))
                self.assertEqual(opens.call_count, 2)
        db.set_config("room_expire_enabled", "1")
        db.set_config("room_expire_hours", "bad")
        db.set_config("room_expire_warn_hours", "bad")
        self.assertEqual(rooms.expiry_warnings(end-4*3600), (4, []))
        self.assertEqual(len(rooms.expiring_soon(end-4*3600+1)), 1)
        self.assertFalse(rooms.expired(end))
        db.set_config("room_expire_warn_hours", "0")
        self.assertFalse(rooms.expiring_soon(end))
        self.assertTrue(rooms.expired(end+1))
        db.set_config("room_expire_hours", "0")
        self.assertFalse(rooms.expired(end+1))
