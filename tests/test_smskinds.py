"""短信的种类（core/smskinds.py，「小纸条」）：各自的条数、三个开关默认都关（完全安全）、停用和改名、匿名、撤回、重置、小手机上选、换季清空。"""
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("CHANGRI_DB_PATH", str(Path(tempfile.mkdtemp()) / "e.db"))

from tests import test_social_e2e as e2e  # noqa: E402
from changri.core import datekinds, extensions, formats, godmode, messaging, overview, roles, smskinds, specials, terms  # noqa: E402
from changri.core.db import get_conn, set_config  # noqa: E402


def row(name="小纸条", n=5, id=0, use=1, lim=None, **kw):
    return {"id": id, "name": name, "n": n, "use": use, "lim": lim or {}, **kw}


class Base(e2e.SocialE2E):
    """借 SocialE2E 的场景（甲乙丙，各有个人群），它自己的用例不在这里重跑。"""

    def setUp(self):
        super().setUp()
        smskinds.reset(); datekinds.reset(); terms.forget()
        for k in ("sms_daily_limit", "sms_cooldown_sec", "letter_public_send"):
            set_config(k, "0")
        self.assertEqual(smskinds.save([row()]), "")
        self.kid = smskinds.items()[0]["id"]
        self.a, self.b = roles.get_role_by_name("甲"), roles.get_role_by_name("乙")

    def tearDown(self):
        smskinds.reset()
        super().tearDown()

    def last(self):
        with get_conn() as c:
            return c.execute("SELECT * FROM messages ORDER BY id DESC LIMIT 1").fetchone()

    def edit(self, **kw):
        x = {**smskinds.items()[0], **kw}
        self.assertEqual(smskinds.save([x]), "")


for _n in [n for n in dir(e2e.SocialE2E) if n.startswith("test_")]:
    setattr(Base, _n, None)


class Play(Base):
    def test_own_quota(self):
        set_config("sms_daily_limit", "1")
        self.edit(n=2)
        self.say("短信 乙 一")
        out = "\n".join(self.say("短信 乙 二"))
        self.assertIn("今天的短信次数用完了（1/1）", out)
        self.assertIn("小纸条 2 条", out)
        self.assertIn("发「小纸条 乙 内容」", out)
        out = "\n".join(self.say("小纸条 乙 老地方见"))
        self.assertIn("甲 发来小纸条\n老地方见", out)
        self.assertIn("小纸条已送达「乙」。（今天 1/2）", out)
        self.assertEqual((self.last()["kind"], self.last()["sub"], self.last()["sub_id"]), ("sms", "小纸条", self.kid))
        self.say("小纸条 乙 二")
        out = "\n".join(self.say("小纸条 乙 三"))
        self.assertIn("今天的小纸条次数用完了（2/2）", out)
        self.assertNotIn("今天还能发", out)                                    # 短信也发完了
        self.assertIn("小纸条 2/2", self.say("我的数量")[0])
        out = "\n".join(self.say("撤回"))
        self.assertIn("已撤回发给「乙」的小纸条", out)
        self.assertEqual(messaging.day_count(self.a["id"], "sms", self.kid), 1)
        self.assertEqual(messaging.day_count(self.a["id"], "sms"), 1)

    def test_forms(self):
        self.assertIn("发来小纸条\n你好", "\n".join(self.say("小纸条\n对象：乙\n内容：你好")))
        self.assertIn("发来小纸条\n你好", "\n".join(self.say("甲小纸条 乙 你好")))
        self.assertEqual(self.say("小纸条真好玩 乙 你好"), [])                   # 平常聊天，不是指令
        self.assertIn("小纸条 · 写给谁", "\n".join(self.say("小纸条")))
        self.assertIn("小纸条 收信人 内容", "\n".join(self.say("格式小纸条")))
        self.assertEqual(formats.fill("小纸条"), "小纸条\n对象：\n内容：")
        self.assertEqual(formats.available()[:3], ["短信", "小纸条", "送礼"])
        from changri.core import contacts
        btns = {b[0]: b[1] for b in contacts.person_card(self.a, self.b)[1]}
        self.assertEqual(btns["小纸条"], "小纸条\n对象：乙\n内容：")
        for t in (formats.template("小纸条")[1], "\n".join(btns.values())):
            self.assertNotRegex(t, r"[【】\[\]]")

    def test_reply_button(self):
        self.say("小纸条 乙 你好")
        with get_conn() as c:
            m = c.execute("SELECT m.*, r.name AS from_name FROM messages m JOIN roles r ON r.id=m.from_role_id ORDER BY m.id DESC").fetchone()
        self.assertEqual(messaging.reply_buttons(m)[0].cmd, "小纸条 甲 ")
        self.edit(use=0)
        self.assertEqual(messaging.reply_buttons(m)[0].cmd, "短信 甲 ")

    def test_anonymous(self):
        """匿名用小纸条也行，对方用小纸条回也行，扣的都是小纸条。"""
        set_config("allow_custom_sign", "1")
        self.addCleanup(set_config, "allow_custom_sign", "0")
        self.assertIn("黑猫 发来小纸条", "\n".join(self.say("黑猫小纸条 乙 猜我是谁")))
        out = "\n".join(self.say("小纸条 黑猫 你是谁", member="MB", group="GB"))
        self.assertIn("小纸条已送达「黑猫」", out)
        self.assertEqual(messaging.day_count(self.b["id"], "sms", self.kid), 1)
        self.assertEqual(messaging.day_count(self.b["id"], "sms"), 0)
        self.assertIn("不能当匿名", "\n".join(self.say("小纸条君短信 乙 你好")))

    def test_closed_and_renamed(self):
        self.edit(use=0)
        self.assertIn("「小纸条」现在停用了。现在可以用：短信。", "\n".join(self.say("小纸条 乙 你好")))
        self.edit(use=1, name="悄悄话")
        self.assertIn("「小纸条」已经停用了。现在可以用：短信、悄悄话。", "\n".join(self.say("小纸条 乙 你好")))
        self.assertEqual(self.say("小纸条 真 好玩"), [])                         # 停用的名字后面不是人名：当平常聊天
        self.assertIn("发来悄悄话", "\n".join(self.say("悄悄话 乙 你好")))
        self.assertEqual(smskinds.save([], delete=self.kid), "")
        self.assertIn("已经停用了", "\n".join(self.say("悄悄话 乙 你好")))
        self.assertEqual(self.last()["sub"], "悄悄话")
        self.assertEqual(smskinds.save([row("悄悄话")]), "")                    # 删了又加回来：今天发过的接着算
        self.assertEqual(messaging.day_count(self.a["id"], "sms", smskinds.items()[0]["id"]), 1)

    def test_base_closed(self):
        self.assertEqual(smskinds.save([], base={"use": 0}), "")
        self.assertIn("「短信」现在停用了。现在可以用：小纸条。", "\n".join(self.say("短信 乙 你好")))
        self.assertIn("发来小纸条", "\n".join(self.say("小纸条 乙 你好")))
        self.assertIn("已送达", "\n".join(self.say("送礼 乙 玫瑰")))             # 停用短信不管礼物
        self.assertNotIn("短信", formats.available())

    def test_days(self):
        self.edit(lim={"days": "1-2"})
        from changri.core import season
        with mock.patch.object(season, "current_day", return_value=3):
            self.assertIn("「小纸条」今天不开放（开放的日子：D1-D2）", "\n".join(self.say("小纸条 乙 你好")))
        with mock.patch.object(season, "current_day", return_value=2):
            self.assertIn("已送达", "\n".join(self.say("小纸条 乙 你好")))

    def test_limits(self):
        self.edit(n=9, lim={"hours": "22:00-02:00"})
        at = lambda hm: mock.patch.object(smskinds.time, "strftime", return_value=hm)
        with at("21:59"):
            self.assertIn("「小纸条」只有 22:00 到次日 02:00 能发，现在还没到时间。现在可以用：短信。", "\n".join(self.say("小纸条 乙 你好")))
        with at("01:30"):
            self.assertIn("已送达", "\n".join(self.say("小纸条 乙 你好")))
        self.edit(lim={"total": 2})
        self.say("小纸条 乙 二")
        self.assertIn("「小纸条」每人一季最多发 2 条，你的用完了。", "\n".join(self.say("小纸条 乙 三")))
        self.assertNotIn("小纸条", [x["name"] for x in smskinds.open_kinds(self.a["id"])])
        self.say("撤回")                                                        # 撤回的不算
        self.assertIn("已送达", "\n".join(self.say("小纸条 乙 三")))
        self.edit(lim={"roles": [self.b["id"]]})
        self.assertIn("不是每个人都能用，你现在用不了。现在可以用：短信。", "\n".join(self.say("小纸条 乙 你好")))
        self.assertIn("已送达", "\n".join(self.say("小纸条 甲 你好", member="MB", group="GB")))
        self.assertNotIn("小纸条", [x[0] for x in overview.my_counts(self.a["id"])[0]])

    def test_base_limits(self):
        self.assertEqual(smskinds.save([], base={"use": 1, "lim": {"roles": [self.b["id"]]}}), "")
        self.assertIn("「短信」不是每个人都能用，你现在用不了。现在可以用：小纸条。", "\n".join(self.say("短信 乙 你好")))

    def test_reset_today(self):
        self.say("小纸条 乙 你好"); self.say("短信 乙 你好")
        key = f"sms:{self.kid}"
        self.assertEqual(godmode.reset_kinds()[key], "小纸条")
        self.assertEqual(godmode.today_counts(self.a["id"])[key], 1)
        godmode.reset_today(self.a["id"], [key])
        self.assertEqual((messaging.day_count(self.a["id"], "sms", self.kid), messaging.day_count(self.a["id"], "sms")), (0, 1))
        self.assertIn(("小纸条", 0, 5), overview.my_counts(self.a["id"])[0])


class Safe(Base):
    """三个开关：默认都关，一样都不会发生；打开哪个，哪个才跟短信一样。"""

    def _send(self, word):
        """混乱必中「错字」、必掉落、乙身上有回音壁：发一条，返回 (送到的正文变没变, 掉没掉, 偷看到没有)。"""
        from changri.core import sendmsg
        with mock.patch.object(extensions, "is_enabled", side_effect=lambda f: True if f == "chaos_letter" else self._on(f)), \
                mock.patch("changri.core.chaosletter.compose", side_effect=lambda f, t, c: {
                    "shown": "◼" + c, "true_to": t["id"], "sign": f["name"], "effects": ["涂黑"], "torn": None, "to_name": "乙"}), \
                mock.patch.object(sendmsg, "_public_drop", new=mock.AsyncMock()) as drop, mock.patch.object(specials, "on_sms") as tap:
            out = "\n".join(self.say(f"{word} 乙 老地方见"))
        self.assertIn("老地方见", out)
        return "◼" in self.last()["content"], drop.called, tap.called

    def setUp(self):
        super().setUp()
        self._on = extensions.is_enabled

    def test_flags(self):
        self.assertEqual(self._send("短信"), (True, True, True))
        self.assertEqual(self._send("小纸条"), (False, False, False))
        self.edit(chaos=1)
        self.assertEqual(self._send("小纸条"), (True, False, False))
        self.edit(chaos=0, drop=1)
        self.assertEqual(self._send("小纸条"), (False, True, False))
        self.edit(drop=0, tap=1)
        self.assertEqual(self._send("小纸条"), (False, False, True))

    def test_deleted_is_safe(self):
        """发出去还没送到，种类就被删了：补送时当安全的，不能反而泄出去。"""
        self.edit(drop=1, tap=1, chaos=1)
        smskinds.save([], delete=self.kid)
        self.assertEqual([smskinds.allows(self.kid, f) for f in smskinds.FLAGS], [False] * 3)

    def test_anonymous_safe(self):
        set_config("allow_custom_sign", "1")
        self.addCleanup(set_config, "allow_custom_sign", "0")
        self.say("黑猫短信 乙 你好")
        with mock.patch.object(extensions, "is_enabled", side_effect=lambda f: True if f == "chaos_letter" else self._on(f)), \
                mock.patch("changri.core.aliases._chaos") as ch:
            self.say("小纸条 黑猫 你是谁", member="MB", group="GB")
        ch.assert_not_called()


class Admin(Base):
    def bad(self, *rows, **kw):
        why = smskinds.save(list(rows), **kw)
        self.assertTrue(why)
        self.assertEqual(smskinds.names(old=False), ["小纸条"])
        return why

    def test_names(self):
        self.assertIn("已经是别的叫法", self.bad(row("小纸条")))
        roles.create_role("小王", "B1", "GZ", "MZ")
        self.assertIn("角色的名字", self.bad(row("小王")))
        self.assertIn("短信", self.bad(row("深夜短信")))
        self.assertIn("约会", self.bad(row("约会条")))
        self.assertIn("别的指令", self.bad(row("撤回")))
        self.assertIn("不能是", self.bad(row("条")))
        for n in ("", "0", "五", "-1", "1000"):
            self.assertIn("要填 1 到 999", self.bad(row("悄悄话", n=n)))
        self.assertEqual(datekinds.save([{"id": 0, "name": "悄悄话", "on": 1, "use": 1, "days": ""}]), "")
        self.assertIn("已经是别的叫法", self.bad(row("悄悄话")))
        self.assertIn("已经是别的叫法", datekinds.save([{"id": 0, "name": "小纸条", "on": 1, "use": 1, "days": ""}]))
        self.assertIn("已经是别的叫法", terms.save({"约会": "小纸条"}))

    def test_max_and_old_page(self):
        self.assertIn("最多加", self.bad(*[row("悄悄话" + c) for c in "一二三四五六"]))
        self.assertEqual(smskinds.save([row("旧的", id=99)]), "")               # 别人刚删掉的，旧页面变不回来
        self.assertEqual(smskinds.names(old=False), ["小纸条"])

    def test_broken_setting(self):
        for raw in ("坏的", "[]", '{"items": [{"id": 1, "name": "纸", "n": "x"}, 3]}'):
            set_config(smskinds.KEY, raw); smskinds.forget()
            self.assertIn("已送达", "\n".join(self.say("短信 乙 你好")))

    def test_reset(self):
        smskinds.reset(keep_old=True)
        self.assertEqual((smskinds.items(), smskinds.names()), ([], ["小纸条"]))
        self.assertGreater(smskinds.state()["next"], self.kid)
        smskinds.reset()
        self.assertEqual(smskinds.names(), [])


    def test_name_moves_to_date(self):
        """短信用过、删掉了的名字给了约会：算约会的，不再回「已经停用」；反过来也一样。"""
        self.assertEqual(smskinds.save([], delete=self.kid), "")
        self.assertIn("小纸条", smskinds.names())
        self.assertEqual(datekinds.save([{"id": 0, "name": "小纸条", "on": 1, "use": 1, "days": ""}]), "")
        self.assertNotIn("小纸条", smskinds.names())
        self.assertEqual(datekinds.save([], delete=datekinds.items()[0]["id"]), "")
        self.assertEqual(smskinds.save([row()]), "")
        self.assertNotIn("小纸条", datekinds.names())


class Page(Base):
    def setUp(self):
        super().setUp()
        from changri.admin import create_app
        from changri.core import webusers
        webusers.create_user("kinds", "pw-for-test-1", "owner")           # 已经有了就不会再建
        self.c = create_app().test_client()
        self.c.get("/login")
        with self.c.session_transaction() as s:
            self.tok = s.setdefault("csrf", "tok")
        self.c.post("/login", data={"username": "kinds", "password": "pw-for-test-1", "_csrf": self.tok})
        with self.c.session_transaction() as s:
            self.tok = s.setdefault("csrf", "tok")

    def post(self, *rows, **base):
        data = {"_csrf": self.tok, "base_use": "1", "base_n": "0", "base_n_was": "0", "sub": [r[0] for r in rows], **base}
        for key, kw in rows:
            data.update({f"sub_{k}_{key}": v for k, v in kw.items()})
        return self.c.post("/sms-kinds", data=data, follow_redirects=True).get_data(as_text=True)

    def test_show(self):
        html = self.c.get("/sms-kinds").get_data(as_text=True)
        for t in ("短信（默认）", 'value="小纸条"', "能被道具偷看", "截信器", "回音壁", "去开公开掉落"):
            self.assertIn(t, html)

    def test_save_add_delete(self):
        k = str(self.kid)
        html = self.post((k, {"name": "小纸条", "n": "3", "use": "1", "tap": "1", "days": "1-2", "total": "20", "roles": str(self.a["id"])}),
                         ("new1", {"name": "悄悄话", "n": "2", "use": "1"}), base_n="10", base_hours="08:00-23:00")
        self.assertIn("短信种类已保存", html)
        x, y = smskinds.items()
        self.assertEqual((x["n"], x["tap"], x["chaos"], x["lim"]), (3, 1, 0, {"days": "1-2", "total": 20, "roles": [self.a["id"]]}))
        self.assertEqual((y["name"], y["n"], y["lim"]), ("悄悄话", 2, {}))
        self.assertEqual(smskinds.state()["base"]["lim"], {"hours": "08:00-23:00"})
        self.assertEqual(messaging.daily_limit("sms"), 10)
        self.post((k, {"name": "小纸条", "n": "3", "use": "1"}), sub_del=k, base_n="10", base_n_was="10")
        self.assertEqual(smskinds.names(old=False), ["悄悄话"])                  # 页面上没列出来的留着

    def test_keep_typed(self):
        html = self.post((str(self.kid), {"name": "小纸条", "n": "0", "use": "1"}), ("new1", {"name": "悄悄话", "n": "2", "use": "1"}))
        self.assertIn("没有保存", html)
        self.assertIn('value="悄悄话"', html)
        self.assertEqual(smskinds.items()[0]["n"], 5)
        self.assertIn("0 到 999", self.post(base_n="很多"))

    def test_stale_limit(self):
        """开着这页时在「短信」设置里改了条数：这页没动过那一格，不能改回去。"""
        set_config("sms_daily_limit", "7")
        self.post((str(self.kid), {"name": "小纸条", "n": "5", "use": "1"}))
        self.assertEqual(messaging.daily_limit("sms"), 7)


class Phone(Base):
    def setUp(self):
        super().setUp()
        from changri.core import phonecodes
        from changri.phone import app as phone_app
        set_config("phone_enabled", "1")
        self.addCleanup(set_config, "phone_enabled", "0")
        phone_app._fails.clear()
        self.c = phone_app.create_phone_app("k" * 32).test_client()
        self.c.get("/p")
        with self.c.session_transaction() as s:
            self.tok = s.setdefault("csrf", "tok")
        self.c.post("/p", data={"code": phonecodes.code_for_role(self.a["id"]), "_csrf": self.tok})
        self.url = f"/p/me/{self.b['id']}"

    def post(self, **data):
        async def fake(bot, grp, text, **kw):
            return "mid"
        with mock.patch("changri.core.qqsend.make_send", return_value=fake):
            return self.c.post("/p/me/send", data={"_csrf": self.tok, "to": self.b["id"], "kind": "sms", **data}, follow_redirects=True).get_data(as_text=True)

    def test_pick_and_send(self):
        html = self.c.get(self.url).get_data(as_text=True)
        self.assertIn('class="sms-pick"', html)
        self.assertIn("还剩 5", html)
        self.assertRegex(html, r'value="0" data-name="短信" checked')
        html = self.post(sub=str(self.kid), text="老地方见")
        self.assertEqual(self.last()["sub"], "小纸条")
        self.assertIn(" · 小纸条</div>", html)
        self.assertIn("还剩 4", html)
        self.assertRegex(html, rf'value="{self.kid}" data-name="小纸条" checked')     # 记住上次用的
        self.post(text="旧页面发的")                                             # 没有这一栏：默认的短信
        self.assertEqual(self.last()["sub_id"], 0)

    def test_no_kinds_no_picker(self):
        smskinds.reset()
        self.assertNotIn('class="sms-pick"', self.c.get(self.url).get_data(as_text=True))

    def test_gone_kind(self):
        smskinds.save([], delete=self.kid)
        self.assertIn("已经停用了", self.post(sub=str(self.kid), text="你好"))


if __name__ == "__main__":
    unittest.main()
