"""「消息被去重」：同一个机器人可能在两处运行。攒够几条合成一条「配置」，不算按钮 / Markdown 被拒。"""
import asyncio, os, sys, tempfile, unittest
from pathlib import Path
from unittest import mock
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
os.environ["QQ_BOTS"] = "[]"
os.environ["CHANGRI_DB_PATH"] = str(Path(tempfile.mkdtemp()) / "dup.db")
import nonebot  # noqa: E402
nonebot.init(driver="~none")
from nonebot import logger  # noqa: E402
from nonebot.adapters.qq.exception import ActionFailed  # noqa: E402
from nonebot.drivers import Response  # noqa: E402
from changri.core import errlog, qqsend  # noqa: E402
from changri.core.buttons import Btn  # noqa: E402
from changri.core.db import init_db, set_config  # noqa: E402

BODY = '{"code": 40054005, "message": "消息被去重，请检查请求msgseq"}'


def dup():
    return ActionFailed(Response(400, content=BODY.encode()))


class Matcher:
    def __init__(self):
        self.sent = []

    async def send(self, m):
        if not isinstance(m, str):
            raise dup()
        self.sent.append(m)


class DupTest(unittest.TestCase):
    def setUp(self):
        init_db()
        errlog.clear()
        errlog._dup_times.clear()
        errlog._dup_noted = 0.0
        errlog._notice_seen.clear()
        qqsend._btn_fails.clear(); qqsend._btn_off_until.clear()
        self.sink = logger.add(errlog._loguru_sink, level="WARNING")
        self.addCleanup(logger.remove, self.sink)

    def fail(self):
        try:
            raise dup()
        except ActionFailed:
            logger.exception("Running Matcher failed.")

    def kinds(self):
        return [(r["kind"], r["source"]) for r in errlog.read_all()]

    def test_never_error_then_merged(self):
        for _ in range(8):
            self.fail()
        ks = self.kinds()
        self.assertEqual([k for k, _ in ks].count("error"), 0)                    # 不算程序出错，不发给作者
        self.assertEqual(ks, [("config", errlog.DUP_SOURCE)])

    def test_single_one_quiet(self):
        self.fail()
        self.assertEqual(self.kinds(), [])                                         # 一条：什么都不记

    def test_spread_out_not_merged(self):
        for i in range(4):
            self.assertFalse(errlog.note_dup(now=1e6 + i * (errlog.DUP_WINDOW + 1)))

    def test_same_day_merged(self):
        t = 1e6
        self.assertEqual([errlog.note_dup(now=t), errlog.note_dup(now=t + 3 * 3600)], [False, True])   # 一晚两条也提醒

    def test_noted_again_after_quiet(self):
        t = 1e6
        self.assertEqual([errlog.note_dup(now=t + i) for i in range(4)], [False, True, True, True])
        t += errlog.DUP_WINDOW + 10
        self.assertEqual([errlog.note_dup(now=t + i) for i in range(2)], [False, True])

    def test_recognised(self):
        self.assertTrue(errlog.is_dup_error(str(dup())))
        self.assertTrue(errlog.is_dup_error(ascii("消息被去重，请检查")))
        for other in ("", "keyboard not allowed", "主动消息失败, 无权限"):
            self.assertFalse(errlog.is_dup_error(other))

    def test_buttons_not_paused(self):
        set_config("buttons_enabled", "1")
        m = Matcher()
        with mock.patch("changri.core.buttons.enabled", return_value=True):
            for _ in range(qqsend.BTN_FAIL_LIMIT + 1):
                asyncio.run(qqsend.reply_buttons(m, "你好", [Btn("a", "b")]))
        self.assertEqual((qqsend._btn_fails.now(), qqsend._btn_off_until.now()), (0, 0))
        self.assertEqual(len(m.sent), qqsend.BTN_FAIL_LIMIT + 1)                 # 照样退回纯文字
        self.assertEqual(self.kinds(), [("config", errlog.DUP_SOURCE)])          # ascii 写的日志也数得到，不记成「QQ 按钮」


if __name__ == "__main__":
    unittest.main()
