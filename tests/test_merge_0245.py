"""0.24.5 两份改动合在一起：查群改成只读短连接以后，「没有默认季度」的规矩照旧。"""
import os
import tempfile
import unittest

os.environ["CHANGRI_DB_PATH"] = os.path.join(tempfile.mkdtemp(), "changri.db")

from changri.core import db  # noqa: E402


class Merged(unittest.TestCase):
    def test_stage_warning_keeps_season_name(self):
        """心动信掉落没地方发的提醒，好几个季度时也要带季度名。"""
        from unittest.mock import patch
        from changri.core import season
        db.init_db()
        db.set_config("lovemail_expose", "1")
        with patch("changri.core.seasonstaff.suffix", return_value=" 海边"):
            hit = [w for w in season.stage_warnings() if "心动信掉落" in w]
        self.assertEqual(len(hit), 1)
        self.assertIn("「设为戏群 海边」", hit[0])
        self.assertNotIn("心动信掉落", "".join(season.stage_warnings(include_drop=False)))


if __name__ == "__main__":
    unittest.main()
