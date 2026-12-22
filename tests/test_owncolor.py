"""后台外观「自选颜色」：挑什么颜色字都看得清；选了才生效；电脑网页和手机后台都跟着变。"""
import itertools
import os
import re
import tempfile
import unittest

os.environ["CHANGRI_DB_PATH"] = os.path.join(tempfile.mkdtemp(), "t.db")
os.environ["QQ_BOTS"] = "[]"
os.environ["ADMIN_PASSWORD"] = ""

from changri.admin import create_app, owncolor  # noqa: E402
from changri.core import webusers  # noqa: E402

PAGE = ("paper", "surface", "soft", "glow", "glow2")
RAIL = ("night", "rail-top", "rail-end")
RULES = [("ink", PAGE, 7), ("mute", PAGE, 4.5), ("dusk", PAGE, 4.5), ("ok", PAGE, 4.5), ("warn", PAGE, 4.5), ("bad", (*PAGE, "badbg"), 4.5), ("dusk-ink", ("dusk",), 4.5),
         ("night-ink", RAIL, 4.5), ("night-mute", RAIL, 4.5), ("rail-accent", RAIL, 3), ("field", ("paper", "surface"), 3), ("sun-on", ("sun",), 3)]


class OwnColor(unittest.TestCase):
    def test_any_color_readable(self):
        colors = [f"#{r:02x}{g:02x}{b:02x}" for r, g, b in itertools.product((0, 90, 170, 255), repeat=3)] + [c for _n, c in owncolor.SWATCHES]
        for c in colors:
            for mode, p in owncolor.palette(c).items():
                for fg, backs, need in RULES:
                    for bg in backs:
                        self.assertGreaterEqual(owncolor.contrast(p[fg], p[bg]), need, (c, mode, fg, bg))

    def test_parse(self):
        self.assertEqual(owncolor.parse("#FFC9B8"), "#ffc9b8")
        for bad in ("", None, "red", "#fff", "#ffc9b8;}</style>", "#12345g"):
            self.assertEqual(owncolor.parse(bad), "")

    def test_pages(self):
        app = create_app()
        webusers.create_user("boss", "longenough1", "owner")
        c = app.test_client()

        def csrf(path):
            return re.search(r'name="_csrf" value="([^"]+)"', c.get(path).get_data(as_text=True))[1]
        c.post("/login", data={"username": "boss", "password": "longenough1", "_csrf": csrf("/login")})
        html = c.get("/settings").get_data(as_text=True)
        self.assertIn('value="own"', html)
        self.assertNotIn('data-theme="own"', html)                     # 没选：一个字的样式都不多
        self.assertNotIn('data-theme="own"', c.get("/m").get_data(as_text=True))
        tok = csrf("/settings")
        r = c.post("/theme", data={"theme": "own", "_csrf": tok})        # 第一次选：带去挑颜色
        self.assertTrue(r.headers["Location"].endswith("/settings#look"))
        c.post("/theme", data={"theme": "own", "color": "#FFC9B8", "_csrf": tok})
        paper = owncolor.palette("#ffc9b8")["light"]["paper"]
        for path in ("/settings", "/m"):
            html = c.get(path).get_data(as_text=True)
            self.assertIn('data-theme="own" data-own="#ffc9b8"', html)
            self.assertIn(f"--paper:{paper}!important", html)
        c.post("/theme", data={"theme": "own", "color": "x</style>", "_csrf": tok})        # 乱填的不收，留着上一次的
        self.assertIn('data-own="#ffc9b8"', c.get("/settings").get_data(as_text=True))
        self.assertIn("--paper:", c.get("/theme/own.css?c=%23000000").get_data(as_text=True))


if __name__ == "__main__":
    unittest.main()
