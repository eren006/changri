"""「手机码」的图文卡片：只有 https 才发；封面公开、不含玩家信息；卡片发不出去不影响文字。"""
import asyncio
import io
import os
import tempfile
import unittest
from types import SimpleNamespace

os.environ["CHANGRI_DB_PATH"] = os.path.join(tempfile.mkdtemp(), "t.db")
os.environ.setdefault("QQ_BOTS", "[]")

from PIL import Image  # noqa: E402

from changri.core import phonecard, qqsend  # noqa: E402
from changri.core.db import get_conn, init_db, set_config  # noqa: E402
from changri.phone.app import create_phone_app  # noqa: E402


class Card(unittest.TestCase):
    def setUp(self):
        init_db()
        with get_conn() as c:
            c.execute("DELETE FROM config")

    def test_body(self):
        self.assertIsNone(phonecard.body("甲", "https://a.b/p", "X"))                  # 默认关
        set_config("phone_card", "1")
        c = phonecard.body("甲", "https://1.2.3.4:6092/p", "ABCD1234", "长季")["content"]
        self.assertEqual((c["url"], c["pic_url"]), ("https://1.2.3.4:6092/p#code=ABCD1234", "https://1.2.3.4:6092/p/card.png"))
        self.assertNotIn("ABCD1234", c["title"] + c["description"])
        self.assertIsNone(phonecard.body("甲", "http://1.2.3.4:5092/p", "X"))
        self.assertIsNone(phonecard.body("甲", "", "X"))
        set_config("phone_card", "0")
        self.assertIsNone(phonecard.body("甲", "https://a.b/p", "X"))

    def test_cover_is_public(self):
        set_config("phone_enabled", "1")
        r = create_phone_app("k" * 32).test_client().get("/p/card.png")
        self.assertEqual((r.status_code, r.mimetype), (200, "image/png"))
        self.assertEqual(Image.open(io.BytesIO(r.data)).size, (400, 400))

    def test_reply_card_shares_sequence(self):
        seen = []

        class Base:
            def joinpath(self, *p):
                return "https://api.test/" + "/".join(p)

        async def req(r):
            seen.append(r)
        bot = SimpleNamespace(adapter=SimpleNamespace(get_api_base=lambda: Base()), _request=req)
        ev = SimpleNamespace(id="m1", group_openid="G", _reply_seq=1)
        asyncio.run(qqsend.reply_card(bot, ev, {"type": "tuwen"}))
        self.assertEqual(ev._reply_seq, 2)
        self.assertEqual(seen[0].json, {"msg_type": 8, "card": {"type": "tuwen"}, "msg_id": "m1", "msg_seq": 2})


if __name__ == "__main__":
    unittest.main()
