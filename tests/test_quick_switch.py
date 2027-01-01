"""总览的快捷开关和「需要处理」里的一键按钮：改的就是原页面上那个开关，两边状态一致。"""
import os
import re
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
os.environ["CHANGRI_DB_PATH"] = str(Path(tempfile.mkdtemp()) / "quick.db")
os.environ["QQ_BOTS"] = "[]"
os.environ["ADMIN_PASSWORD"] = ""

from changri.admin import create_app, quick  # noqa: E402
from changri.core import godmode as god_core, season, sheets, webusers  # noqa: E402
from changri.core.db import get_config, get_conn, init_db, set_config  # noqa: E402


def setup_data(running=True):
    init_db()
    with get_conn() as c:
        for t in ("sheet_images", "sheets", "roles", "config", "web_users", "seasons", "global_perms"):
            try:
                c.execute(f"DELETE FROM {t}")
            except Exception:  # noqa: BLE001  有的表可能不存在
                pass
        ids = [c.execute("INSERT INTO roles(name,member_openid,created_ts) VALUES(?,?,1)", (n, f"M{n}")).lastrowid for n in ("甲", "乙")]
        c.execute("INSERT INTO roles(name,member_openid,created_ts,is_npc) VALUES('路人','MN',1,1)")
        if running:
            c.execute("INSERT INTO seasons(name,start_date,end_date,status) VALUES('S','2000-01-01','2099-01-01','running')")
    return ids


def client():
    webusers.create_user("boss", "longenough1", "owner")
    c = create_app().test_client()
    tok = lambda p: re.search(r'name="_csrf" value="([^"]+)"', c.get(p).get_data(as_text=True)).group(1)
    c.post("/login", data={"username": "boss", "password": "longenough1", "_csrf": tok("/login")})
    return c, tok


class Switches(unittest.TestCase):
    def test_pause_all_shown_even_when_phone_off(self):
        """「暂停短信、礼物和论坛」：小手机关着、没开季时，总览照样提醒、能一键恢复。"""
        from changri.core import extensions, mapp
        for phone, running in (("1", True), ("0", True), ("0", False)):
            with self.subTest(phone=phone, running=running):
                setup_data(running)
                c, tok = client()
                extensions.set_enabled("phone", phone == "1")
                set_config("phone_enabled", phone)
                self.assertNotIn("短信、礼物和论坛暂停着", c.get("/", follow_redirects=True).get_data(as_text=True))
                set_config("msg_paused", "1")
                html = c.get("/", follow_redirects=True).get_data(as_text=True)
                self.assertIn("短信、礼物和论坛暂停着", html)
                self.assertIn("暂停短信、礼物和论坛", html)
                self.assertIn("paused", [t["key"] for t in mapp.todos([])])
                c.post("/quick/msg_paused", data={"on": "0", "_csrf": tok("/")})
                self.assertEqual(get_config("msg_paused"), "0")
                self.assertNotIn("短信、礼物和论坛暂停着", c.get("/", follow_redirects=True).get_data(as_text=True))

    def test_old_pause_becomes_pause_all(self):
        """更新前开着「暂停通讯」的：两个开关都开着，玩家那边不变；没开的不动。"""
        import sqlite3
        from pathlib import Path
        import changri
        sql = (Path(changri.__file__).parent / "storage/migrations/0058_pause_split.sql").read_text(encoding="utf-8")
        for old, want in (("1", {"phone_paused": "1", "msg_paused": "1"}), ("0", {"phone_paused": "0"}), (None, {})):
            db = sqlite3.connect(":memory:")
            db.execute("CREATE TABLE config(key TEXT PRIMARY KEY, value TEXT NOT NULL)")
            if old:
                db.execute("INSERT INTO config VALUES('phone_paused',?)", (old,))
            db.executescript(sql)
            self.assertEqual(dict(db.execute("SELECT key, value FROM config")), want)
            db.close()

    def test_used_cards_open_after_update(self):
        """以前卡片关着也能用的几个：这一季在用、又没动过开关的，更新时打开；自己关过的、没人用的不动。"""
        import importlib
        up = importlib.import_module("changri.storage.migrations.0059_open_used_cards").up
        a, b = setup_data()
        with get_conn() as c:
            c.execute("UPDATE seasons SET started_ts=1000")
            for t in ("wishes", "drift_msgs", "drift_bottles", "alarms", "letters"):
                c.execute(f"DELETE FROM {t}")
            c.execute("INSERT INTO wishes(poster_id,created_ts) VALUES(?,2000)", (a,))                    # 在用、没动过
            c.execute("INSERT INTO alarms(id,role_id,trigger_ts,content,created_ts) VALUES('x',?,1,'x',2000)", (a,))   # 在用，但自己关过
            c.execute("INSERT INTO letters(from_id,to_id,content,ts) VALUES(?,?,'x',500)", (a, b))         # 上一季的
        set_config("ext:alarm", "0")
        set_config(f"poke_at:{a}", "2000")
        for _ in range(2):                                                                               # 跑两遍结果一样
            with get_conn() as c:
                up(c)
        self.assertEqual({k: get_config(f"ext:{k}", "") for k in ("wishes", "alarm", "letters", "bottle", "song", "gacha", "dinner")},
                         {"wishes": "1", "alarm": "0", "letters": "", "bottle": "", "song": "", "gacha": "", "dinner": "1"})

    def test_admin_phone_switch_wins_over_outage(self):
        """掉线自动打开小手机以后：管理员在哪个页面自己开，恢复后都不再关；只是保存别的设置、开关没动，恢复后照样关回去。"""
        from unittest import mock
        from changri.core import outage, phoneserver
        from changri.platform import service
        with mock.patch.object(phoneserver, "start", lambda *a, **k: ""), mock.patch.object(phoneserver, "check_port", lambda *a: ""), \
                mock.patch.object(phoneserver, "set_port", lambda *a: None), mock.patch.object(service, "open_firewall_async", lambda *a: None), \
                mock.patch.object(service, "open_firewall", lambda *a: ""), mock.patch("changri.core.httpsproxy.sync", lambda *a: ""):
            base = {"phone_port": "5092", "phone_base_url": "http://9.9.9.9:5092"}
            for path, data, keep in (("/phone/enable", base, True), ("/extensions/toggle", {"id": "phone", "on": "1"}, True),
                                     ("/m/do", {"act": "ext", "id": "phone", "v": "1"}, True),
                                     ("/phone/settings", {**base, "phone_enabled": "1", "visual": "modern"}, False)):
                with self.subTest(path=path):
                    setup_data()
                    c, tok = client()
                    set_config("ext:phone", "0")
                    outage.start(1)
                    self.assertEqual(get_config("phone_enabled"), "1")
                    r = c.post(path, data={**data, "_csrf": tok("/")})
                    self.assertIn(r.status_code, (200, 302))
                    self.assertEqual(outage.end(1)["phone_closed"], not keep)
                    self.assertEqual(get_config("phone_enabled"), "1" if keep else "0")

    def test_same_setting_both_ways(self):
        """总览改了，原页面跟着变；原页面改了，总览跟着变。"""
        setup_data()
        c, tok = client()
        self.assertFalse(quick.get_switch("gongzhi"))
        self.assertIn('id="quick"', c.get("/").get_data(as_text=True))
        c.post("/quick/gongzhi", data={"_csrf": tok("/"), "on": "1"})
        self.assertEqual(get_config("gongzhi_public"), "1")
        self.assertTrue(sheets.public())
        self.assertIn('aria-checked="true" aria-label="展示公知"', c.get("/relations?view=sheets").get_data(as_text=True))
        c.post("/sheets/public", data={"_csrf": tok("/relations?view=sheets"), "on": "0"})   # 原页面关掉
        self.assertFalse(quick.get_switch("gongzhi"))
        c.post("/quick/gongzhi", data={"_csrf": tok("/")})                              # 复选框没勾 = 关
        self.assertFalse(quick.get_switch("gongzhi"))

        c.post("/quick/lovemail", data={"_csrf": tok("/"), "on": "0"})
        self.assertEqual(get_config("lovemail_enabled"), "0")
        c.post("/lovemail/open", data={"_csrf": tok("/lovemail"), "on": "1"})
        self.assertTrue(quick.get_switch("lovemail"))

        yesterday = season._prev_day(season.today())
        c.post("/quick/autoday", data={"_csrf": tok("/"), "on": "1"})
        self.assertEqual(get_config("auto_day"), "1")
        self.assertEqual(get_config("auto_day_last", ""), yesterday)                   # 当晚照常加一天，不会一打开就补好几天
        set_config("auto_day_last", "")
        c.post("/season/autoday", data={"_csrf": tok("/season"), "on": "1"})
        self.assertEqual(get_config("auto_day_last", ""), yesterday)                   # 季度页上的是同一个开关

        c.post("/quick/god:sms", data={"_csrf": tok("/"), "on": "0"})
        self.assertTrue(god_core.global_off("sms"))
        c.post("/quick/god:sms", data={"_csrf": tok("/"), "on": "1"})
        self.assertFalse(god_core.global_off("sms"))

        self.assertEqual(c.post("/quick/nope", data={"_csrf": tok("/"), "on": "1"}).status_code, 404)


class MoreGroups(unittest.TestCase):
    def test_auto_send_switches(self):
        """「群里会自动发什么」：开关改的就是「功能」里那一项；要填字的只显示现值，链接直接打开那一项。"""
        setup_data()
        c, tok = client()
        html = c.get("/").get_data(as_text=True)
        self.assertIn("群里会自动发什么", html)
        self.assertIn("礼物公开播报", html)
        self.assertIn("open=announce_frequency", html)                                # 频率：点了打开那一项
        self.assertFalse(quick.get_switch("cfg:gift_public_send"))                      # 默认关
        c.post("/quick/cfg:gift_public_send", data={"_csrf": tok("/"), "on": "1"})
        self.assertEqual(get_config("gift_public_send"), "1")
        self.assertTrue(quick.get_switch("cfg:lovemail_notice5"))                       # 默认开
        c.post("/quick/cfg:lovemail_notice5", data={"_csrf": tok("/")})
        self.assertEqual(get_config("lovemail_notice5"), "0")
        set_config("announce_frequency", "0")
        self.assertIn("不发", c.get("/").get_data(as_text=True))

    def test_hidden_when_extension_off(self):
        from changri.core import extensions
        setup_data()
        c, tok = client()
        extensions.set_enabled("lovemail", False)
        html = c.get("/").get_data(as_text=True)
        self.assertNotIn("心动信邮差提醒", html)
        self.assertNotIn("每日指令提示", html)
        self.assertEqual(c.post("/quick/cfg:lovemail_notice5", data={"_csrf": tok("/"), "on": "1"}).status_code, 404)
        self.assertIn("礼物公开播报", html)                                            # 礼物是核心功能，一直在

    def test_windows_and_master(self):
        setup_data()
        set_config("window_sms", "10-23")
        groups = dict((t, rows) for t, rows, _ in quick.groups(lambda ep, **kw: ep + "?" + "&".join(f"{k}={v}" for k, v in kw.items())))
        win = {r["key"]: r for r in groups["开放时段（不在时段里玩家就用不了）"]}
        self.assertEqual(win["window_sms"]["value"], "10:00–23:00")
        self.assertEqual(win["window_date"]["value"], "全天")
        self.assertIn("open=window_sms", win["window_sms"]["page"])
        master = {r["label"]: r for r in groups["功能总开关"]}
        self.assertEqual(master["公知、二表与关系线"]["value"], "公知开、二表开、关系线开")
        self.assertIn("tab=aux", master["公知、二表与关系线"]["page"])


class Todos(unittest.TestCase):
    def test_gongzhi_all_in(self):
        a, b = setup_data()
        c, tok = client()
        with get_conn() as conn:
            for rid in (a, b):
                conn.execute("INSERT OR REPLACE INTO sheets(role_id,kind,text,updated_ts) VALUES(?,?,?,1)", (rid, "gongzhi", "公知"))
        html = c.get("/").get_data(as_text=True)
        self.assertIn("公知都交齐了（2/2）", html)                                      # NPC 不算
        self.assertIn("现在展示", html)
        c.post("/quick/gongzhi", data={"_csrf": tok("/"), "on": "1", "from": "todo"})
        self.assertNotIn("公知都交齐了", c.get("/").get_data(as_text=True))

    def test_lovemail_and_god(self):
        setup_data()
        c, tok = client()
        set_config("lovemail_enabled", "0")
        god_core.set_global("gift", False)
        html = c.get("/").get_data(as_text=True)
        self.assertIn("心动信信箱是关的", html)
        self.assertIn("打开信箱", html)
        self.assertIn("全体关掉了：礼物", html)
        c.post("/quick/lovemail", data={"_csrf": tok("/"), "on": "1", "from": "todo"})
        self.assertNotIn("心动信信箱是关的", c.get("/").get_data(as_text=True))

    def test_no_season_no_lovemail_todo(self):
        setup_data(running=False)
        c, _ = client()
        set_config("lovemail_enabled", "0")
        self.assertNotIn("心动信信箱是关的", c.get("/").get_data(as_text=True))           # 季度结束了，心动信本来就该关


class Mine(unittest.TestCase):
    """自己挑的「快速开关」：设置框里点☆加进来，总览上直接开关、改数字、改选项，和设置框存的是同一个设置。"""

    def setUp(self):
        setup_data()
        self.c, self.tok = client()
        self.uid = webusers.list_users()[0]["id"]
        can = quick.pickable()
        self.bool_k = quick.tour_example()
        self.num_k = next(k for k, f in can.items() if f["kind"] == "number" and quick._card_of(k)[0] is None and not f.get("advanced"))
        self.choice_k = next(k for k, f in can.items() if f["kind"] == "choice" and quick._card_of(k)[0] is None)

    def test_pick_from_settings_and_change_on_dashboard(self):
        page = self.c.get("/extensions").get_data(as_text=True)
        self.assertIn(f'name="pick" value="{self.bool_k}"', page)                  # 设置框里开关后面有☆
        self.assertIn("把常改的设置放到这里", self.c.get("/").get_data(as_text=True))   # 还没挑：总览上空的那块带说明
        r = self.c.post("/quick/mine/pick", data={"_csrf": self.tok("/"), "key": self.bool_k, "on": "1"}, headers={"X-Requested-With": "fetch"})
        self.assertTrue(r.get_json()["ok"])
        for k in (self.num_k, self.choice_k):
            self.c.post("/quick/mine/pick", data={"_csrf": self.tok("/"), "pick": k})          # 没带 on（不用脚本时）：没加的就加上
        self.assertEqual(quick.mine(self.uid), [self.bool_k, self.num_k, self.choice_k])
        self.assertIn('class="fav on"', self.c.get("/extensions").get_data(as_text=True))
        hub = self.c.get("/").get_data(as_text=True)
        self.assertIn(f'data-k="{self.num_k}"', hub)
        self.assertNotIn('id="mine"', self.c.get("/settings").get_data(as_text=True))       # 作者 2026-12-18 定：放总览，齿轮设置页不再放
        # 开关
        before = get_config(self.bool_k, "")
        self.c.post(f"/quick/mine/set/{self.bool_k}", data={"_csrf": self.tok("/"), **({} if before == "1" else {"on": "1"})})
        self.assertEqual(get_config(self.bool_k), "0" if before == "1" else "1")
        # 数字：要整数，乱填不存
        self.c.post(f"/quick/mine/set/{self.num_k}", data={"_csrf": self.tok("/"), "value": "7"})
        self.assertEqual(get_config(self.num_k), "7")
        r = self.c.post(f"/quick/mine/set/{self.num_k}", data={"_csrf": self.tok("/"), "value": "三"}, follow_redirects=True)
        self.assertEqual(get_config(self.num_k), "7")
        self.assertIn("要填一个整数", r.get_data(as_text=True))
        # 选项：只认列表里有的
        opts = [v for v, _ in quick.pickable()[self.choice_k]["options"]]
        self.c.post(f"/quick/mine/set/{self.choice_k}", data={"_csrf": self.tok("/"), "value": opts[-1]})
        self.assertEqual(get_config(self.choice_k), opts[-1])
        self.c.post(f"/quick/mine/set/{self.choice_k}", data={"_csrf": self.tok("/"), "value": "没有这个"})
        self.assertEqual(get_config(self.choice_k), opts[-1])
        # 拿掉
        self.c.post("/quick/mine/pick", data={"_csrf": self.tok("/"), "key": self.num_k, "on": "0"})
        self.assertEqual(quick.mine(self.uid), [self.bool_k, self.choice_k])

    def test_text_settings_cannot_be_picked(self):
        from changri.admin.common import SETTINGS
        k = "hello_text" if "hello_text" in SETTINGS else None
        if k:
            self.assertNotIn(k, quick.pickable())
            r = self.c.post("/quick/mine/pick", data={"_csrf": self.tok("/"), "key": k, "on": "1"}, headers={"X-Requested-With": "fetch"})
            self.assertEqual(r.status_code, 400)
        self.assertFalse(quick.set_mine(self.uid, "没有这一项", True))
        self.assertEqual(quick.mine(self.uid), [])

    def test_feature_off_shows_but_cannot_change(self):
        k = next((k for k, f in quick.pickable().items() if f["kind"] == "bool" and quick._card_of(k)[0]), None)
        if not k:
            self.skipTest("没有扩展里的开关")
        ext = quick._card_of(k)[0]
        quick.set_mine(self.uid, k, True)
        from changri.core import extensions
        extensions.set_enabled(ext, False)
        rows = quick.mine_rows(self.uid, lambda ep, **kw: "/")
        self.assertFalse(rows[0]["ok"])
        before = get_config(k, "")
        ok, msg = quick.set_value(k, "0" if before == "1" else "1")
        self.assertFalse(ok)
        self.assertIn("关着", msg)
        self.assertEqual(get_config(k, ""), before)

    def test_each_account_has_own(self):
        quick.set_mine(self.uid, self.bool_k, True)
        webusers.create_user("helper", "longenough2", "admin")
        other = next(u["id"] for u in webusers.list_users() if u["username"] == "helper")
        self.assertEqual(quick.mine(other), [])
        self.assertEqual(quick.mine(self.uid), [self.bool_k])

    def test_phone_app_lists_mine_first(self):
        quick.set_mine(self.uid, self.bool_k, True)
        g = self.c.get("/m/switches").get_json()["groups"]
        self.assertEqual(g[0]["title"], "快速开关")
        self.assertEqual(g[0]["rows"][0]["key"], f"cfg:{self.bool_k}")
        self.assertTrue(quick.set_switch(f"cfg:{self.bool_k}", True))
        self.assertEqual(get_config(self.bool_k), "1")

    def test_tour_on_both_pages(self):
        self.assertIn("changri-qt-step", self.c.get("/").get_data(as_text=True))
        self.assertIn("changri-qt-step", self.c.get("/extensions").get_data(as_text=True))


if __name__ == "__main__":
    unittest.main()
