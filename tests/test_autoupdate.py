"""落后太多时自动更新：该不该更新（decide）、更新前检查（pre_check）、更新后检查（post_check）、后台提示和设置页。"""
import asyncio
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
_tmp = Path(tempfile.mkdtemp())
os.environ["CHANGRI_DB_PATH"] = str(_tmp / "a.db")
os.environ["QQ_BOTS"] = "[]"
import changri.admin as admin_mod  # noqa: E402

os.environ.pop("ADMIN_PASSWORD", None)
os.environ.pop("FLASK_SECRET_KEY", None)
from changri.admin import create_app  # noqa: E402
from changri.core import autoupdate, errlog, updater, webusers  # noqa: E402
from changri.core.db import get_conn, init_db, set_config  # noqa: E402
from changri.platform import layout  # noqa: E402


def at(hm: str) -> float:
    """今天本地时间 hm 的时间戳。"""
    h, m = map(int, hm.split(":"))
    t = time.localtime()
    return time.mktime((t.tm_year, t.tm_mon, t.tm_mday, h, m, 0, 0, 0, -1))


def info(n=3, version="0.2.0", **flags):
    pend = [{"version": f"0.1.{i + 1}", "date": "", "auto": True, "urgent": False} for i in range(n)]
    for c in pend:
        c.update(flags)
    return {"version": version, "newer": True, "pending": pend, "size": 1000}


class Base(unittest.TestCase):
    def setUp(self):
        init_db()
        with get_conn() as c:
            c.execute("DELETE FROM config")
            c.execute("PRAGMA foreign_keys=OFF")
            c.execute("DELETE FROM room_lines")
        self.data = Path(tempfile.mkdtemp())


class DecideTests(Base):
    def test_behind_enough(self):
        self.assertEqual(autoupdate.decide(info(3), data_dir=self.data), (True, "落后 3 个版本"))
        ok, why = autoupdate.decide(info(2), data_dir=self.data)
        self.assertFalse(ok)
        self.assertIn("只落后 2 个", why)

    def test_setting_changes_threshold(self):
        set_config("auto_update_behind", "1")
        self.assertTrue(autoupdate.decide(info(1), data_dir=self.data)[0])

    def test_old_release_date(self):
        i = info(1)
        i["pending"][0]["date"] = "2026-01-01"
        ok, why = autoupdate.decide(i, now=at("05:00"), data_dir=self.data)
        self.assertTrue(ok)
        self.assertIn("天", why)

    def test_disabled(self):
        set_config("auto_update_enabled", "0")
        self.assertFalse(autoupdate.decide(info(5), data_dir=self.data)[0])

    def test_manual_only_version_blocks(self):
        i = info(5)
        i["pending"][2]["auto"] = False
        self.assertEqual(autoupdate.decide(i, data_dir=self.data), (False, "中间有作者要求手动更新的版本"))

    def test_urgent_skips_threshold_and_skip(self):
        i = info(1)
        i["pending"][0]["urgent"] = True
        set_config("update_skip", "0.2.0")
        self.assertEqual(autoupdate.decide(i, data_dir=self.data), (True, "有重要更新，不等时段，半小时没人写戏就装"))

    def test_pause_before_urgent(self):
        with mock.patch.object(updater, "paused", return_value=True):
            self.assertFalse(autoupdate.decide(dict(info(1), gray=True, pending=[{"urgent": True}]))[0])

    def test_beta_installs_without_waiting_behind(self):
        """测试名单里的机器：测试版不等落后几个版本，空闲时段里就装；主人点了「这次先不更新」照样尊重。"""
        i = dict(info(1), beta=True)
        self.assertTrue(autoupdate.decide(i, data_dir=self.data)[0])
        set_config("update_skip", "0.2.0")
        self.assertFalse(autoupdate.decide(i, data_dir=self.data)[0])

    def test_skipped_version_not_auto(self):
        set_config("update_skip", "0.2.0")
        self.assertFalse(autoupdate.decide(info(5), data_dir=self.data)[0])

    def test_failed_version_not_retried(self):
        (self.data / "update_failed.json").write_text(json.dumps({"to": "0.2.0", "ts": int(time.time())}))
        self.assertFalse(autoupdate.decide(info(5), data_dir=self.data)[0])
        self.assertTrue(autoupdate.decide(info(5, version="0.3.0"), data_dir=self.data)[0])   # 出了更新的版本再试

    def test_failed_version_retried_once_next_day(self):
        """回滚过的版本隔一天再自动试一次；第二次还不行就等下一版（2026-12-02）。"""
        (self.data / "update_failed.json").write_text(json.dumps({"to": "0.2.0", "ts": int(time.time()) - 25 * 3600}))
        self.assertTrue(autoupdate.decide(info(5), data_dir=self.data)[0])
        (self.data / "update_failed.json").write_text(json.dumps({"to": "0.2.0", "tries": 2, "ts": int(time.time()) - 25 * 3600}))
        self.assertFalse(autoupdate.decide(info(5), data_dir=self.data)[0])


class WindowTests(unittest.TestCase):
    def test_parse(self):
        self.assertEqual(autoupdate.parse_window("04:00-06:00"), (240, 360))
        self.assertEqual(autoupdate.parse_window("23:30～1:00"), (1410, 60))
        self.assertIsNone(autoupdate.parse_window("4点到6点"))
        self.assertIsNone(autoupdate.parse_window("04:00-04:00"))
        self.assertIsNone(autoupdate.parse_window("25:00-26:00"))

    def test_in_window_across_midnight(self):
        win = (1410, 60)
        self.assertTrue(autoupdate.in_window(1420, win))
        self.assertTrue(autoupdate.in_window(30, win))
        self.assertFalse(autoupdate.in_window(60, win))
        self.assertFalse(autoupdate.in_window(600, win))


class PreCheckTests(Base):
    def test_ok_in_window(self):
        self.assertEqual(autoupdate.pre_check(info(), now=at("04:30"), data_dir=self.data), "")

    def test_outside_window(self):
        self.assertIn("不在自动更新时段", autoupdate.pre_check(info(), now=at("12:00"), data_dir=self.data))
        # 紧急版本不等时段：白天也装；但有人在写戏照样等
        self.assertEqual(autoupdate.pre_check(info(urgent=True), now=at("12:00"), data_dir=self.data), "")

    def test_recent_play_blocks(self):
        now = at("04:30")
        with get_conn() as c:
            c.execute("PRAGMA foreign_keys=OFF")
            c.execute("INSERT INTO room_lines(room_id, ts, text) VALUES (1, ?, '戏')", (int(now) - 600,))
        self.assertIn("写戏", autoupdate.pre_check(info(), now=now, data_dir=self.data))
        self.assertEqual(autoupdate.pre_check(info(), now=now + 3600, data_dir=self.data), "")

    def test_urgent_daytime_still_waits_for_quiet(self):
        now = at("12:00")
        with get_conn() as c:
            c.execute("PRAGMA foreign_keys=OFF")
            c.execute("INSERT INTO room_lines(room_id, ts, text) VALUES (1, ?, '戏')", (int(now) - 600,))
        self.assertIn("写戏", autoupdate.pre_check(info(urgent=True), now=now, data_dir=self.data))      # 紧急也不在跑戏时更新
        self.assertEqual(autoupdate.pre_check(info(urgent=True), now=now + 3600, data_dir=self.data), "")

    def test_lovemail_time_blocks(self):
        set_config("lovemail_delivery_time", "04:45")
        self.assertEqual(autoupdate.pre_check(info(), now=at("04:20"), data_dir=self.data), "心动信派送前后")
        set_config("lovemail_enabled", "0")
        self.assertEqual(autoupdate.pre_check(info(), now=at("04:20"), data_dir=self.data), "")

    def test_deliver_now_pending_blocks(self):
        set_config("lovemail_deliver_now", "1")
        self.assertEqual(autoupdate.pre_check(info(), now=at("04:30"), data_dir=self.data), "心动信派送前后")

    def test_disk_space(self):
        with mock.patch.object(autoupdate.shutil, "disk_usage", return_value=mock.Mock(free=1)):
            self.assertIn("磁盘空间不够", autoupdate.pre_check(info(), now=at("04:30"), data_dir=self.data))


class MaybeUpdateTests(Base):
    def test_installs_when_all_ok(self):
        with mock.patch.object(layout, "INSTALLED", True), mock.patch.object(updater, "check", return_value=info(3)), \
                mock.patch.object(autoupdate, "pre_check", return_value=""), mock.patch.object(autoupdate, "DATA_DIR", self.data), \
                mock.patch.object(updater, "update_now", return_value={"to": "0.2.0"}) as up:
            self.assertEqual(autoupdate.maybe_update({"bots_online": 1}), "0.2.0")
        up.assert_called_once_with(extra={"bots_online": 1, "auto": True})

    def test_nothing_when_not_idle(self):
        with mock.patch.object(layout, "INSTALLED", True), mock.patch.object(updater, "check", return_value=info(3)), \
                mock.patch.object(autoupdate, "pre_check", return_value="不在自动更新时段"), \
                mock.patch.object(updater, "update_now") as up:
            self.assertEqual(autoupdate.maybe_update({}), "")
        up.assert_not_called()

    def test_dev_checkout_never(self):
        with mock.patch.object(layout, "INSTALLED", False), mock.patch.object(updater, "check") as ck:
            self.assertEqual(autoupdate.maybe_update({}), "")
        ck.assert_not_called()

    def test_network_error_quiet(self):
        with mock.patch.object(layout, "INSTALLED", True), mock.patch.object(updater, "check", side_effect=updater.UpdateError("x")):
            self.assertEqual(autoupdate.maybe_update({}), "")


class PostCheckTests(Base):
    def run_check(self, pending, bots=1, http=True, jobs=("a", "b")):
        sleeps = []

        async def fake_sleep(s):
            sleeps.append(s)
        fake_bots = {str(i): object() for i in range(bots)}
        sched = mock.Mock(get_jobs=lambda: [mock.Mock(id=j) for j in jobs])
        with mock.patch.object(updater, "read_pending", return_value=pending), \
                mock.patch.object(updater, "confirm_healthy") as ok, mock.patch.object(updater, "request_rollback") as rb, \
                mock.patch("nonebot.get_bots", return_value=fake_bots), \
                mock.patch.dict(sys.modules, {"nonebot_plugin_apscheduler": mock.Mock(scheduler=sched)}), \
                mock.patch.object(autoupdate, "_http_ok", return_value=http):
            res = asyncio.run(autoupdate.post_check(time.time() - 100, sleep=fake_sleep))
        return res, ok, rb, sleeps

    def test_pass_confirms(self):
        res, ok, rb, _ = self.run_check({"bots_online": 1, "jobs": ["a", "b"]})
        self.assertEqual(res, "通过")
        ok.assert_called_once()
        rb.assert_not_called()

    def test_no_pending_does_nothing(self):
        res, ok, rb, _ = self.run_check(None)
        self.assertEqual(res, "没有待确认的更新")
        ok.assert_not_called()
        rb.assert_not_called()

    def test_bots_missing_waits_then_rolls_back(self):
        res, ok, rb, sleeps = self.run_check({"bots_online": 2}, bots=1)
        self.assertIn("机器人没全连上", res)
        self.assertEqual(sum(sleeps), autoupdate.BOTS_WAIT)
        rb.assert_called_once()
        ok.assert_not_called()

    def test_bots_refused_by_qq_not_blamed_on_update(self):
        """新版本起来后 QQ 明说 AppSecret 不对 / 白名单没加：机器人连不上不怪更新，不回滚，不然一直卡在旧版（2026-12-02）。"""
        for src in (errlog.AUTH_SOURCE, errlog.WHITELIST_SOURCE):
            rows = [{"ts": int(time.time()), "kind": "config", "source": src}]
            with mock.patch.object(errlog, "read_all", return_value=rows):
                res, ok, rb, _ = self.run_check({"bots_online": 2}, bots=1)
            self.assertEqual(res, "通过")
            rb.assert_not_called()

    def test_admin_down_rolls_back(self):
        res, _, rb, _ = self.run_check({}, http=False)
        self.assertIn("设置平台打不开", res)
        rb.assert_called_once()

    def test_missing_job_rolls_back(self):
        res, _, rb, _ = self.run_check({"jobs": ["a", "lovemail_tick"]})
        self.assertIn("lovemail_tick", res)
        rb.assert_called_once()

    def test_one_shot_job_from_old_snapshot_ignored(self):
        # 旧版刚启动不到 90 秒就点了更新：清单里记着还没跑的 ext_boot_confirm，新版起来时它早跑完了，不能算「少了」
        res, ok, rb, _ = self.run_check({"bots_online": 1, "jobs": ["a", "ext_boot_confirm", "usage_on_connect"]})
        self.assertEqual(res, "通过")
        ok.assert_called_once()
        rb.assert_not_called()

    def test_random_job_id_from_old_snapshot_ignored(self):
        # 旧版记下的、扩展里没写 id 的定时任务（每次启动随机 32 位 id），新版里换了一个 id，不能算「少了」
        res, ok, rb, _ = self.run_check({"bots_online": 1, "jobs": ["a", "4b03d2bd759f4cfdb0dd462a65f981b3"]})
        self.assertEqual(res, "通过")
        rb.assert_not_called()

    def test_job_without_id_compared_by_function(self):
        def job(jid, ref):
            return mock.Mock(id=jid, func_ref=ref)
        self.assertEqual(autoupdate._job_key(job("lovemail_tick", "x:y")), "lovemail_tick")
        self.assertEqual(autoupdate._job_key(job("4b03d2bd759f4cfdb0dd462a65f981b3", "ext_x:nightly")), "fn:ext_x:nightly")
        sched = mock.Mock(get_jobs=lambda: [job("9" * 32, "ext_x:nightly")])
        with mock.patch.dict(sys.modules, {"nonebot_plugin_apscheduler": mock.Mock(scheduler=sched)}), \
                mock.patch.object(autoupdate, "_http_ok", return_value=True):
            self.assertEqual(autoupdate.check_once({"jobs": ["fn:ext_x:nightly"]}, time.time()), [])
            self.assertIn("fn:ext_y:gone", "".join(autoupdate.check_once({"jobs": ["fn:ext_y:gone"]}, time.time())))

    def test_error_burst_rolls_back(self):
        rows = [{"ts": int(time.time()), "kind": "error"}] * autoupdate.ERROR_LIMIT
        with mock.patch.object(errlog, "read_all", return_value=rows):
            res, _, rb, _ = self.run_check({})
        self.assertIn("报错", res)
        rb.assert_called_once()

    def test_old_pending_without_snapshot_still_checks(self):
        """从老版本手动更新上来的：待确认记录里没有更新前的样子，只查能对照不需要的几项。"""
        res, ok, _, _ = self.run_check({"from": "0.1.0", "to": "0.2.0"}, bots=0)
        self.assertEqual(res, "通过")
        ok.assert_called_once()


class TellBackstageTests(Base):
    """更新完在后台群说一声（2026-12-10）：成功了说更新到哪版、改了什么；没装好退回了也说；没设后台群不发，不退回公告群。"""

    def setUp(self):
        super().setUp()
        from changri.core import announce
        self.announce = announce
        self.sent = []

        async def fake_send(bot, gid, text, **kw):
            self.sent.append((bot, gid, text))
            return 1
        p = mock.patch("changri.core.qqsend.send_text_to_group", side_effect=fake_send)
        p.start()
        self.addCleanup(p.stop)
        self.bots = mock.patch("nonebot.get_bots", return_value={"b1": "BOT1"})
        self.bots.start()
        self.addCleanup(self.bots.stop)

    def test_done_text_lists_changes(self):
        updater.remember_changes(updater.parse_changes([
            {"version": "9.1.0", "features": ["新功能甲"], "fixes": ["修好乙"]},
            {"version": "9.0.9", "features": ["新功能丙"], "fixes": []},
            {"version": "9.0.8", "features": ["旧的不列"], "fixes": []}]))
        t = autoupdate.done_text({"from": "9.0.8", "to": "9.1.0", "auto": True})
        self.assertIn("在空闲时自动更新到 9.1.0", t)
        self.assertIn("原来是 9.0.8", t)
        for x in ("新功能甲", "新功能丙", "修好乙"):
            self.assertIn(x, t)
        self.assertNotIn("旧的不列", t)

    def test_done_text_caps_long_list(self):
        updater.remember_changes(updater.parse_changes([{"version": "9.2.0", "features": [f"功能{i}" for i in range(12)], "fixes": []}]))
        t = autoupdate.done_text({"from": "9.1.0", "to": "9.2.0"})
        self.assertIn("功能7", t)
        self.assertNotIn("功能8", t)
        self.assertIn("还有 4 条", t)
        self.assertNotIn("自动", t.splitlines()[0])        # 手动点的更新不说「自动」

    def test_done_text_without_notes(self):
        t = autoupdate.done_text({"from": "1.0.0", "to": "77.0.0"})
        self.assertIn("「更新」页", t)

    def test_sends_to_backstage_only(self):
        self.announce.set_announce("b1", "ANN")
        self.assertEqual(asyncio.run(autoupdate.tell_backstage("hi")), 0)       # 没设后台群：不退回公告群
        self.assertEqual(self.sent, [])
        self.announce.set_backstage("b1", "BACK")
        self.assertEqual(asyncio.run(autoupdate.tell_backstage("hi")), 1)
        self.assertEqual(self.sent, [("BOT1", "BACK", "hi")])

    def test_offline_bot_skipped(self):
        self.announce.set_backstage("b2", "BACK")
        self.assertEqual(asyncio.run(autoupdate.tell_backstage("hi")), 0)

    def test_post_check_pass_tells_backstage(self):
        self.announce.set_backstage("b1", "BACK")
        sched = mock.Mock(get_jobs=lambda: [])
        with mock.patch.object(updater, "read_pending", return_value={"from": "1.0.0", "to": "1.0.1"}), \
                mock.patch.object(updater, "confirm_healthy"), mock.patch.object(updater, "request_rollback"), \
                mock.patch.dict(sys.modules, {"nonebot_plugin_apscheduler": mock.Mock(scheduler=sched)}), \
                mock.patch.object(autoupdate, "_http_ok", return_value=True):
            res = asyncio.run(autoupdate.post_check(time.time() - 100))
        self.assertEqual(res, "通过")
        self.assertEqual(len(self.sent), 1)
        self.assertIn("1.0.1", self.sent[0][2])

    def test_failed_told_once(self):
        self.announce.set_backstage("b1", "BACK")
        p = self.data / "update_failed.json"
        p.write_text(json.dumps({"from": "1.0.0", "to": "1.0.1", "auto": True, "tries": 1, "ts": int(time.time()),
                                 "message": "更新到 1.0.1 后检查没通过（数据库读不了（OperationalError））"}), encoding="utf-8")
        self.assertTrue(asyncio.run(autoupdate.tell_failed(self.data)))
        text = self.sent[0][2]
        self.assertIn("已经自动退回到 1.0.0", text)
        self.assertIn("过一天会自动再试", text)
        self.assertNotIn("OperationalError", text)             # 程序的字不往群里发
        self.assertFalse(asyncio.run(autoupdate.tell_failed(self.data)))
        self.assertEqual(len(self.sent), 1)
        self.assertEqual(autoupdate.note(self.data)["kind"], "failed")   # 后台顶上的提示照旧

    def test_old_failure_not_told(self):
        p = self.data / "update_failed.json"
        p.write_text(json.dumps({"from": "1.0.0", "to": "1.0.1", "ts": int(time.time()) - 3 * 86400}), encoding="utf-8")
        self.assertFalse(asyncio.run(autoupdate.tell_failed(self.data)))


class NoteTests(Base):
    def test_note_and_seen(self):
        self.assertIsNone(autoupdate.note(self.data))
        (self.data / "update_auto.json").write_text(json.dumps({"from": "0.1.0", "to": "0.2.0", "ts": 1}))
        self.assertEqual(autoupdate.note(self.data)["kind"], "done")
        (self.data / "update_failed.json").write_text(json.dumps({"from": "0.1.0", "to": "0.3.0", "message": "回到 0.1.0"}))
        self.assertEqual(autoupdate.note(self.data)["kind"], "failed")            # 失败的先说
        autoupdate.mark_seen(self.data)
        self.assertIsNone(autoupdate.note(self.data))


def token(client, path="/login"):
    html = client.get(path).get_data(as_text=True)
    return re.search(r'name="_csrf" value="([0-9a-f]+)"', html).group(1)


class PageTests(Base):
    def setUp(self):
        super().setUp()
        with get_conn() as c:
            c.execute("DELETE FROM web_users")
        admin_mod._fails.clear()
        self.c = create_app().test_client()
        webusers.create_user("boss", "longenough1", "owner")
        self.c.post("/login", data={"username": "boss", "password": "longenough1", "_csrf": token(self.c)})

    def test_update_button_before_any_notes(self):
        """有新版本：「立即更新」排在所有说明前面；已装版本的说明收着、在最底下。"""
        updater.remember_changes(updater.parse_changes([{"version": "9.0.2", "features": ["旧功能"], "fixes": []}]))
        set_config("update_latest", "9.0.3")
        info = {"newer": True, "version": "9.0.3", "current": "9.0.2", "size": 1, "features": ["新东西"], "fixes": [], "notes": ""}
        with mock.patch.object(updater, "current_version", return_value="9.0.2"), mock.patch.object(updater, "check", return_value=info):
            html = self.c.get("/update").get_data(as_text=True)
        set_config("update_latest", "")
        at = [html.index(x) for x in ("有新版本 9.0.3", "立即更新", "<li>新东西", "<h2>自动更新", "<li>旧功能")]
        self.assertEqual(at, sorted(at))
        self.assertIn('<details class="chg-d plain"><summary>这一版更新了什么', html)

    def test_update_page_lists_what_this_version_changed(self):
        """更新装好以后（没有更新的版本了），「更新」页照样列出现在这一版更新了什么；自动更新跳过了几版的，列出这几版的。"""
        changes = [{"version": "9.0.2", "features": ["新功能二"], "fixes": ["修二"]},
                   {"version": "9.0.1", "features": ["新功能一"], "fixes": []},
                   {"version": "9.0.0", "features": ["旧的"], "fixes": []}]
        updater.remember_changes(updater.parse_changes(changes))
        set_config("update_latest", "")
        with mock.patch.object(updater, "current_version", return_value="9.0.2"):
            html = self.c.get("/update").get_data(as_text=True)
            self.assertIn("这一版更新了什么", html)
            self.assertIn("新功能二", html)
            self.assertNotIn("新功能一", html)
            auto_file = autoupdate.DATA_DIR / "update_auto.json"
            auto_file.write_text(json.dumps({"ts": time.time(), "from": "9.0.0", "to": "9.0.2"}), encoding="utf-8")
            try:
                html = self.c.get("/update").get_data(as_text=True)
            finally:
                auto_file.unlink()
            self.assertIn("从 9.0.0 更新到 9.0.2", html)
            self.assertIn("新功能一", html)
            self.assertNotIn("旧的", html)
        self.assertEqual(updater.installed_changes("8.0.0"), [])                     # 没存过这一版的说明：什么都不列

    def test_midseason_review(self):
        from changri.core import updateguard, repair
        info = dict(newer=True, version="9.0.3", size=0, app=dict(sha256="a"*64), repair="修复短信")
        rows = [dict(label="索罗", name="海边", busy=True, status="进行中")]
        with mock.patch.object(updater, "check", return_value=info), mock.patch.object(updateguard, "review", return_value=rows):
            page = self.c.get("/update?check=1").get_data(as_text=True)
            self.assertIn("索罗 · 海边", page)
            self.assertIn("暂停并备份更新", page)
            self.assertIn(repair.ticket(info,rows),page)
            self.assertNotIn("立即更新", page)
            info.pop("repair")
            self.assertNotIn("暂停并备份更新", self.c.get("/update?check=1").get_data(as_text=True))
        set_config("update_latest","")

    def test_update_page_shows_and_saves_settings(self):
        html = self.c.get("/update").get_data(as_text=True)
        self.assertIn("自动更新", html)
        self.assertIn('type="time" name="win_from" value="04:00"', html)
        tok = token(self.c, "/update")
        html = self.c.post("/update/auto", data={"_csrf": tok, "auto_update_behind": "5", "auto_update_days": "7", "win_from": "03:00", "win_to": "05:30"},
                           follow_redirects=True).get_data(as_text=True)
        self.assertIn("已保存", html)
        self.assertFalse(autoupdate.enabled())                       # 没勾开关 = 关
        self.assertEqual((autoupdate.behind_limit(), autoupdate.days_limit(), autoupdate.window_text()), (5, 7, "03:00-05:30"))
        html = self.c.post("/update/auto", data={"_csrf": tok, "on": "1", "win_from": "03:00", "win_to": "03:00"}, follow_redirects=True).get_data(as_text=True)
        self.assertIn("两个不一样的时间", html)
        self.assertTrue(autoupdate.enabled())
        self.assertEqual(autoupdate.window_text(), "03:00-05:30")

    def test_banner_after_auto_update(self):
        with mock.patch.object(autoupdate, "DATA_DIR", self.data):
            (self.data / "update_auto.json").write_text(json.dumps({"from": "0.1.0", "to": "0.2.0", "ts": int(time.time())}))
            html = self.c.get("/accounts").get_data(as_text=True)
            self.assertIn("自动从 0.1.0 更新到 0.2.0", html)
            tok = token(self.c, "/accounts")
            html = self.c.post("/update/auto/seen", data={"_csrf": tok, "next": "/accounts"}, follow_redirects=True).get_data(as_text=True)
            self.assertNotIn("自动从 0.1.0 更新到 0.2.0", html)
            r = self.c.post("/update/auto/seen", data={"_csrf": tok, "next": "//evil.example"})
            self.assertNotIn("evil", r.headers["Location"])


if __name__ == "__main__":
    unittest.main()
