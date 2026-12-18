"""后台「改记录次数」：看「第 N 次××记录」现在数到几、手动改、按今天真实记录重算。只改公告计数，不排公告、不动别的数据。"""
import json
import os
import re
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
os.environ["CHANGRI_DB_PATH"] = str(Path(tempfile.mkdtemp()) / "rc.db")
os.environ["QQ_BOTS"] = "[]"
import changri.admin as admin_mod  # noqa: E402

os.environ.pop("ADMIN_PASSWORD", None)
os.environ.pop("FLASK_SECRET_KEY", None)
from changri.admin import create_app  # noqa: E402
from changri.core import milestone, season, webusers  # noqa: E402
from changri.core.db import get_config, get_conn, init_db, set_config  # noqa: E402


def token(client, path="/record-counts"):
    return re.search(r'name="_csrf" value="([0-9a-f]+)"', client.get(path).get_data(as_text=True)).group(1)


class RecordCounts(unittest.TestCase):
    def setUp(self):
        init_db()
        with get_conn() as c:
            for t in ("web_users", "config", "rooms", "messages", "lovemails", "rel_details", "relations", "seasons", "roles"):
                c.execute(f"DELETE FROM {t}")
        admin_mod._fails.clear()
        self.c = create_app().test_client()
        webusers.create_user("boss", "longenough1", "owner")
        self.c.post("/login", data={"username": "boss", "password": "longenough1", "_csrf": token(self.c, "/login")})

    def _real_records(self):
        """今天真实发生了：约会 2 场、短信 3 条（另有 1 条被拉黑的不算）、1 条前一天的短信不算、1 段今天的关系线。"""
        key = season.day_key()
        with get_conn() as c:
            c.execute("INSERT INTO roles(id,name,member_openid,created_ts) VALUES(1,'甲','M1',1),(2,'乙','M2',1)")
            c.execute("INSERT INTO relations(id,role_lo,role_hi,initiator_id,created_ts) VALUES(1,1,2,1,1)")
            for _ in range(2):
                c.execute("INSERT INTO rooms(kind, creator_id, day, start_hm, end_hm, dkey, created_ts) VALUES('约会',1,'','10:00','11:00',?,?)", (key, int(time.time())))
            for err in ("", "", "", "被拉黑（已告知发件人）"):
                c.execute("INSERT INTO messages(kind, from_role_id, to_role_id, content, created_ts, day, error) VALUES('sms',1,2,'hi',?,?,?)", (int(time.time()), key, err))
            c.execute("INSERT INTO messages(kind, from_role_id, to_role_id, content, created_ts, day) VALUES('sms',1,2,'old',0,'昨天')")
            c.execute("INSERT INTO rel_details(rel_id, from_role_id, text, created_ts) VALUES(1,1,'x',?)", (int(time.time()),))
            c.execute("INSERT INTO rel_details(rel_id, from_role_id, text, created_ts) VALUES(1,1,'old',0)")

    def test_set_counts_only_changes_counter(self):
        set_config("announce_frequency", "2")
        milestone.bump("短信", 7)
        milestone.take()
        changed = milestone.set_counts({"短信": "3", "约会": "0", "瞎写": "5", "电话": "abc", "礼物": "-4"})
        self.assertEqual(changed, {"短信": (7, 3)})                     # 约会、礼物本来就是 0；不认识的、不是数字的忽略
        self.assertEqual(milestone.counts()["短信"], 3)
        self.assertEqual(milestone.take(), [])                          # 改数字不发公告
        self.assertEqual(milestone.bump("短信"), "📮 【第4次短信记录】")    # 接着新数字往下数

    def test_real_today(self):
        self._real_records()
        real = milestone.real_today()
        self.assertEqual(real["约会"], 2)
        self.assertEqual(real["短信"], 3)
        self.assertEqual(real["拉线"], 1)
        self.assertEqual(real["电话"], 0)
        self.assertEqual(set(real), set(milestone.LABELS))

    def test_page_and_save(self):
        set_config("announce_frequency", "2")
        milestone.bump("约会", 9)
        html = self.c.get("/record-counts").get_data(as_text=True)
        for s in ("改记录次数", "第 9 次", "满 10 次时发", "不影响每个人每天能发几次", "全部改成今天的真实次数"):
            self.assertIn(s, html)
        r = self.c.post("/record-counts", data={"_csrf": token(self.c), "n_约会": "2", "n_短信": "0"}, follow_redirects=True)
        self.assertIn("约会 9 → 2", r.get_data(as_text=True))
        self.assertEqual(milestone.counts()["约会"], 2)

    def test_recount_button(self):
        milestone.bump("短信", 20)
        milestone.bump("约会", 5)
        milestone.take()
        self._real_records()
        self.c.post("/record-counts", data={"_csrf": token(self.c), "how": "real"})
        c = milestone.counts()
        self.assertEqual((c["短信"], c["约会"], c["拉线"]), (3, 2, 1))
        self.assertEqual(json.loads(get_config("record_outbox", "") or "[]"), [])

    def test_entry_on_base_card(self):
        html = self.c.get("/extensions").get_data(as_text=True)
        self.assertIn('href="/record-counts"', html)
        self.assertIn("看看、改改现在数到第几次", html)                     # 数量公告「高级」下面也有


if __name__ == "__main__":
    unittest.main()
