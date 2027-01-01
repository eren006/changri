"""同时开着几个季度：小号掉线每个季度都提醒、都能切到小手机；扩展的定时任务每个季度都跑。"""
import asyncio
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ["QQ_BOTS"] = "[]"
import nonebot

nonebot.init()
from changri.core import admins, botconf, db, extensions, outage, qqmanager, qqpool, season, seasonstore, seasonwork

nonebot.require("nonebot_plugin_apscheduler")
from changri import ext_api as api
from changri.plugins import qqwatch


class SeasonSplit(unittest.TestCase):
    def setUp(self):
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
        self.sea, self.old = seasonstore.create_store(), seasonstore.create_store()    # old：已经收尾的季度
        for k, name in (("", "春日"), (self.sea, "海边"), (self.old, "往季")):
            with seasonwork.scope(k):
                self.assertTrue(season.book(name, "2026-12-20", "2027-01-20")[0])
                db.set_config("phone_enabled", "0")
                with db.get_conn() as c:
                    c.execute("UPDATE seasons SET status=?", ("ended" if k == self.old else "running",))
                    c.execute("INSERT INTO roles(id,name,member_openid,created_ts) VALUES(1,?,?,0)", (name + "甲", name))
        db.set_config("qqdown_phone_fallback", "1")
        db.set_config("phone_base_url", "http://9.9.9.9:5092")
        db.set_config("phone_net_last", json.dumps({"state": "ok"}))

    def cfg(self, k, field):
        with seasonwork.scope(k):
            return db.get_config(field, "")

    def outage_env(self):
        self.notes, self.told, self.dms = [], [], []
        self.down, self.events = "连不上", [("alert", "连不上")]

        async def notify(text):
            self.notes.append((seasonwork.current_key(), text))

        async def push(rid, text, send, at):
            self.told.append((seasonwork.current_key(), rid, text))
            return (True,)

        class Bot:
            async def send_to_c2c(_, openid, message):
                self.dms.append(openid)

        for t, name, new in ((qqwatch, "_notify", notify), (qqwatch.messaging, "push_to_role_ex", push), (qqwatch, "make_send", lambda: None),
                             (outage, "_restart_phone", lambda: None), (qqwatch.nonebot, "get_bots", lambda: {"111111": Bot()}),
                             (qqpool, "links", lambda: [{"id": 1, "enabled": 1, "name": "A"}]),
                             (qqmanager, "watch", lambda *a, **k: self.events.pop(0) if self.events else None),
                             (qqmanager, "alerted", lambda *a: bool(self.down)), (qqmanager, "down_reason", lambda *a: self.down)):
            p = patch.object(t, name, new)
            p.start()
            self.addCleanup(p.stop)

    def tick(self):
        self.notes.clear(), self.told.clear(), self.dms.clear()
        asyncio.run(qqwatch._tick())

    def test_outage_reaches_every_unfinished_season(self):
        self.outage_env()
        for k, people in (("", ("主",)), (self.sea, ("主", "海边管理员")), (self.old, ("往季管理员",))):
            with seasonwork.scope(k), db.get_conn() as c:
                for p in people:
                    c.execute("INSERT INTO admins(bot_id,member_openid,note,created_ts) VALUES('111111',?,?,0)", (p, p))
        self.tick()
        self.assertEqual([k for k, t in self.notes if "掉线了" in t], ["", self.sea])
        self.assertEqual(sorted(self.dms), sorted(["主", "海边管理员"]))              # 管两季的只收一次
        self.assertEqual([k for k, *_ in self.told], ["", self.sea])
        self.assertIn(f"http://9.9.9.9:5092/p/q/{self.sea}/p", self.told[1][2])          # 海边没单独填网址：用共用的，链接是海边的
        self.assertFalse(any("没准备好" in t for _, t in self.notes))
        self.assertEqual([self.cfg(k, "phone_enabled") for k in ("", self.sea, self.old)], ["1", "1", "0"])
        self.tick()
        self.assertEqual((self.notes, self.told), ([], []))                               # 不重复
        self.down, self.events = "", [("recover", "")]
        self.tick()
        self.assertEqual([k for k, t in self.notes if "已恢复连接" in t], ["", self.sea])
        self.assertEqual([k for k, *_ in self.told], ["", self.sea])
        self.assertEqual([self.cfg(k, "phone_enabled") for k in ("", self.sea)], ["0", "0"])
        self.assertFalse(outage.any_active())

    def test_one_season_error_does_not_stop_the_other(self):
        self.outage_env()
        real = outage.start

        def flaky(link):
            if not seasonwork.current_key():
                raise RuntimeError("坏了")
            return real(link)
        with patch.object(outage, "start", flaky):
            self.tick()
        self.assertEqual([k for k, *_ in self.told], [self.sea])
        self.tick()
        self.assertEqual([k for k, *_ in self.told], [""])                                # 下一轮补上，另一季不重复

    def test_switch_is_shared_and_deleted_link_ends_everywhere(self):
        self.outage_env()
        with seasonwork.scope(self.sea):
            self.assertTrue(outage.enabled())
        db.set_config("qqdown_phone_fallback", "0")
        self.tick()
        self.assertEqual(self.told, [])
        db.set_config("qqdown_phone_fallback", "1")
        self.tick()
        self.assertTrue(outage.any_active())
        with patch.object(qqpool, "links", lambda: []):
            self.tick()
        self.assertEqual([k for k, *_ in self.told], ["", self.sea])
        self.assertFalse(outage.any_active())

    def test_wrapped_original_season_stays_quiet(self):
        self.outage_env()
        with db.get_conn() as c:
            c.execute("UPDATE seasons SET status='ended'")
        self.tick()
        self.assertEqual({k for k, _ in self.notes}, {self.sea})
        self.assertEqual({k for k, *_ in self.told}, {self.sea})

    def test_season_created_during_outage_does_not_keep_phone_on(self):
        from changri.core import parallel
        with patch.object(outage, "_restart_phone", lambda: None):
            outage.start(1)
        key, note = parallel.book("新季", "2027-02-01", "2027-02-10")
        self.assertTrue(key, note)
        self.assertEqual(self.cfg(key, "phone_enabled"), "0")

    def test_extension_job_runs_per_season_where_enabled(self):
        seen = []

        @api.each_team
        def job():
            seen.append(seasonwork.current_key())
            if not seasonwork.current_key():
                raise RuntimeError("坏了")
        asyncio.run(job())
        self.assertEqual(seen, ["", self.sea])                                          # 收尾了的不跑；一季出错不影响另一季
        seen.clear()
        with patch.dict(extensions._module_ext, {__name__: "my_ext"}):
            asyncio.run(job())
            self.assertEqual(seen, [])
            with seasonwork.scope(self.sea):
                db.set_config("ext:my_ext", "1")
            self.assertTrue(extensions.enabled_anywhere("my_ext", user=True))          # 只在新季度打开，重启也会加载
            asyncio.run(job())
            self.assertEqual(seen, [self.sea])
            extensions._set_everywhere("my_ext", "0")
            self.assertFalse(extensions.enabled_anywhere("my_ext", user=True))


if __name__ == "__main__":
    unittest.main()
