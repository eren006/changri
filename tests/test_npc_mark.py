"""名单里给 NPC 的名字后面标「NPC」：后台公知二表 / 关系线 / 手机码，群里「查看公知 / 二表」，收集导出，管理员手机。"""
import os
import re
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
os.environ["CHANGRI_DB_PATH"] = str(Path(tempfile.mkdtemp()) / "npcmark.db")
os.environ["QQ_BOTS"] = "[]"
os.environ["ADMIN_PASSWORD"] = ""
os.environ.setdefault("DRIVER", "~fastapi+~httpx+~websockets")

import nonebot  # noqa: E402
from nonebot.adapters.qq import Adapter  # noqa: E402

nonebot.init(qq_bots=[], command_start={"/", ".", "。", ""}, log_level="WARNING")
nonebot.get_driver().register_adapter(Adapter)

from changri.admin import create_app  # noqa: E402
from changri.core import relations, sheets, webusers  # noqa: E402
from changri.core.db import get_conn, init_db  # noqa: E402

init_db()
R = (nonebot.get_plugin_by_module_name("changri.plugins.relations") or nonebot.load_plugin("changri.plugins.relations")).module


def setup_data():
    with get_conn() as c:
        for t in ("rel_details", "relations", "sheets", "roles", "web_users"):
            c.execute(f"DELETE FROM {t}")
        a = c.execute("INSERT INTO roles(name,member_openid,created_ts) VALUES('阿玩','M1',1)").lastrowid
        n = c.execute("INSERT INTO roles(name,member_openid,created_ts,is_npc) VALUES('老板','M2',1,1)").lastrowid
    return a, n


class NpcMarkTests(unittest.TestCase):
    def test_overview_and_group_text(self):
        a, n = setup_data()
        sheets.submit(a, "erbiao", "玩家的二表", [])
        sheets.submit(n, "erbiao", "NPC 的二表", [])
        ov = {x["name"]: x["is_npc"] for x in sheets.overview()}
        self.assertEqual(ov, {"阿玩": False, "老板": True})
        body = "\n".join(b for part in R._pack_people(sheets.all_of("erbiao"), "erbiao") for _, b in part)
        self.assertIn("## 老板（NPC）", body)
        self.assertIn("## 阿玩\n", body)
        self.assertNotIn("阿玩（NPC）", body)

    def test_admin_pages(self):
        a, n = setup_data()
        sheets.submit(n, "erbiao", "x", [])
        relations.add_detail(a, n, "老板", "x")
        webusers.create_user("boss", "longenough1", "owner")
        c = create_app().test_client()
        tok = lambda p: re.search(r'name="_csrf" value="([^"]+)"', c.get(p).get_data(as_text=True)).group(1)
        c.post("/login", data={"username": "boss", "password": "longenough1", "_csrf": tok("/login")})
        html = c.get("/relations").get_data(as_text=True)
        self.assertIn('<b>老板 <span class="kind">NPC</span></b>', html)
        self.assertIn("<b>阿玩</b>", html)
        html = c.get("/relations?view=relations").get_data(as_text=True)
        self.assertIn('老板 <span class="kind">NPC</span>', html)

    def test_collect_export(self):
        from changri.core import collect
        a, n = setup_data()
        rows = [{"role_name": "阿玩", "is_npc": 0, "ts": 0, "content": "a"}, {"role_name": "老板", "is_npc": 1, "ts": 0, "content": "b"}]
        orig = collect.items
        collect.items = lambda cid, k: rows
        try:
            out = collect.export_text({"id": 1, "title": "问卷", "repeat_days": 1}, 0)
        finally:
            collect.items = orig
        self.assertIn("【老板（NPC）】", out)
        self.assertIn("【阿玩】", out)


if __name__ == "__main__":
    unittest.main()
