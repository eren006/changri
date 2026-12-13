"""播报的「一句话」组合设置（作者 2026-12-13 要的）：礼物播报、短信掉落、心动信曝光各一句，概率、发到哪、送 / 收人实名还是匿名都在句子里改；
送礼人 / 寄信人 / 落款也能匿名。"""
import asyncio
import os
import re
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
os.environ["CHANGRI_DB_PATH"] = str(Path(tempfile.mkdtemp()) / "sentence.db")
os.environ["QQ_BOTS"] = "[]"
os.environ["ADMIN_PASSWORD"] = ""

from changri.admin import common, create_app, quick  # noqa: E402
from changri.core import messaging, roles, webusers  # noqa: E402
from changri.core.db import get_config, get_conn, init_db, set_config  # noqa: E402


def reset():
    init_db()
    with get_conn() as c:
        for t in ("messages", "role_groups", "roles", "config", "web_users", "public_feed"):
            c.execute(f"DELETE FROM {t}")


class Sentence(unittest.TestCase):
    def setUp(self):
        reset()
        webusers.create_user("boss", "longenough1", "owner")
        self.c = create_app().test_client()
        self.c.post("/login", data={"username": "boss", "password": "longenough1", "_csrf": self.tok("/login")})

    def tok(self, p):
        return re.search(r'name="_csrf" value="([^"]+)"', self.c.get(p).get_data(as_text=True)).group(1)

    def test_combine(self):
        fs = [common.field_view(k, *common.SETTINGS[k], common.SETTINGS[k][1]) for k in
              ("gift_daily_limit", "gift_public_send", "gift_public_target", "gift_public_chance", "gift_hide_sender", "gift_hide_receiver")]
        out = common.combine_sentences(fs)
        self.assertEqual([f["key"] for f in out], ["gift_daily_limit", "gift_public_send"])          # 句子里的几项不再单独一行
        s = out[1]
        self.assertEqual(s["kind"], "sentence"); self.assertEqual(s["label"], "礼物公开播报")
        subs = [p["key"] for p in s["parts"] if not isinstance(p, str)]
        self.assertEqual(subs, ["gift_public_chance", "gift_public_target", "gift_hide_sender", "gift_hide_receiver"])
        self.assertEqual(dict(s["parts"][5]["options"]), {"0": "实名", "1": "匿名"})
        self.assertEqual(common.sentence_text("gift_public_send"), "礼物送到后，有 50% 的概率播报到 戏群，送礼人 实名，收礼人 实名")

    def test_settings_page_and_save(self):
        page = self.c.get("/extensions").get_data(as_text=True)
        for k in ("gift_public_chance", "gift_hide_sender", "letter_hide_receiver"):
            self.assertIn(f'class="inl" id="{k}"', page)                                     # 都在句子里
        self.assertIn('name="pick" value="gift_public_send"', page)                            # 整句的☆
        self.assertNotIn('name="pick" value="gift_hide_receiver"', page)                        # 句子里的不单独加星
        self.c.post("/settings/礼物", data={"_csrf": self.tok("/extensions"), "_was": "{}", "gift_public_send": "1",
                                          "gift_public_chance": "30", "gift_public_target": "announce", "gift_hide_sender": "1", "gift_hide_receiver": "0"})
        self.assertEqual([get_config(k) for k in ("gift_public_send", "gift_public_chance", "gift_public_target", "gift_hide_sender")], ["1", "30", "announce", "1"])
        self.assertIn("有 30% 的概率播报到 公告群，送礼人 匿名", common.sentence_text("gift_public_send"))

    def test_star_whole_sentence(self):
        """整句加星就是总开关加进快速开关。"""
        uid = next(iter(get_conn().execute("SELECT id FROM web_users")))[0]
        self.assertTrue(quick.set_mine(uid, "gift_public_send", True))
        self.assertIn("gift_public_send", quick.mine(uid))

    def test_gift_sender_anonymous(self):
        roles.create_role("甲", "B1", "P0", "M0"); roles.create_role("乙", "B1", "P1", "M1")
        a, b = roles.get_role_by_name("甲"), roles.get_role_by_name("乙")
        set_config("announce_group", "B1|ANN"); set_config("gift_public_target", "announce")
        set_config("gift_public_send", "1"); set_config("gift_public_chance", "100"); set_config("gift_hide_sender", "1")
        sent = []

        async def send(bot, grp, text):
            sent.append((grp, text)); return "id"
        mid = messaging.queue_message("gift", a["id"], b["id"], "玫瑰", "", "")
        self.assertTrue(asyncio.run(messaging.deliver(mid, send)))
        line = [t for g, t in sent if g == "ANN"][0]
        self.assertIn("有人 送出了一份礼物「玫瑰」给 乙", line); self.assertNotIn("甲", line)


if __name__ == "__main__":
    unittest.main()
