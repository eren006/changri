"""备份设置：打包、对比、恢复；恢复码、加密；什么时候存；后台页面。官网那边用一个假的代替（真的在 test_console_setbackup.py）。"""
import base64
import json
import os
import re
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
os.environ["QQ_BOTS"] = "[]"
os.environ["ADMIN_PASSWORD"] = ""
os.environ["CHANGRI_DB_PATH"] = str(Path(tempfile.mkdtemp()) / "x.db")
os.environ.setdefault("CHANGRI_HOME", tempfile.mkdtemp())

import changri.core.db as db  # noqa: E402
from changri.core import (autoreply, botconf, cloudbackup as cb, datekinds, decks, dice, dicecard, extensions, gacha, gifts, qqpool, rewards, roles, rpg, season,  # noqa: E402
                          setbackup as sb, smskinds, storycal, terms, webusers)

SECRET = "SecretSecretSecret99"
TOKEN = "xiaohao-token-1"


class FakeSite:
    """跟官网一样的规矩，只在内存里。"""

    def __init__(self):
        self.sets, self.down, self.calls, self.n = {}, False, [], 0

    def __call__(self, what, body):
        self.calls.append(what)
        if self.down:
            raise cb.CloudError(cb.NET, "net")
        s, t = self.sets, body["token"]
        if what == "save" and body["kind"] == "first":
            s.setdefault(t, {"copies": [], "reissued": False})
        if t not in s:
            raise cb.CloudError(cb.WHY["nocode"], "nocode")
        if what == "save":
            self.n += 1
            s[t]["copies"].insert(0, {"id": self.n, **{k: body[k] for k in ("ts", "kind", "data", "locked")}})
        elif what == "list":
            return {"ok": True, "reissued": s[t]["reissued"], "copies": [{"id": c["id"], "ts": c["ts"], "kind": c["kind"], "locked": bool(c["locked"])} for c in s[t]["copies"]]}
        elif what == "get":
            return next(c for c in s[t]["copies"] if c["id"] == body["id"])
        elif what in ("rotate", "droplocked"):
            for c in s[t]["copies"]:
                c["locked"] = ""
            if what == "rotate":
                s[body["new"]] = {**s.pop(t), "reissued": False}
        elif what == "stop":
            del s[t]
        return {"ok": True}


class Base(unittest.TestCase):
    def setUp(self):
        self.site = FakeSite()
        p = mock.patch.object(cb, "_call", self.site)
        p.start()
        self.addCleanup(p.stop)
        self.saved = (db.DB_PATH, db.BOTS_DIR, db.LEGACY_SINGLE, set(db._inited), cb.DATA_DIR)
        self.machine()

    def machine(self):
        """换一台全新的机器：数据库、data 目录都是空的。"""
        d = Path(tempfile.mkdtemp())
        db.DB_PATH, db.BOTS_DIR, db.LEGACY_SINGLE, cb.DATA_DIR = d / "changri.db", d / "bots", False, d
        from changri.core import usage
        usage.DATA_DIR = d
        db._inited.clear()
        db.forget_bots()
        db.init_db()
        for m in (terms, datekinds, smskinds):
            m.forget()

    def tearDown(self):
        db.DB_PATH, db.BOTS_DIR, db.LEGACY_SINGLE, _, cb.DATA_DIR = self.saved
        db._inited.clear()
        db._inited.update(self.saved[3])
        db.forget_bots()

    def fill(self, bot="111111"):
        botconf.add_account(bot, SECRET, "甲号")
        with db.use_bot(bot):
            db.set_config("sms_daily_limit", "7")
            db.set_config("contact_qq", "12345678")
            extensions.set_enabled("wishes", True)
            storycal.save("民国", {1: "3月1日-3月31日"})
            dice.save_custom_lines({"coc.大成功": ["漂亮！"]})
            dicecard.save_custom_marks({"大成功": "🌟"})
            self.assertEqual(datekinds.save_all({"约会": {"rows": [{"id": 0, "name": "秘密约会", "on": 1, "use": 1, "lim": {"days": "1-2"}}]}}, {"微信": "群聊天"}), "")
            self.assertEqual(smskinds.save([{"id": 0, "name": "小纸条", "n": "5", "use": 1}]), "")
            self.assertTrue(autoreply.save_rule({"name": "早安", "mode": "exact", "words": "早", "replies": ["早呀"]})[0])
            self.assertTrue(decks.save(None, "【今日运势】\n大吉\n小吉", 0, "运势")[0])
            rpg.seed_defaults()
            self.assertTrue(rpg.save_attr_def("体力", 0, 10, 5)[0])
            self.assertTrue(rpg.save_item("ROSE", "玫瑰", "item", "一朵", {"体力": 2})[0])
            self.assertTrue(rpg.save_item("BUNCH", "花束")[0])
            self.assertTrue(rpg.set_listing("ROSE", 3, "GOLD")[0])
            self.assertTrue(rpg.save_exchange("金币", 5, "玫瑰", 1)[0])
            self.assertTrue(rpg.save_recipe("扎花", [("玫瑰", 3)], "花束", 1)[0])
            self.assertTrue(rpg.save_place("天台", "风大")[0])
            self.assertTrue(gifts.add("香水", "很香")[0])
            gacha.save_pool("春日", mode="stock", pity_n=3)
            pid = gacha.pools()[0]["id"]
            self.assertTrue(gacha.add_prize(pid, "ROSE", copies=4, rare=True)[0])
            fixed, err = rewards.rows_fixed(["i:ROSE", "a:体力", f"g:{pid}"], ["1", "2", "1"])
            self.assertEqual(err, "")
            self.assertTrue(rewards.save_rule(None, "写满一百字", ["约会"], {"chars": [100, None]}, fixed, [{"ref": "ROSE", "n": 1, "stock": 9, "p": 50}], 1, True)[0])
            db.set_config("announce_group", f"{bot}|OPENID")
            qqpool.add_link("小号甲", "ws://127.0.0.1:3001", TOKEN, True)
            lid = qqpool.links()[0]["id"]
            self.assertEqual(qqpool.join_set(bot, "1234567", "约会组", lid), "")


class Content(Base):
    def test_everything_comes_back(self):
        self.fill()
        p = sb.load(sb.dump(sb.pack()))
        self.assertNotIn(SECRET, json.dumps(p))
        self.assertNotIn(TOKEN, json.dumps(p))
        self.assertNotIn("12345678", json.dumps(p))
        self.assertEqual(sb.diff("111111", p["bots"][0]), [])            # 没变就没有不同
        self.machine()
        botconf.add_account("111111", SECRET, "甲号")
        self.assertGreater(len(sb.diff("111111", p["bots"][0])), 9)
        notes = sb.apply("111111", p["bots"][0], list(sb.LABELS), p["machine"])
        self.assertEqual(notes, [])
        self.assertEqual(sb.diff("111111", p["bots"][0]), [])
        with db.use_bot("111111"):
            self.assertEqual(terms.custom(), {"微信": "群聊天"})
            self.assertEqual(datekinds.items()[0]["days"], "1-2")
            self.assertEqual(smskinds.items()[0]["n"], 5)
            self.assertEqual(rpg.recipes()[0]["mats"][0]["name"], "玫瑰")
            self.assertEqual(gacha.pools()[0]["prizes"][0]["stock"], 4)
            r = rewards.rules()[0]
            self.assertEqual([f["ref"] for f in r["fixed"]], ["ROSE", "体力", str(gacha.pools()[0]["id"])])
            self.assertEqual(db.get_config("contact_qq", ""), "")

    def test_swap_and_merge(self):
        self.fill()
        old = sb.pack()["bots"][0]
        with db.use_bot("111111"):
            sub = datekinds.items()[0]["id"]
            datekinds.save_all({"约会": {"rows": [{"id": 0, "name": "公开约会", "on": 1, "use": 1}], "delete": sub}}, {"电话": "视讯"})
            smskinds.save([{"id": 0, "name": "明信片", "n": "2", "use": 1}])
            rpg.save_item("NEW", "新道具")
            rpg.save_item("ROSE", "玫瑰", "item", "改过")
            d = {x["id"]: x for x in sb.diff("111111", old)}
            self.assertIn("「公开约会」", d["words"]["only"])
            self.assertEqual(d["items"]["only"], ["「新道具」"])
        self.assertEqual(sb.apply("111111", old, list(sb.LABELS), sb.machine()), [])
        with db.use_bot("111111"):
            self.assertEqual([x["name"] for x in datekinds.items()], ["秘密约会"])
            self.assertEqual(datekinds.items()[0]["id"], sub)             # 还是原来那个，接着数
            self.assertIn("公开约会", datekinds.names())                  # 老名字照样认
            self.assertEqual(terms.custom(), {"微信": "群聊天"})
            self.assertEqual([x["name"] for x in smskinds.items()], ["小纸条"])
            self.assertEqual({x["name"]: x["description"] for x in rpg.items()}["玫瑰"], "一朵")
            self.assertTrue(rpg.find_item("新道具"))                      # 多出来的不删
            self.assertEqual((len(rpg.exchanges()), len(rpg.recipes())), (1, 1))

    def test_item_codes_from_another_bot(self):
        """两台机器人编号撞了：按名字认，不能把别的道具盖掉。"""
        self.fill()
        b = sb.pack()["bots"][0]
        botconf.add_account("222222", SECRET, "乙号")
        with db.use_bot("222222"):
            rpg.save_item("ROSE", "石头")
        self.assertEqual(sb.apply("222222", b, ["items", "gacha", "groups"]), [])
        with db.use_bot("222222"):
            self.assertEqual(rpg.find_item("ROSE")["name"], "石头")
            self.assertEqual(gacha.pools()[0]["prizes"][0]["name"], "玫瑰")
            self.assertEqual(db.get_config("announce_group", ""), "")     # 群的记号换了机器人就不认

    def test_only_some_people(self):
        """限定了谁能用的：人对不上就先停用，不能变成谁都能用。"""
        self.fill()
        with db.use_bot("111111"):
            with db.get_conn() as c:
                c.execute("INSERT INTO roles(id, name, member_openid, created_ts) VALUES(5, '小明', 'M', 1)")
            x = datekinds.items()[0]
            datekinds.save([{**x, "lim": {"roles": [5]}}])
            smskinds.save([{**smskinds.items()[0], "lim": {"roles": [5]}}])
        p = sb.pack()
        sb.apply("111111", p["bots"][0], ["words", "sms"], p["machine"])
        with db.use_bot("111111"):
            self.assertEqual(datekinds.items()[0]["lim"], {"roles": [5]})  # 同一台、人还在：照旧
        notes = sb.apply("111111", p["bots"][0], ["words", "sms"], "别的机器")
        self.assertEqual(len(notes), 2)
        with db.use_bot("111111"):
            self.assertEqual((datekinds.items()[0]["use"], smskinds.items()[0]["use"]), (0, 0))

    def test_bad_files(self):
        for raw in (b"", b"{}", b"[1]", b"\xff\xfe", b"[" * 100000, json.dumps({"app": sb.APP, "bots": 3}).encode()):
            with self.assertRaises(sb.BadPack):
                sb.load(raw)
        self.fill()
        junk = {"id": "111111", "name": "x", "s": {"settings": {"keys": {"sms_daily_limit": "很多", "error_report_url": "http://bad", "remote_admin_enabled": "1", "sms_image_enabled": "9"}, "on": {"nope": 1}},
                "dice": {"lines": {"coc.大成功": ["a\nb" * 100], "x": 3}, "marks": []}, "words": {"words": {"约会": "短信"}, "kinds": 3}, "sms": {"items": [3, {"id": 1}]},
                "reply": [{"name": "x"}, 5], "decks": [{}], "items": {"items": [{"name": "坏", "effects": {"没有的": 1}}], "ex": [{}], "mix": [{}]}, "places": [{}], "gifts": [{"name": "1"}],
                "gacha": [{"name": "池", "prizes": [["没有", 1, 1, 0, 0], 3]}], "rewards": [{"name": "奖", "fixed": [{"ref": "没有"}]}], "groups": {"announce_group": "9|x"}, "nope": {}}}
        b = sb.load(json.dumps({"app": sb.APP, "v": 1, "bots": [junk]}).encode())["bots"][0]
        self.assertNotIn("nope", b["s"])
        sb.diff("111111", b)
        notes = sb.apply("111111", b, list(sb.LABELS))
        self.assertGreater(len(notes), 5)
        self.assertFalse([n for n in notes if re.search(r"Error|Traceback|None", n)], notes)
        with db.use_bot("111111"):
            self.assertEqual(db.get_config("sms_daily_limit"), "7")
            self.assertEqual(db.get_config("error_report_url", "-"), "-")
            self.assertEqual(db.get_config("sms_image_enabled"), "1")
            self.assertEqual(db.get_config("announce_group"), "111111|OPENID")


class Cloud(Base):
    def test_code(self):
        c = cb.new_code()
        self.assertEqual(cb.norm(" " + cb.show(c).lower() + "\n"), c)
        self.assertEqual([cb.norm(x) for x in ("", "ABCD", "0" * 16, c + "A")], [""] * 4)
        t, k = cb.derive(c)
        self.assertNotIn(k.hex(), t)
        self.assertEqual(cb.unlock(k, cb.lock(k, {"a": 1})), {"a": 1})
        self.assertIsNone(cb.unlock(cb.derive(cb.new_code())[1], cb.lock(k, {"a": 1})))

    def test_reinstall(self):
        """重装：只凭恢复码，机器人、小号、设置全回来，然后接着自动存。"""
        self.fill()
        code = cb.start(True)
        sent = json.dumps(self.site.sets)
        import gzip
        plain = gzip.decompress(base64.b64decode(next(iter(self.site.sets.values()))["copies"][0]["data"])).decode()
        for x in (SECRET, TOKEN, code):
            self.assertNotIn(x, plain + sent)
        self.machine()
        d = cb.find(cb.show(code))
        self.assertEqual(cb.add_accounts(d["private"]), ["甲号"])
        self.assertEqual(botconf.get_account("111111")["secret"], SECRET)
        self.assertEqual(sb.apply("111111", d["pack"]["bots"][0], list(sb.LABELS), d["pack"]["machine"]), [])
        self.assertEqual(cb.add_small("111111", d["private"]), (1, 1, []))
        self.assertEqual(cb.add_small("111111", d["private"]), (0, 0, []))    # 再来一次不会重复加
        with db.use_bot("111111"):
            self.assertEqual(qqpool.links()[0]["token"], TOKEN)
            self.assertEqual(qqpool.sets("111111")[0]["name"], "约会组")
        self.assertEqual(cb.adopt(d["code"], d["reissued"], True), "")
        self.assertEqual(cb.state()["code"], code)

    def test_no_secrets_unless_ticked(self):
        self.fill()
        cb.start(False)
        s = next(iter(self.site.sets.values()))
        self.assertEqual(s["copies"][0]["locked"], "")
        cb.set_secrets(True)
        self.assertTrue(s["copies"][0]["locked"])
        cb.set_secrets(False)
        self.assertFalse(any(c["locked"] for c in s["copies"]))

    def test_reissued_code_is_replaced(self):
        self.fill()
        code = cb.start(True)
        s = next(iter(self.site.sets.values()))
        s["reissued"] = True
        for c in s["copies"]:
            c["locked"] = ""
        self.machine()
        d = cb.find(code)
        self.assertIsNone(d["private"])
        new = cb.adopt(d["code"], d["reissued"], False)
        self.assertNotEqual(new, code)
        with self.assertRaises(cb.CloudError):
            cb.find(code)
        self.assertTrue(cb.find(new)["copies"])

    def test_rotate_cut_off(self):
        """换码换到一半断了网：官网换好了、这边没收到回复，下次认得回来。"""
        self.fill()
        old = cb.start(True)
        real = self.site

        def cut(what, body):
            real(what, body)
            raise cb.CloudError(cb.NET, "net")
        with mock.patch.object(cb, "_call", cut), self.assertRaises(cb.CloudError):
            cb.rotate()
        self.assertEqual(cb.state()["code"], old)
        cb.save_now()
        self.assertNotEqual(cb.state()["code"], old)
        self.assertEqual(cb.derive(cb.state()["code"])[0], next(iter(real.sets)))

    def test_when(self):
        self.fill()
        noon = time.mktime((2026, 12, 24, 12, 0, 0, 0, 0, -1))
        cb.start(True, now=noon)
        self.assertEqual(cb.tick(noon + 600), "")
        night = [cb.tick(noon + 600 * i) for i in range(1, 6 * 24)]
        self.assertEqual([x for x in night if x], ["same"])                 # 一夜只看一次；没改就不传
        self.assertEqual(self.site.calls, ["save"])
        with db.use_bot("111111"):
            db.set_config("sms_daily_limit", "9")
        night = [cb.tick(noon + 86400 + 600 * i) for i in range(1, 6 * 24)]
        self.assertEqual([x for x in night if x], ["saved"])
        self.assertEqual(cb.tick(noon + 86400 * 5), "same")                 # 夜里不开机的，白天补看
        with db.use_bot("111111"):
            db.set_config("sms_daily_limit", "8")
        self.site.down = True
        self.assertEqual(cb.tick(noon + 86400 * 7), "failed")
        self.assertEqual(cb.tick(noon + 86400 * 7 + 600), "")               # 没存上隔一小时再试
        self.site.down = False
        self.assertEqual(cb.tick(noon + 86400 * 7 + 3700), "saved")
        self.assertEqual(cb.state()["err"], "")

    def test_manual(self):
        self.fill()
        cb.start(True)
        self.assertIn("一样", cb.save_now())
        for i in range(cb.MANUAL_PER_DAY):
            with db.use_bot("111111"):
                db.set_config("sms_daily_limit", str(20 + i))
            self.assertEqual(cb.save_now(), "存好了。")
        with db.use_bot("111111"):
            db.set_config("sms_daily_limit", "99")
        with self.assertRaises(cb.CloudError):
            cb.save_now()

    def test_wipe(self):
        """收尾清空之前先留一份；官网连不上也不拦收尾，之后补传。"""
        self.fill()
        code = cb.start(True)
        self.site.down = True
        with db.use_bot("111111"):
            season.wipe()
            self.assertEqual(terms.custom(), {})
        for _ in range(100):
            if cb._sending.acquire(timeout=1):
                cb._sending.release()
            if cb.state().get("tried"):
                break
            time.sleep(0.02)
        out = cb._outbox()
        self.assertEqual(len(out), 1)
        self.assertNotIn(SECRET, out[0].read_text())
        self.site.down = False
        cb.tick(time.time() + 3700)
        self.assertEqual(cb._outbox(), [])
        d = cb.find(code)
        wipe = next(c for c in d["copies"] if c["kind"] == "wipe")
        self.assertEqual(cb.find(code, wipe["id"])["pack"]["bots"][0]["s"]["words"]["words"], {"微信": "群聊天"})

    def test_wipe_never_blocked(self):
        self.fill()
        with db.use_bot("111111"), mock.patch.object(cb, "on", side_effect=RuntimeError("坏了")):
            season.wipe()
            self.assertEqual(terms.custom(), {})

    def test_undo(self):
        self.fill()
        b = sb.pack()["bots"][0]
        with db.use_bot("111111"):
            db.set_config("sms_daily_limit", "50")
        cb.keep_undo({"111111": ["settings"]})
        sb.apply("111111", b, ["settings"], sb.machine())
        self.assertEqual(cb.undo(), [])
        with db.use_bot("111111"):
            self.assertEqual(db.get_config("sms_daily_limit"), "50")
        self.assertIsNone(cb.undo_info())

    def test_stop(self):
        self.fill()
        cb.start(True)
        self.site.down = True
        with self.assertRaises(cb.CloudError):
            cb.stop()
        self.assertTrue(cb.on())                                            # 官网没删成，不能说停了
        self.site.down = False
        cb.stop()
        self.assertEqual((self.site.sets, cb.on()), ({}, False))


class Page(Base):
    def setUp(self):
        super().setUp()
        ip = mock.patch("changri.core.netcheck.public_ip_cached", return_value="1.2.3.4")
        ip.start()
        self.addCleanup(ip.stop)
        self.fill()
        self.login()

    def login(self, name="boss", role="owner"):
        from changri.admin import create_app
        self.app = create_app()
        webusers.create_user(name, "longenough1", role)
        self.c = self.app.test_client()
        self.c.post("/login", data={"username": name, "password": "longenough1", "_csrf": self.csrf("/login")})

    def csrf(self, url):
        return re.search(r'name="_csrf" value="([^"]+)"', self.c.get(url).get_data(as_text=True)).group(1)

    def post(self, url, **d):
        return self.c.post(url, data={"_csrf": self.csrf("/setbackup"), **d}, follow_redirects=True).get_data(as_text=True)

    def test_flow(self):
        h = self.c.get("/setbackup").get_data(as_text=True)
        for x in ("同意，开始存", "重装后怎么恢复", "LLBot", "ip-whitelist", "/b/111111/qqlink?view=guide", TOKEN):
            self.assertIn(x, h)
        h = self.post("/setbackup/start", secrets="1")
        code = cb.show(cb.state()["code"])
        self.assertIn(code, h)
        self.assertIn("我存好了", h)
        self.assertNotIn("我存好了", self.post("/setbackup/seen"))
        self.assertIn(code, self.c.get("/setbackup/code.txt").get_data(as_text=True))
        f = self.c.get("/setbackup/file").get_data(as_text=True)
        for x in (SECRET, TOKEN, code):
            self.assertNotIn(x, f)
        # 换一台全新的机器：还没有机器人也能打开、一键找回
        self.machine()
        self.login()
        self.assertIn("/setbackup", self.c.get("/wizard").get_data(as_text=True))
        self.assertIn("恢复码是 16 个", self.post("/setbackup/find", code="abc"))
        h = self.post("/setbackup/find", code=code)
        self.assertIn("接回机器人：甲号", h)
        self.assertNotIn(SECRET, h)
        d = {"t": re.search(r'name="t" value="([^"]+)"', h).group(1), "bots": "1", "small": "1", "adopt": "1", "to_111111": "111111", "s_111111": re.findall(r'name="s_111111" value="(\w+)"', h)}
        h = self.post("/setbackup/restore", **d)
        self.assertIn("接回了机器人：甲号", h)
        self.assertNotIn("要你自己看一下", h)
        with db.use_bot("111111"):
            self.assertEqual(terms.custom(), {"微信": "群聊天"})
        self.assertTrue(cb.on())
        self.assertIn("放得太久", self.post("/setbackup/restore", **d))          # 用过就作废

    def test_upload_to_another_bot(self):
        import io
        raw = sb.dump(sb.pack())
        self.machine()
        botconf.add_account("333333", SECRET, "丙号")
        self.login()
        r = self.c.post("/setbackup/upload", data={"_csrf": self.csrf("/setbackup"), "file": (io.BytesIO(raw), "x.json")}, follow_redirects=True)
        h = r.get_data(as_text=True)
        self.assertIn("先不恢复", h)
        t = re.search(r'name="t" value="([^"]+)"', h).group(1)
        h = self.c.get(f"/setbackup/restore?t={t}&to_111111=333333").get_data(as_text=True)
        self.assertNotIn("checked", h.split("name=\"s_111111\"", 1)[1].split("</form>")[0])      # 别的机器人的设置：一项都不替他勾
        self.post("/setbackup/restore", t=t, to_111111="333333", s_111111=["words"])
        with db.use_bot("333333"):
            self.assertEqual(terms.custom(), {"微信": "群聊天"})
            self.assertEqual(rpg.places(), [])
        self.assertIn("退回恢复之前", self.c.get("/setbackup").get_data(as_text=True))
        self.post("/setbackup/undo")
        with db.use_bot("333333"):
            self.assertEqual(terms.custom(), {})

    def test_owner_only(self):
        from changri.admin.remote import is_blocked_path
        self.assertTrue(is_blocked_path("/setbackup/code.txt") and is_blocked_path("/setbackup"))
        self.login("helper", "admin")
        for u in ("/setbackup", "/setbackup/file", "/setbackup/code.txt", "/setbackup/restore"):
            self.assertEqual(self.c.get(u).status_code, 403)
        self.assertNotIn("备份设置", self.c.get("/b/111111/settings").get_data(as_text=True))


class SeasonSettings(Base):
    def test_multi_format_preserves_identity(self):
        key = "111111:" + "b" * 32
        data = {"app": sb.APP, "v": 2, "bots": [
            {"id": key, "name": "海边", "s": {"groups": {"backstage_group": "111111|海边后台"}}},
            {"id": "111111:../", "name": "错误", "s": {}},
        ]}
        result = sb.load(sb.dump(data))
        self.assertEqual(result["bots"], data["bots"][:1])
        self.assertEqual(result["v"], 2)

    @unittest.skipUnless(hasattr(db, "workspace_key"), "需要季度独立存储")
    def test_two_backstage_groups_export_restore_and_undo(self):
        from changri.core import announce, seasonstore
        botconf.add_account("111111", SECRET)
        with db.use_bot("111111"):
            announce.set_backstage("111111", "春日后台")
            self.assertEqual(sb.pack()["v"], 1)
            key = seasonstore.create_store()
            target = "111111:" + key
            with seasonstore.use_store(key):
                announce.set_backstage("111111", "海边后台")
                saved = sb.load(sb.dump(sb.pack()))
                self.assertEqual(announce.get_staff_notice(), ("111111", "海边后台"))
                announce.set_backstage("111111", "新后台")
            self.assertEqual(announce.get_staff_notice(), ("111111", "春日后台"))
            first, second = saved["bots"]
            self.assertEqual(first["s"]["groups"]["backstage_group"], "111111|春日后台")
            self.assertEqual(second["id"], target)
            self.assertEqual(second["s"]["groups"]["backstage_group"], "111111|海边后台")
            cb.keep_undo({target: ["groups"]})
            self.assertEqual(sb.apply(target, second, ["groups"]), [])
            with seasonstore.use_store(key):
                self.assertEqual(announce.get_staff_notice(), ("111111", "海边后台"))
            sb.apply("111111", second, ["groups"])
            self.assertEqual(announce.get_staff_notice(), ("111111", "春日后台"))
            self.assertEqual(cb.undo(), [])
            with seasonstore.use_store(key):
                self.assertEqual(announce.get_staff_notice(), ("111111", "新后台"))
            self.assertEqual(announce.get_staff_notice(), ("111111", "春日后台"))

            # 旧备份里的后台群已经分给另一季时，不能抢回来。
            old = {"id": "111111", "s": {"groups": {"backstage_group": "111111|新后台"}}}
            self.assertTrue(sb.apply("111111", old, ["groups"]))
            self.assertEqual(announce.get_staff_notice(), ("111111", "春日后台"))


if __name__ == "__main__":
    unittest.main()
