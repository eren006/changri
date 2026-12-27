"""时间写在最后（约会 对方 地点 时间）：按钮填好接着写就能发；时间写在别处不照办，回一句排好的；地点叫 D1、D2 不当成天数；没写、写错、撞了时能把前面的放回输入框。"""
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
            "乙 咖啡厅 1400-1500": ("1400-1500", "咖啡厅", "乙", "", False), "乙 咖啡厅 14：00 ～ 15：00": ("14:00-15:00", "咖啡厅", "乙", "", False),
            "乙 1400-1500 咖啡厅": ("1400-1500", "咖啡厅", "乙", "", True), "咖啡厅 乙 1400-1500": ("1400-1500", "咖啡厅", "乙", "", False),
            "乙 /丙 咖啡厅 1400-1500": ("1400-1500", "咖啡厅", "乙/丙", "", False), "乙 丙 咖啡厅 1400-1500": ("1400-1500", "咖啡厅", "乙/丙", "", False),
            "乙 咖啡厅1400-1500": ("1400-1500", "咖啡厅", "乙", "", False), "乙 二楼 咖啡厅 1400-1500": ("1400-1500", "二楼 咖啡厅", "乙", "", False),
            "乙 咖啡厅": ("", "咖啡厅", "乙", "", False), "乙 1400-1500": ("1400-1500", "", "乙", "", False), "路人 咖啡厅 1400-1500": ("1400-1500", "咖啡厅", "路人", "", False),
            "乙 咖啡厅 2500-2600": ("2500-2600", "咖啡厅", "乙", "", False),
            "1400-1500 咖啡厅 乙": ("1400-1500", "咖啡厅", "乙", "", True), "1400-1500 咖啡厅 路人": ("1400-1500", "咖啡厅", "路人", "", True),
            "时间 地点 乙": ("", "", "乙", "", False), "路人": None, "1400-1500": None,
            # 地点就叫 D1
            "乙 D1 1400-1500": ("1400-1500", "D1", "乙", "", False), "乙 d2 1400-1500": ("1400-1500", "d2", "乙", "", False), "乙 D1": ("", "D1", "乙", "", False),
            "1400-1500 D1 乙": ("1400-1500", "D1", "乙", "", True), "D1 乙 1400-1500": ("1400-1500", "D1", "乙", "", True), "D1 1400-1500": None,
            # 另外还有地点：是多写的天数
            "乙 咖啡厅 D2 1400-1500": ("1400-1500", "咖啡厅", "乙", "D2", False), "乙 D2 咖啡厅 1400-1500": ("1400-1500", "咖啡厅", "乙", "D2", False),
            "D2 乙 咖啡厅 1400-1500": ("1400-1500", "咖啡厅", "乙", "D2", False), "D2 1400-1500 咖啡厅 乙": ("1400-1500", "咖啡厅", "乙", "D2", True),
        }.items():
            self.assertEqual(f("约会", text), want, text)
        self.assertEqual(f("电话", "乙1400-1500"), ("1400-1500", "", "乙", "", False))
        self.assertEqual(f("电话", "乙/丙"), ("", "", "乙/丙", "", False))
        self.assertEqual(f("电话", "乙 D2 1400-1500"), ("1400-1500", "", "乙", "D2", False))
        self.assertEqual(f("踩点", "大图书馆 1400-1500"), ("1400-1500", "大图书馆", "", "", False))
        self.assertEqual(f("踩点", "D1 1400-1500"), ("1400-1500", "D1", "", "", False))
        self.assertEqual(f("踩点", "1400-1500 D1"), ("1400-1500", "D1", "", "", True))
        with unittest.mock.patch("changri.core.datepick.is_preset", side_effect=lambda x: x == "D1 仓库"):      # 录过的地点名字里有空格
            self.assertEqual(f("约会", "乙 D1 仓库 1400-1500"), ("1400-1500", "D1 仓库", "乙", "", False))

    def test_wrong_order(self):
        """时间没写在最后、多写了天数：不开约会，回一句排好的，按钮填进输入框。"""
        for text, tip, cmd in (("约会 1400-1500 D1 乙", "时间放在最后", "约会 乙 D1 1400-1500"), ("约会 乙 1400-1500 咖啡厅", "时间放在最后", "约会 乙 咖啡厅 1400-1500"),
                               ("电话 1400-1500 乙", "时间放在最后", "电话 乙 1400-1500"), ("约会 乙 咖啡厅 D2 1400-1500", "只能约当天，不用写 D2", "约会 乙 咖啡厅 1400-1500"),
                               ("电话 D2 乙 1400-1500", "只能约当天，不用写 D2", "电话 乙 1400-1500")):
            with unittest.mock.patch("changri.core.rooms.create") as create:
                out, btns = self.one(text)
            create.assert_not_called()
            self.assertIn(tip, out, text)
            self.assertEqual(btns, [("填入输入框", cmd, False)], text)

    def test_place_named_d1(self):
        """地点叫 D1：照推荐的写法就能约成，地点存的是 D1，日子还是当天。"""
        with unittest.mock.patch("changri.core.rooms.create", return_value=(False, "停在这里", 0)) as create:
            self.one("约会 乙 D1 1400-1500")
        self.assertEqual(create.call_args[0][3:5], ("1400-1500", "D1"))

    def test_official(self):
        """管理员的官约、官电：天数只认写在最前面的，后面的 D1 是地点；时间只认最后。"""
        from changri.plugins.play import parse_official as f
        for text, place in (("D3 乙/丙 后山 1400-1500", "后山"), ("D3 后山 乙/丙 1400 - 1500", "后山"), ("D3 乙/丙 D1 1400-1500", "D1")):
            day, t, got, names = f(text)
            self.assertEqual((day, t, got, names), (3, "1400-1500", place, ["乙", "丙"]), text)
        self.assertEqual(f("乙/丙 1400-1500"), (None, "1400-1500", "", ["乙", "丙"]))
        self.assertEqual(f("乙/丙 无 1400-1500"), (None, "1400-1500", "", ["乙", "丙"]))
        self.assertEqual(f("D2 乙/丙 2000-2100", call=True), (2, "2000-2100", "", ["乙", "丙"]))
        for text in ("乙/丙 后山", "乙/丙 后山 2500-2600", "D3 1400-1500 后山 乙/丙", "乙/丙 后山 D3 1400-1500", "乙/丙 D3 1400-1500"):
            self.assertIsNone(f(text), text)
        with unittest.mock.patch("changri.core.datepick.is_preset", return_value=True):              # 录过的地点就叫 D3：不用问
            self.assertEqual(f("乙/丙 D3 1400-1500"), (None, "1400-1500", "D3", ["乙", "丙"]))

    def test_official_reply(self):
        with unittest.mock.patch("changri.plugins.play.launch._is_admin", return_value=True), unittest.mock.patch("changri.core.season.current_day", return_value=1):
            out, btns = self.one("发起官约 D3 1400-1500 后山 乙/丙")
            self.assertIn("时间要写在最后", out)
            self.assertEqual(btns, [("填入输入框", "发起官约 D3 乙/丙 后山 1400-1500", False)])
            out = self.one("发起官约 乙/丙 D3 1400-1500")[0]
            self.assertIn("发起官约 D3 乙/丙 1400-1500", out)
            self.assertIn("发起官约 D1 乙/丙 D3 1400-1500", out)
            out = self.one("发起官电 乙/丙 D3 1400-1500")[0]
            self.assertIn("发起官电 D3 乙/丙 1400-1500", out)
            self.assertNotIn("地点的名字，就", out)

    def test_missing_time(self):
        for text, fill in (("电话 乙", "电话 乙 "), ("约会 乙 咖啡厅", "约会 乙 咖啡厅 "), ("约会 乙 D1", "约会 乙 D1 ")):
            out, btns = self.one(text)
            self.assertIn("还差时间没写", out)
            self.assertEqual(btns, [("填入输入框", fill, False)])
        out, btns = self.one("约会 乙")
        self.assertIn("还差地点、时间", out)
        self.assertIn("D2", self.one("约会 乙 咖啡厅 D2 1400-1500")[0])

    def test_wrong_time_put_back(self):
        for text, fill in (("电话 乙 2500-2600", "电话 乙 "), ("约会 乙 咖啡厅 1400-1405", "约会 乙 咖啡厅 ")):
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
        for text, want in {
            "花园 想 2000 - 2100 看星星 1400 - 1500": ("1400-1500", "花园", "想 2000 - 2100 看星星", False),
            "花园 散步1400～1500": ("1400-1500", "花园", "散步", False), "D1 散步 1400-1500": ("1400-1500", "D1", "散步", False),
            "花园 第一行\n第二行 1400-1500": ("1400-1500", "花园", "第一行\n第二行", False),
            # 老写法：拆得出来，但不照办
            "花园 1400 - 1500 想 2000 - 2100 看星星": ("1400-1500", "花园", "想 2000 - 2100 看星星", True),
            "1400 - 1500 花园 想 2000 - 2100 看星星": ("1400-1500", "花园", "想 2000 - 2100 看星星", True),
            "1400-1500 花园 等到 2000-2100": ("1400-1500", "花园", "等到 2000-2100", True),
            # 没写全
            "花园 想 2000-2100 看星星": ("", "花园", "想 2000-2100 看星星", False), "花园 1400-1500": ("1400-1500", "花园", "", False),
            "1400-1500": ("1400-1500", "", "", False), "花园": ("", "花园", "", False), "时间 花园 散步": ("", "花园", "散步", False), "时间": ("", "", "", False),
        }.items():
            self.assertEqual(_split(text, me), want, text)
        for text, cmd in (("挂心愿 花园 1400-1500 散步 | 小雨", "挂心愿 花园 散步 1400-1500 | 小雨"), ("挂心愿 1400-1500 花园 散步", "挂心愿 花园 散步 1400-1500"),
                          ("挂心愿 花园 散步 | 小雨 1400-1500", "挂心愿 花园 散步 1400-1500 | 小雨")):
            with unittest.mock.patch("changri.core.wishes.post") as post:
                out, btns = self.one(text)
            post.assert_not_called()
            self.assertIn("还没挂上：时间要写在最后", out)
            self.assertEqual(btns, [("填入输入框", cmd, False)], text)
        for text, miss, fill in (("挂心愿 花园", "内容、时间", "挂心愿 花园 "), ("挂心愿 花园 散步", "时间", "挂心愿 花园 散步 "), ("挂心愿 花园 1400-1500", "内容", "挂心愿 花园 ")):
            out, btns = self.one(text)
            self.assertIn(f"还差{miss}没写", out)
            self.assertEqual(btns, [("填入输入框", fill, False)])
        with unittest.mock.patch("changri.core.season.phase", return_value="playing"):
            self.assertEqual(self.one("挂心愿 花园 散步 2500-2600")[1], [("重新写时间", "挂心愿 花园 散步 ", False)])
            self.assertEqual(self.one("挂心愿 花园 散步 2500-2600 | 小雨")[1], [("放回输入框", "挂心愿 花园 散步 2500-2600 | 小雨", False)])

    def test_wish_story_date(self):
        """故事历的日期也写在最后。"""
        from changri.plugins.wishes import _split
        me = roles.get_role_by_name("甲")["id"]
        with unittest.mock.patch("changri.core.datepick.timeish", side_effect=lambda x: x == "3月5日"):
            self.assertEqual(_split("花园 散步 3月5日", me), ("3月5日", "花园", "散步", False))
            self.assertEqual(_split("花园 3月5日 散步", me), ("3月5日", "花园", "散步", True))


for _n in [n for n in dir(Base) if n.startswith("test_")]:
    if _n not in vars(TimeLast):
        setattr(TimeLast, _n, None)
del Base

if __name__ == "__main__":
    unittest.main()
