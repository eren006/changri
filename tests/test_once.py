import asyncio
import unittest
from unittest.mock import AsyncMock, patch
from changri.core import db, messaging, qq_compat, qqmanager
from changri.core.qqlink import GroupMsg


class Once(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        qq_compat._seen_msgs.clear()
        self.addCleanup(qq_compat._seen_msgs.clear)

    def test_full_and_other_group(self):
        with patch.object(qq_compat, "SEEN_MAX", 2):
            seen = qq_compat.seen_before
            self.assertFalse(seen("a", "1", source="x"))
            self.assertFalse(seen("a", "1", source="y"))
            self.assertTrue(seen("a", "1", source="x"))
            self.assertFalse(seen("a", "2", source="x"))

    async def test_small(self):
        handler = qqmanager._make_handler("a")
        listener = AsyncMock()
        with patch.object(qqmanager, "_listeners", [listener]), patch.object(
                qqmanager.qqpool, "owner_of", return_value=0), patch.object(qqmanager.qqpool, "in_pool", return_value=True):
            for mid in ("1", "1", "2", "", ""):
                await handler(GroupMsg("b", "g", "u", "", "一样", 100, mid))
        self.assertEqual(listener.await_count, 4)

    async def test_race_cancel_and_other_season(self):
        gate = asyncio.Event()
        with patch.object(messaging, "_deliver", side_effect=lambda_async(gate)), patch.object(
                db, "workspace_key", return_value="a:x", create=True) as scope:
            first = asyncio.create_task(messaging.deliver(1, None))
            await asyncio.sleep(0)
            self.assertFalse(await messaging.deliver_late(1, None))
            self.assertFalse(await messaging.deliver(1, None))
            scope.return_value = "a:y"
            gate.set()
            self.assertTrue(await messaging.deliver(1, None))
            first.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await first
            scope.return_value = "a:x"
            self.assertTrue(await messaging.deliver(1, None))
        self.assertFalse(messaging._sending)


def lambda_async(gate):
    async def send(*args):
        await gate.wait()
        return True
    return send
