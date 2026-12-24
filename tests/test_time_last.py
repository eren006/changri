"""时间写在最后（约会 对方 地点 时间）：按钮填好接着写就能发；老写法照样认；没写、写错、撞了时能把前面的放回输入框。"""
import unittest
import unittest.mock

import test_buttons as tb
from changri.core import datepick, roles
from changri.core.db import get_conn, set_config

Base = next(c for n, c in vars(tb).items() if isinstance(c, type) and issubclass(c, unittest.TestCase) and "test_date_picker_card" in vars(c))


class TimeLast(Base):
    def one(self, text):
        return self.say(text, member="M1", group="G1")[0]

    def test_split(self):
        f = datepick.split_args
        for text, want in {
            "乙 咖啡厅 1400-1500": ("1400-1500", "咖啡厅", "乙"), "乙 咖啡厅 14：00 ～ 15：00": ("14:00-15:00", "咖啡厅", "乙"),
            "乙 1400-1500 咖啡厅": ("1400-1500", "咖啡厅", "乙"), "咖啡厅 乙 1400-1500": ("1400-1500", "咖啡厅", "乙"),
            "乙 /丙 咖啡厅 1400-1500": ("1400-1500", "咖啡厅", "乙/丙"), "乙 丙 咖啡厅 1400-1500": ("1400-1500", "咖啡厅", "乙/丙"),
            "乙 咖啡厅1400-1500": ("1400-1500", "咖啡厅", "乙"), "乙 二楼 咖啡厅 1400-1500": ("1400-1500", "二楼 咖啡厅", "乙"),
            "乙 咖啡厅": ("", "咖啡厅", "乙"), "乙 1400-1500": ("1400-1500", "", "乙"), "路人 咖啡厅 1400-1500": ("1400-1500", "咖啡厅", "路人"),
            "乙 咖啡厅 2500-2600": ("2500-2600", "咖啡厅", "乙"), "乙 咖啡厅 D2 1400-1500": ("D2", "咖啡厅", "乙"),
            "1400-1500 咖啡厅 乙": None, "时间 地点 乙": None, "D2 1400-1500 咖啡厅 乙": None, "路人": None,
        }.items():
            self.assertEqual(f("约会", text), want, text)
        self.assertEqual(f("电话", "乙1400-1500"), ("1400-1500", "", "乙"))
        self.assertEqual(f("电话", "乙/丙"), ("", "", "乙/丙"))
        self.assertEqual(f("踩点", "大图书馆 1400-1500"), ("1400-1500", "大图书馆", ""))

    def test_official(self):
        """管理员的官约、官电也是时间在最后；以前的写法照样认。"""
        from changri.plugins.play import parse_official as f
        for text in ("D3 乙/丙 后山 1400-1500", "乙/丙 后山 D3 1400-1500", "D3 1400-1500 后山 乙/丙", "D3 后山 乙/丙 1400 - 1500"):
            day, t, place, names = f(text)
            self.assertEqual((day, t.replace(":", ""), place, names), (3, "1400-1500", "后山", ["乙", "丙"]), text)
        self.assertEqual(f("乙/丙 1400-1500"), (None, "1400-1500", "", ["乙", "丙"]))
        self.assertEqual(f("乙/丙 无 1400-1500"), (None, "1400-1500", "", ["乙", "丙"]))
        self.assertEqual(f("D2 乙/丙 2000-2100", call=True), (2, "2000-2100", "", ["乙", "丙"]))
        self.assertIsNone(f("乙/丙 后山"))
        self.assertIsNone(f("乙/丙 后山 2500-2600"))

    def test_missing_time(self):
        for text, fill in (("电话 乙", "电话 乙 "), ("约会 乙 咖啡厅", "约会 乙 咖啡厅 ")):
            out, btns = self.one(text)
            self.assertIn("还差时间没写", out)
            self.assertEqual(btns, [("填入输入框", fill, False)])
        out, btns = self.one("约会 乙")
        self.assertIn("还差地点、时间", out)
        self.assertIn("D2", self.one("约会 乙 咖啡厅 D2 1400-1500")[0])

    def test_wrong_time_put_back(self):
        for text, fill in (("电话 乙 2500-2600", "电话 乙 "), ("约会 乙 咖啡厅 1400-1405", "约会 乙 咖啡厅 "), ("约会 时间 地点 乙", "约会 乙 ")):
            with unittest.mock.patch("changri.core.season.phase", return_value="playing"):
                out, btns = self.one(text)
            self.assertIn("❌", out)
            self.assertEqual(btns, [("重新写时间", fill, False)], text)

    def test_place_card_keeps_time(self):
        from changri.core import rpg
        with get_conn() as c:
            c.execute("DELETE FROM rpg_place_keys"); c.execute("DELETE FROM rpg_places")
        set_config("ext:places", "1"); rpg.save_place("花园")
        try:
            self.assertIn(("花园", "约会 乙 花园 1400-1500", False), self.one("约会 乙 1400-1500")[1])
        finally:
            set_config("ext:places", "0")

    def test_wish(self):
        import nonebot
        set_config("ext:wishes", "1")
        if "changri.plugins.wishes" not in {p.module_name for p in nonebot.get_loaded_plugins()}:
            nonebot.load_plugin("changri.plugins.wishes")
        from changri.plugins.wishes import _split
        me = roles.get_role_by_name("甲")["id"]
        want = ("1400-1500", "花园", "想 2000 - 2100 看星星")
        self.assertEqual(_split("花园 1400 - 1500 想 2000 - 2100 看星星", me), want)
        self.assertEqual(_split("1400 - 1500 花园 想 2000 - 2100 看星星", me), want)
        out, btns = self.one("挂心愿 花园")
        self.assertIn("还差时间、内容", out)
        self.assertEqual(btns, [("填入输入框", "挂心愿 花园 ", False)])
        with unittest.mock.patch("changri.core.season.phase", return_value="playing"):
            self.assertEqual(self.one("挂心愿 花园 2500-2600 散步")[1], [("放回输入框", "挂心愿 花园 2500-2600 散步", False)])


for _n in [n for n in dir(Base) if n.startswith("test_")]:
    if _n not in vars(TimeLast):
        setattr(TimeLast, _n, None)
del Base

if __name__ == "__main__":
    unittest.main()
