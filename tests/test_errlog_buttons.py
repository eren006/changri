"""带按钮的消息被 QQ 拒绝：记一条「配置」进后台报错日志（带 QQ 返回的原文），10 分钟内不重复记；IP 白名单的问题不归这里。"""
import os, sys, tempfile, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
os.environ["QQ_BOTS"] = "[]"
os.environ["CHANGRI_DB_PATH"] = str(Path(tempfile.mkdtemp()) / "eb.db")
from changri.core import errlog  # noqa: E402
from changri.core.db import init_db  # noqa: E402

ERR = "<ActionFailed: 400, code=304003, message=keyboard not allowed>"


class ButtonRejected(unittest.TestCase):
    def setUp(self):
        init_db()
        errlog.clear()

    def test_recorded_with_qq_reason(self):
        self.assertTrue(errlog.note_button_rejected("主动推送通知时", ERR))
        rows = errlog.read_all()
        self.assertEqual(len(rows), 1)
        self.assertEqual((rows[0]["kind"], rows[0]["source"]), ("config", errlog.BUTTON_SOURCE))
        self.assertIn("主动推送通知时", rows[0]["message"])
        self.assertIn("keyboard not allowed", rows[0]["trace"])                 # QQ 原话放在「给作者看的原文」里
        self.assertNotIn("keyboard", rows[0]["message"])

    def test_quiet_for_ten_minutes(self):
        t = 1_000_000.0
        self.assertTrue(errlog.note_button_rejected("回复指令时", ERR, now=t))
        rows = errlog.read_all()
        rows[-1]["ts"] = int(t)
        errlog._path().write_text("".join(__import__("json").dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8")
        self.assertFalse(errlog.note_button_rejected("回复指令时", ERR, now=t + 60))
        self.assertTrue(errlog.note_button_rejected("回复指令时", ERR, now=t + errlog.BUTTON_QUIET + 1))
        self.assertEqual(len(errlog.read_all()), 2)

    def test_whitelist_not_counted(self):
        self.assertFalse(errlog.note_button_rejected("回复指令时", "code=11298 接口访问源IP不在白名单"))
        self.assertEqual(errlog.read_all(), [])


NO_PUSH = "<ActionFailed: 400, code=40034, message=主动消息失败, 无权限, trace_id=abc>"


class NoPushPermission(unittest.TestCase):
    """群里没打开「机器人主动在群聊内发言」：记成「配置」，说清去哪打开，不说是按钮 / Markdown 的问题。"""
    def setUp(self):
        init_db()
        errlog.clear()

    def test_button_reject_routed_to_no_push(self):
        self.assertTrue(errlog.note_button_rejected("主动推送通知时", NO_PUSH))
        rows = errlog.read_all()
        self.assertEqual((rows[0]["kind"], rows[0]["source"]), ("config", errlog.NO_PUSH_SOURCE))
        self.assertIn("机器人主动在群聊内发言", rows[0]["message"])
        self.assertNotIn("Markdown 权限", rows[0]["message"])

    def test_warning_becomes_config_once(self):
        from nonebot import logger
        sink = logger.add(errlog._loguru_sink, level="WARNING")
        try:
            logger.warning(f"点歌 #1 没发到公告群：{NO_PUSH}")
            logger.warning(f"[@] 没发出去（群里没打开机器人主动在群聊内发言）：{NO_PUSH}")
        finally:
            logger.remove(sink)
        rows = errlog.read_all()
        self.assertEqual(len(rows), 1)
        self.assertEqual((rows[0]["kind"], rows[0]["source"]), ("config", errlog.NO_PUSH_SOURCE))
        self.assertIn("点歌 #1 没发到公告群", rows[0]["message"])
        self.assertNotIn("trace_id", rows[0]["message"])

    def test_other_errors_untouched(self):
        self.assertFalse(errlog.is_no_push_error(ERR))
        self.assertTrue(errlog.is_no_push_error(NO_PUSH))


if __name__ == "__main__":
    unittest.main()


NOT_MEMBER = "<ActionFailed: 400, code=11293, message=消息发送失败，机器人非群成员, trace_id=abc>"


class NotGroupMember(unittest.TestCase):
    """机器人被移出了群（code 11293）：记成「配置」只在本机提醒，不发给作者；长图失败也不再改发文字（作者 2026-12-02）。"""
    def setUp(self):
        init_db()
        errlog.clear()

    def test_warning_becomes_local_config_once(self):
        from nonebot import logger
        sink = logger.add(errlog._loguru_sink, level="WARNING")
        try:
            logger.warning(f"[复盘] R58 自动复盘没发到角色 7：{NOT_MEMBER}")
            logger.warning(f"[长图] 画图或发图失败，改发文字：{NOT_MEMBER}")
        finally:
            logger.remove(sink)
        rows = errlog.read_all()
        self.assertEqual(len(rows), 1)
        self.assertEqual((rows[0]["kind"], rows[0]["source"]), ("config", errlog.NOT_MEMBER_SOURCE))
        self.assertIn("R58 自动复盘没发到角色 7", rows[0]["message"])
        self.assertIn("重新拉进群", rows[0]["message"])
        self.assertNotIn("11293", rows[0]["message"])
        self.assertIn("config", errlog.LOCAL_ONLY)

    def test_long_image_does_not_fall_back_to_text(self):
        import asyncio
        from changri.core import qqsend

        class Bot:
            calls = 0

            async def send_to_group(self, group_openid, message):
                Bot.calls += 1
                raise RuntimeError(NOT_MEMBER)
        with self.assertRaises(RuntimeError):
            asyncio.run(qqsend.send_to_group(Bot(), "G", qqsend.IMG + "很长的复盘\n" * 200))
        self.assertEqual(Bot.calls, 1)                    # 只试了一次图，没再改发文字


class GroupGone(unittest.TestCase):
    """群或玩家 QQ 已注销（code 11255，日志里是 \\uXXXX）：也算「机器人不在群里」，只在本机提醒。"""
    def setUp(self):
        init_db()
        errlog.clear()

    def test_escaped_11255_is_local_config(self):
        from nonebot import logger
        e = "<ActionFailed: 400, code=11255, message=请求的资源不存在(用户/群已注销), trace_id=x>"
        sink = logger.add(errlog._loguru_sink, level="WARNING")
        try:
            logger.warning("[长文] 1023 字的 Markdown带按钮被 QQ 拒绝：" + ascii(e))
        finally:
            logger.remove(sink)
        rows = errlog.read_all()
        self.assertEqual((len(rows), rows[0]["kind"], rows[0]["source"]), (1, "config", errlog.NOT_MEMBER_SOURCE))


class NotButtonFault(unittest.TestCase):
    """玩家退了个人群、群解散、内容违规：跟按钮无关，不计入「连续被拒 3 次暂停按钮」，也不说成按钮权限问题（作者 2026-12-02）。"""
    def setUp(self):
        init_db()
        errlog.clear()

    def test_push_to_gone_group_does_not_count(self):
        import asyncio
        from nonebot.adapters.qq.exception import ActionFailed
        from changri.core import qqsend
        from changri.core.buttons import Btn

        class Resp:
            status_code = 400
            content = b'{"code": 11293, "message": "\\u6d88\\u606f\\u53d1\\u9001\\u5931\\u8d25\\uff0c\\u673a\\u5668\\u4eba\\u975e\\u7fa4\\u6210\\u5458"}'
            headers = {}

        class Bot:
            async def send_to_group(self, group_openid, message):
                raise ActionFailed(Resp())
        before = qqsend._btn_fails.now()
        for _ in range(qqsend.BTN_FAIL_LIMIT + 1):
            self.assertIsNone(asyncio.run(qqsend._send_with_buttons(Bot(), "G", "你收到一条短信", [Btn("回短信", "短信 甲 ")])))
        self.assertEqual(qqsend._btn_fails.now(), before)
        self.assertLess(qqsend._btn_off_until.now() or 0, __import__("time").time())
        rows = errlog.read_all()
        self.assertEqual([r["source"] for r in rows], [errlog.NOT_MEMBER_SOURCE])

    def test_content_violation_not_called_button_problem(self):
        self.assertTrue(errlog.note_button_rejected("主动推送通知时", "<ActionFailed: 400, code=304003, message=消息内容违规, trace_id=x>"))
        rows = errlog.read_all()
        self.assertEqual((rows[0]["kind"], rows[0]["source"]), ("config", errlog.CONTENT_SOURCE))
        self.assertNotIn("Markdown", rows[0]["message"])
