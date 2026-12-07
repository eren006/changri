"""QQ 把同一条消息推两次：只处理第一次，不再把指令跑两遍、回复被 QQ 当成重复拒收（消息被去重，请检查请求msgseq）。"""
import os, sys, tempfile, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
os.environ["QQ_BOTS"] = "[]"
os.environ["CHANGRI_DB_PATH"] = str(Path(tempfile.mkdtemp()) / "dedupe.db")
import nonebot  # noqa: E402
nonebot.init(driver="~none")
from nonebot.adapters.qq import Adapter  # noqa: E402
from nonebot.adapters.qq.models import Dispatch  # noqa: E402
from changri.core import qq_compat  # noqa: E402


class Bot:
    def __init__(self, bot_id):
        self.self_id = bot_id


def payload(msg_id, typ="GROUP_AT_MESSAGE_CREATE"):
    return Dispatch(data={"id": msg_id, "content": "/r"}, sequence=1, type=typ, id="evt")


class DedupeTest(unittest.TestCase):
    def setUp(self):
        qq_compat._seen_msgs.clear()

    def test_seen_before(self):
        self.assertFalse(qq_compat.seen_before("b1", "m1", now=100))
        self.assertTrue(qq_compat.seen_before("b1", "m1", now=200))
        self.assertFalse(qq_compat.seen_before("b2", "m1", now=200))         # 别的机器人的同号消息不算
        self.assertFalse(qq_compat.seen_before("b1", "", now=200))           # 没 id 的不拦
        self.assertFalse(qq_compat.seen_before("b1", "", now=200))

    def test_expire(self):
        qq_compat.seen_before("b1", "m1", now=100)
        self.assertFalse(qq_compat.seen_before("b1", "m1", now=100 + qq_compat.SEEN_TTL + 1))

    def test_cap(self):
        for i in range(qq_compat.SEEN_MAX + 10):
            qq_compat.seen_before("b1", f"m{i}", now=100)
        self.assertLessEqual(len(qq_compat._seen_msgs), qq_compat.SEEN_MAX)
        self.assertTrue(qq_compat.seen_before("b1", f"m{qq_compat.SEEN_MAX + 9}", now=100))

    def test_apply_patches_dispatch(self):
        qq_compat.apply()
        self.assertEqual(Adapter.dispatch_event.__module__, qq_compat.__name__)

    def test_dispatch_drops_repeat(self):
        orig = Adapter.dispatch_event
        seen = []

        def fake(self, bot, p):
            seen.append(p.data["id"])
        try:
            Adapter.dispatch_event = fake             # 底层换成记录：补丁放行的才会走到这里
            qq_compat._dedupe_messages()
            bot = Bot("b1")
            Adapter.dispatch_event(None, bot, payload("m1"))
            Adapter.dispatch_event(None, bot, payload("m1"))
            Adapter.dispatch_event(None, bot, payload("m1", "GROUP_MESSAGE_CREATE"))   # 同一条换个事件名也只算一次
            Adapter.dispatch_event(None, bot, payload("m2", "C2C_MESSAGE_CREATE"))
            Adapter.dispatch_event(None, bot, Dispatch(data={"id": "m1"}, sequence=2, type="GROUP_ADD_ROBOT", id="e2"))  # 不是消息的照常
            self.assertEqual(seen, ["m1", "m2", "m1"])
        finally:
            Adapter.dispatch_event = orig

if __name__ == "__main__":
    unittest.main()
