"""读合并转发：几种 OneBot 实现的返回格式都能认；收到的消息里认出「回复」和「合并转发」。"""
import asyncio
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
from changri.core.qqlink import QQLink, forward_nodes, parse_group_message  # noqa: E402


class ForwardTests(unittest.TestCase):
    def test_napcat_style(self):
        data = {"messages": [{"sender": {"user_id": 555, "nickname": "阿甲", "card": "甲"}, "time": 100,
                              "message": [{"type": "text", "data": {"text": "甲：你好"}}, {"type": "image", "data": {}}]}]}
        self.assertEqual(forward_nodes(data), [{"ts": 100, "qq": "555", "nickname": "甲", "text": "甲：你好[图片]"}])

    def test_node_wrapped_and_content_style(self):
        data = [{"type": "node", "data": {"user_id": 666, "nickname": "阿乙", "time": 200, "content": "乙：嗯"}},
                {"type": "node", "data": {"uin": "777", "name": "丙", "time": 300, "content": [{"type": "forward", "data": {"id": "x"}}]}}]
        out = forward_nodes(data)
        self.assertEqual(out[0], {"ts": 200, "qq": "666", "nickname": "阿乙", "text": "乙：嗯"})
        self.assertEqual(out[1]["text"], "[合并转发]")                                # 套娃的转发不展开
        self.assertEqual(forward_nodes(None), [])

    def test_parse_reply_and_forward_ids(self):
        ev = {"post_type": "message", "message_type": "group", "group_id": 1, "user_id": 2, "message_id": 3, "time": 4,
              "message": [{"type": "reply", "data": {"id": "99"}}, {"type": "text", "data": {"text": "补录 R3"}}]}
        m = parse_group_message(ev)
        self.assertEqual((m.reply_id, m.text, m.forward_ids), ("99", "补录 R3", []))
        ev["message"] = [{"type": "forward", "data": {"id": "F7"}}]
        self.assertEqual(parse_group_message(ev).forward_ids, ["F7"])

    def test_string_format_same_as_array(self):
        """小号程序「消息格式」选 String：引用、@、图片、转发、转义过的符号，认出来的跟 Array 一样。"""
        base = {"post_type": "message", "message_type": "group", "group_id": 1, "user_id": 2, "message_id": 3, "time": 4}
        pairs = [
            ("[CQ:reply,id=-99][CQ:at,qq=9,name=旁听 小号] 撤回",
             [{"type": "reply", "data": {"id": "-99"}}, {"type": "at", "data": {"qq": "9", "name": "旁听 小号"}}, {"type": "text", "data": {"text": " 撤回"}}]),
            ("甲：看&#91;这个&#93; A&amp;B,好吗[CQ:image,file=a.jpg,url=http://x/?a=1&amp;b=2][CQ:face,id=1]",
             [{"type": "text", "data": {"text": "甲：看[这个] A&B,好吗"}}, {"type": "image", "data": {}}, {"type": "face", "data": {}}]),
            ("[CQ:forward,id=F7]", [{"type": "forward", "data": {"id": "F7"}}]),
            ("甲：第一行\n第二行", [{"type": "text", "data": {"text": "甲：第一行\n第二行"}}])]
        for s, arr in pairs:
            self.assertEqual(parse_group_message({**base, "message": s}), parse_group_message({**base, "message": arr}), s)
        self.assertEqual(parse_group_message({**base, "message": pairs[0][0]}).reply_id, "-99")
        out = forward_nodes([{"user_id": 1, "nickname": "a", "time": 2, "message": "[CQ:at,qq=5] 在[CQ:image,file=x]"},
                             {"user_id": 1, "nickname": "a", "time": 2, "message": "[CQ:forward,id=x]"}])
        self.assertEqual([x["text"] for x in out], ["@5 在[图片]", "[合并转发]"])

    def test_reply_to_forward_string_format(self):
        link = QQLink("ws://x")

        async def call(action, params=None, timeout=10):
            if action == "get_msg":
                return {"message": "[CQ:forward,id=F7]"}
            self.assertEqual(params["id"], "F7")
            return {"messages": [{"user_id": 1, "nickname": "甲", "time": 2, "message": "甲：好"}]}
        link.call = call
        self.assertEqual(asyncio.run(link.forward_of("99"))[0]["text"], "甲：好")


if __name__ == "__main__":
    unittest.main()
