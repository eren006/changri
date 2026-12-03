"""小手机论坛：发帖（播报到公告群）、帖子页、回帖（引用楼层）、赞踩（同一边不能重复）、违禁词、没开扩展 404。"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
os.environ.setdefault("CHANGRI_DB_PATH", str(Path(tempfile.mkdtemp()) / "pf.db"))

from changri.core import forum, phonecodes, phonegate, roles  # noqa: E402
from changri.core.db import get_conn, init_db, set_config  # noqa: E402
from changri.phone import app as phone_app  # noqa: E402
from changri.phone.app import create_phone_app  # noqa: E402


class PhoneForum(unittest.TestCase):
    def setUp(self):
        init_db()
        with get_conn() as c:
            for t in ("votes", "replies", "posts", "phone_codes", "roles", "config"):
                c.execute(f"DELETE FROM {t}")
        set_config("phone_enabled", "1"); set_config("ext:forum", "1")
        roles.create_role("甲", "B1", "P0", "M0")
        self.a = roles.get_role_by_name("甲")
        phone_app._fails.clear()
        self.app = create_phone_app("k" * 32)
        self.said = []
        self.app.config["FORUM_ANNOUNCE"] = lambda *a: self.said.append(a)
        self.c = self.app.test_client()
        self.c.get("/p")
        with self.c.session_transaction() as s:
            self.tok = s.setdefault("csrf", "tok")
        self.c.post("/p", data={"code": phonecodes.code_for_role(self.a["id"]), "_csrf": self.tok})

    def post(self, url, **data):
        return self.c.post(url, data={"_csrf": self.tok, **data}, follow_redirects=True).get_data(as_text=True)

    def test_post_reply_vote(self):
        self.assertIn("发现</a>", self.c.get("/p/me/forum").get_data(as_text=True))
        self.assertIn('href="/p/me/forum"', self.c.get("/p/me/discover").get_data(as_text=True))
        html = self.post("/p/me/forum/new", sign="路人甲", content="今天天气真好")
        pid = forum.list_posts(1)[0]["id"]
        self.assertIn("已发帖，贴号", html); self.assertIn("今天天气真好", html)
        self.assertEqual(forum.get_post(pid)["sign"], "路人甲")
        self.assertEqual(self.said, [(pid, "路人甲", "今天天气真好")])                 # 播全文，跟群里发帖共用 plugins/forum.new_post_text
        self.post(f"/p/me/forum/{pid}/reply", content="同意")                         # 不写署名：用角色名
        html = self.post(f"/p/me/forum/{pid}/reply", content="我也是", quote="2", sign="路人乙")
        self.assertIn("你在 3 楼", html)
        self.assertIn("甲：同意", html)                                              # 引用了 2 楼
        html = self.post(f"/p/me/forum/{pid}/reply", content="顶", quote="1")
        self.assertIn("路人甲：今天天气真好", html)                                   # 1 楼（主帖）也能引用（2026-12-02）
        self.post(f"/p/me/forum/{pid}/vote", floor="1", val="1")
        self.assertIn("你已经投过这一边了", self.post(f"/p/me/forum/{pid}/vote", floor="1", val="1"))
        self.assertEqual(forum.tally(f"p{pid}"), (1, 0))
        self.post(f"/p/me/forum/{pid}/vote", floor="3", val="-1")
        self.assertEqual(forum.tally(f"r{forum.reply_id(pid, 3)}"), (0, 1))
        lst = self.c.get("/p/me/forum").get_data(as_text=True)
        self.assertIn("3 条回复", lst); self.assertIn("最后回复 · 刚刚", lst)
        self.assertIn('href="#reply">去回复', self.c.get(f"/p/me/forum/{pid}").get_data(as_text=True))

    def test_sign_and_long_reply(self):
        """署名不能用别的角色的名字；回复太长照发前 1000 字并提示（作者 2026-12-03）。"""
        roles.create_role("乙", "B1", "P1", "M1")
        self.assertIn("别的角色的名字", self.post("/p/me/forum/new", sign="乙", content="冒充"))
        self.assertEqual(forum.list_posts(), [])
        self.post("/p/me/forum/new", sign="甲", content="自己的名字可以")
        pid = forum.list_posts(1)[0]["id"]
        self.assertIn("别的角色的名字", self.post(f"/p/me/forum/{pid}/reply", sign="乙", content="嗯"))
        self.assertIn('value="甲"', self.c.get(f"/p/me/forum/{pid}").get_data(as_text=True))   # 自动填上上次的署名
        html = self.post(f"/p/me/forum/{pid}/reply", content="长" * 1005)
        self.assertIn("只发出了前 1000 个字", html)
        self.assertEqual(len(forum.thread(pid)[1][0]["content"]), 1000)

    def test_gate_and_disabled(self):
        words = phonegate.DB_PATH.parent / "blocklist.txt"
        words.write_text("坏词\n", encoding="utf-8"); self.addCleanup(lambda: words.unlink(missing_ok=True))
        self.assertIn("不能发送的词", self.post("/p/me/forum/new", content="这是坏词"))
        self.assertEqual(forum.list_posts(), [])
        set_config("ext:forum", "0")
        self.assertEqual(self.c.get("/p/me/forum").status_code, 404)


if __name__ == "__main__":
    unittest.main()
