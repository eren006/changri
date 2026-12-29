import os
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

os.environ["QQ_BOTS"] = "[]"
from changri.core import db, botconf, qqpool, pool, season, rooms


@unittest.skipUnless(hasattr(db, "workspace_key"), "需要独立季度")
class ParallelPhone(unittest.TestCase):
    def setUp(self):
        from changri.core import seasonstore
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        d = patch.multiple(db, DB_PATH=root/"changri.db", BOTS_DIR=root/"bots", LEGACY_SINGLE=False,
                           _default_bot=None, _inited=set())
        d.start()
        self.addCleanup(d.stop)
        db.init_db()
        self.assertTrue(botconf.add_account("111111", "a"*20)[0])
        db.init_db()
        self.key = seasonstore.create_store()

    def test_same_browser(self):
        import re
        from werkzeug.test import Client
        from changri.core import phoneserver, seasonphone, phonecodes
        client = Client(phoneserver.dispatch)
        pages = []
        with patch.object(phoneserver, "phone_bots", return_value=["111111"]), patch.object(phoneserver, "_apps", {}):
            for key, name in [("", "小春"), (self.key, "小夏")]:
                with seasonphone.scope(key):
                    db.set_config("phone_enabled", "1")
                    db.set_config("phone_base_url", "https://example.org")
                    with db.get_conn() as c:
                        c.execute("INSERT INTO roles(name,member_openid,created_ts) VALUES(?,'same',1)",(name,))
                    code = phonecodes.code_for_role(1)
                    path = phoneserver.player_url().removeprefix("https://example.org")
                page = client.get(path)
                self.assertEqual(page.status_code, 200)
                token = re.search(r'name="_csrf" value="([^"]+)"', page.text)[1]
                result = client.post(path, data={"_csrf":token, "code":code})
                self.assertEqual(result.status_code,302)
                self.assertTrue(result.location.startswith(path+"/"))
                pages.append((path, token))
            self.assertNotEqual(pages[0][1], pages[1][1])
            for path, token in pages:
                self.assertTrue(client.get(path).location.startswith(path+"/"))
            self.assertEqual(client.get("/p/q/"+"b"*32+"/p").status_code,404)
            self.assertEqual(client.post(pages[1][0], data={"_csrf":pages[0][1],"code":code}).status_code,400)

    def test_recap_ambiguous(self):
        from changri.core import seasonphone, seasonview
        with patch.object(seasonview, "season_for", side_effect=lambda t: 1 if seasonphone.prefix() else None):
            self.assertEqual(seasonphone.select("/v/abc/day/1", ["111111"], "111111"), ("111111",self.key))
        with patch.object(seasonview, "season_for", return_value=1):
            self.assertIsNone(seasonphone.select("/v/abc", ["111111"], "111111"))

    def test_common_entry_and_android_poll(self):
        import re
        from werkzeug.test import Client
        from changri.core import phoneserver, seasonphone, phonecodes
        client = Client(phoneserver.dispatch)
        with patch.object(phoneserver, "phone_bots", return_value=["111111"]), patch.object(phoneserver, "_apps", {}):
            db.set_config("phone_enabled","1")
            with seasonphone.scope(self.key):
                db.set_config("phone_enabled","1")
                with db.get_conn() as c:
                    c.execute("INSERT INTO roles(name,member_openid,created_ts) VALUES('小夏','second',1)")
                code = phonecodes.code_for_role(1)
            token = re.search(r'name="_csrf" value="([^"]+)"',client.get("/p").text)[1]
            r = client.post("/p", data={"_csrf":token, "code":code})
            path = "/p/q/"+self.key+"/p/me"
            self.assertEqual(r.location,path)
            self.assertEqual(client.get(path).status_code,200)
            self.assertEqual(client.get("/p/me").status_code,302)
            self.assertEqual(client.get("/p/me",headers={"User-Agent":"ChangriTeamApp/1"}).location,path)
            self.assertEqual(client.get(path+"/poll").status_code,200)

    def test_only_new_season_open(self):
        import re
        from werkzeug.test import Client
        from changri.core import phoneserver, seasonphone, phonecodes
        client = Client(phoneserver.dispatch)
        with patch.object(phoneserver, "phone_bots", return_value=["111111"]), patch.object(phoneserver, "_apps", {}):
            db.set_config("phone_enabled", "0")
            with seasonphone.scope(self.key):
                db.set_config("phone_enabled","1")
                with db.get_conn() as c:
                    c.execute("INSERT INTO roles(name,member_openid,created_ts) VALUES('小夏','summer',1)")
                code = phonecodes.code_for_role(1)
            page = client.get("/p?choose=1")
            self.assertEqual(page.status_code,200)
            token = re.search(r'name="_csrf" value="([^"]+)"',page.text)[1]
            r = client.post("/p", data={"_csrf":token,"code":code})
            self.assertEqual(r.location, "/p/q/"+self.key+"/p/me")
            self.assertEqual(client.get("/p/me").location, "/p?choose=1")
