"""「设置状态」：后台群里看现在的设置（core/setstatus.py）。"""
import asyncio
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
os.environ.setdefault("CHANGRI_DB_PATH", str(Path(tempfile.mkdtemp()) / "e.db"))
os.environ["QQ_BOTS"] = "[]"
os.environ.setdefault("DRIVER", "~fastapi+~httpx+~websockets")

import nonebot  # noqa: E402
from nonebot.adapters.qq import Adapter, Bot as QBot, GroupMessageCreateEvent  # noqa: E402
from nonebot.adapters.qq.config import BotInfo  # noqa: E402
from nonebot.adapters.qq.exception import ActionFailed  # noqa: E402
from nonebot.drivers import Response  # noqa: E402

from changri.core import admins, announce, extensions, pool, season, setstatus  # noqa: E402
from changri.core.db import get_conn, init_db, set_config  # noqa: E402

try:
    nonebot.get_driver()
except ValueError:
    nonebot.init(qq_bots=[], command_start={"/", ".", "。", ""}, log_level="WARNING")
    nonebot.get_driver().register_adapter(Adapter)
    init_db()
    from changri.core import extensions
    extensions.load_all()

from nonebot.message import handle_event  # noqa: E402

SENT: list = []


def rng(back=1, fwd=5):
    t = time.time()
    return time.strftime("%m%d", time.localtime(t - back * 86400)) + "-" + time.strftime("%m%d", time.localtime(t + fwd * 86400))


class FakeBot(QBot):
    async def send(self, event, message, **kw):
        SENT.append(message)

    allow_md = False

    async def send_to_group(self, group_openid, message, **kw):
        if str(message).startswith("<markdown:"):
            if not self.allow_md:
                raise ActionFailed(Response(400, content=b"{}"))          # 没有 Markdown 权限：QQ 明确拒绝
            SENT.append(f"[{group_openid}] MD:{message}")
            return
        SENT.append(f"[{group_openid}] {message}")


class SetStatusE2E(unittest.TestCase):
    def setUp(self):
        init_db()
        with get_conn() as c:
            for t in ("lovemails", "messages", "rooms", "pool_groups", "seasons", "entrance", "role_groups", "roles", "admins", "admin_codes", "config"):
                c.execute(f"DELETE FROM {t}")
        SENT.clear()
        self.bot = FakeBot(nonebot.get_adapter(Adapter), "B1", BotInfo(id="B1", token="", secret="x" * 16))
        nonebot.get_bots()["B1"] = self.bot
        admins.claim(admins.make_code(), "B1", "ADMIN")
        self.n = 0

    def tearDown(self):
        nonebot.get_bots().pop("B1", None)

    def say(self, text, member="ADMIN", group="G1"):
        self.n += 1
        ev = GroupMessageCreateEvent.model_validate({
            "id": f"e{self.n}", "content": " " + text, "timestamp": "2026-11-13T00:00:00+08:00",
            "author": {"id": member, "member_openid": member, "union_openid": member, "bot": False},
            "group_id": group, "group_openid": group})
        before = len(SENT)
        asyncio.new_event_loop().run_until_complete(handle_event(self.bot, ev))
        return [m if isinstance(m, str) else "<图>" for m in SENT[before:]]

    def test_who_can_see(self):
        set_config("qq_buttons", "0")                      # 发纯文字，好看内容
        self.assertIn("只有管理员能用", self.say("设置状态", member="PLAYER")[0])
        self.assertIn("设置状态（", self.say("设置状态")[0])                       # 没设后台群：管理员在哪都行
        announce.set_backstage("B1", "BACK")
        out = self.say("设置状态")
        self.assertIn("请到后台群", out[0])
        self.assertNotIn("开着的", out[0])
        for cmd in ("设置状态", "查看设置", "当前设置"):
            self.assertIn("开着的", self.say(cmd, member="PLAYER", group="BACK")[0])   # 后台群里谁发都行
        self.assertIn("只有管理员能用", self.say("设置状态", member="PLAYER")[0])

    def test_default(self):
        out = setstatus.text()
        self.assertIn("没有进行中的季度", out)
        self.assertIn("没有停着的功能", out)
        self.assertNotIn("论坛：", out)
        self.assertIn("空着 0 个", out)
        self.assertIn("正在进行：没有", out)

    def test_paused(self):
        set_config("msg_paused", "1")
        set_config("god_off:电话", "1")
        set_config("lovemail_enabled", "0")
        h = time.localtime().tm_hour
        set_config("window_date", f"{(h + 2) % 24}:00-{(h + 3) % 24}:00")
        set_config("rel_deadline", "2020-01-01 20:00")
        stop = "\n".join(setstatus.paused())
        for x in ("短信、礼物和论坛：暂停中", "电话：对所有人关着", "心动信：信箱关着", "约会/电话/微信：现在不在开放时间里"):
            self.assertIn(x, stop)
        self.assertNotIn("电话", setstatus.opened())
        self.assertNotIn("心动信", setstatus.opened())
        self.assertIn("约会", setstatus.opened())
        times = "\n".join(setstatus.times())
        self.assertIn("关系线：01-01 20:00 已截止，玩家不能再改", times)
        self.assertNotIn("派送", times)
        set_config("rel_reopened", "1")
        self.assertIn("重新开放", "\n".join(setstatus.times()))

    def test_off_features_leave_no_trace(self):
        """功能关着：它的时段、上限、截止时间都不出现。"""
        extensions.set_enabled("forum", False)
        extensions.set_enabled("lovemail", False)
        extensions.set_enabled("relations", False)
        extensions.set_enabled("wishes", False)
        set_config("window_forum", "10-23")
        set_config("limit_挂心愿", "2")
        set_config("gongzhi_deadline", "2020-01-01 20:00")
        out = setstatus.text()
        for x in ("论坛", "心动信", "公知", "二表", "关系线", "心愿"):
            self.assertNotIn(x, out)

    def test_limits_and_counts(self):
        set_config("sms_daily_limit", "10")
        set_config("limit_约会", "2")
        out = "\n".join(setstatus.limits())
        self.assertIn("短信：10 条", out)
        self.assertIn("约会：2 次", out)
        self.assertRegex(out, "不限次数：.*礼物")
        self.assertIn("心动信：今天 3 封", out)
        set_config("lovemail_default_limit", "0")
        self.assertIn("心动信：今天不能投", "\n".join(setstatus.limits()))
        pool.register("B1", "P1", "123456")
        self.assertIn("空着 1 个", setstatus.now_counts()[0])

    def test_terms(self):
        from changri.core import terms
        terms.store({"约会": "密会"})
        terms.forget()
        try:
            out = setstatus.text()
            self.assertIn("密会", out)
            self.assertNotIn("约会", out)
        finally:
            terms.reset()
            terms.forget()

    def test_rest_and_collect(self):
        from changri.core import collect
        self.assertIn("睡觉时间：00:00–08:00，不算弧长", setstatus.times())
        set_config("arc_skip_rest", "0")
        self.assertNotIn("睡觉时间", "\n".join(setstatus.times()))
        cid = int(collect.create("最想约谁", "")[1])
        try:
            self.assertIn("正在收集：「最想约谁」", setstatus.now_counts())
        finally:
            collect.delete(cid)
        self.assertNotIn("正在收集", "\n".join(setstatus.now_counts()))

    def test_season_head(self):
        self.say(f"预订季度 甲季 {rng()}")
        self.say("开始季度")
        self.say("设置天数 D3")
        self.assertIn("「甲季」D3，今晚", setstatus.text())

    # ---------- 每晚小结 ----------

    def _at(self, h, m):
        t = time.localtime()
        return time.localtime(time.mktime((t.tm_year, t.tm_mon, t.tm_mday, h, m, 5, 0, 0, -1)))

    def _start(self):
        self.say(f"预订季度 甲季 {rng()}")
        self.say("开始季度")

    def test_report_due(self):
        self.assertFalse(setstatus.report_due(self._at(23, 0)))              # 没有季度
        self._start()
        self.assertFalse(setstatus.report_due(self._at(22, 59)))
        self.assertTrue(setstatus.report_due(self._at(23, 0)))
        self.assertTrue(setstatus.report_due(self._at(23, 40)))              # 到点时没在线，晚一点补
        self.assertFalse(setstatus.report_due(self._at(0, 10)))
        setstatus.mark_report(self._at(23, 0))
        self.assertFalse(setstatus.report_due(self._at(23, 1)))              # 一天一次
        set_config("nightly_report_last", "")
        set_config("nightly_report_hm", "21:30")
        self.assertTrue(setstatus.report_due(self._at(21, 30)))
        self.assertFalse(setstatus.report_due(self._at(23, 0)))
        set_config("nightly_report_hm", "乱写")
        self.assertTrue(setstatus.report_due(self._at(23, 0)))
        set_config("nightly_report", "0")
        self.assertFalse(setstatus.report_due(self._at(23, 0)))

    def test_report_sends_once_to_backstage_only(self):
        from unittest import mock
        from changri.core.db import use_bot
        from changri.plugins import season as plug
        self._start()
        set_config("qq_buttons", "0")
        run = lambda: asyncio.new_event_loop().run_until_complete(plug._nightly_report())
        with mock.patch.object(setstatus.time, "localtime", side_effect=lambda *a, _r=time.localtime, _n=self._at(23, 0): _r(*a) if a else _n):
            announce.set_announce("B1", "ANN")
            SENT.clear()
            run()
            self.assertEqual(SENT, [])                                       # 没设后台群：不发，也不发到公告群
            announce.set_backstage("B1", "BACK")
            run()
            run()
        self.assertEqual(len(SENT), 1)
        self.assertTrue(SENT[0].startswith("[BACK] 🌙 今晚小结"), SENT[0])
        self.assertIn("今天全员一共", SENT[0])
        self.assertIn("开着的", SENT[0])

    def test_today_all(self):
        from changri.core import roles
        self._start()
        a, b = (roles.create_role(n, "B1", f"G{n}", f"M{n}") for n in "甲乙")
        ids = [r["id"] for r in (roles.get_role_by_name("甲"), roles.get_role_by_name("乙"))]
        extensions.set_enabled("forum", False)
        now, key = int(time.time()), season.day_key()
        with get_conn() as c:
            c.execute("INSERT INTO rooms(kind, creator_id, day, start_hm, end_hm, dkey, created_ts) VALUES('约会',?,0,'20:00','21:00',?,?)", (ids[0], key, now))
            for err in ("", "", "已撤回"):
                c.execute("INSERT INTO messages(kind, from_role_id, to_role_id, title, content, day, created_ts, status, error) VALUES('sms',?,?,'','x',?,?,'sent',?)", (*ids, key, now, err))
            c.execute("INSERT INTO lovemails(from_role_id, to_role_id, content, day, created_ts) VALUES(?,?,'x',?,?)", (*ids, key, now + 5))
        out = setstatus.today_all()
        for x in ("约会 1 场", "短信 2 条", "礼物 0 份", "心动信新投 1 封", "心动信派送 0 封", "关系线 0 段"):
            self.assertIn(x, out)
        self.assertNotIn("论坛", "".join(out))                                # 关着又没人用过的不写
        self.assertNotIn("点歌", "".join(out))
        self.assertIn("今天一共：约会 1 场、短信 2 条、心动信新投 1 封", setstatus.now_counts())


if __name__ == "__main__":
    unittest.main()
