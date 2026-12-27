"""结束季度时交给作者的季度概况（core/seasonshare.py）：季名、档期、每个玩家的字数、场次、弧长；
QQ 号默认带、能关；上报关着就不攒；报出去以后清掉、失败留到下次。"""
import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
os.environ["CHANGRI_DB_PATH"] = str(Path(tempfile.mkdtemp()) / "share.db")
os.environ["QQ_BOTS"] = "[]"
from changri.core import roles, season, seasonshare, usage  # noqa: E402
from changri.core.db import get_conn, init_db, set_config  # noqa: E402


class _Resp:
    status = 200

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def read(self, n=-1):
        return b'{"ok": true}'


def _restart():
    usage._cmds, usage._by_name, usage._loaded, usage._dirty, usage._last_online = 0, {}, False, False, -1
    usage._seasons, usage._season_info = 0, []


class ShareTests(unittest.TestCase):
    def setUp(self):
        init_db()
        with get_conn() as c:
            for t in ("season_archives", "seasons", "room_lines", "room_members", "rooms", "messages", "person_qq", "roles", "config"):
                c.execute(f"DELETE FROM {t}")
        set_config("usage_report", "1")
        set_config("arc_skip_rest", "0")      # 别让半夜跑测试时等待时间被睡觉时间扣掉
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        old, usage.DATA_DIR = usage.DATA_DIR, Path(self.tmp.name)
        self.addCleanup(setattr, usage, "DATA_DIR", old)
        _restart()
        self.addCleanup(_restart)

    def play(self):
        today = time.strftime("%Y-%m-%d")
        season.book("甲季", today, today)
        season.start(now=today)
        set_config("brand_name", "长日将尽")
        roles.create_role("甲", "B", "G1", "M1")
        roles.create_role("乙", "B", "G2", "M2")
        roles.create_role("丙", "B", "G3", "M3")          # 一句戏都没写
        a, b = roles.get_role_by_name("甲")["id"], roles.get_role_by_name("乙")["id"]
        now = int(time.time())
        with get_conn() as c:
            rid = c.execute("INSERT INTO rooms(kind, creator_id, day, status, created_ts) VALUES('约会',?,1,'ended',?)", (a, now - 7200)).lastrowid
            for r in (a, b):
                c.execute("INSERT INTO room_members(room_id, role_id) VALUES(?,?)", (rid, r))
            for ts, r, n in ((now - 7200, a, 100), (now - 3600, b, 300), (now - 1800, a, 50)):      # 乙隔 1 小时回，甲隔半小时回
                c.execute("INSERT INTO room_lines(room_id, ts, role_id, name, text, is_rp, chars) VALUES(?,?,?,?,?,1,?)", (rid, ts, r, "x", "x", n))
            w = c.execute("INSERT INTO rooms(kind, creator_id, day, status, created_ts) VALUES('微信',?,1,'ended',?)", (a, now)).lastrowid
            c.execute("INSERT INTO room_lines(room_id, ts, role_id, name, text, is_rp, chars) VALUES(?,?,?,?,?,1,999)", (w, now, a, "x", "x"))  # 微信不算字数
            c.execute("INSERT INTO person_qq(qq, member_openid, created_ts) VALUES('123456789','M1',?)", (now,))

    def test_end_builds_and_reports(self):
        self.play()
        self.assertTrue(season.end()[0])
        self.assertEqual(json.loads((Path(self.tmp.name) / "usage_pending.json").read_text(encoding="utf-8"))["seasons"], 1)
        with mock.patch.object(usage.urllib.request, "urlopen", return_value=_Resp()) as up:
            self.assertTrue(usage.report(1, 1))
        info = json.loads(up.call_args[0][0].data)["season_info"]
        self.assertEqual(len(info), 1)
        x = info[0]
        self.assertEqual((x["name"], x["brand"], x["rooms"]), ("甲季", "长日将尽", 2))
        ps = {p["name"]: p for p in x["players"]}
        self.assertEqual(list(ps), ["乙", "甲", "丙"])                      # 按字数排
        self.assertEqual((ps["甲"]["chars"], ps["甲"]["scenes"], ps["甲"]["replies"]), (150, 1, 1))
        self.assertAlmostEqual(ps["甲"]["arc_avg"], 0.5, places=1)
        self.assertAlmostEqual(ps["乙"]["arc_max"], 1.0, places=1)
        self.assertEqual(ps["甲"]["qq"], ["123456789"])                    # 默认带绑定的 QQ 号
        with mock.patch.object(usage.urllib.request, "urlopen", return_value=_Resp()) as up:
            usage.report(1, 1)
        self.assertNotIn("season_info", json.loads(up.call_args[0][0].data))      # 报过一次就清掉

    def test_qq_switch_off(self):
        self.play()
        ps = {p["name"]: p for p in seasonshare.build(season.running())["players"]}
        self.assertEqual(ps["甲"]["qq"], ["123456789"])
        self.assertNotIn("qq", ps["乙"])                                  # 没绑的不带
        set_config("season_share_qq", "0")
        ps = {p["name"]: p for p in seasonshare.build(season.running())["players"]}
        self.assertNotIn("qq", ps["甲"])

    def test_failure_keeps_info_and_survives_restart(self):
        self.play()
        season.end()
        _restart()
        with mock.patch.object(usage.urllib.request, "urlopen", side_effect=OSError("down")):
            self.assertFalse(usage.report(1, 1))
        _restart()
        with mock.patch.object(usage.urllib.request, "urlopen", return_value=_Resp()) as up:
            self.assertTrue(usage.report(1, 1))
        self.assertEqual(json.loads(up.call_args[0][0].data)["season_info"][0]["name"], "甲季")

    def test_report_off_sends_nothing(self):
        self.play()
        set_config("usage_report", "0")
        season.end()
        self.assertEqual(usage._season_info, [])


if __name__ == "__main__":
    unittest.main()
