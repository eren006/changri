"""季度与出场的指令，走真正的 NoneBot 事件分发。"""
import asyncio
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
os.environ.setdefault("CHANGRI_DB_PATH", str(Path(tempfile.mkdtemp()) / "e.db"))
os.environ["QQ_BOTS"] = "[]"
os.environ.setdefault("DRIVER", "~fastapi+~httpx+~websockets")

import nonebot  # noqa: E402
from nonebot.adapters.qq import Adapter, Bot as QBot, GroupMessageCreateEvent  # noqa: E402
from nonebot.adapters.qq.config import BotInfo  # noqa: E402
from nonebot.adapters.qq.exception import ActionFailed  # noqa: E402
from nonebot.drivers import Response  # noqa: E402

from changri.core import admins, entrance, roles, season  # noqa: E402
from changri.core.db import get_conn, init_db  # noqa: E402

try:
    nonebot.get_driver()
except ValueError:
    nonebot.init(qq_bots=[], command_start={"/", ".", "。", ""}, log_level="WARNING")
    nonebot.get_driver().register_adapter(Adapter)
    init_db()
    from changri.core import extensions
    extensions.load_all()

from nonebot.message import handle_event  # noqa: E402

SENT: list = []


def rng(back=1, fwd=5):
    t = time.time()
    return time.strftime("%m%d", time.localtime(t - back * 86400)) + "-" + time.strftime("%m%d", time.localtime(t + fwd * 86400))


class FakeBot(QBot):
    async def send(self, event, message, **kw):
        SENT.append(message)

    allow_md = False

    async def send_to_group(self, group_openid, message, **kw):
        if str(message).startswith("<markdown:"):
            if not self.allow_md:
                raise ActionFailed(Response(400, content=b"{}"))          # 没有 Markdown 权限：QQ 明确拒绝
            SENT.append(f"[{group_openid}] MD:{message}")
            return
        SENT.append(f"[{group_openid}] {message}")


class SeasonE2E(unittest.TestCase):
    def setUp(self):
        init_db()
        with get_conn() as c:
            for t in ("seasons", "entrance", "role_groups", "roles", "admins", "admin_codes", "config"):
                c.execute(f"DELETE FROM {t}")
        SENT.clear()
        self.bot = FakeBot(nonebot.get_adapter(Adapter), "B1", BotInfo(id="B1", token="", secret="x" * 16))
        nonebot.get_bots()["B1"] = self.bot
        admins.claim(admins.make_code(), "B1", "ADMIN")
        self.n = 0

    def tearDown(self):
        nonebot.get_bots().pop("B1", None)

    def say(self, text, member="ADMIN", group="G1"):
        self.n += 1
        ev = GroupMessageCreateEvent.model_validate({
            "id": f"e{self.n}", "content": " " + text, "timestamp": "2026-11-13T00:00:00+08:00",
            "author": {"id": member, "member_openid": member, "union_openid": member, "bot": False},
            "group_id": group, "group_openid": group})
        before = len(SENT)
        asyncio.new_event_loop().run_until_complete(handle_event(self.bot, ev))
        return [m if isinstance(m, str) else "<图>" for m in SENT[before:]]

    def test_admin_only(self):
        for t in ("开始季度", "结束季度", "收尾", "季度状态", "设置天数 D1", "开始出场", "设为戏群"):
            self.assertIn("只有管理员能用", self.say(t, member="PLAYER")[0], t)

    def test_stage_and_announce_must_differ(self):
        """戏群和公告群不能是同一个群（作者 2026-12-02 定）：两边都拒绝。"""
        from changri.core import announce
        self.say("设为公告群", group="ANN")
        self.assertIn("已经是公告群", self.say("设为戏群", group="ANN")[0])
        self.assertIsNone(entrance.get_stage())
        self.say("设为戏群", group="STAGE")
        self.assertIn("已经是戏群", self.say("设为公告群", group="STAGE")[0])
        self.assertEqual(announce.get_announce(), ("B1", "ANN"))

    def test_stage_works_with_entrance_off(self):
        """「出场」扩展关着也能设戏群、取消戏群（以前指令放在出场里，关了就一声不吭；戏群论坛、点歌、掉落也要用）。"""
        from changri.core import extensions
        extensions.set_enabled("entrance", False)
        try:
            self.assertIn("已把这个群设为戏群", self.say("设为戏群", group="STAGE")[0])
            self.assertEqual(entrance.get_stage(), ("B1", "STAGE"))
            self.assertIn("已取消戏群", self.say("取消戏群", group="STAGE")[0])
            self.assertIsNone(entrance.get_stage())
            self.assertEqual(self.say("抽取出场顺序", group="STAGE"), [])      # 出场自己的指令照样不响应
        finally:
            extensions.set_enabled("entrance", True)

    def test_season_commands(self):
        self.assertIn("没有季度", self.say("季度状态")[0])
        self.assertIn("预订", self.say(f"预订季度 甲季 {rng()}")[0])
        self.assertIn("没有叫", self.say("开始季度 乙季")[0])
        self.assertIn("档期格式不对", self.say("预订季度 乙季 abc")[0])
        self.assertIn("补戏到", self.say(f"预订季度 丙季 {rng(-20, 22)} {time.strftime('%m%d', time.localtime(time.time() + 25 * 86400))} 阿林")[0])
        out = self.say("开始季度")[0]
        self.assertIn("开始了", out)
        self.assertEqual(season.running()["name"], "甲季")
        self.assertIn("已经有进行中", self.say("开始季度")[0])
        self.assertIn("D5", self.say("设置天数 d5")[0])
        self.assertEqual(season.current_day(), 5)

    def test_end_and_wipe(self):
        roles.create_role("甲", "B1", "G1", "M1")
        self.say(f"预订季度 甲季 {rng()}")
        self.assertIn("没清空", self.say("开始季度")[0])
        self.assertIn("开始了", self.say("开始季度 确认")[0])
        self.assertIn("还在进行中", self.say("收尾")[0])
        self.assertIn("已结束", self.say("结束季度")[0])
        self.assertIn("确认请发", self.say("收尾")[0])
        self.assertIn("已收尾", self.say("收尾 确认")[0])
        self.assertEqual(season.phase(), "none")

    def test_entrance_flow(self):
        self.say(f"预订季度 甲季 {rng()}")
        self.say("开始季度")
        for i, n in enumerate(["甲", "乙", "阿林"]):
            roles.create_role(n, "B1", f"P{i}", f"M{i}")
        self.assertIn("已设为 NPC", self.say("设为NPC 阿林")[0])
        self.assertIn("共 2 人", self.say("抽取出场顺序")[0])
        self.assertIn("还没有戏群", self.say("开始出场")[0])
        self.assertIn("已把这个群设为戏群", self.say("设为戏群", group="STAGE")[0])
        out = self.say("开始出场")
        self.assertTrue(any("出场开始" in o for o in out))
        cur = entrance.current()
        self.assertFalse(any("[STAGE]" in o and "轮到" in o for o in out))           # 戏群不提醒
        mem = {"甲": "M0", "乙": "M1"}
        grp = {"甲": "P0", "乙": "P1"}
        self.assertTrue(any(f"[{grp[cur['name']]}]" in o and "轮到你出场" in o and f"@{cur['name']} " in o for o in out))   # 没有 markdown 权限：退回纯文字「@名字」
        # 别人替你交不行
        other = [n for n in mem if n != cur["name"]][0]
        self.assertIn("不符", self.say(f"提交出场 {cur['name']} 我不是本人", member=mem[other], group=grp[other])[0])
        out = self.say(f"提交出场 {cur['name']} 本人出场啦", member=mem[cur["name"]], group=grp[cur["name"]])
        self.assertTrue(any("本人出场啦" in o and "[STAGE]" in o for o in out))
        nxt = entrance.current()
        self.assertTrue(any(f"[{grp[nxt['name']]}]" in o and "轮到你出场" in o for o in out))
        # 戏群里本人直接发「角色名 内容」也行，别人发的不算
        stranger = [n for n in mem if n != nxt["name"]][0]
        self.say(f"{nxt['name']} 我不是本人", member=mem[stranger], group="STAGE")
        self.assertEqual(entrance.current()["name"], nxt["name"])
        out = self.say(f"{nxt['name']} 直接在戏群发", member=mem[nxt["name"]], group="STAGE")
        self.assertFalse(any("直接在戏群发" in o for o in out))                       # 玩家自己发的，机器人不重发
        self.assertTrue(any("[STAGE]" in o and "全部完成" in o for o in out))
        self.assertIn("已全部完成", self.say("查看出场状态")[0])

    def _cast(self, n=3):
        self.say(f"预订季度 甲季 {rng()}")
        self.say("开始季度")
        for i, name in enumerate(["甲", "乙", "丙"][:n]):
            roles.create_role(name, "B1", f"P{i}", f"M{i}")
        self.say("设为戏群", group="STAGE")
        self.say("抽取出场顺序")

    def test_entrance_end_and_resume(self):
        self._cast()
        self.assertIn("没有正在进行", self.say("结束出场")[0])
        self.say("开始出场")
        first, second = entrance.queue()[0]["name"], entrance.queue()[1]["name"]
        self.assertIn("只有管理员", self.say("结束出场", member="M0", group="P0")[0])
        self.say(f"提交出场 {first} 我来了")
        out = self.say("结束出场")
        self.assertEqual(len(out), 1)                                    # 只回管理员，戏群和玩家都不打扰
        self.assertIn("还有 2 位", out[0])
        self.assertEqual(entrance.state(), "paused")
        self.assertIn("中途结束", self.say("查看出场状态")[0])
        n = {"甲": 0, "乙": 1, "丙": 2}[second]
        out = self.say(f"提交出场 {second} 先存着", member=f"M{n}", group=f"P{n}")
        self.assertIn("停着", out[0])
        self.assertFalse(any("[STAGE]" in o for o in out))
        out = self.say("开始出场")
        self.assertIn("接着上次", out[0])
        self.assertTrue(any("[STAGE]" in o and "先存着" in o for o in out))
        self.assertEqual(entrance.current()["pos"], 2)

    def test_entrance_proxy_remove_add(self):
        self._cast()
        a, b, c = [r["name"] for r in entrance.queue()]
        self.say("开始出场")
        i = {"甲": 0, "乙": 1, "丙": 2}[b]
        self.assertIn("不符", self.say(f"提交出场 {a} 偷偷替", member=f"M{i}", group=f"P{i}")[0])     # 玩家不能替别人交
        self.assertIn("没找到", self.say("提交出场 路人 你好")[0])
        out = self.say(f"提交出场 {c} 提前替交")                              # 还没轮到：先存着
        self.assertIn("轮到他时", out[0])
        self.assertFalse(any("[STAGE]" in o for o in out))
        out = self.say(f"提交出场 {a} 管理员替发")
        self.assertTrue(any("[STAGE]" in o and "管理员替发" in o for o in out))
        self.assertTrue(any("轮到你出场" in o for o in out))
        out = self.say("移出出场顺序")                                       # 不写名字就是当前这位；接着自动发丙的，全部完成
        self.assertIn(b, out[0])
        self.assertTrue(any("[STAGE]" in o and "提前替交" in o for o in out))
        self.assertTrue(any("[STAGE]" in o and "全部完成" in o for o in out))
        self.assertIn("这次不出场", self.say("查看出场状态")[0])
        self.assertIn("都已经出完", self.say("开始出场")[0])
        i = {"甲": 0, "乙": 1, "丙": 2}[b]
        self.assertIn("移出了", self.say(f"提交出场 {b} 我又来了", member=f"M{i}", group=f"P{i}")[0])
        self.assertIn("排在最后", self.say(f"加回出场顺序 {b}")[0])
        self.say("开始出场")
        self.assertEqual(entrance.current()["name"], b)
        self.assertIn("只剩", self.say("跳过出场")[0])

    def test_entrance_send_fail_then_retry(self):
        """戏群发不出去：告诉管理员、内容不丢，再「开始出场」就重发。"""
        self._cast(1)
        self.say("开始出场")
        ok = FakeBot.send_to_group

        async def broken(self, group_openid, message, **kw):
            raise RuntimeError("code=11298")
        FakeBot.send_to_group = broken
        try:
            out = self.say("提交出场 甲 发不出去")
        finally:
            FakeBot.send_to_group = ok
        self.assertTrue(any("没能发到戏群" in o for o in out))
        self.assertFalse(any("11298" in o for o in out))
        self.assertTrue(any("[STAGE]" in o and "发不出去" in o for o in self.say("开始出场")))
        self.assertEqual(entrance.state(), "done")

    def test_at_uses_markdown_when_allowed(self):
        import changri.core.qqsend as L
        self.say(f"预订季度 甲季 {rng()}")
        self.say("开始季度")
        roles.create_role("甲", "B1", "P0", "M0")
        self.say("设为戏群", group="STAGE")
        self.say("抽取出场顺序")
        FakeBot.allow_md = True
        L._md_off_until.clear()
        try:
            out = self.say("开始出场")
        finally:
            FakeBot.allow_md = False
            L._md_off_until.clear()
        self.assertTrue(any("[P0]" in o and '<qqbot-at-user id="M0" />' in o and "轮到你出场" in o for o in out))
        # 被拒一次后一小时内不再试 markdown，直接纯文字
        self.say("跳过出场")


if __name__ == "__main__":
    unittest.main()
