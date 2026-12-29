"""完整备份必须同时保留原季度和新增季度各自的后台群。"""
import sqlite3
import tempfile
import unittest
from pathlib import Path

from changri.platform import backup


class SeasonBackupTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.data = Path(tmp.name) / "data"
        self.dest = Path(tmp.name) / "copy"
        self.bot = self.data / "bots" / "111111"
        self.original = self.bot / "changri.db"
        self.extra = self.bot / "seasons" / ("a" * 32) / "changri.db"
        for path, name in ((self.data / "changri.db", "全局"), (self.original, "春日"), (self.extra, "海边")):
            path.parent.mkdir(parents=True, exist_ok=True)
            conn = sqlite3.connect(path)
            self.addCleanup(conn.close)
            with conn:
                conn.execute("PRAGMA journal_mode=WAL")
                conn.execute("CREATE TABLE config(key TEXT PRIMARY KEY,value TEXT)")
                conn.execute("INSERT INTO config VALUES('backstage_group',?)", ("111111|" + name,))
            conn.close()

    def read_group(self, path):
        conn = sqlite3.connect(path)
        try:
            return conn.execute("SELECT value FROM config WHERE key='backstage_group'").fetchone()[0]
        finally:
            conn.close()

    def test_live_and_restore(self):
        conn = sqlite3.connect(self.extra)
        try:
            with conn:
                conn.execute("UPDATE config SET value='111111|海边新群'")
            backup.snapshot(self.dest, self.data)
        finally:
            conn.close()
        restored = self.data.parent / "restored"
        backup.restore(self.dest, restored)
        for path in backup.databases(self.data):
            self.assertEqual(self.read_group(restored / path.relative_to(self.data)), self.read_group(path))
        self.assertEqual(self.read_group(restored / self.extra.relative_to(self.data)), "111111|海边新群")

    def test_missing_or_bad_extra_cannot_overwrite_original(self):
        backup.snapshot(self.dest, self.data)
        conn = sqlite3.connect(self.original)
        with conn:
            conn.execute("UPDATE config SET value='111111|新后台'")
        conn.close()
        broken = self.dest / self.extra.relative_to(self.data)
        broken.unlink()
        for missing in (True, False):
            if not missing:
                broken.write_bytes(b"broken")
            with self.assertRaises((ValueError, sqlite3.DatabaseError)):
                backup.restore(self.dest, self.data)
            self.assertEqual(self.read_group(self.original), "111111|新后台")

    def test_legacy_restore_leaves_other_season_alone(self):
        target = self.dest / self.original.relative_to(self.data)
        target.parent.mkdir(parents=True)
        target.write_bytes(self.original.read_bytes())
        backup.restore(self.dest, self.data)
        self.assertEqual(self.read_group(self.original), "111111|春日")
        self.assertEqual(self.read_group(self.extra), "111111|海边")
