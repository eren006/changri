import asyncio
import unittest
from unittest.mock import patch
from changri.core import timing


class Timing(unittest.TestCase):
    def setUp(self):
        timing._minutes.clear()
        self.addCleanup(timing._minutes.clear)

    def test_bound_and_expire(self):
        with patch.object(timing.time, "monotonic") as clock:
            for minute in range(120):
                clock.return_value = minute * 60
                timing.record("jobs", .01)
            self.assertEqual(len(timing._minutes), 60)
            self.assertIn("60 次", timing.summary()[0])
            clock.return_value += 3600
            self.assertFalse(timing.summary())

    def test_result_and_exception(self):
        @timing.monitor_jobs(lambda fn: fn)
        async def f(secret):
            if not secret:
                raise ValueError("private")
            return secret
        self.assertEqual(asyncio.run(f("secret")), "secret")
        with self.assertRaises(ValueError):
            asyncio.run(f(""))
        text = str(timing.summary())
        self.assertIn("中断 1 次", text)
        self.assertNotIn("secret", text)
        self.assertNotIn("private", text)
