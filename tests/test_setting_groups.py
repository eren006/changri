"""设置框里项目多的卡片分组：一项都不能少，第一组打开，新加的设置不会被藏起来。"""
import os
import re
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
os.environ["QQ_BOTS"] = "[]"
os.environ["ADMIN_PASSWORD"] = ""
os.environ["CHANGRI_DB_PATH"] = str(Path(tempfile.mkdtemp()) / "x.db")

from changri.admin.common import FIELD_GROUPS, SECTIONS, SETTINGS, card_groups, group_fields  # noqa: E402
from changri.core import extensions as ext_core  # noqa: E402


class SettingGroups(unittest.TestCase):
    def fields(self, card):
        c = next(c for c in ext_core.CORE_CARDS + ext_core.OFFICIAL if c["id"] == card)
        return [{"key": k, "label": re.split("[（]", v[0])[0], "hint": ""} for g in card_groups(c) for k, v in dict(SECTIONS)[g].items()]

    def test_nothing_lost(self):
        for card in FIELD_GROUPS:
            fs = self.fields(card)
            out = group_fields(card, fs)
            self.assertEqual(sorted(f["key"] for f in fs), sorted(f["key"] for f in out), card)
            self.assertEqual([f["grp"] for f in out if f.get("grp")], [n for n, _ in FIELD_GROUPS[card]], card)

    def test_every_listed_key_exists(self):
        for card, plan in FIELD_GROUPS.items():
            for _, keys in plan:
                for k in keys:
                    self.assertTrue(any(s.startswith(k) for s in SETTINGS), k)

    def test_new_setting_stays_visible(self):
        out = group_fields("play", self.fields("play") + [{"key": "brand_new_thing", "label": "新东西", "hint": ""}])
        second = next(i for i, f in enumerate(out) if i and f.get("grp"))
        self.assertIn("brand_new_thing", [f["key"] for f in out[:second]])

    def test_other_cards_untouched(self):
        fs = self.fields("lovemail")
        self.assertIs(group_fields("lovemail", fs), fs)


if __name__ == "__main__":
    unittest.main()
