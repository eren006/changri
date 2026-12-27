"""功能关掉、后台那一页跟着藏起来以后，留下的东西不能再影响玩家（管理员已经找不到地方处理了）。"""
import asyncio
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
os.environ["CHANGRI_DB_PATH"] = str(Path(tempfile.mkdtemp()) / "hidden.db")
os.environ["QQ_BOTS"] = "[]"
os.environ["ADMIN_PASSWORD"] = ""

from changri.core import deadlines, extensions, outage, qqpool, rooms, wishes  # noqa: E402
from changri.core.db import get_config, get_conn, init_db, set_config  # noqa: E402


def setup_data():
    init_db()
    with get_conn() as c:
        for t in ("wishes", "room_members", "rooms", "qq_links", "roles", "config"):
            c.execute(f"DELETE FROM {t}")
        return [c.execute("INSERT INTO roles(name,member_openid,created_ts) VALUES(?,?,1)", (n, f"M{n}")).lastrowid for n in ("甲", "乙")]


class WishesOff(unittest.TestCase):
    def test_open_wish_does_not_block_when_card_off(self):
        """挂着的心愿：功能关了，玩家撤不了、后台也没有心愿页，就不能再占 TA 的时间和名额；打开以后照旧算。"""
        a, _ = setup_data()
        set_config("date_open_cap", "1")
        with get_conn() as c:
            c.execute("INSERT INTO wishes(poster_id,day,start_hm,end_hm,place,content,status,created_ts) VALUES(?,3,'20:00','21:00','海边','看海','open',?)", (a, int(time.time())))
        for on in (True, False, True):
            with self.subTest(on=on):
                extensions.set_enabled("wishes", on)
                self.assertEqual(bool(rooms.conflict(a, 3, "20:00", "21:00")), on)
                self.assertEqual(rooms.open_date_count(a), int(on))
                self.assertEqual(bool(rooms.date_cap_hit(a)), on)
                self.assertEqual(bool(rooms._busy_spans(a, 3)), on)
        self.assertEqual(len(wishes.list_open(a)), 1)                      # 只是不算，没有删


class DeadlineOff(unittest.TestCase):
    def test_no_broadcast_when_hidden(self):
        """「公知、二表与关系线」或「公知开关」关着：到了截止时间不往公告群播「发查看公知」。"""
        setup_data()
        sent = []

        async def send(*a):
            sent.append(a)
        deadlines.set("gongzhi", "2000-01-01 00:00")
        tick = lambda: asyncio.run(deadlines.tick(send, ("B", "G")))
        extensions.set_enabled("relations", False)
        self.assertFalse(tick())
        extensions.set_enabled("relations", True)
        set_config("gongzhi_enabled", "0")
        self.assertFalse(tick())
        self.assertEqual(sent, [])
        set_config("gongzhi_enabled", "1")
        self.assertTrue(tick())
        self.assertEqual(len(sent), 1)


class OutageLinkDeleted(unittest.TestCase):
    def test_deleted_link_ends_outage(self):
        """掉线的小号被管理员删掉：不会再「恢复」，掉线状态要自己收尾，自动打开的小手机关回去。"""
        import nonebot
        try:
            nonebot.get_driver()
        except ValueError:
            nonebot.init()
        nonebot.load_plugin("nonebot_plugin_apscheduler")
        from changri.plugins import qqwatch
        from changri.core import phoneserver
        setup_data()
        keep, _ = qqpool.add_link("甲号", "ws://127.0.0.1:1")
        gone, _ = qqpool.add_link("乙号", "ws://127.0.0.1:2")
        told, noted = [], []

        async def tell(text_for):
            told.append(text_for(0))
            return 1

        async def note(text):
            noted.append(text)
        saved = qqwatch._tell_players, qqwatch._notify, phoneserver.start
        qqwatch._tell_players, qqwatch._notify, phoneserver.start = tell, note, lambda *a: ""
        try:
            outage.start(gone)
            self.assertEqual(get_config("phone_enabled"), "1")
            self.assertEqual(outage.gone_links(), [])
            self.assertEqual(qqpool.delete_link("", gone), "")
            self.assertEqual(outage.gone_links(), [gone])
            for lid in outage.gone_links():
                asyncio.run(qqwatch._fallback_off(lid, outage.GONE_TEXT))
            self.assertFalse(outage.active())
            self.assertEqual(get_config("phone_enabled"), "0")
            self.assertEqual(told, [outage.GONE_TEXT])
            outage.start(keep)                                             # 还在的号照旧等恢复
            self.assertEqual(outage.gone_links(), [])
        finally:
            qqwatch._tell_players, qqwatch._notify, phoneserver.start = saved


class WordsPage(unittest.TestCase):
    def test_words_editable_without_phone(self):
        """违禁词：群里的短信也查，小手机关着时后台要能看、能加、能停用、能恢复；涉及未成年的词不能停用。"""
        import re
        from changri.admin import create_app
        from changri.core import phonegate, webusers
        setup_data()
        extensions.set_enabled("phone", False)
        with get_conn() as c:
            c.execute("DELETE FROM web_users")
        webusers.create_user("boss", "longenough1", "owner")
        c = create_app().test_client()
        tok = lambda p: re.search(r'name="_csrf" value="([^"]+)"', c.get(p).get_data(as_text=True)).group(1)
        c.post("/login", data={"username": "boss", "password": "longenough1", "_csrf": tok("/login")})
        post = lambda url, **d: c.post(url, data={**d, "_csrf": tok("/words")}, follow_redirects=True).get_data(as_text=True)
        self.assertIn("words_page", [x["id"] for g in c.get("/m/all").get_json()["groups"] for x in g["items"]])
        self.assertIn("加了 1 个", post("/words/add", words="香蕉"))
        self.assertTrue(phonegate.blocked_hit("甲", "短信", "吃香蕉吗"))
        post("/words/set", word="香蕉", on="0")
        self.assertIsNone(phonegate.blocked_hit("甲", "短信", "吃香蕉吗"))
        w = next(x for x in phonegate.word_lists()["on"] if x not in phonegate.LOCKED)
        post("/words/set", word=w, on="0")
        self.assertIn(w, phonegate.word_lists()["off"])
        post("/words/set", word=w, on="1")
        self.assertIn(w, phonegate.word_lists()["on"])
        self.assertIn("不能停用", post("/words/set", word="萝莉", on="0"))
        self.assertIn("萝莉", phonegate.word_lists()["on"])

        # 关系线、心动信关着：总览不再给点开就打不开的链接，也不催没人能处理的关系线
        from unittest import mock
        from changri.core import relations
        late = [{"a_name": "甲", "b_name": "乙", "waiting_on": "乙", "hours": 50}]
        for on in (True, False):
            for k in ("relations", "lovemail"):
                extensions.set_enabled(k, on)
            with self.subTest(on=on), mock.patch.object(relations, "overdue", lambda *a: late):
                html = c.get("/").get_data(as_text=True)
                self.assertEqual("没人回复" in html, on)
                for url in ("/relations", "/lovemail"):
                    self.assertEqual(f'href="{url}' in html, on)
        self.assertNotIn('href="/storycal"', c.get("/extensions").get_data(as_text=True))      # 故事历关着，按钮也不给

        # 关功能时说清还剩什么；关着时卡片上也写着；没剩的不说
        with get_conn() as k:
            k.execute("DELETE FROM lovemails"); k.execute("DELETE FROM letters")
            a, b = [r["id"] for r in k.execute("SELECT id FROM roles ORDER BY id")]
            k.execute("INSERT INTO lovemails(from_role_id,to_role_id,content,day,created_ts,status) VALUES(?,?,'x','1',1,'pool')", (a, b))
        off = lambda i: c.post("/extensions/toggle", data={"id": i, "on": "0", "_csrf": tok("/words")}, follow_redirects=True).get_data(as_text=True)
        extensions.set_enabled("lovemail", True)
        self.assertNotIn("没派送。", c.get("/extensions?tab=aux").get_data(as_text=True))
        off("lovemail")
        self.assertIn("还有 1 封心动信没派送", c.get("/extensions?tab=aux").get_data(as_text=True) + c.get("/extensions").get_data(as_text=True))
        extensions.set_enabled("letters", True)
        self.assertNotIn("羽毛笔扣着", off("letters"))
        # 出场关着：季度页不给出场按钮，说去哪里打开
        for on in (True, False):
            extensions.set_enabled("entrance", on)
            html = c.get("/season").get_data(as_text=True)
            self.assertEqual("/season/entrance/draw" in html, on)
            self.assertEqual("出场功能现在关着" in html, not on)


if __name__ == "__main__":
    unittest.main()
