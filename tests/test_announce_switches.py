"""数量公告每一类的播报开关（作者 2026-12-18 要的）：筹备期只开关系线、进 D0 全开；关着的照样计数只是不发；
设置框里合成一格开关、能保存；筹备期礼物公开播报、短信公开掉落不发。"""
import os
import re
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
os.environ["CHANGRI_DB_PATH"] = str(Path(tempfile.mkdtemp()) / "as.db")
os.environ["QQ_BOTS"] = "[]"
import changri.admin as admin_mod  # noqa: E402

os.environ.pop("ADMIN_PASSWORD", None)
os.environ.pop("FLASK_SECRET_KEY", None)
from changri.admin import create_app  # noqa: E402
from changri.core import milestone, season, webusers  # noqa: E402
from changri.core.db import get_config, get_conn, init_db, set_config  # noqa: E402


def token(client, path="/login"):
    return re.search(r'name="_csrf" value="([0-9a-f]+)"', client.get(path).get_data(as_text=True)).group(1)


def on():
    return {k: milestone.announce_on(k) for k in milestone.KIND_KEYS}


class AnnounceSwitches(unittest.TestCase):
    def setUp(self):
        init_db()
        with get_conn() as c:
            for t in ("web_users", "config", "seasons", "roles"):
                c.execute(f"DELETE FROM {t}")
        admin_mod._fails.clear()

    def test_default_on_when_never_set(self):
        """老版本升上来、从没设过：跟以前一样全开。"""
        self.assertTrue(all(on().values()))

    def test_prep_only_relation_then_d0_all_on(self):
        season.book("测试季", "2026-12-20", "2026-12-30")
        ok, _ = season.start("测试季", now="2026-12-18")
        self.assertTrue(ok)
        self.assertEqual(season.phase("2026-12-18"), "prep")
        self.assertEqual({k for k, v in on().items() if v}, {"拉线"})
        season.enter_d0("2026-12-20", skip_tonight=False)
        self.assertTrue(all(on().values()))

    def test_start_on_start_date_goes_straight_to_all_on(self):
        season.book("测试季", "2026-12-18", "2026-12-30")
        season.start("测试季", now="2026-12-18")
        self.assertTrue(all(on().values()))

    def test_set_day_from_prep_turns_all_on(self):
        season.book("测试季", "2026-12-20", "2026-12-30")
        season.start("测试季", now="2026-12-18")
        season.set_day(1, now="2026-12-18")
        self.assertTrue(all(on().values()))

    def test_off_counts_but_does_not_announce(self):
        set_config("announce_frequency", "1")
        set_config("announce_on_sms", "0")
        milestone.reset()
        self.assertEqual(milestone.bump("短信"), "")
        self.assertEqual(milestone.counts().get("短信"), 1)
        self.assertEqual(milestone.take(), [])
        set_config("announce_on_sms", "1")                 # 中途打开：接着数
        self.assertIn("第2次", milestone.bump("短信"))
        self.assertIn("【第1次", milestone.bump("礼物"))

    def test_digest_skips_off_kinds(self):
        set_config("announce_on_sms", "0")
        text = milestone.digest_text()
        self.assertNotIn("短信", text)
        self.assertIn("约会", text)
        for k in milestone.KIND_KEYS:
            set_config(milestone.switch_key(k), "0")
        self.assertEqual(milestone.digest_text(), "")

    def test_settings_dialog_grid_and_save(self):
        c = create_app().test_client()
        webusers.create_user("boss", "longenough1", "owner")
        c.post("/login", data={"username": "boss", "password": "longenough1", "_csrf": token(c)})
        html = c.get("/extensions").get_data(as_text=True)
        self.assertIn("数量公告：哪些要播报", html)
        self.assertIn('name="announce_on_relation"', html)
        self.assertNotIn("数量公告播报：电话", html)        # 不再一项一行
        self.assertIn("还没有进行中的季度", html)
        # 设置框一起提交：只开短信，其余关
        form = {"_csrf": token(c, "/extensions")}
        data = list(form.items())
        for k in milestone.KIND_KEYS.values():
            if k == "sms":
                data.append((f"announce_on_{k}", "1"))
            data.append((f"announce_on_{k}", "0"))
        from werkzeug.datastructures import MultiDict
        r = c.post("/settings/基础", data=MultiDict(data))
        self.assertIn(r.status_code, (200, 302))
        self.assertEqual(get_config("announce_on_sms"), "1")
        self.assertEqual(get_config("announce_on_phone"), "0")


class PrepNoPublic(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        init_db()
        with get_conn() as c:
            for t in ("config", "seasons"):
                c.execute(f"DELETE FROM {t}")

    async def test_gift_and_letter_public_skip_in_prep(self):
        from changri.core import messaging, sendmsg
        set_config("gift_public_send", "1")
        set_config("gift_public_chance", "100")
        set_config("letter_public_send", "1")
        set_config("letter_public_chance", "100")
        season.book("测试季", "2099-12-20", "2099-12-30")
        season.start("测试季")
        self.assertEqual(season.phase(), "prep")
        sent = []

        async def send(*a, **k):
            sent.append(a)
            return True
        await messaging._maybe_broadcast({"id": 1}, send)
        await sendmsg._public_drop({"id": 1}, "甲", None, send)
        self.assertEqual(sent, [])


if __name__ == "__main__":
    unittest.main()
