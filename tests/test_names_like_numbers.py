"""名字长得像数量、天数的东西（作者 2026-12-26 让查的）：叫「新年 2024」的池子、「药水 2」的道具、「3D眼镜」，不能被拆成数量。"""
import unittest
import unittest.mock

import test_buttons as tb
from changri.core import datepick, longterm
from changri.core.db import set_config
from changri.core.textutil import split_count

Base = next(c for n, c in vars(tb).items() if isinstance(c, type) and issubclass(c, unittest.TestCase) and "test_date_picker_card" in vars(c))


class NamesLikeNumbers(Base):
    def one(self, text):
        return self.say(text, member="M1", group="G1")[0]

    def test_split_count(self):
        have = {"药水 2", "新年 2024", "7"}.__contains__
        for text, want in {"药水 2": ("药水 2", 1), "药水 2 3": ("药水 2", 3), "药水 3": ("药水", 3), "药水": ("药水", 1), "药水  ×３": ("药水", 3),
                           "7": ("7", 1), "7 2": ("7", 2), "8": ("8", 1), "": ("", 1), "新年 2024": ("新年 2024", 1)}.items():
            self.assertEqual(split_count(text, have), want, text)

    def test_rpg_commands(self):
        import nonebot
        if "changri.plugins.rpg" not in {p.module_name for p in nonebot.get_loaded_plugins()}:
            nonebot.load_plugin("changri.plugins.rpg")
        from changri.core import rpg
        for n in ("药水", "药水 2"):
            if not rpg.find_item(n):
                self.assertTrue(rpg.save_item("", n, "item", "", "", -1, True)[0])
        with unittest.mock.patch("changri.core.rpg.use_item", return_value=(True, "好")) as use:
            self.one("使用 药水 2"); self.assertEqual(use.call_args[0][1:], ("药水 2", 1))
            self.one("使用 药水 3"); self.assertEqual(use.call_args[0][1:], ("药水", 3))
        with unittest.mock.patch("changri.core.rpg.give", return_value=(False, "停")) as give:
            self.one("赠送道具 乙 药水 2"); self.assertEqual(give.call_args[0][2:], ("药水 2", 1))
            self.one("赠送道具 乙 药水 2 5"); self.assertEqual(give.call_args[0][2:], ("药水 2", 5))

    def test_draw_pool(self):
        import nonebot
        if "changri.plugins.gacha" not in {p.module_name for p in nonebot.get_loaded_plugins()}:
            nonebot.load_plugin("changri.plugins.gacha")
        set_config("ext:gacha", "1")
        self.addCleanup(set_config, "ext:gacha", "0")
        find = lambda k: ({"id": 1}, "") if k in ("新年 2024", "1") else (None, "没有")      # noqa: E731
        with unittest.mock.patch("changri.core.gacha.find_pool", side_effect=find), \
                unittest.mock.patch("changri.core.gacha.draw_more", return_value=(False, "停", {})) as draw:
            for text, want in (("抽取 新年 2024", ("新年 2024", 1)), ("抽取 新年 2024 3", ("新年 2024", 3)), ("抽取 1", ("1", 1)), ("抽取 5", ("", 5)), ("抽取", ("", 1))):
                self.one(text)
                self.assertEqual(draw.call_args[0][1:], want, text)

    def test_adjust_name_starting_with_digit(self):
        f = longterm.parse_adjust
        self.assertEqual(f("3D眼镜+1 苹果+2金币+5"), [("3D眼镜", "+", 1), ("苹果", "+", 2), ("金币", "+", 5)])
        self.assertEqual(f("HP-10 金币=50"), [("HP", "-", 10), ("金币", "=", 50)])

    def test_place_named_like_role(self):
        self.assertEqual(datepick.split_args("约会", "乙 丙 1400-1500")[1:3], ("", "乙/丙"))
        with unittest.mock.patch("changri.core.datepick.is_preset", side_effect=lambda x: x == "丙"):
            self.assertEqual(datepick.split_args("约会", "乙 丙 1400-1500")[1:3], ("丙", "乙"))


for _n in [n for n in dir(Base) if n.startswith("test_")]:
    if _n not in vars(NamesLikeNumbers):
        setattr(NamesLikeNumbers, _n, None)
del Base

if __name__ == "__main__":
    unittest.main()
