import asyncio
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
os.environ.setdefault("CHANGRI_DB_PATH", str(Path(tempfile.mkdtemp()) / "r.db"))
from changri.core.db import init_db, set_config  # noqa: E402
from changri.core.render import forward_image as F  # noqa: E402


class RenderTests(unittest.TestCase):
    def test_emoji_with_fe0f_not_drawn_as_box(self):
        """↩️ 这种「字 + FE0F」的 emoji 字体里没有，以前画成方块（2026-12-02 回信图）；键帽留下数字；去掉的 emoji 后面的空格一起去。"""
        self.assertEqual(F.clean("↩️ 回你那封：「x」 → 好 ©️ 1️⃣ 号"), "回你那封：「x」 → 好 1 号")

    def test_long_name_letter_still_letter_paper(self):
        """收信人名字很长、回信带「回你 D3 那封信」：抬头照样当标题、正文画成信纸、「—— 署名」当落款。"""
        from changri.core import letters
        t = letters.render("伟大的八翼赤金天使长兼任精灵女王二宫稚子", "行。", "", "", "吐槽役", quote="你 D3 寄来的信里写：\n「邀请函」")
        blocks = F._blocks([{"name": F.BRAND, "text": t}])
        kinds = [k for k, _ in blocks]
        self.assertEqual(kinds[:1], ["title"]); self.assertIn("letter", kinds); self.assertIn("sign", kinds)
        self.assertIn(("meta", "「邀请函」"), blocks)                        # 原信摘录画成小字，不当正文
        self.assertEqual([b for k, b in blocks if k == "letter"], ["行。"])

    def test_bundled_fonts_exist_and_draw_names(self):
        fonts = Path(__file__).resolve().parent.parent / "src" / "changri" / "assets" / "fonts"
        for n in ("SansSC-Regular.otf", "SansSC-Bold.otf", "SerifSC-Regular.otf"):
            self.assertTrue((fonts / n).exists(), n)
        pngs, cut = F.render_forward([{"name": "长日将尽", "text": "【关系线】\n曦玥 ↔ 昱珩\n1. 初见：雨里借了一把伞"}])
        self.assertTrue(pngs and pngs[0].startswith(b"\x89PNG"))
        self.assertFalse(cut)

    def test_very_long_text_is_paginated_not_dropped_silently(self):
        text = "\n".join(f"第 {i} 行：" + "很长的一段话" * 6 for i in range(400))
        pngs, cut = F.render_forward([{"name": "长日将尽", "text": text}])
        self.assertGreater(len(pngs), 1)
        self.assertLessEqual(len(pngs), F.MAX_PAGES)


class LongReplyTests(unittest.TestCase):
    def setUp(self):
        init_db()
        set_config("long_as_image", "1"); set_config("image_min_chars", "50")
        from changri.core import qqsend as _long
        self.long = _long

    class Matcher:
        def __init__(self): self.sent = []
        async def send(self, m): self.sent.append(m)

    def run_(self, coro): return asyncio.new_event_loop().run_until_complete(coro)

    def test_short_goes_as_text(self):
        m = self.Matcher(); self.run_(self.long.reply_long(m, "短短一句"))
        self.assertEqual(m.sent, ["短短一句"])

    def test_long_goes_as_image(self):
        m = self.Matcher(); self.run_(self.long.reply_long(m, "很长的内容。" * 150))     # 900 字：一条发不完才发图
        self.assertTrue(m.sent and all(not isinstance(x, str) for x in m.sent))

    def test_fits_one_message_goes_as_text(self):
        m = self.Matcher(); self.run_(self.long.reply_long(m, "很长的内容。" * 30))      # 180 字：一条发得完，发文字
        self.assertEqual(m.sent, ["很长的内容。" * 30])

    def test_force_text(self):
        m = self.Matcher(); self.run_(self.long.reply_long(m, "很长的内容。" * 150, as_image=False))
        self.assertTrue(m.sent and all(isinstance(x, str) for x in m.sent))

    def test_render_failure_falls_back_to_text(self):
        m = self.Matcher()
        with mock.patch.object(self.long, "_render", side_effect=RuntimeError("no font")):
            self.run_(self.long.reply_long(m, "很长的内容。" * 150))
        self.assertTrue(m.sent and all(isinstance(x, str) for x in m.sent))

    def test_render_off_loop_and_cached(self):
        """画长图放到线程里（不卡住机器人），同一段文字（自动复盘发给每个参与者）只画一次。"""
        import threading
        seen = []
        real = F.render_forward

        def spy(nodes, owners=None):
            seen.append(threading.current_thread() is threading.main_thread())
            return real(nodes, owners)
        self.long._render_cache.clear()
        with mock.patch.object(F, "render_forward", side_effect=spy):
            for _ in range(3):
                m = self.Matcher(); self.run_(self.long.reply_long(m, "同一段复盘。" * 150))
                self.assertTrue(m.sent and all(not isinstance(x, str) for x in m.sent))
        self.assertEqual(seen, [False])                   # 只画了一次，而且不在主线程（事件循环）里

    def test_switch_off_means_text(self):
        set_config("long_as_image", "0")
        m = self.Matcher(); self.run_(self.long.reply_long(m, "很长的内容。" * 30))
        self.assertTrue(all(isinstance(x, str) for x in m.sent))


if __name__ == "__main__":
    unittest.main()
