"""论坛提醒：被 @、被回复、被引用、被赞时发到本人的个人群（作者 2026-12-13 要）。"""
import asyncio
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
os.environ.setdefault("CHANGRI_DB_PATH", str(Path(tempfile.mkdtemp()) / "forum_notice.db"))

from changri.core import forum, forumnotice, roles  # noqa: E402
from changri.core.db import get_conn, init_db, set_config  # noqa: E402


class ForumNotice(unittest.TestCase):
    def setUp(self):
        init_db()
        with get_conn() as c:
            for t in ("forum_notices", "votes", "replies", "posts", "role_groups", "roles", "config"):
                c.execute(f"DELETE FROM {t}")
        for n, g in (("波菲里奥·维塔利", "GA"), ("乙", "GB"), ("丙", "GC")):
            roles.create_role(n, "B1", g, "M" + g)
        self.a, self.b, self.c = (roles.get_role_by_name(n)["id"] for n in ("波菲里奥·维塔利", "乙", "丙"))
        self.sent = []

    async def _send(self, bot_id, gid, text, buttons=None):
        self.sent.append((gid, text, [b.label for b in buttons or []]))
        return "mid"

    def push(self):
        self.sent.clear()
        self._send.__func__.buttons_ok = True
        return asyncio.run(forumnotice.push_pending(self._send))

    def rows(self, **where):
        q = "SELECT * FROM forum_notices" + (" WHERE " + " AND ".join(f"{k}=?" for k in where) if where else "") + " ORDER BY id"
        with get_conn() as c:
            return c.execute(q, tuple(where.values())).fetchall()

    def test_mentions(self):
        self.assertEqual(forumnotice.mentions("@波菲里奥·维塔利你好，＠乙 也来看看 @不存在 @乙"), [self.a, self.b])
        self.assertEqual(forumnotice.mentions("邮箱 a@b"), [])

    def test_post_at(self):
        pid = forum.new_post(self.b, "路人甲", "@波菲里奥·维塔利 你看这个 @乙")          # 自己 @ 自己不提醒
        self.assertEqual([(r["role_id"], r["kind"]) for r in self.rows()], [(self.a, "at")])
        self.assertEqual(self.push(), 1)
        gid, text, labels = self.sent[0]
        self.assertEqual(gid, "GA")
        self.assertIn("有人在论坛提到了你", text)
        self.assertIn(f"帖子 #{forum.pid(pid)}，署名「路人甲」", text)
        self.assertNotIn("乙", text.split("：", 1)[0])                                # 不露真名
        self.assertEqual(labels, ["看帖", "回复"])
        self.assertEqual(self.push(), 0)                                              # 发过就不再发

    def test_reply_quote_dedupe(self):
        pid = forum.new_post(self.a, "楼主", "主帖")
        forum.new_reply(pid, self.b, "路人乙", "二楼")                                 # 2 楼：乙
        forum.new_reply(pid, self.a, "楼主", "楼主自己回")                             # 自己回自己：没提醒
        self.assertEqual([(r["role_id"], r["kind"]) for r in self.rows()], [(self.a, "reply")])
        forum.new_reply(pid, self.c, "路人丙", "@波菲里奥·维塔利 同意", quote_floor=2)  # 4 楼：楼主被 @（只收一条），乙被引用
        got = {(r["role_id"], r["kind"], r["floor"], r["from_floor"]) for r in self.rows()[1:]}
        self.assertEqual(got, {(self.a, "at", 1, 4), (self.b, "quote", 2, 4)})
        self.push()
        ga = "\n".join(t for g, t, _ in self.sent if g == "GA")
        gb = "\n".join(t for g, t, _ in self.sent if g == "GB")
        self.assertIn(f"你的帖子 #{forum.pid(pid)} 有新回复\n2 楼，署名「路人乙」", ga)
        self.assertIn(f"有人在论坛提到了你\n帖子 #{forum.pid(pid)} 的 4 楼，署名「路人丙」", ga)
        self.assertIn(f"有人在帖子 #{forum.pid(pid)} 里引用了你的 2 楼\n4 楼，署名「路人丙」", gb)
        self.assertIn(["看帖", "回复"], [lb for _, _, lb in self.sent])

    def test_deleted_floor_dropped(self):
        pid = forum.new_post(self.a, "楼主", "主帖")
        forum.new_reply(pid, self.b, "路人乙", "@丙 看")
        forum.delete_floor(pid, 2)
        self.push()
        self.assertEqual(self.sent, [])
        self.assertEqual({r["status"] for r in self.rows()}, {"dropped"})

    def test_likes_batched(self):
        pid = forum.new_post(self.a, "楼主", "主帖")
        _, _, fl = forum.new_reply(pid, self.a, "楼主", "补充")
        with get_conn() as c:
            c.execute("DELETE FROM forum_notices")
        forum.vote(f"p{pid}", self.b, 1)
        forum.vote(f"p{pid}", self.b, -1)
        forum.vote(f"p{pid}", self.b, 1)                                              # 改来改去只算一个
        forum.vote(f"p{pid}", self.c, 1)
        forum.vote(f"r{forum.reply_id(pid, fl)}", self.c, 1)
        forum.vote(f"p{pid}", self.a, 1)                                              # 自己赞自己：没提醒
        forum.vote(f"r{forum.reply_id(pid, fl)}", self.b, -1)                         # 点踩：没提醒
        self.assertEqual(len(self.rows(kind="like")), 3)
        self.assertEqual(self.push(), 0)                                              # 还没攒够时间
        with get_conn() as c:
            c.execute("UPDATE forum_notices SET created_ts=?", (int(time.time()) - forumnotice.LIKE_WAIT - 1,))
        self.assertEqual(self.push(), 1)
        gid, text, labels = self.sent[0]
        self.assertEqual(gid, "GA")
        self.assertIn("收到了 3 个赞", text)
        self.assertIn(f"帖子 #{forum.pid(pid)}：2 个", text)
        self.assertIn(f"帖子 #{forum.pid(pid)} 的 2 楼：1 个", text)
        self.assertNotIn("乙", text); self.assertNotIn("丙", text)
        self.assertEqual(labels, [f"看帖 #{forum.pid(pid)}"])

    def test_switches(self):
        set_config("forum_notify", "0"); set_config("forum_notify_like", "0")
        pid = forum.new_post(self.b, "x", "@波菲里奥·维塔利")
        forum.new_reply(pid, self.c, "y", "回")
        forum.vote(f"p{pid}", self.c, 1)
        self.assertEqual(self.rows(), [])


if __name__ == "__main__":
    unittest.main()
