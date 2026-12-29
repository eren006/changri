import asyncio
import unittest
from unittest.mock import AsyncMock, Mock, patch
from changri.core import outbound as out


class Sending(unittest.IsolatedAsyncioTestCase):
    async def test_fair_order_and_cancel(self):
        seen = []
        async def job(who, item):
            async with out.turn("official", "a", who):
                seen.append(item)
        async with out.turn("official", "a", "x"):
            tasks = [asyncio.create_task(job(w, i)) for i, w in enumerate("xxyy")]
            await asyncio.sleep(0)
            tasks[1].cancel()
            await asyncio.sleep(0)
            async with out.turn("official", "b", "x"):
                self.assertFalse(seen)
        await asyncio.gather(*tasks, return_exceptions=True)
        self.assertEqual(seen, [2, 0, 3])
        self.assertFalse(out._active)

    async def test_recheck_after_wait(self):
        bot = Mock(self_id="a", send_to_group=AsyncMock())
        route = Mock()
        with patch.object(out, "routing", return_value=route):
            async with out.turn("official", "a", "x"):
                task = asyncio.create_task(out.official(bot, group_openid="g", message="hello"))
                await asyncio.sleep(0)
                route.check_send.side_effect = RuntimeError("changed")
            with self.assertRaises(RuntimeError):
                await task
        bot.send_to_group.assert_not_awaited()
        self.assertFalse(out._active)

    async def test_link_shared_across_bots(self):
        link = Mock(self_id="same", send_group_text=AsyncMock())
        with patch.object(out, "routing", return_value=None), patch("changri.core.qqpool.in_pool", return_value=False):
            async with out.turn("small", "same", "a"):
                task = asyncio.create_task(out.small(link, "123", "text", [], "b"))
                await asyncio.sleep(0)
                self.assertFalse(task.done())
            self.assertTrue(await task)
        link.send_group_text.assert_not_awaited()

    async def test_failure_does_not_replay(self):
        bot = Mock(self_id="a", send_to_group=AsyncMock(side_effect=[TimeoutError(), "ok"]))
        with patch.object(out, "routing", return_value=None):
            with self.assertRaises(TimeoutError):
                await out.official(bot, group_openid="g", message="a")
            self.assertEqual(await out.official(bot, group_openid="g", message="b"), "ok")
        self.assertEqual(bot.send_to_group.await_count, 2)
