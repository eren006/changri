"""没送到的消息：照实说、能收了补送；打错指令的提示、找管理员；改时间的「不同意」；约会没了告诉申请加入的人（作者 2026-12-26 定）。"""
import asyncio
import time
import unittest

from tests import test_play_e2e as T
from changri.core import announce, cmdhint, extensions, grpperm, messaging, roles, rooms, sendmsg, trpg, undelivered
from changri.core.db import get_config, get_conn, set_config
from changri.core.qqsend import make_send

NO_PUSH = "主动消息失败, 无权限"


def run(x):
    return asyncio.new_event_loop().run_until_complete(x)


class UndeliveredTests(T.PlayE2E):
    __test__ = True

    def setUp(self):
        super().setUp()
        undelivered._tried.clear()
        self.shut: set[str] = set()
        old = T.FakeBot.send_to_group
        tests = self

        async def send(bot, group_openid, message, **kw):
            if group_openid in tests.shut:
                raise RuntimeError(NO_PUSH)
            return await old(bot, group_openid=group_openid, message=message, **kw)
        T.FakeBot.send_to_group = send
        self.addCleanup(lambda: setattr(T.FakeBot, "send_to_group", old))

    def rid(self, name):
        return roles.get_role_by_name(name)["id"]

    def notices(self, name):
        return undelivered.notices(self.rid(name))

    # ---------- 约会邀请 ----------

    def test_invite_says_so_and_comes_when_they_talk(self):
        self.add_pool(1); self.shut = {"P1"}
        out = "\n".join(self.say("约会 乙 咖啡厅 1400-1500"))
        self.assertIn("「乙」还没收到通知", out); self.assertNotIn("对方已收到通知", out)
        self.assertEqual(len(self.notices("乙")), 2)                  # 邀请 + 单独一条群号
        out = "\n".join(self.say("时间线", member="M1", group="P1"))   # TA 一说话就用「回复」补上，不用开主动发言
        self.assertIn("甲", out); self.assertIn("改时间", out)
        self.assertEqual(self.notices("乙"), [])
        self.assertNotIn("写戏", "\n".join(self.say("时间线", member="M1", group="P1")))      # 不重复补

    def test_invite_ok_wording_unchanged(self):
        self.add_pool(1)
        self.assertIn("对方已收到通知。", "\n".join(self.say("约会 乙 咖啡厅 1400-1500")))

    def test_stale_invite_dropped(self):
        self.add_pool(1); self.shut = {"P1"}
        self.say("约会 乙 咖啡厅 1400-1500"); self.say("拒绝约会 R1")
        self.assertFalse([n for n in self.notices("乙") if n["ref"].startswith("room:")])

    def test_retry_when_switch_opened(self):
        self.add_pool(1); self.shut = {"P1"}
        self.say("约会 乙 咖啡厅 1400-1500")
        self.assertEqual(run(undelivered.retry(make_send())), 0)
        self.shut = set(); T.SENT.clear()
        self.assertEqual(run(undelivered.retry(make_send())), 2)
        self.assertTrue(any(o.startswith("[P1]") for o in T.SENT)); self.assertEqual(self.notices("乙"), [])

    def test_retry_slows_down(self):
        for _ in range(3):
            self.assertTrue(undelivered.due("msg", 7, 1000)); undelivered.note_try("msg", 7, 1000)
        self.assertFalse(undelivered.due("msg", 7, 1000 + 1700)); self.assertTrue(undelivered.due("msg", 7, 1000 + 1801))

    # ---------- 短信 ----------

    def _sms(self):
        mid = messaging.queue_message("sms", self.rid("甲"), self.rid("乙"), "", "在吗")
        self.assertFalse(run(messaging.deliver(mid, make_send())))
        return mid

    def status(self, mid):
        with get_conn() as c:
            return c.execute("SELECT status FROM messages WHERE id=?", (mid,)).fetchone()[0]

    def test_sms_waits_then_tells_sender(self):
        self.shut = {"P1"}; mid = self._sms()
        for _ in range(5):
            run(messaging.retry_pending(make_send(), sendmsg.after_delivered))
        self.assertEqual(self.status(mid), "pending")                 # 以前 3 次就放弃
        out = self.say("时间线", member="M1", group="P1")
        self.assertTrue(any("在吗" in o for o in out), out)
        self.assertTrue(any(o.startswith("[P0]") and "发给「乙」的短信送到了" in o for o in out), out)
        self.assertEqual(self.status(mid), "sent")

    def test_sms_gives_up_after_a_day_and_says_so(self):
        self.shut = {"P1"}; mid = self._sms(); T.SENT.clear()
        run(messaging.retry_pending(make_send(), now=time.time() + messaging.RETRY_WINDOW + 60))
        self.assertEqual(self.status(mid), "failed")
        self.assertTrue(any(o.startswith("[P0]") and "还是没送到" in o for o in T.SENT), T.SENT)

    def test_late_notice_names_the_intended_person(self):
        """混乱短信误投：告诉发件人时写原本发给的人，不能说漏真正收到的是谁。"""
        self.shut = {"P1"}; mid = self._sms()
        messaging.set_original(mid, self.rid("丙"), None)
        self.shut = set(); T.SENT.clear()
        run(messaging.deliver_late(mid, make_send()))
        told = next(o for o in T.SENT if o.startswith("[P0]"))
        self.assertIn("「丙」", told); self.assertNotIn("乙", told)

    # ---------- 建角色时试一下 ----------

    def test_teach_when_closed_then_opened(self):
        with get_conn() as c:
            c.execute("DELETE FROM person_qq")
        self.shut = {"P1"}
        out = "\n".join(self.say("绑定QQ 66667777", member="M1", group="P1"))
        self.assertIn("还不能主动给你发消息", out); self.assertIn("机器人主动在群聊内发言", out)
        self.assertIn("还是发不了", "\n".join(self.say("我打开了", member="M1", group="P1")))
        self.shut = set()
        self.assertIn("以后的消息都能收到", "\n".join(self.say("我打开了", member="M1", group="P1")))

    def test_settings_picture_right_after_create(self):
        """建好角色马上发设置图（作者 2026-12-26 定），步骤和图在同一条；图发不出去只发步骤。"""
        out = self.say("创建新角色 新人", member="M77", group="P77")
        self.assertIn("新人 来了", out[0]); self.assertEqual(len([o for o in out if "<图>" in o]), 1, out)
        from changri.plugins import pushcheck
        got = []

        class Bot:
            async def send(self, event, msg):
                if not isinstance(msg, str):
                    got.append([(s.type, s.data.get("text", "")) for s in msg])
                    raise RuntimeError("图没传上去")
                got.append(msg)
        run(pushcheck.show_settings(Bot(), None))
        self.assertEqual([t for t, _ in got[0]], ["text", "file_image"]); self.assertIn("获取群内全部消息", got[0][0][1])
        self.assertIn("机器人主动在群聊内发言", got[1]); self.assertNotIn("图", got[1])

    # ---------- 打错指令、找管理员 ----------

    def test_wrong_command_hint(self):
        self.assertIn("你是不是想发「约会 乙 咖啡厅 1400」", self.say("/约回 乙 咖啡厅 1400")[0])
        self.assertIn("帮助", self.say("/菜单")[0])
        self.assertIn("找管理员", self.say("/请假")[0]); self.assertEqual(self.say("/签到"), [])
        self.assertIn("短信", self.say("/我的短信")[0])
        for t in ("约回 乙", "。。。", "你好", "/ /"):
            self.assertEqual(self.say(t), [], t)
        self.assertEqual(self.say("/约回 乙", group="POOL9"), [])      # 不在自己的个人群：不出声
        trpg_mode = get_config("play_mode:P0", "")
        set_config("play_mode:P0", "trpg"); self.addCleanup(set_config, "play_mode:P0", trpg_mode)
        self.assertEqual(self.say("/约回 乙"), [])

    def test_guess_skips_closed_features(self):
        self.assertEqual(cmdhint.guess("看心原", lambda c: True), "看心愿")
        self.assertNotEqual(cmdhint.guess("看心原", lambda c: c != "看心愿"), "看心愿")

    def test_find_admin(self):
        from changri.plugins import cmdhint as plug
        plug._last_ask.clear()
        self.assertIn("直接在 QQ 里找管理员", self.say("找管理员 我想换群")[0])
        announce.set_backstage("B1", "STAFF"); announce.set_announce("B1", "ANN")
        self.assertIn("想跟管理员说什么", self.say("找管理员")[0])
        out = self.say("找管理员 我想换群")
        self.assertTrue(any(o.startswith("[STAFF]") and "「甲」" in o and "我想换群" in o for o in out), out)
        self.assertFalse(any(o.startswith("[ANN]") for o in out))
        self.assertIn("秒后再发", self.say("找管理员 还有一件事")[0])

    # ---------- 申请有下文 ----------

    def test_disagree_change(self):
        self.add_pool(1); self.say("约会 乙 咖啡厅 1400-1500")
        self.assertTrue(any("不同意改时间 R1" in o for o in self.say("修改时间线 R1 D1 1600-1700")))
        out = self.say("不同意改时间 R1", member="M1", group="P1")
        self.assertTrue(any(o.startswith("[P0]") and "拒绝了你" in o for o in out), out)
        r = rooms.get(1)
        self.assertEqual((r["status"], r["pending_change"], r["start_hm"]), ("open", "", "14:00"))      # 约会还在，时间没变

    def test_applicant_told_when_room_ends(self):
        extensions.set_enabled("joinreq", True); self.add_pool(1)
        for how, at in (("结束约会 R%d", "1400-1500"), ("拒绝约会 R%d", "1800-1900")):
            with self.subTest(how=how):
                self.say("约会 乙 咖啡厅 " + at)
                with get_conn() as c:
                    rid = c.execute("SELECT MAX(id) FROM rooms").fetchone()[0]
                ok, why, qid = rooms.request_join(rid, self.rid("丙"))
                self.assertTrue(ok, why)
                out = self.say(how % rid)
                self.assertTrue(any(o.startswith("[P2]") and "没来得及加入" in o for o in out), out)
                self.assertFalse(rooms.drop_requests(rid))
                with get_conn() as c:
                    c.execute("UPDATE pool_groups SET state='free', room_id=NULL")


for _n in [n for n in dir(T.PlayE2E) if n.startswith("test_") and n not in UndeliveredTests.__dict__]:
    setattr(UndeliveredTests, _n, None)               # 只借用 setUp / say，不把原来的用例再跑一遍


if __name__ == "__main__":
    unittest.main()
