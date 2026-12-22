"""登录容错：全角半角不一样、粘贴带了空格、账号名前后带空格也能登；系统随机给的密码不带难复制的字。"""
import os
import tempfile
import unittest

os.environ["CHANGRI_DB_PATH"] = os.path.join(tempfile.mkdtemp(), "t.db")
os.environ["QQ_BOTS"] = "[]"
os.environ["ADMIN_PASSWORD"] = ""
from changri.core import webusers  # noqa: E402
from changri.core.db import get_conn, init_db  # noqa: E402

PW = "longenough1"


class Lenient(unittest.TestCase):
    def setUp(self):
        init_db()
        with get_conn() as c:
            c.execute("DELETE FROM web_users")
        webusers.create_user("Boss", PW, "owner")

    def test_spaces_around_password(self):
        for pw in (PW + " ", " " + PW, PW + "　", PW + "\n", "\t" + PW + "  "):
            self.assertIsNotNone(webusers.verify("Boss", pw), repr(pw))

    def test_wrong_password_still_fails(self):
        self.assertIsNone(webusers.verify("Boss", "longenough2"))
        self.assertIsNone(webusers.verify("Boss", PW[:-1]))
        self.assertIsNone(webusers.verify("nobody", PW))

    def test_password_with_real_spaces_still_works(self):
        webusers.create_user("sp", " has spaces ", "admin")
        self.assertIsNotNone(webusers.verify("sp", " has spaces "))

    def test_username_case_and_spaces(self):
        self.assertIsNotNone(webusers.verify("boss", PW))
        self.assertIsNotNone(webusers.verify(" BOSS　", PW))

    def test_fullwidth_and_halfwidth_match_both_ways(self):
        webusers.create_user("fw", "ｍｙｐａｓｓ１２３！", "admin")          # 设的时候输入法开着全角
        self.assertIsNotNone(webusers.verify("fw", "mypass123!"))          # 登录时半角
        self.assertIsNotNone(webusers.verify("fw", "ｍｙｐａｓｓ１２３！"))
        webusers.create_user("hw", "mypass123!", "admin")                   # 反过来
        self.assertIsNotNone(webusers.verify("hw", "ｍｙｐａｓｓ１２３！"))
        self.assertIsNotNone(webusers.verify("ｈｗ", "mypass123!"))          # 账号名打成全角
        self.assertIsNone(webusers.verify("hw", "mypass123。"))             # 句号和叹号不是一回事，照旧算错

    def test_old_fullwidth_hash_still_works(self):
        """这次改之前设的全角密码，库里存的是原样，照样能登。"""
        from werkzeug.security import generate_password_hash
        webusers.create_user("old", "placeholder1", "admin")
        with get_conn() as c:
            c.execute("UPDATE web_users SET password_hash=? WHERE username='old'", (generate_password_hash("ａｂｃｄｅｆｇｈ"),))
        self.assertIsNotNone(webusers.verify("old", "ａｂｃｄｅｆｇｈ"))

    def test_change_password_fullwidth(self):
        uid = webusers.verify("Boss", PW)["id"]
        ok, _ = webusers.change_password(uid, "ｌｏｎｇｅｎｏｕｇｈ１", "newpass99 ")
        self.assertTrue(ok)
        self.assertIsNotNone(webusers.verify("Boss", "ｎｅｗｐａｓｓ９９"))

    def test_generated_passwords_are_easy_to_copy(self):
        for _ in range(200):
            pw = webusers.new_password()
            self.assertEqual(len(pw), 12)
            self.assertTrue(pw.isalnum(), pw)
            self.assertFalse(set(pw) & set("0O1lIi-_"), pw)
        name, pw = webusers.reset_owner()
        self.assertEqual(name, "Boss")
        self.assertTrue(pw.isalnum())
        self.assertIsNotNone(webusers.verify("Boss", pw + " "))


if __name__ == "__main__":
    unittest.main()
