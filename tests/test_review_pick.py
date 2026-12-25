"""后台复盘页：勾选几条闲聊，一起改成戏文，再改回去。"""
import os
import re
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
os.environ["CHANGRI_DB_PATH"] = str(Path(tempfile.mkdtemp()) / "a.db")
os.environ["QQ_BOTS"] = "[]"
import changri.admin  # noqa: E402,F401

os.environ.pop("ADMIN_PASSWORD", None)
os.environ.pop("FLASK_SECRET_KEY", None)
from changri.admin import create_app  # noqa: E402
from changri.core import roomlog, webusers  # noqa: E402
from changri.core.db import get_conn, init_db  # noqa: E402


class Pick(unittest.TestCase):
    def test_pick(self):
        init_db()
        webusers.create_user("boss", "longenough1", "owner")
        cl = create_app().test_client()
        with get_conn() as c:
            a = c.execute("INSERT INTO roles(name,member_openid,created_ts) VALUES('小满','M1',1)").lastrowid
            rid = c.execute("INSERT INTO rooms(kind,creator_id,day,start_hm,end_hm,place,status,created_ts) VALUES('约会',?,1,'10:00','11:00','','ended',1)", (a,)).lastrowid
            c.execute("INSERT INTO room_members(room_id,role_id) VALUES(?,?)", (rid, a))
            ids = [c.execute("INSERT INTO room_lines(room_id,ts,qq,role_id,name,text) VALUES(?,1,'1',?,'小满',?)", (rid, a, t)).lastrowid for t in ("你好呀", "再见")]

        def tok(path):
            return re.search(r'name="_csrf" value="([0-9a-f]+)"', cl.get(path).get_data(as_text=True))[1]
        cl.post("/login", data={"username": "boss", "password": "longenough1", "_csrf": tok("/login")})
        page = f"/reviews/{rid}"

        def mark(**d):
            return cl.post(page + "/lines/mark", data={**d, "_csrf": tok(page)}, follow_redirects=True).get_data(as_text=True)
        self.assertIn("已把 2 条改成戏文", mark(line=ids, to="rp", role=""))
        self.assertEqual([x["text"] for x in roomlog.lines(rid)], ["小满：你好呀", "小满：再见"])
        self.assertIn("已把 1 条改成闲聊", mark(line=ids[:1], to="chat", role=""))
        self.assertEqual([x["is_rp"] for x in roomlog.lines(rid)], [0, 1])
        self.assertIn("还没有勾选发言", mark(to="rp"))


if __name__ == "__main__":
    unittest.main()
