"""论坛主帖带图（作者 2026-12-22）：平时关着；最多 3 张；群里先文字后图；回帖不能带；删帖、收尾、图片管理一起删；存之前去掉照片信息。"""
import asyncio
import io
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
os.environ.setdefault("CHANGRI_DB_PATH", str(Path(tempfile.mkdtemp()) / "fi.db"))
os.environ["QQ_BOTS"] = "[]"
os.environ.setdefault("DRIVER", "~fastapi+~httpx+~websockets")

import nonebot  # noqa: E402
from nonebot.adapters.qq import Adapter, Bot as QBot, GroupMessageCreateEvent  # noqa: E402
from nonebot.adapters.qq.config import BotInfo  # noqa: E402

from changri.core.db import get_conn, init_db, set_config  # noqa: E402

try:
    nonebot.get_driver()
except ValueError:
    nonebot.init(qq_bots=[], command_start={"/", ".", "。", ""}, log_level="WARNING")
    nonebot.get_driver().register_adapter(Adapter)
    init_db()
(nonebot.get_plugin_by_module_name("changri.plugins.forum") or nonebot.load_plugin("changri.plugins.forum"))
from nonebot.message import handle_event  # noqa: E402

from changri.core import forum, forumimages, imagemgr, phonecodes, qq_compat, roles, season  # noqa: E402
from changri.phone import app as phone_app  # noqa: E402
from changri.phone.app import create_phone_app  # noqa: E402
from changri.plugins import forum as F  # noqa: E402
from tests._linkup import links_up  # noqa: E402

qq_compat.apply()
LOG: list = []


def jpg(color=(200, 80, 90), exif=False) -> bytes:
    from PIL import Image
    im, buf = Image.new("RGB", (60, 40), color), io.BytesIO()
    ex = Image.Exif()
    if exif:
        ex[0x010F] = "SECRETPHONE"
    im.save(buf, "JPEG", exif=ex)
    return buf.getvalue()


class FakeBot(QBot):
    bad_pics = 0

    async def _note(self, where, message):
        segs = [message] if hasattr(message, "type") else ([] if isinstance(message, str) else list(message))
        kinds = [s.type for s in segs]
        if "file_image" in kinds:
            if FakeBot.bad_pics:
                FakeBot.bad_pics -= 1
                raise RuntimeError("发不出去")
            LOG.append((where, "图", ""))
        else:
            LOG.append((where, "字", str(message)))

    async def send(self, event, message, **kw):
        await self._note("回复", message)

    async def send_to_group(self, group_openid, message, **kw):
        await self._note(group_openid, message)


@links_up
class ForumImages(unittest.TestCase):
    def setUp(self):
        init_db()
        with get_conn() as c:
            for t in ("forum_images", "forum_notices", "votes", "replies", "posts", "phone_codes", "role_groups", "roles", "seasons", "config"):
                c.execute(f"DELETE FROM {t}")
        for k, v in (("ext:forum", "1"), ("phone_enabled", "1"), ("stage_group", "B1|STAGE"), ("forum_image_enabled", "1")):
            set_config(k, v)
        roles.create_role("甲", "B1", "P0", "M0")
        self.a = roles.get_role_by_name("甲")
        LOG.clear(); FakeBot.bad_pics = 0
        self.bot = FakeBot(nonebot.get_adapter(Adapter), "B1", BotInfo(id="B1", token="", secret="x" * 16))
        nonebot.get_bots()["B1"] = self.bot
        self.addCleanup(lambda: nonebot.get_bots().pop("B1", None))
        self.n = 0

    def say(self, text, pics=0, got=None):
        self.n += 1
        ev = GroupMessageCreateEvent.model_validate({
            "id": f"fi{self.n}-{time.time()}", "content": text, "timestamp": "2026-12-22T12:00:00+08:00", "group_openid": "P0", "group_id": "P0",
            "author": {"id": "M0", "member_openid": "M0", "union_openid": "M0", "bot": False},
            "attachments": [{"content_type": "image/jpeg", "filename": f"{i}.jpg", "url": f"https://x.test/{i}.jpg"} for i in range(pics)]})
        LOG.clear()

        async def dl(message, limit=3, max_bytes=0):
            return [jpg() for _ in range(pics if got is None else got)][:limit]
        with mock.patch.object(F, "download_images", dl), mock.patch("changri.core.qqsend.PART_PAUSE", 0):
            asyncio.run(handle_event(self.bot, ev))
        return "\n".join(t for w, k, t in LOG if w == "回复" and k == "字")

    def test_group_post_text_then_images(self):
        r = self.say("发帖 署名：路人甲 玫瑰开了", 2)
        self.assertIn("带了 2 张图", r)
        self.assertEqual([k for w, k, _ in LOG if w == "STAGE"], ["字", "图", "图"])          # 先文字再单独发图
        pid = forum.list_posts(1)[0]["id"]
        self.assertEqual(len(forumimages.blobs(pid)), 2)
        self.say(f"看帖 {pid}")
        self.assertEqual([k for *_, k, _ in LOG], ["字", "图", "图"])
        self.assertIn("🖼2", self.say("看帖"))

    def test_only_pic_and_failed_send(self):
        FakeBot.bad_pics = 1
        r = self.say("发帖", 1)
        self.assertIn("有 1 张图没能发到戏群里", r)
        self.assertEqual(forum.list_posts(1)[0]["content"], forumimages.ONLY_PIC)

    def test_refused_and_nothing_saved(self):
        self.assertIn("最多带 3 张图", self.say("发帖 你好", 4))
        self.assertIn("有图片没收到", self.say("发帖 你好", 2, got=1))
        set_config("forum_image_total_mb", "1")
        with mock.patch.object(forumimages, "total_limit", lambda: 10):
            self.assertIn("地方满了", self.say("发帖 你好", 1))
        set_config("forum_image_enabled", "0")
        self.assertEqual(self.say("发帖 你好", 1), forumimages.OFF_MSG)
        self.assertEqual(forum.list_posts(), [])
        self.assertIn("已发帖", self.say("发帖 你好"))                                        # 不带图照常发
        set_config("forum_image_enabled", "1")
        self.assertEqual(self.say(f"回帖 {forum.list_posts(1)[0]['id']} 好看", 1), forumimages.REPLY_MSG)
        self.assertEqual(forum.list_posts(1)[0]["n"], 0)

    def test_default_off(self):
        with get_conn() as c:
            c.execute("DELETE FROM config WHERE key='forum_image_enabled'")
        self.assertFalse(forumimages.enabled())

    def test_deletes_and_exif(self):
        pics, why = forumimages.prepare([jpg(exif=True)] * 2)
        self.assertEqual(why, "")
        self.assertNotIn(b"SECRETPHONE", pics[0][0] + pics[0][1])
        self.assertIn("打不开", forumimages.prepare([b"not a picture"])[1])
        a, b = (forum.new_post(self.a["id"], "路人", "x", pics) for _ in range(2))
        self.assertEqual((imagemgr.counts()["forum"], len(imagemgr.listing("forum", 10, 0))), (4, 4))
        i = forumimages.ids_by_post([a])[a][0]
        self.assertEqual(imagemgr.raw("forum", i)[1], "image/jpeg")
        imagemgr.delete("forum", i)
        self.assertEqual(len(forumimages.blobs(a)), 1)
        forum.delete_post(a)
        self.assertEqual(forumimages.stats()["n"], 2)
        self.assertEqual(season.wipe_preview()["论坛图片"], 2)
        self.assertEqual(forumimages.delete_older_than(1), 0)
        season.wipe()
        self.assertEqual(forumimages.stats()["n"], 0)

    def test_role_delete_takes_images(self):
        """删掉一个角色：TA 的帖子没了，图也要一起没，不然看不见又占着空间。"""
        pics, _ = forumimages.prepare([jpg()])
        forum.new_post(self.a["id"], "路人", "x", pics)
        roles.create_role("乙", "B1", "P1", "M1")
        keep = forum.new_post(roles.get_role_by_name("乙")["id"], "乙", "y", pics)
        roles.delete_role(self.a["id"])
        self.assertEqual(forumimages.stats()["n"], 1)
        self.assertEqual(len(forumimages.blobs(keep)), 1)

    def _phone(self):
        phone_app._fails.clear()
        app = create_phone_app("k" * 32)
        app.config["FORUM_ANNOUNCE"] = lambda *a: None
        c = app.test_client(); c.get("/p")
        with c.session_transaction() as s:
            tok = s.setdefault("csrf", "tok")
        c.post("/p", data={"code": phonecodes.code_for_role(self.a["id"]), "_csrf": tok})

        def post(n, content="好看"):
            return c.post("/p/me/forum/new", data={"_csrf": tok, "content": content, "images": [(io.BytesIO(jpg()), f"{i}.jpg") for i in range(n)]},
                          content_type="multipart/form-data", follow_redirects=True).get_data(as_text=True)
        return app, c, post

    def test_phone(self):
        app, c, post = self._phone()
        self.assertIn('name="images"', c.get("/p/me/forum").get_data(as_text=True))
        html = post(2)
        ids = forumimages.ids_by_post([forum.list_posts(1)[0]["id"]]).popitem()[1]
        self.assertEqual(html.count("data-view><img"), 2)
        self.assertNotIn('name="images"', html)                                             # 回帖那栏没有选图
        self.assertEqual(c.get(f"/p/me/forum/img/{ids[0]}?s=thumb").headers["Content-Type"], "image/jpeg")
        self.assertEqual(app.test_client().get(f"/p/me/forum/img/{ids[0]}").status_code, 404)   # 没登录看不到
        self.assertIn("最多带 3 张图", post(4))
        set_config("forum_image_enabled", "0")
        self.assertNotIn('name="images"', c.get("/p/me/forum").get_data(as_text=True))
        self.assertIn("现在论坛不能带图", post(1))
        self.assertEqual(len(forum.list_posts()), 1)
        self.assertEqual(c.get(f"/p/me/forum/img/{ids[0]}").status_code, 200)               # 关掉以后旧图还在


if __name__ == "__main__":
    unittest.main()
