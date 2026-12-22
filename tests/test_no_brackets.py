"""给玩家看的格式不带方框（【】、[]）：总有人以为方框也要打进去。新写法「栏目：内容」能认，以前教的【栏目】写法照样认。"""
import ast
import os
import re
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
os.environ["CHANGRI_DB_PATH"] = os.path.join(tempfile.mkdtemp(), "t.db")

from changri.core import db, formats, forms, letters, lovemail, paidan, roles  # noqa: E402
from changri.core.textutil import form_fields  # noqa: E402

db.init_db()


class FormTest(unittest.TestCase):
    def test_sms_and_gift(self):
        new, old = (forms.match_social(h + "\n对象：乙\n内容：第一行\n第二行") for h in ("短信", "【短信】"))
        self.assertEqual(new, old)
        self.assertEqual((new["to"], new["content"], new["form"]), ("乙", "第一行\n第二行", True))
        g = forms.match_social("送礼\n对象：乙\n礼物：一束花\n留言：\n署名：神秘人")
        self.assertEqual((g["to"], g["gift"], g["sign"], g["bad"]), ("乙", "一束花", "神秘人", False))
        self.assertTrue(forms.match_social(formats.fill("短信"))["bad"])                  # 空着就发：给用法
        one = forms.match_social("短信 乙 内容：我想你")                                   # 一行写的不受影响
        self.assertEqual((one["to"], one["content"]), ("乙", "内容：我想你"))

    def test_lovemail(self):
        self.assertEqual(lovemail.parse_post("发送对象：乙\n内容：想你\n多行\n署名：小风"), ("乙", "想你\n多行", "小风"))
        self.assertEqual(lovemail.parse_post("【发送对象】乙\n【内容】想你\n多行\n【署名】小风"), ("乙", "想你\n多行", "小风"))
        self.assertEqual(lovemail.parse_post("发送对象：乙\n内容：想你\n署名："), ("乙", "想你", "匿名"))
        self.assertEqual(lovemail.parse_post("乙 我想说\n内容：没有"), ("乙", "我想说\n内容：没有", "匿名"))

    def test_letter(self):
        a = letters.parse("收件人：乙\n内容：你好\n\n日期：那天很晴\n再见\n日期：D3\n附件：\n署名：无名")
        self.assertEqual(a, {"to": "乙", "content": "你好\n\n日期：那天很晴\n再见", "date": "D3", "attachment": "", "sign": "无名"})
        self.assertEqual(letters.parse("【收件人】乙【内容】你好")["content"], "你好")
        self.assertEqual(letters.parse("【收件人】乙\n【内容】附件：不是栏目\n【署名】无名")["content"], "附件：不是栏目")
        code, p = letters.parse_reply("AB3C\n内容：好\n日期：\n附件：银杏叶\n署名：")
        self.assertEqual((code, p["content"], p["attachment"], p["date"]), ("AB3C", "好", "银杏叶", ""))
        code, p = letters.parse_reply("AB3C 我也在看\n日期：都可以\n署名：绫")
        self.assertEqual((p["content"], p["sign"], p["date"]), ("我也在看\n日期：都可以", "绫", ""))
        self.assertEqual(letters.parse_reply("AB3C\n内容：\n署名：绫")[1]["content"], "")      # 没写内容：照样提醒

    def test_order(self):
        new, old = (paidan.parse_order(h + "\n名称：猫\nQQ号：12345678") for h in ("a下单", "【A下单】"))
        self.assertEqual(new, old)
        self.assertEqual(new["letter"], "A")
        self.assertIsNone(paidan.parse_order("A下单"))                                  # 聊天里随口一句
        self.assertIsNone(form_fields("随便说说", ("内容",)))

    def test_name_in_brackets(self):
        roles.create_role("小明", "B", "G", "M")
        for n in ("小明", "【小明】", "[小明]"):
            self.assertEqual(roles.get_role_by_name(n)["name"], "小明")
        self.assertIsNone(roles.get_role_by_name("【】"))


class NoBracketsTest(unittest.TestCase):
    """新加的用法、格式里别再写 [可选] 和【栏目】。"""
    OPT = re.compile(r"(?:用法|格式|写法|发「|发：)[^\n]*? \[[^\[\]\n]*[一-龥D+|][^\[\]\n]*\]|"
                     r"【(?:短信|送礼|收件人|发送对象|内容|日期|附件|署名)】")

    def test_templates(self):
        for name, _on, t in formats.ENTRIES:
            self.assertNotRegex(t, r"[【】\[\]]", name)
        for name, t in formats.FILL.items():
            self.assertNotRegex(t, r"[【】\[\]]", name)

    def test_source(self):
        bad = []
        for p in (ROOT / "src" / "changri").rglob("*.py"):
            tree = ast.parse(p.read_text(encoding="utf-8"))
            docs = {id(n.body[0].value) for n in ast.walk(tree)
                    if isinstance(n, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) and n.body and isinstance(n.body[0], ast.Expr)}
            for n in ast.walk(tree):
                if isinstance(n, ast.Constant) and isinstance(n.value, str) and id(n) not in docs and "(?:" not in n.value and self.OPT.search(n.value):
                    bad.append(f"{p.name}:{n.lineno} {n.value[:60]}")
        self.assertEqual(bad, [])


if __name__ == "__main__":
    unittest.main()
