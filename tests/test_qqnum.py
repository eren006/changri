"""绑 QQ 号时拦下不可能存在的号；以前绑错的号不挡住整条群消息；没回应时不提管理员。"""
import os
import tempfile
import unittest

os.environ["CHANGRI_DB_PATH"] = os.path.join(tempfile.mkdtemp(), "t.db")

from changri.core import extra_accounts, qqmanager, qqnum, qqpool, roles, trpg  # noqa: E402
from changri.core.db import get_conn, init_db  # noqa: E402
from changri.core.qqlink import QQLink, QQLinkError, QQLinkTimeout  # noqa: E402

PHONE = "138" + "0" * 8          # 假号；拆开写，公开仓库同步前的检查不会把它当成真手机号


class BindTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        init_db()
        with get_conn() as c:
            c.execute("INSERT INTO roles(name, member_openid, created_ts) VALUES('甲','m1',1)")
        cls.rid = roles.get_role_by_name("甲")["id"]

    def test_problem(self):
        for ok in ("10001", "123456", "3125500000", "4294967295"):
            self.assertEqual(qqnum.problem(ok), "")
        self.assertIn("手机号", qqnum.problem(PHONE))
        for bad in ("4294967296", "012345", "99999999999", "1234", "abc", "", "１２３４５"):
            self.assertTrue(qqnum.problem(bad), bad)

    def test_every_way_to_bind(self):
        self.assertIn("手机号", roles.bind_qq(self.rid, PHONE))
        self.assertIn("手机号", roles.bind_qq(self.rid, PHONE, force=True))        # 管理员在后台替人绑也拦
        self.assertIn("手机号", trpg.bind_qq(1, PHONE))
        ok, msg = extra_accounts.use_code(extra_accounts.make_code(self.rid), PHONE, "B", "m2")
        self.assertFalse(ok)
        self.assertIn("手机号", msg)
        self.assertEqual(roles.qqs_of_role(self.rid), [])
        self.assertEqual(roles.bind_qq(self.rid, "123456"), "")


class RolePageTests(unittest.TestCase):
    def test_unbind_on_role_page(self):
        import re

        from changri.admin import create_app
        from changri.core import webusers
        init_db()
        with get_conn() as c:
            c.execute("INSERT INTO roles(name, member_openid, created_ts) VALUES('丙','m3',1)")
            c.execute("INSERT INTO roles(name, member_openid, created_ts) VALUES('丁','m4',1)")
            for q, m in ((PHONE, "m3"), ("222333", "m3"), ("444555", "m4")):         # 错号是更新前绑进来的
                c.execute("INSERT INTO person_qq(qq, member_openid, created_ts) VALUES(?,?,?)", (q, m, 1))
        rid = roles.get_role_by_name("丙")["id"]
        webusers.create_user("boss_qq", "longenough1", "owner")
        cl = create_app().test_client()
        tok = lambda p: re.search(r'name="_csrf" value="([^"]+)"', cl.get(p).get_data(as_text=True)).group(1)  # noqa: E731
        cl.post("/login", data={"username": "boss_qq", "password": "longenough1", "_csrf": tok("/login")})
        page = f"/god?role={rid}"
        self.assertEqual(cl.get(page).get_data(as_text=True).count("这个不是 QQ 号"), 1)
        press = lambda q: cl.post(f"/god/{rid}/unbindqq", data={"tab": "info", "qq": q, "_csrf": tok(page)}, follow_redirects=True).get_data(as_text=True)  # noqa: E731
        self.assertIn("没找到", press("444555"))                       # 别人的号在这里解不掉
        self.assertIn("已解除", press(PHONE))
        self.assertEqual(roles.qqs_of_role(rid), ["222333"])
        self.assertIn("444555", [b["qq"] for b in roles.qq_bindings()])


class SendTests(unittest.IsolatedAsyncioTestCase):
    async def test_bad_number_skipped(self):
        link, sent = QQLink("ws://x"), []

        async def call(action, params=None, timeout=10.0):
            sent.append(params)
        link.call = call
        await link.send_group_text("111111", "人齐了", [PHONE, "123456", "", "654321"])
        segs = sent[0]["message"]
        self.assertEqual([x["data"]["qq"] for x in segs if x["type"] == "at"], ["123456", "654321"])
        self.assertEqual(segs[-1]["data"]["text"], "人齐了")


class RenameTextTests(unittest.IsolatedAsyncioTestCase):
    async def test_timeout_does_not_blame_admin(self):
        init_db()
        qqpool.add_group("111111")

        class Fake:
            connected = True

            async def set_group_name(self, gid, name):
                raise self.err
        f = Fake()
        qqmanager._links[("", 1)] = f
        self.addCleanup(qqmanager._links.clear)
        f.err = QQLinkTimeout("QQ 号没有回应")
        err = await qqmanager.rename("", "111111", "新名")
        self.assertIn("没有回应", err)                    # play/common._warn_name 靠这几个字认掉线
        self.assertNotIn("管理员", err)
        f.err = QQLinkError("没有权限")
        self.assertIn("管理员", await qqmanager.rename("", "111111", "新名"))


if __name__ == "__main__":
    unittest.main()
