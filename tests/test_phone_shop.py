"""小手机商城（RPG → 商城）：玩家购买、余额不够；管理员手机上架、改价、下架（跟后台、群里「商城」同一份）。"""
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
os.environ.setdefault("CHANGRI_DB_PATH", str(Path(tempfile.mkdtemp()) / "psh.db"))

from changri.core import phonecodes, phoneshare, roles, rpg  # noqa: E402
from changri.core.db import get_conn, init_db, set_config  # noqa: E402
from changri.phone import app as phone_app  # noqa: E402
from changri.phone.app import create_phone_app  # noqa: E402


class PhoneShop(unittest.TestCase):
    def setUp(self):
        init_db()
        with get_conn() as c:
            for t in ("rpg_shop", "rpg_inventory", "rpg_items", "phone_share_links", "phone_codes", "roles", "config"):
                c.execute(f"DELETE FROM {t}")
        set_config("phone_enabled", "1"); set_config("ext:rpg", "1")
        roles.create_role("甲", "B1", "P0", "M0")
        self.a = roles.get_role_by_name("甲")
        rpg.save_item("", "金币", kind="currency"); rpg.save_item("", "玫瑰", description="一支红玫瑰")
        self.gold, self.rose = rpg.find_item("金币"), rpg.find_item("玫瑰")
        rpg.adjust(self.a["id"], "金币", 10)
        self.assertTrue(rpg.set_listing("玫瑰", 4, "金币")[0])
        phone_app._fails.clear()
        self.app = create_phone_app("k" * 32)
        self.c = self.client()
        self.c.post("/p", data={"code": phonecodes.code_for_role(self.a["id"]), "_csrf": "tok"})

    def client(self):
        c = self.app.test_client(); c.get("/p")
        with c.session_transaction() as s:
            s["csrf"] = "tok"
        return c

    def test_player_buys(self):
        html = self.c.get("/p/me/char?view=shop").get_data(as_text=True)
        self.assertIn("玫瑰", html); self.assertIn("我有 10 金币", html)
        self.assertIn('href="/p/me/char?view=shop"', html)
        r = self.c.post("/p/me/char/buy", data={"item": self.rose["code"], "n": "2", "price": "4", "currency": self.gold["code"], "_csrf": "tok"}, follow_redirects=True).get_data(as_text=True)
        self.assertIn("✅ 获得「玫瑰」×2，花费 8金币", r)
        self.assertIn("我有 2 金币", r); self.assertIn(">不够</button>", r)
        r = self.c.post("/p/me/char/buy", data={"item": self.rose["code"], "n": "1", "price": "4", "currency": self.gold["code"], "_csrf": "tok"}, follow_redirects=True).get_data(as_text=True)
        self.assertIn("「金币」只有 2 件", r)
        rpg.adjust(self.a["id"], "金币", 50); rpg.set_listing("玫瑰", 9, "金币")       # 页面停在旧价：不扣钱
        r = self.c.post("/p/me/char/buy", data={"item": self.rose["code"], "n": "1", "price": "4", "currency": self.gold["code"], "_csrf": "tok"}, follow_redirects=True).get_data(as_text=True)
        self.assertIn("价格刚刚改过", r); self.assertIn("我有 52 金币", r)
        friend = self.client()
        friend.get(f"/p/s/{phoneshare.reset(self.a['id'])}"); friend.post("/p/fan/join", data={"name": "小姨", "_csrf": "tok"})
        r = friend.post("/p/me/char/buy", data={"item": self.rose["code"], "n": "1", "price": "4", "currency": self.gold["code"], "_csrf": "tok"}, follow_redirects=True).get_data(as_text=True)
        self.assertIn("亲友只读", r)

    def test_admin_manages(self):
        self.assertEqual(self.client().get("/p/admin/shop").status_code, 404)           # 没有管理员登录
        adm = self.client()
        set_config("phone_admin:t0k", str(int(time.time()) + 60))
        adm.get("/p/admin/enter/t0k")
        self.assertIn("上架、下架、改价格", adm.get("/p/admin").get_data(as_text=True))
        html = adm.get("/p/admin/shop").get_data(as_text=True)
        self.assertIn("玫瑰", html)
        with adm.session_transaction() as s:
            s["csrf"] = "tok"
        adm.post("/p/admin/shop/save", data={"item": self.rose["code"], "price": "7", "currency": self.gold["code"], "_csrf": "tok"})
        self.assertEqual(rpg.listings()[0]["price"], 7)
        r = adm.post("/p/admin/shop/save", data={"item": self.rose["code"], "price": "0", "currency": self.gold["code"], "_csrf": "tok"}, follow_redirects=True).get_data(as_text=True)
        self.assertIn("价格要大于 0", r)
        rpg.save_item("", "怀表")
        html = adm.get("/p/admin/shop").get_data(as_text=True)
        self.assertIn(">怀表</option>", html)
        adm.post("/p/admin/shop/off", data={"item": self.rose["code"], "_csrf": "tok"})
        self.assertEqual(rpg.listings(), [])


if __name__ == "__main__":
    unittest.main()
