"""每个群的两个开关开没开（core/grpperm.py）：从收发消息推出来；「不用 @ 也能回」页列出来、能试发；开季清单第 3 项自动打勾。"""
import asyncio
import os
import re
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
os.environ["CHANGRI_DB_PATH"] = str(Path(tempfile.mkdtemp()) / "grpperm.db")
os.environ["QQ_BOTS"] = "[]"
import changri.admin as admin_mod  # noqa: E402

os.environ.pop("ADMIN_PASSWORD", None)
os.environ.pop("FLASK_SECRET_KEY", None)
from changri.admin import checklist, create_app  # noqa: E402
from changri.core import grpperm, webusers  # noqa: E402
from changri.core.announce import set_announce  # noqa: E402
from changri.core.db import get_conn, init_db  # noqa: E402

NOAUTH = "主动消息失败, 无权限"


def token(client, path="/no-at"):
    return re.search(r'name="_csrf" value="([0-9a-f]+)"', client.get(path).get_data(as_text=True)).group(1)


def add_role(name, gid, real=""):
    with get_conn() as c:
        rid = c.execute("INSERT INTO roles(name, member_openid, created_ts) VALUES (?, ?, ?)", (name, "m-" + name, 1)).lastrowid
        c.execute("INSERT INTO role_groups(role_id, bot_id, group_openid, real_gid, kind, created_ts) VALUES (?, '', ?, ?, 'main', 1)",
                  (rid, gid, real))


class Base(unittest.TestCase):
    def setUp(self):
        init_db()
        with get_conn() as c:
            for t in ("role_groups", "roles", "config"):
                c.execute(f"DELETE FROM {t}")
        grpperm._mem.clear()


class Core(Base):
    def test_unknown_then_learned(self):
        self.assertEqual(grpperm.status("g1"), {"all": None, "push": None})
        grpperm.note_plain("g1")
        grpperm.note_push("g1", False, now=100)
        self.assertEqual(grpperm.status("g1"), {"all": True, "push": False})

    def test_latest_push_result_wins(self):
        grpperm.note_push("g1", False, now=100)
        grpperm.note_push("g1", True, now=200)
        self.assertTrue(grpperm.status("g1")["push"])
        grpperm.note_push("g1", False, now=300)          # 群主又关了
        self.assertFalse(grpperm.status("g1")["push"])

    def test_same_result_written_once_an_hour(self):
        now = time.time()
        self.assertTrue(grpperm.note_plain("g1", now=now))
        self.assertFalse(grpperm.note_plain("g1", now=now + 60))
        self.assertTrue(grpperm.note_plain("g1", now=now + grpperm.THROTTLE + 1))

    def test_groups_lists_announce_and_personal(self):
        set_announce("", "ann")
        add_role("小满", "g1", "123456")
        add_role("阿林", "g2")
        grpperm.note_plain("g1")
        grpperm.note_push("g1", True)
        rows = grpperm.groups()
        self.assertEqual([r["label"] for r in rows], ["公告群", "小满 的个人群（123456）", "阿林 的个人群"])
        self.assertTrue(rows[1]["ok"])
        self.assertFalse(rows[2]["ok"])

    def test_groups_lists_stage(self):
        """戏群以前不在表里（论坛、点歌、播报都发戏群，2026-12-02 补上）。"""
        from changri.core.entrance import set_stage
        set_announce("", "ann")
        set_stage("", "stage")
        rows = grpperm.groups()
        self.assertEqual([r["label"] for r in rows], ["公告群", "戏群"])
        set_stage("", "ann")                                  # 戏群和公告群设成了同一个群
        self.assertEqual([r["label"] for r in grpperm.groups()], ["公告群 / 戏群"])

    def test_probe_records_results(self):
        add_role("小满", "g1")
        add_role("阿林", "g2")
        add_role("小林", "g3")

        async def send(bot_id, gid, text):
            if gid == "g2":
                raise RuntimeError(NOAUTH)
            if gid == "g3":
                raise RuntimeError("机器人当前不在线")
            return "mid"
        self.assertEqual(asyncio.run(grpperm.probe(send, "", ["g1", "g2", "g3"])), (1, 1))
        self.assertTrue(grpperm.status("g1")["push"])
        self.assertFalse(grpperm.status("g2")["push"])
        self.assertIsNone(grpperm.status("g3")["push"])      # 别的原因没发出去：还是不知道


class Checklist(Base):
    def item(self):
        rows = checklist.items(lambda ep, **kw: "/" + ep)
        return next(x for x in rows if x["key"] == "bot_perm")

    def test_auto_ticks_when_all_groups_ok(self):
        add_role("小满", "g1")
        self.assertFalse(self.item()["done"])
        grpperm.note_plain("g1")
        grpperm.note_push("g1", True)
        it = self.item()
        self.assertTrue(it["done"])
        self.assertIn("都开好了", it["hint"])

    def test_hint_names_groups_without_push(self):
        add_role("小满", "g1")
        grpperm.note_push("g1", False)
        it = self.item()
        self.assertFalse(it["done"])
        self.assertIn("小满 的个人群", it["hint"])
        self.assertIn("主动发言", it["hint"])

    def test_manual_tick_still_works(self):
        add_role("小满", "g1")
        checklist.set_tick("bot_perm", True)
        self.assertTrue(self.item()["done"])


class Page(Base):
    def setUp(self):
        super().setUp()
        with get_conn() as c:
            c.execute("DELETE FROM web_users")
        admin_mod._fails.clear()
        self.c = create_app().test_client()
        webusers.create_user("boss", "longenough1", "owner")
        self.c.post("/login", data={"username": "boss", "password": "longenough1", "_csrf": token(self.c, "/login")})

    def test_page_lists_groups(self):
        add_role("小满", "g1")
        grpperm.note_push("g1", False)
        html = self.c.get("/no-at").get_data(as_text=True)
        self.assertIn("小满 的个人群", html)
        self.assertIn("没开", html)
        self.assertIn("试发一条", html)

    def test_probe_button(self):
        add_role("小满", "g1")
        add_role("阿林", "g2")
        grpperm.note_push("g1", True)
        sent = []

        def make_send():
            async def send(bot_id, gid, text):
                sent.append(gid)
                if gid == "g2":
                    raise RuntimeError(NOAUTH)
                return "mid"
            return send
        with mock.patch("changri.core.qqsend.make_send", make_send):
            r = self.c.post("/no-at/probe", data={"_csrf": token(self.c)}, follow_redirects=True)
        self.assertEqual(sent, ["g2"])                     # 已经确认开着的不再发
        html = r.get_data(as_text=True)
        self.assertIn("1 个还没开「主动发言」", html)
        self.assertFalse(grpperm.status("g2")["push"])

    def test_no_groups_yet(self):
        self.assertIn("还没有要查的群", self.c.get("/no-at").get_data(as_text=True))


if __name__ == "__main__":
    unittest.main()
