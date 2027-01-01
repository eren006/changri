"""复盘发 Markdown 文字：排版、拆条、指令写法、QQ 拒绝时退回长图。"""
import asyncio
import os
import tempfile
import unittest
from unittest import mock

os.environ["CHANGRI_DB_PATH"] = os.path.join(tempfile.mkdtemp(), "t.db")
os.environ.setdefault("QQ_BOTS", "[]")

import nonebot  # noqa: E402

nonebot.init(driver="~none")
from nonebot.adapters.qq.exception import ActionFailed, NetworkError, RateLimitException  # noqa: E402
from nonebot.drivers import Response  # noqa: E402

from changri.core import qqsend, recapmd, roles, roomlog  # noqa: E402
from changri.core.buttons import Btn  # noqa: E402
from changri.core.db import get_conn, init_db  # noqa: E402


class Layout(unittest.TestCase):
    def setUp(self):
        init_db()
        with get_conn() as c:
            for t in ("room_lines", "room_members", "rooms", "role_groups", "roles", "config"):
                c.execute(f"DELETE FROM {t}")
        for n in "甲乙":
            roles.create_role(n, "B1", "P" + n, "M" + n)
        self.ids = {n: roles.get_role_by_name(n)["id"] for n in "甲乙"}
        with get_conn() as c:
            self.rid = c.execute("INSERT INTO rooms(kind,creator_id,day,dkey,start_hm,end_hm,place,status,created_ts) "
                                 "VALUES('约会',?,1,'D1','22:00','23:00','咖啡厅','ended',1)", (self.ids["甲"],)).lastrowid
            for i in self.ids.values():
                c.execute("INSERT INTO room_members(room_id,role_id) VALUES(?,?)", (self.rid, i))
        self.n = 0

    def say(self, name, text, rp=1):
        self.n += 1
        with get_conn() as c:
            c.execute("INSERT INTO room_lines(room_id,role_id,name,qq,text,ts,is_rp,chars) VALUES(?,?,?,'',?,?,?,?)",
                      (self.rid, self.ids[name], name, text, self.n, rp, len(text)))

    def test_review_speaker_rows(self):
        from changri.core.render import forward_image as f
        self.say("甲", "甲：开头\n\n乙\n时间：八点")
        self.say("甲", "甲：继续")
        self.say("乙", "乙：收到")
        before = roomlog.stats(self.rid)
        text = roomlog.review_text(self.rid)
        self.assertTrue(text.endswith("甲\n开头\n\n乙\n时间：八点\n\n继续\n\n乙\n收到"))
        for x in before:
            self.assertIn(f"{x['name']}　{x['chars']:,} 字", text)
        self.assertEqual(before, roomlog.stats(self.rid))
        md = recapmd.render(recapmd.parts(self.rid)[0])
        self.assertIn("**甲**  \n开头\n\n乙", md)
        self.assertIn("**乙**  \n收到", md)
        for msg in (text, qqsend._strip_img(qqsend.force_image(text))):
            blocks = f._blocks([{"text": msg}])
            self.assertEqual([v for kind,v in blocks if kind == "speaker"], ["甲", "乙"])
            self.assertIn(("text", "乙"), blocks)
            self.assertIn(("text", "时间：八点"), blocks)
        self.assertNotIn(("speaker", "甲"), f._blocks([{"text": str(text)}]))

    def test_speaker_moves_with_first_line(self):
        from changri.core.render import forward_image as f
        rows = [(48, ("text",)), (48, ("speaker",)), (48, ("text",))]
        self.assertEqual(f._paginate(rows, 96), ([rows[:1], rows[1:]], False))

    def test_layout(self):
        self.say("甲", "甲：第一段")
        self.say("甲", "甲：第二段")
        self.say("乙", "闲聊不放", 0)
        self.say("乙", "乙：# 不是标题\n    四个空格 *不加粗*\n====\n\n空一行")
        ps = recapmd.parts(self.rid)
        self.assertEqual(len(ps), 1)
        md = recapmd.render(ps[0])
        self.assertTrue(md.startswith(f"## 约会复盘 · 咖啡厅\n第 1 天　22:00–23:00　房间 R{self.rid}"))
        self.assertEqual(md.count("**甲**"), 1)                        # 连着写的只写一次名字
        self.assertNotIn("闲聊", md)
        for bad in ("\n# ", "\n    ", "*不", "\n===", "\n>", "甲："):
            self.assertNotIn(bad, md)
        self.assertIn("\n\n空一行", md)
        self.assertRegex(md, r"甲　\d+ 字  \n乙　\d+ 字\n\n\*\*\*")

    def test_review_name_dot_does_not_change_body(self):
        from changri.core.textutil import ReviewText
        from changri.core.render import forward_image as f
        msg = ReviewText("复盘\n甲・乙　3 字\n\n甲・乙\n甲・乙", (3,))
        blocks = f._blocks([{"text": msg}])
        self.assertIn(("speaker", "甲·乙"), blocks)
        self.assertIn(("text", "甲・乙"), blocks)
        self.assertEqual(msg.splitlines()[3], "甲・乙")

    def test_midnight_header_with_story_and_no_place(self):
        from unittest.mock import patch
        from changri.core.render import forward_image as f
        self.say("甲", "甲：等你")
        with get_conn() as c:
            c.execute("UPDATE rooms SET place='', start_hm='23:00', end_hm='01:00' WHERE id=?", (self.rid,))
            c.execute("UPDATE room_lines SET chars=1349 WHERE room_id=?", (self.rid,))
        with patch.object(roomlog.storycal, "label_for_slot", return_value="初雪"):
            text = roomlog.review_text(self.rid)
            md = recapmd.render(recapmd.parts(self.rid)[0])
        self.assertEqual(f._blocks([{"text": text}])[0], ("title", "约会复盘"))
        for out in (text, md):
            self.assertIn(f"第 1 天（初雪）　23:00–次日01:00　房间 R{self.rid}", out)
            self.assertIn("甲　1,349 字", out)

    def test_long_review_batches_preserve_page_and_final_line(self):
        from changri.core.render import forward_image as f
        from changri.core.textutil import ReviewPageError, ReviewText
        msg = ReviewText("约会复盘\n房间 R73\n\n甲\n" +
                         "\n".join(f"行{i:03d}" for i in range(70)), (3,), 73)
        self.assertEqual(recapmd.parse_arg("R73 图片 第 5 页"), ("R73", True, 5))
        next_msg = qqsend._strip_img(qqsend.force_image(msg.from_page(5)))
        self.assertEqual((next_msg.page, next_msg.room_id, next_msg.speakers), (5, 73, (3,)))
        real = f.ImageDraw.ImageDraw.text
        seen, footers = [], []

        def draw(d, xy, text, *args, **kwargs):
            if text.startswith("行"):
                seen.append(text)
            if text.startswith("第 "):
                footers.append(text)
            return real(d, xy, text, *args, **kwargs)

        qqsend._render_cache.clear()
        self.addCleanup(qqsend._render_cache.clear)
        with mock.patch.object(f, "REVIEW_MAX_H", 800), mock.patch.object(f.ImageDraw.ImageDraw, "text", draw):
            self.assertEqual(len(qqsend._render(msg)), 4)
            self.assertIn("复盘 R73 图片 第 5 页", footers[-1])
            self.assertTrue(qqsend._render(next_msg))
            self.assertEqual(seen, [f"行{i:03d}" for i in range(70)])
            self.assertNotIn("还有后文", footers[-1])
            with self.assertRaises(ReviewPageError):
                qqsend._render(msg.from_page(100))

    def test_keep_a_short_speech_together(self):
        from changri.core.render import forward_image as f
        line = (48, ("text",))
        gap = (20, None)
        speaker = (48, ("speaker",))
        rows = [line] * 8 + [gap, speaker, line, line]
        pages, cut = f._paginate(rows, 520, review=True)
        self.assertFalse(cut)
        self.assertEqual(pages, [[line] * 8, [speaker, line, line]])

    def test_empty(self):
        self.say("乙", "闲聊", 0)
        self.assertEqual(recapmd.parts(self.rid), [])

    def test_segments_never_split(self):
        bodies = [f"第{i}段头" + "".join(chr(0x4e00 + (i * 991 + k * 7) % 20000) for k in range(37 + i * 131 % 2500)) + f"第{i}段尾" for i in range(40)] + ["长" * 9000]
        for i, b in enumerate(bodies):
            self.say("甲乙"[i % 2], b)
        ps = recapmd.parts(self.rid)
        self.assertGreater(len(ps), 5)
        mds = [recapmd.render(p) for p in ps]
        for b in bodies:
            self.assertEqual(sum(b in m for m in mds), 1)                    # 每一段完整地在某一条里
        for p, m in zip(ps, mds):
            self.assertTrue(len(m) <= recapmd.PART or len([x for x in p if x[0]]) == 1, len(m))
        self.assertEqual([b for p in ps for n, b in p if n], bodies)

    def test_split_by_segment_first(self):
        part = [("甲", "一" * 1500), ("乙", "二" * 1500), ("甲", "三" * 900)]
        out = recapmd.split(part)
        self.assertEqual([s for p in out for s in p], part)                   # 按段分，一段没切
        self.assertGreater(len(out), 1)
        self.assertEqual(recapmd.split([("甲", "短")]), [])
        out = recapmd.split([("甲", "字" * 5000)])                            # 只剩一段才切开
        self.assertEqual("".join(p[0][1] for p in out), "字" * 5000)
        self.assertIn("**甲**（接上条）", recapmd.render(out[1]))

    def test_parse_arg(self):
        for text, want in {"R12": ("R12", False, 1), "R12 图片": ("R12", True, 1), "R12图片": ("R12", True, 1), "图片 12": ("12", True, 1),
                           "12 长图": ("12", True, 1), "图片": ("", True, 1), "": ("", False, 1), "R12 第2页": ("R12", False, 2),
                           "R12第 3 页": ("R12", False, 3), "R12 第0页": ("R12", False, 0)}.items():
            self.assertEqual(recapmd.parse_arg(text), want, text)

    # ---------- 发送 ----------

    def run_send(self, reject=lambda md, kb, active: None, parts=None, push=False):
        """返回 (发出去的 [(正文, 有没有按钮, 是不是主动发)], 画了长图的)。"""
        out, drawn = [], []

        def take(m, active):
            segs = [] if isinstance(m, str) else list(m)
            md = m if isinstance(m, str) else segs[0].data["markdown"].content
            kb = any(s.type == "keyboard" for s in segs)
            e = reject(md, kb, active) if segs else None
            if e:
                raise e
            out.append((md, kb, active))

        class M:
            async def send(_, m):
                take(m, False)

        class B:
            async def send_to_group(_, group_openid, message):
                take(message, True)

        async def long(matcher, text, as_image=True):
            drawn.append(text)

        async def nap(_):
            pass
        parts = parts or [[("甲", "一")], [("乙", "二")]]
        args = (parts, [Btn("图片", "复盘 R1 图片")], "原文", "复盘 R1 图片", lambda i: f"复盘 R1 第{i + 1}页")
        with mock.patch.object(qqsend, "reply_long", long), mock.patch.object(qqsend.asyncio, "sleep", nap), mock.patch.object(qqsend, "_md_max", 0):
            if push:
                with mock.patch.object(nonebot, "get_bots", lambda: {"B1": B()}):
                    asyncio.run(qqsend.push_parts("B1", "G", *args))
            else:
                asyncio.run(qqsend.reply_parts(M(), B(), "G", *args))
            self.learned = qqsend._md_max
        return out, drawn

    BAD = staticmethod(lambda: ActionFailed(Response(400, content=b"{}")))
    LIMIT = staticmethod(lambda: RateLimitException(Response(429, content=b"{}")))

    @staticmethod
    def noauth():
        e = ActionFailed(Response(400, content=b"{}"))
        e.__class__ = type("NoAuth", (ActionFailed,), {"__str__": lambda s: "主动消息失败, 无权限", "__repr__": lambda s: "x"})
        return e

    def test_buttons_only_on_last(self):
        out, drawn = self.run_send()
        self.assertEqual([o[1] for o in out], [False, True])
        self.assertEqual(drawn, [])

    def test_sends_everything(self):
        parts = [[("甲", f"第{i}段")] for i in range(12)]
        out, _ = self.run_send(parts=parts)
        self.assertEqual([o[0] for o in out], [recapmd.render(p) for p in parts])
        self.assertEqual([o[2] for o in out], [False] * 4 + [True] * 8)        # 前 4 条回复，后面主动发
        out, _ = self.run_send(parts=parts, push=True)
        self.assertEqual(len(out), 12)

    def test_no_markdown_falls_back_to_image(self):
        out, drawn = self.run_send(lambda *a: self.BAD())
        self.assertEqual((out, drawn), ([], [qqsend.IMG + "原文"]))

    def test_keyboard_rejected_keeps_text(self):
        out, drawn = self.run_send(lambda md, kb, a: self.BAD() if kb else None)
        self.assertEqual([o[1] for o in out], [False, False])
        self.assertEqual(drawn, [])

    def test_too_long_is_split_anywhere_and_learned(self):
        segs = [("甲乙"[i % 2], chr(0x4e00 + i) * 900) for i in range(12)]
        out, drawn = self.run_send(lambda md, kb, a: self.BAD() if len(md) > 2500 else None, recapmd.pack(segs))
        self.assertEqual(drawn, [])
        self.assertTrue(all(len(o[0]) <= 2500 for o in out))
        for _, b in segs:
            self.assertEqual(sum(b in o[0] for o in out), 1)                    # 变短了也不拆一个人的一段
        self.assertTrue(recapmd.PART_SMALL <= self.learned <= 2500)
        self.assertTrue(out[-1][1])

    def test_blocked_segment_says_so(self):
        out, drawn = self.run_send(lambda md, kb, a: self.BAD() if "二" in md else None, [[("甲", "一")], [("乙", "二")], [("甲", "三")]])
        self.assertEqual(len(out), 2)
        self.assertIn("复盘 R1 第3页", out[1][0])
        self.assertIn("复盘 R1 图片", out[1][0])
        self.assertEqual((drawn, self.learned), ([], 0))

    # ---------- QQ 说内容违规：只跳过那一段 ----------

    @staticmethod
    def banned(word="违"):
        """QQ 的样子：正文里有这个词就不收。"""
        def reject(md, kb, active):
            return ActionFailed(Response(400, content='{"code": 304003, "message": "消息内容违规"}'.encode())) if word in md else None
        return reject

    def run_blocked(self, parts, image=False, **kw):
        """image：QQ 收不收长图。返回 (发出去的, 发了几张长图, 后台记的话)。"""
        from changri.core import errlog
        pics, notes = [], []

        async def imgs(send, text):
            pics.append(text)
            return image
        with mock.patch.object(qqsend, "send_images", imgs), mock.patch.object(errlog, "note_setup", lambda s, t, **k: notes.append(t)):
            out, drawn = self.run_send(self.banned(), parts, **kw)
        self.assertEqual(drawn, [])
        return out, pics, notes

    def test_blocked_only_that_segment_skipped(self):
        segs = [("甲乙"[i % 2], f"第{i:02}段" + "字" * 300) for i in range(30)]
        for bad in (0, 13, 29):
            for push in (False, True):
                mine = [(n, b + "违" if i == bad else b) for i, (n, b) in enumerate(segs)]
                out, pics, notes = self.run_blocked(recapmd.pack(mine), push=push)
                text = "\n".join(o[0] for o in out)
                got = [i for i in range(30) if f"第{i:02}段" in text]
                self.assertEqual(got, [i for i in range(30) if i != bad])               # 前后一段不少、顺序不乱
                self.assertEqual([text.count(f"第{i:02}段") for i in got], [1] * 29)     # 也不重复
                self.assertEqual(text.count("QQ 没让发"), 1)
                pos = [text.index(f"第{i:02}段") for i in got]
                gap = text.index("QQ 没让发")
                self.assertEqual(sum(p < gap for p in pos), bad)                        # 那行字就在原来的位置
                self.assertIn("复盘 R1 图片", text)
                self.assertTrue(out[-1][1])                                             # 按钮还在最后一条
                self.assertEqual(pics, [])
                self.assertEqual(len(notes), 1); self.assertIn("甲乙"[bad % 2] + "写的", notes[0])

    def test_blocked_short_goes_image_first(self):
        parts = [[("甲", "一"), ("乙", "违"), ("甲", "三")]]
        for push in (False, True):
            out, pics, notes = self.run_blocked(parts, image=True, push=push)
            self.assertEqual((out, len(pics)), ([], 1))
            self.assertIn("改发长图", notes[0])
            out, pics, _ = self.run_blocked(parts, push=push)                            # 长图也不收：发文字，只少那一段
            text = "\n".join(o[0] for o in out)
            self.assertEqual(len(pics), 1)
            self.assertIn("一", text); self.assertIn("三", text); self.assertNotIn("违", text)
            self.assertIn("乙的这一段 QQ 没让发", text); self.assertNotIn("复盘 R1 图片", text)

    def test_blocked_everything_still_says_something(self):
        out, _, _ = self.run_blocked([[("甲", "违")]])
        self.assertEqual(len(out), 1); self.assertIn("QQ 没让发", out[0][0])

    def test_blocked_too_many_stops(self):
        out, _, notes = self.run_blocked([[("甲", "违")] * 20, [("乙", "二")]])        # 一条都没发出去、长图也不收：照样说一声
        self.assertIn("QQ 没让发", out[-1][0])
        out, _, notes = self.run_blocked([[("甲", "一")] + [("甲", "违")] * 20, [("乙", "二")]])
        self.assertIn("复盘 R1 第2页", out[-1][0])
        self.assertIn("没有接着发", notes[0])

    def test_our_words_never_touch_recap(self):
        """我们自己的违禁词不管复盘和补录：记、补录、文字、长图、导出、往季 TXT、小手机戏录都原样（作者 2026-12-25 定）。"""
        from changri.core import phonegate, seasonarchive
        words = phonegate.DB_PATH.parent / "blocklist.txt"
        words.write_text("坏词\n", encoding="utf-8"); self.addCleanup(lambda: words.unlink(missing_ok=True))
        self.assertTrue(phonegate.blocked_hit("甲", "t", "坏词"))
        with mock.patch.object(phonegate, "blocked_hit", side_effect=AssertionError("复盘不该查违禁词")):
            self.say("甲", "甲：坏词一")
            res = roomlog.backfill_quoted(self.rid, [{"nickname": "x", "text": "乙：坏词二"}])
            self.assertEqual(res["added"], 1)
            room = {"id": self.rid, "kind": "约会", "day": 1, "start_hm": "22:00", "end_hm": "23:00", "place": "", "members": ["甲", "乙"],
                    "lines": [{"ts": x["ts"], "name": x["name"], "text": x["text"], "rp": x["is_rp"]} for x in roomlog.lines(self.rid)]}
            for text in (roomlog.review_text(self.rid), roomlog.export_text(self.rid), "".join(recapmd.render(p) for p in recapmd.parts(self.rid)),
                         seasonarchive.room_text("S", room), seasonarchive.room_text("S", room, public=True)):
                self.assertIn("坏词一", text); self.assertIn("坏词二", text)

    def test_no_active_permission_tells_how_to_continue(self):
        parts = [[("甲", f"第{i}段")] for i in range(6)]
        out, _ = self.run_send(lambda md, kb, active: self.noauth() if active else None, parts)
        self.assertEqual(len(out), 5)
        self.assertIn("主动在群聊内发言", out[-1][0])
        self.assertIn("复盘 R1 第5页", out[-1][0])

    @staticmethod
    def gone():
        e = ActionFailed(Response(400, content=b"{}"))
        msg = "<ActionFailed: 400, code=11255, message=" + ascii("请求的资源不存在(用户/群已注销)")[1:-1] + ">"
        e.__class__ = type("Gone", (ActionFailed,), {"__str__": lambda s: msg, "__repr__": lambda s: "x"})
        return e

    def test_long_last_part_sends_buttons_apart(self):
        """最后一条正文太长：正文一条（不带按钮），按钮另发一条短的（作者 2026-12-03）。"""
        long = "长" * (qqsend.BTN_MD_MAX + 10)
        out, drawn = self.run_send(parts=[[("甲", "一")], [("乙", long)]])
        self.assertEqual([(long in o[0], o[1]) for o in out], [(False, False), (True, False), (False, True)])
        self.assertEqual(out[-1][0], qqsend.BTN_TAIL)
        self.assertEqual(drawn, [])

    def test_buttons_rejected_with_text_sent_apart(self):
        """带按钮的那条被拒、单发正文收了：按钮另发一条，不丢。"""
        out, _ = self.run_send(lambda md, kb, a: self.BAD() if kb and md != qqsend.BTN_TAIL else None)
        self.assertEqual([o[1] for o in out], [False, False, True])
        self.assertEqual(out[-1][0], qqsend.BTN_TAIL)

    def test_at_user_gone_retries_without_at(self):
        """「资源不存在」是 @ 的人没了：去掉 @ 再发一次就收了。"""
        at = '<qqbot-at-user id="M1" />'
        out, drawn = self.run_send(lambda md, kb, a: self.gone() if at in md else None,
                                   [[("", at), ("甲", "一")], [("乙", "二")]], push=True)
        self.assertEqual(len(out), 2)
        self.assertNotIn(at, out[0][0])
        self.assertIn("一", out[0][0])
        self.assertTrue(out[-1][1])

    def test_group_gone_stops_quietly(self):
        """群解散了：不再拆、不去掉按钮重试，不说「没打开主动发言」；自动复盘抛 GroupGone。"""
        tries = []

        def gone(md, kb, a):
            tries.append(md)
            return self.gone()
        out, drawn = self.run_send(gone)
        self.assertEqual((out, drawn), ([], []))
        self.assertEqual(len(tries), 1)
        from changri.core import gonegroups
        gonegroups.clear("B1", "G")
        with self.assertRaises(qqsend.GroupGone) as c:
            self.run_send(gone, push=True)
        self.assertTrue(c.exception.first)
        n = len(tries)
        with self.assertRaises(qqsend.GroupGone) as c:            # 记下来了：下次直接跳过，不再试、不再提醒
            self.run_send(gone, push=True)
        self.assertEqual((c.exception.first, len(tries)), (False, n))
        self.assertTrue(gonegroups.clear("B1", "G"))               # 群里又有动静了：恢复照常发
        out, _ = self.run_send(push=True)
        self.assertEqual(len(out), 2)

    def test_rate_limit_waits_and_retries(self):
        n = [0]

        def lim(md, kb, active):
            n[0] += active
            return self.LIMIT() if active and n[0] in (1, 2) else None
        parts = [[("甲", f"第{i}段")] for i in range(6)]
        out, _ = self.run_send(lim, parts)
        self.assertEqual(len(out), 6)
        with self.assertRaises(RuntimeError):
            self.run_send(lambda *a: self.LIMIT(), push=True)

    @staticmethod
    def net(inner):
        """QQ 适配器的样子：网络库的错包在 NetworkError 里（raise ... from e）。"""
        e = NetworkError("API request failed")
        e.__cause__ = type(inner, (Exception,), {})("x")
        return e

    def test_network_glitch_on_first_part_retries(self):
        """12-13 v0.23.19：长文第 1 条就连不上 QQ（NetworkError），整份没发。连不上（肯定没发出去）的歇几秒再发一次。"""
        n = [0]

        def flaky(md, kb, active):
            n[0] += 1
            return self.net("ConnectError") if n[0] == 1 else None
        out, drawn = self.run_send(flaky, push=True)
        self.assertEqual((len(out), drawn), (2, []))
        n[0] = 0
        out, _ = self.run_send(flaky)                                  # 被动回复也一样
        self.assertEqual(len(out), 2)

    def test_network_glitch_maybe_sent_not_resent(self):
        """读回复时超时：QQ 可能已经收到了，不再发一遍免得重复；告诉玩家是网络卡了，怎么接着看。不记成提醒。"""
        tries = []

        def slow(md, kb, active):
            tries.append(md)
            return self.net("ReadTimeout") if "二" in md else None
        with mock.patch.object(qqsend.logger, "warning") as warn:
            out, _ = self.run_send(slow, [[("甲", "一")], [("乙", "二")], [("甲", "三")]])
        self.assertEqual(sum("二" in t for t in tries), 1)
        self.assertEqual(len(out), 2)
        self.assertIn("网络卡了一下", out[-1][0])
        self.assertIn("复盘 R1 第2页", out[-1][0])
        warn.assert_not_called()
        with self.assertRaises(RuntimeError):                         # 自动复盘一条都没发出去：抛给调用方
            self.run_send(lambda *a: self.net("ReadTimeout"), push=True)

    def test_never_sent(self):
        self.assertTrue(qqsend._never_sent(self.net("ConnectTimeout")))
        self.assertFalse(qqsend._never_sent(self.net("ReadTimeout")))
        self.assertFalse(qqsend._never_sent(NetworkError("API request failed")))


if __name__ == "__main__":
    unittest.main()
