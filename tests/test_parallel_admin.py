import os
from importlib.util import find_spec
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ["QQ_BOTS"] = "[]"
os.environ["ADMIN_PASSWORD"] = ""
from changri.platform import backup
from changri.core import setbackup, botconf, db, parallel, webusers, season, qqpool


@unittest.skipUnless(hasattr(backup, "_inventory") and hasattr(setbackup, "original_scope") and hasattr(db, "workspace_key") and all(find_spec("changri.core."+m) for m in ("seasonpool","seasonwork","seasonroute","seasonphone","seasonstaff","seasonplayer")), "需要季度存储")
class Admin(unittest.TestCase):
    def setUp(self):
        from changri.admin import create_app
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        d = patch.multiple(db, DB_PATH=root/"changri.db", BOTS_DIR=root/"bots", LEGACY_SINGLE=False,
                           _default_bot=None, _inited=set())
        d.start()
        self.addCleanup(d.stop)
        app = create_app()
        app.testing = True
        self.client = app.test_client()
        webusers.create_user("boss", "longenough1", "owner")
        botconf.add_account("111111", "a"*20)
        db.init_db()
        self.client.post("/login",data={"username":"boss","password":"longenough1","_csrf":self.csrf("/login")})
        self.base = "/b/111111"
        self.assertTrue(season.book("春日","2026-01-01","2026-01-20")[0])
        self.assertTrue(season.start("春日",now="2026-01-03")[0])
        db.set_config("game_day","8")

    def csrf(self, path):
        import re
        html = self.client.get(path).get_data(as_text=True)
        return re.search(r'name="_csrf" value="([^"]+)"',html)[1]

    def test_groups_of_every_quarter_side_by_side(self):
        import re
        from changri.core import announce, entrance, grpperm
        from changri.core.qqsend import make_send  # noqa: F401
        announce.set_announce("111111", "AAAA1111xxxx")
        page = self.client.get(self.base + "/season").get_data(as_text=True)
        self.assertIn("代号 AAAA1111", page)
        self.assertNotIn("设为戏群 春日", page)                     # 只有一个季度时不用写季度名
        key, msg = parallel.book("夏日", "2026-02-01", "2026-02-12")
        self.assertTrue(key, msg)
        from changri.core import seasonwork
        with seasonwork.scope(key):
            entrance.set_stage("111111", "BBBB2222xxxx")
            with db.get_conn() as c:
                c.execute("INSERT INTO qq_groups(gid,group_openid,created_ts) VALUES('123456789','BBBB2222xxxx',1)")
        page = self.client.get(self.base + "/season").get_data(as_text=True)
        self.assertIn("代号 AAAA1111", page)
        self.assertIn("群号 123456789", page)
        self.assertIn("设为公告群 夏日", page)
        self.assertEqual(page.count("在群里说一句</button>"), 1)      # 别的季度要先切换过去
        sent = []

        async def probe(send, bot, gids, text=""):
            sent.append((gids, text))
            return 1, 0
        with patch.object(grpperm, "probe", probe), patch("changri.core.loopbridge.run", lambda co, **k: __import__("asyncio").run(co)):
            token = re.search(r'name="_csrf" value="([^"]+)"', page)[1]
            for kind in ("announce_group", "stage_group", "别的"):
                self.client.post(self.base + "/season/groups/say", data={"_csrf": token, "kind": kind})
        self.assertEqual([g for g, _ in sent], [["AAAA1111xxxx"]])
        self.assertIn("「春日」的公告群", sent[0][1])
        announce.set_announce("", "")
        self.assertEqual(db.get_config("announce_group_at", ""), "")

    def test_new_season_shows_shared_small_groups(self):
        key, msg = parallel.book("夏日", "2026-01-02", "2026-01-12")
        self.assertTrue(key, msg)
        self.assertEqual(qqpool.add_rooms("111111", "123456 123457", "湖边"), (2, []))
        extra = self.base + "/q/" + key
        html = self.client.get(extra + "/backup-pool").get_data(as_text=True)
        self.assertIn("QQ 小号的群不列在这一页", html)
        self.assertIn("现在能用小号的群 2 个，其中空闲 2 个", html)
        self.assertIn("空闲 <b>2</b>", html)
        self.assertIn("现在能用小号的群 2 个", self.client.get(self.base + "/backup-pool").get_data(as_text=True))
        phone = self.client.get(extra + "/m/page/pool").get_data(as_text=True)
        self.assertIn("2 个，空闲 2 个", phone.encode().decode("unicode_escape") if "\\u" in phone else phone)

    def test_upgrade_scopes_access_on_desktop_phone_and_alerts(self):
        from changri.core import appstatus, quarter_access, seasonwork, official_move, roles
        webusers.create_user("earlier", "longenough1")
        uid = next(u["id"] for u in webusers.list_users() if u["username"] == "earlier")
        with db.get_global_conn() as c:
            c.execute("DROP TABLE quarter_access")
        db.init_db()
        original = seasonwork.tag()
        self.assertEqual(quarter_access.grants(uid), {original})
        key, msg = parallel.book("夏日", "2026-01-02", "2026-01-12")
        self.assertTrue(key, msg)
        with seasonwork.scope(key):
            other = seasonwork.tag()
        extra = self.base + "/q/" + key
        self.assertTrue(parallel.allowed("", uid, False))
        self.assertFalse(parallel.allowed(key, uid, False))
        page = self.client.get("/accounts").get_data(as_text=True)
        self.assertIn("管理季度", page)
        self.assertIn(other, page)
        client = self.client.application.test_client()
        import re
        token = re.search(r'name="_csrf" value="([^"]+)"', client.get("/login").get_data(as_text=True))[1]
        client.post("/login", data={"username":"earlier","password":"longenough1","_csrf":token})
        self.assertEqual(client.get(extra + "/m/data").status_code,403)
        path = f"/accounts/{uid}/quarters"
        def grant(before, selection):
            return self.client.post(path, data={"_csrf":self.csrf("/accounts"),"selecting":"1",
                                                "quarter":selection,"before":before})
        grant([original], [original,other])
        self.assertEqual(client.get(extra + "/m/data").status_code,200)
        grant([original], [original])
        self.assertEqual(quarter_access.grants(uid), {original,other})
        grant([original,other], [other])
        db.init_db()
        self.assertEqual(client.get(self.base + "/season").status_code,403)
        self.assertEqual(client.get(self.base + "/m/data").status_code,403)
        self.assertEqual(client.get(extra + "/season").status_code,200)
        with client.session_transaction() as logged_in:
            token = logged_in["csrf"]
        self.assertEqual(client.post(path, data={"_csrf":token}).status_code,403)
        botconf.add_account("333333", "c"*20, "独立官骰")
        self.assertEqual(client.get("/b/333333/m/data").status_code,403)
        self.assertNotIn("独立官骰", client.get(extra + "/settings").get_data(as_text=True))
        st = {"bots":[{"id":"333333","label":"独立官骰"}], "issues":[{"key":k} for k in
              ("bot:333333","pool:111111:original","pool:111111:"+key)]}
        filtered = appstatus.for_user(st, {"id":uid,"role":"admin"})
        self.assertEqual(filtered["bots"], [])
        self.assertEqual(filtered["issues"], [{"key":"pool:111111:"+key}])
        with db.use_bot("111111"):
            self.assertTrue(roles.create_role("模拟", "111111", "g", "m")[0])
        botconf.set_enabled("111111", False)
        from changri.core import official_check
        self.enterContext(patch.object(botconf,"test_credentials",return_value={"ok":True}))
        self.enterContext(patch.object(official_check,"connected",return_value=object()))
        official_move.start("111111", "444444", "d"*20)
        p = official_move.state()
        row = p["rows"][0]
        reply = official_move.receive("444444", "恢复角色 "+official_move.issue(p["ticket"],row["id"]), "ng","nm")
        official_move.confirm(p["ticket"], row["id"], re.search(r"[0-9]{8}",reply)[0])
        official_move.review(p["ticket"], accepted=True)
        official_move.finish(p["ticket"], True)
        with db.use_bot("444444"):
            self.assertFalse(parallel.allowed("",uid,False))
            self.assertTrue(parallel.allowed(key,uid,False))
        official_move.undo(p["ticket"])
        grant([other], [])
        self.assertEqual(client.get(extra + "/m/data").status_code,403)

    def test_generate_with_scope(self):
        from changri.core import quarter_access, seasonwork
        key, _ = parallel.book("秋季", "2026-01-02", "2026-01-12")
        with seasonwork.scope(key):
            tag = seasonwork.tag()
        form = {"_csrf":self.csrf("/accounts"), "selecting":"1", "note":"授权测试"}
        self.client.post("/accounts/generate", data={**form, "quarter":"not-a-season"})
        self.assertEqual(len(webusers.list_users()),1)
        self.client.post("/accounts/generate", data={**form, "quarter":tag})
        user = webusers.list_users()[-1]
        self.assertEqual(quarter_access.grants(user["id"]),{tag})
        self.assertFalse(parallel.allowed("",user["id"],False))
        self.assertTrue(parallel.allowed(key,user["id"],False))

    def test_tabs_and_overlap(self):
        first = self.csrf(self.base + "/season")
        response = self.client.post(self.base+"/season/parallel",data={"name":"海边","start":"2026-01-01","end":"2026-01-20","_csrf":first})
        self.assertIn("/q/",response.location)
        extra = response.location.removesuffix("/season")
        second = self.csrf(extra + "/season")
        self.assertNotEqual(first,second)
        self.client.post(extra+"/season/start",data={"name":"海边","_csrf":second})
        self.client.post(extra+"/season/day",data={"day":"3","_csrf":second})
        self.client.post(self.base+"/season/day",data={"day":"6","_csrf":second})
        self.assertEqual(season.current_day(),8)
        self.assertEqual(season.running()["name"],"春日")
        self.assertIn(r"\u6d77\u8fb9",self.client.get(extra+"/m").get_data(as_text=True))
        self.assertEqual(self.client.get(extra+"/m/data").status_code,200)
        from changri.core import seasonwork, seasonpool
        with seasonwork.scope(extra.split("/")[-1]):
            self.assertEqual(season.current_day(),3)
            self.assertEqual(season.running()["name"],"海边")
        self.assertEqual(qqpool.add_rooms("111111", "123456", "晚风"),(1,[]))
        first = self.csrf(self.base + "/season")
        self.client.post(self.base+"/season/pin",data={"group":"晚风","quarter":extra.split("/")[-1],"_csrf":first})
        self.assertEqual(seasonpool.assignments()[0],{"晚风":extra.split("/")[-1]})
        self.assertIn("海边专用",self.client.get(self.base+"/qqlink?view=settings").get_data(as_text=True))
        self.assertEqual(self.client.get(extra+"/season").status_code,200)
        page = self.client.get(extra+"/qqlink?view=settings")              # 留在选好的季度，不跳回原季度
        self.assertEqual(page.status_code, 200)
        self.assertIn("当前季度 · 海边", page.get_data(as_text=True))
        self.assertIn(f'href="{extra}/season"', page.get_data(as_text=True))
        self.assertNotIn(f'href="{self.base}/admins"', page.get_data(as_text=True))
        # 在这一季的页面上改的是各季共用的那一份，改完还回到这一季
        tok = self.csrf(extra+"/qqlink?view=settings")
        moved = self.client.post(extra+"/qqlink/sets/rename",data={"old":"晚风","new":"海风","_csrf":tok})
        self.assertEqual(moved.location, extra+"/qqlink")
        self.assertEqual([x["name"] for x in qqpool.sets("111111")], ["海风"])
        self.assertEqual(seasonpool.assignments()[0],{"海风":extra.split("/")[-1]})
        self.client.post(extra+"/qqlink/rooms",data={"gids":"234567 234568","set_name":"共用组","_csrf":tok})
        self.client.post(extra+"/qqlink/rooms",data={"gids":"345678","set_name":"春组","_csrf":tok})
        self.client.post(extra+"/season/pin",data={"group":"春组","quarter":"","_csrf":tok})
        with seasonwork.scope(extra.split("/")[-1]):
            self.assertEqual(qqpool.sets("111111"), [])
        def order(root):
            html = self.client.get(root+"/qqlink?view=settings").get_data(as_text=True)
            return sorted(("海风","共用组","春组"), key=lambda n: html.index(f">{n} <span")), html
        names, html = order(extra)
        self.assertEqual(names, ["海风","共用组","春组"])
        self.assertIn("「海边」现在空着、能用的群有 3 个", html)
        self.assertIn("自己专用的 1 个（先用），各季共用的 2 个", html)
        self.assertIn("春日专用", html)
        self.assertEqual(order(self.base)[0], ["春组","共用组","海风"])
        # 群名、自动通过入群每季各设各的，不能从共用页改；外来的校验码也不收
        self.assertEqual(self.client.post(extra+"/qqlink/roomname",data={"preset":"auto","_csrf":tok}).status_code,403)
        self.client.post(extra+"/qqlink/sets/rename",data={"old":"海风","new":"坏","_csrf":self.csrf(self.base+"/season")})
        self.assertIn("海风", [x["name"] for x in qqpool.sets("111111")])

    def test_inherit_no_players(self):
        from changri.core import roles, seasonwork
        self.assertTrue(roles.create_role("小春", "111111", "群一", "同一人")[0])
        key, note = parallel.book("夏夜", "2026-01-03", "2026-01-15", inherit=True)
        self.assertTrue(key, note)
        with seasonwork.scope(key):
            self.assertEqual(season.role_count(), 0)
        self.assertEqual(season.role_count(), 1)

    def test_collision_and_cancelled_creation(self):
        self.assertFalse(parallel.book("春日","2027-01-01","2027-01-20")[0])
        self.assertFalse(parallel.book("海边","2027-01-20","2027-01-01")[0])
        self.assertEqual(parallel.entries(),[])
        self.assertEqual(season.current_day(),8)

    def test_scope_storage(self):
        from changri.core import seasonwork, phoneserver, extdata, joinapprove, roomnotify
        key, _ = parallel.book("夏夜", "2026-01-03", "2026-01-15")
        botconf.add_account("222222", "b"*20)
        db.init_db()
        with db.use_bot("222222"):
            db.set_config("phone_base_url", "http://two:5092/p")
            qqpool.add_link("同一小号", "ws://localhost:4500")
        with db.use_bot("111111"):
            qqpool.add_link("小号", "ws://localhost:4500")
            db.set_config("room_notify_max","2")
            db.set_config("phone_base_url", "http://one:5092")
            extdata.save("demo", {"original": True}, season=True)
            with seasonwork.scope(key):
                self.assertEqual(extdata.load("demo", season=True), {})
                extdata.save("demo", {"extra": True}, season=True)
                extdata.clear_season()
                db.set_config("phone_base_url", "https://secure:443")
                phoneserver.set_port(12345)
                self.assertEqual(db.get_config("phone_base_url"), "https://secure:443")
                db.set_config("qqlink_free_name", "空房")
                joinapprove.save(True)
                self.assertTrue(roomnotify.reserve(2))
            self.assertNotEqual(db.get_config("join_approve"), "1")
            self.assertEqual(db.get_config("qqlink_free_name"), "")
            self.assertEqual(extdata.load("demo", season=True), {"original": True})
            self.assertEqual(db.get_config("phone_base_url"), "http://one:12345")
        with db.use_bot("222222"):
            self.assertFalse(roomnotify.reserve(1))
            self.assertEqual(db.get_config("phone_base_url"), "http://two:12345/p")
            self.assertEqual(db.get_config("qqlink_free_name"), "")
        with db.use_bot("111111"), seasonwork.scope(key):
            db.set_config("phone_base_url", "http://new:12345")
            with db.get_conn() as conn:
                conn.execute("CREATE TRIGGER fail BEFORE UPDATE ON config BEGIN SELECT RAISE(ABORT,'test'); END")
            import sqlite3
            with self.assertRaises(sqlite3.IntegrityError):
                phoneserver.set_port(23456)
            self.assertEqual(phoneserver.port(),12345)
        with db.use_bot("111111"):
            self.assertEqual(db.get_config("phone_base_url"), "http://one:12345")

    def test_permissions_and_shared_confirm(self):
        from changri.core import seasonwork
        webusers.create_user("staff1", "longenough1")
        uid = next(u["id"] for u in webusers.list_users() if u["username"] == "staff1")
        key, _ = parallel.book("冬日", "2026-01-03", "2026-01-15", staff=[uid])
        extra = self.base + "/q/" + key
        original = self.csrf(self.base + "/season")
        second = self.csrf(extra + "/season")
        for path in ("/extensions", "/settings", "/m", "/phone", "/season"):
            self.assertEqual(self.client.get(extra + path).status_code, 200, path)
        for target, token, n in ((self.base, original, 6), (extra, second, 12)):
            self.client.post(target+"/settings/约会房间", data={"_csrf":token,"room_expire_hours":n})
        self.assertEqual(db.get_config("room_expire_hours"),"6")
        with seasonwork.scope(key):
            self.assertEqual(db.get_config("room_expire_hours"),"12")
        f = dict(act="set",key="room_notify_max",v="8",_csrf=second,old="5")
        self.assertTrue(self.client.post(extra+"/m/do", data=f).json["ok"])
        self.assertEqual(db.get_config("season_notify_max"), "")
        with seasonwork.scope(key):
            self.assertEqual(db.get_config("season_notify_max"), "8")
        self.assertEqual(db.get_config("room_notify_max"), "")
        self.assertIn("选择季度",self.client.get(self.base+"/?choose=1").get_data(as_text=True))
        with self.client.session_transaction() as s:
            s.clear()
        self.client.post("/login", data={"username":"staff1","password":"longenough1","_csrf":self.csrf("/login")})
        self.assertEqual(self.client.get(self.base + "/season").status_code,403)
        self.assertEqual(self.client.get(self.base + "/m?choose=1").location, extra+"/m?selected=1")
        f["_csrf"] = self.csrf(extra+"/season")
        self.assertEqual(self.client.post(extra+"/settings-shared/notify",data={**f,"_shared":"yes","limit":"10"}).status_code,403)
        with seasonwork.scope(key):
            db.set_config("season_staff","")
        self.assertEqual(self.client.get(extra + "/m/data").status_code,403)

    def test_shared_forms_and_alerts(self):
        from changri.core import appstatus, adminpush, seasonwork
        key, _ = parallel.book("冬日", "2026-01-03", "2026-01-15", staff=[91])
        extra = self.base+"/q/"+key
        t = self.csrf(extra+"/season")
        html = self.client.get(extra+"/extensions").get_data(as_text=True)
        self.assertIn("核对共用设置", html)
        self.assertNotIn('name="room_notify_max"', html)
        self.assertIn("保存到 冬日", html)
        for path in ("/m/page/settings/play","/m/page/settings/base","/m/find","/m/data","/backup-pool","/season/bindings","/"):
            self.assertEqual(self.client.get(extra+path).status_code,200,path)
        self.assertEqual(self.client.post(extra+"/settings/约会房间",data={"_csrf":t,"room_notify_max":"88"}).status_code,400)
        f = {"_csrf":t,"old":"5","limit":"9","_shared":"yes"}
        self.client.post(extra+"/settings-shared/notify",data=f)
        self.assertEqual(db.get_config("room_notify_max"),"9")
        self.client.post(extra+"/settings-shared/notify",data={**f,"limit":"99"})
        self.assertEqual(db.get_config("room_notify_max"),"9")
        db.set_config("runlog_share","0")
        with seasonwork.scope(key):
            self.assertEqual(db.get_config("runlog_share","1"),"0")
        st = {"issues":[{"key":"pool:111111:"+k,"text":"等待","level":"warn"} for k in (key,"original")],
              "err_ts":0,"latest":""}
        own = appstatus.for_user(st, {"id":91,"role":"admin"})
        self.assertEqual(len(own["issues"]),1)
        self.assertEqual(len(st["issues"]),2)
        seen = {}
        adminpush.notes(seen,{**st,"issues":[]},1)
        self.assertIn(("等待",extra+"/m"), adminpush.notes(seen,own,10000))

    def test_season_defaults_and_fresh_tag(self):
        from changri.core import seasonwork, roomnotify, joinapprove
        tag = seasonwork.tag()
        db.set_config("room_expire_hours","7")
        db.set_config("qqlink_free_name","早春")
        joinapprove.save(False)
        key, msg = parallel.book("冬日", "2026-01-03", "2026-01-15", inherit=True)
        self.assertTrue(key,msg)
        extra = self.base+"/q/"+key
        token = self.csrf(extra+"/season")
        self.client.post(extra+"/season/room-rules",data={"_csrf":token,"room_name":"auto","free_name":"冬季","join_approve":"1"})
        with seasonwork.scope(key):
            self.assertNotEqual(seasonwork.tag(),tag)
            self.assertEqual(db.get_config("room_expire_hours"),"7")
            db.set_config("room_expire_hours","9")
            self.assertTrue(joinapprove.enabled())
            self.assertEqual(db.get_config("qqlink_free_name"),"冬季")
            db.set_config("season_notify_max","1")
            self.assertTrue(roomnotify.reserve(1))
            self.assertFalse(roomnotify.reserve(1))
        self.assertTrue(roomnotify.reserve(1))
        self.assertFalse(joinapprove.enabled())
        self.assertTrue(joinapprove.any_enabled())
        self.assertEqual(db.get_config("qqlink_free_name"),"早春")
        self.assertEqual(db.get_config("room_expire_hours"),"7")
        self.assertTrue(season.end()[0])
        self.assertEqual(seasonwork.tag(),tag)
        db.init_db()
        self.assertEqual(seasonwork.tag(),tag)

    def test_upgrade_settings_once(self):
        import sqlite3
        from changri.storage.migrate import migrate, MIGRATIONS_DIR
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)/"old"
            folder.mkdir()
            for step in MIGRATIONS_DIR.iterdir():
                if step.name[:4].isdigit() and int(step.name[:4]) <= 65:
                    (folder/step.name).write_bytes(step.read_bytes())
            for status in ("running","ended"):
                path = Path(tmp)/(status+".db")
                self.assertEqual(migrate(path, folder=folder),65)
                with sqlite3.connect(path) as c:
                    c.execute("INSERT INTO seasons(name,status,start_date,end_date) VALUES('旧季',?,'2026-01-01','2026-01-31')",(status,))
                    c.execute("INSERT INTO config(key,value) VALUES('season_wiped','0'),('room_expire_hours','9'),('qqlink_token','dummy')")
                migrate(path)
                with sqlite3.connect(path) as c:
                    tag = c.execute("SELECT tag FROM quarter_identity").fetchone()[0]
                    saved = dict(c.execute("SELECT key,value FROM quarter_upgrade_settings"))
                    self.assertEqual(saved["room_expire_hours"], "9")
                    self.assertNotIn("qqlink_token", saved)
                    self.assertEqual(saved["phone_enabled"], "1")
                    c.execute("UPDATE config SET value='6' WHERE key='room_expire_hours'")
                    c.execute("INSERT INTO seasons(name,start_date,end_date) VALUES('下一季','2027-01-01','2027-01-31')")
                migrate(path)
                with sqlite3.connect(path) as c:
                    tags = [r[0] for r in c.execute("SELECT tag FROM quarter_identity ORDER BY season_id")]
                    self.assertEqual(tags[0],tag)
                    self.assertNotEqual(tags[0],tags[1])
                    self.assertEqual(c.execute("SELECT tag,value FROM quarter_upgrade_settings WHERE key='room_expire_hours'").fetchall(),[(tag,"9")])
                    self.assertEqual(c.execute("SELECT value FROM config WHERE key='room_expire_hours'").fetchone()[0],"6")
