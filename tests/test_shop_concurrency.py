"""网页、App、个人群同时操作同一个背包：一份钱不能花两次；逛礼品店、偷礼物连点也只算一次。"""
import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
os.environ.setdefault("CHANGRI_DB_PATH", str(Path(tempfile.mkdtemp()) / "sc.db"))

from changri.core import gifts, roles, rpg  # noqa: E402
from changri.core.db import get_conn, init_db, set_config  # noqa: E402


class ShopConcurrency(unittest.TestCase):
    def setUp(self):
        init_db()
        with get_conn() as c:
            for t in ("rpg_shop", "rpg_inventory", "rpg_items", "roles"):
                c.execute(f"DELETE FROM {t}")
        roles.create_role("甲", "B1", "P0", "M0"); roles.create_role("乙", "B1", "P1", "M1")
        self.a, self.b = (roles.get_role_by_name(n)["id"] for n in "甲乙")
        rpg.save_item("", "金币", kind="currency"); rpg.save_item("", "玫瑰")
        rpg.set_listing("玫瑰", 10, "金币")

    def count(self, rid, name):
        return sum(x["count"] for x in rpg.inventory(rid) if x["name"] == name)

    def race(self, *jobs):
        gate, out = threading.Barrier(len(jobs)), []

        def run(f):
            gate.wait()
            out.append(f())
        ts = [threading.Thread(target=run, args=(f,)) for f in jobs]
        [t.start() for t in ts]; [t.join() for t in ts]
        self.assertEqual(len(out), len(jobs))          # 没有线程因为锁库报错
        return out

    def test_money_spent_once(self):
        for _ in range(25):
            with get_conn() as c:
                c.execute("DELETE FROM rpg_inventory")
            rpg.adjust(self.a, "金币", 10)             # 只够买一件 / 转一次
            out = self.race(*[lambda: rpg.buy(self.a, "玫瑰", 1)] * 3, *[lambda: rpg.give(self.a, self.b, "金币", 10)] * 3)
            self.assertEqual(sum(1 for r in out if r[0]), 1, out)
            self.assertEqual(self.count(self.a, "金币"), 0)
            self.assertEqual(self.count(self.a, "玫瑰") * 10 + self.count(self.b, "金币"), 10)

    def test_concurrent_income_not_lost(self):
        for _ in range(10):
            with get_conn() as c:
                c.execute("DELETE FROM rpg_inventory")
            self.race(*[lambda: rpg.adjust(self.a, "金币", 5)] * 6)
            self.assertEqual(self.count(self.a, "金币"), 30)


    def test_shop_visit_and_steal_once(self):
        for n in range(12):
            gifts.add(f"礼{n}")
        set_config("gift_shop_bonus_pct", "0"); set_config("ext:giftshop", "1")
        set_config("gift_steal_enabled", "1"); set_config("gift_steal_cooldown_hours", "1")
        for _ in range(8):
            with get_conn() as c:
                for t in ("gift_unlocks", "gift_shop_visits", "gift_steals"):
                    c.execute(f"DELETE FROM {t}")
            self.race(*[lambda: gifts.visit(self.a)] * 6)
            self.assertEqual(len(gifts.unlocked(self.a)), 1)
            gifts.grant(self.b, None)
            self.assertEqual(sum(r[0] for r in self.race(*[lambda: gifts.steal(self.a, self.b)] * 6)), 1)


if __name__ == "__main__":
    unittest.main()
