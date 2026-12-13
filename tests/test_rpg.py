import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
os.environ["CHANGRI_DB_PATH"] = str(Path(tempfile.mkdtemp()) / "rpg.db")

from changri.core import attrs, roles, rpg  # noqa: E402
from changri.core.db import get_conn, init_db, set_config  # noqa: E402


class RPGTests(unittest.TestCase):
    def setUp(self):
        init_db()
        with get_conn() as c:
            for t in ("rpg_item_log", "rpg_shop", "rpg_inventory", "rpg_place_keys", "rpg_places", "rpg_items",
                      "rpg_attr_defs", "role_attrs", "reward_rules", "rpg_exchanges", "rpg_recipes", "role_groups", "wishes", "rooms", "roles", "config"):
                c.execute(f"DELETE FROM {t}")
        roles.create_role("甲", "B", "G1", "M1")
        roles.create_role("乙", "B", "G2", "M2")
        self.a = roles.get_role_by_name("甲")["id"]
        self.b = roles.get_role_by_name("乙")["id"]

    def test_item_code_auto_generated(self):
        ok, code = rpg.save_item("", "药水")
        self.assertEqual((ok, code), (True, "ITEM_001"))
        self.assertEqual(rpg.save_item("  ", "绷带"), (True, "ITEM_002"))
        self.assertEqual(rpg.save_item("", "金币", kind="currency"), (True, "CUR_001"))
        rpg.save_item("ITEM_003", "手写码")
        self.assertEqual(rpg.save_item("", "新物品"), (True, "ITEM_004"))            # 跳过已被占用的
        self.assertEqual(rpg.save_item("potion", "药水2")[1], "POTION")              # 手写的照旧（转大写）
        self.assertFalse(rpg.save_item("1bad", "x")[0])                              # 手写不合法的照旧拒绝

    def test_bulk_items_and_places(self):
        rpg.save_attr_def("体力", 0, 100, 50, "")
        rpg.save_attr_def("理智", 0, 99, 60, "")
        text = ("金苹果【恢复体力】【5次】【体力+10】\n一封旧信【无限】\n银币【货币】\n毒药【体力-30,理智-5】【不可赠送】\n"
                "金苹果【重复】\n【只有标签】\n坏效果【缺属性+5】\n")
        created, skipped, errors = rpg.bulk_items(text)
        self.assertEqual(created, ["金苹果", "一封旧信", "银币", "毒药"])
        self.assertEqual(skipped, ["金苹果"])                                       # 重名跳过
        self.assertEqual(len(errors), 2)                                            # 只有标签、没注册的属性
        apple = rpg.find_item("金苹果")
        self.assertEqual((apple["max_uses"], apple["description"]), (5, "恢复体力"))
        self.assertIn("体力", apple["attr_effects"])
        self.assertEqual(rpg.find_item("银币")["kind"], "currency")
        self.assertEqual(rpg.find_item("一封旧信")["max_uses"], -1)
        self.assertEqual(rpg.find_item("毒药")["can_give"], 0)
        self.assertTrue(rpg.find_item("金苹果")["code"].startswith("ITEM_"))
        pc, ps, pe = rpg.bulk_places("图书馆：安静的阅读空间\n天台|风很大\n顶楼花园：只有住户能上去【钥匙】\n花园 种满蔷薇\n只写名字\n图书馆：重复\n")
        self.assertEqual(pc, ["图书馆", "天台", "顶楼花园", "花园", "只写名字"])
        self.assertEqual(ps, ["图书馆"]); self.assertEqual(pe, [])
        by = {p["name"]: p for p in rpg.places()}
        self.assertEqual(by["顶楼花园"]["locked"], 1); self.assertEqual(by["顶楼花园"]["description"], "只有住户能上去")
        self.assertEqual(by["花园"]["description"], "种满蔷薇"); self.assertEqual(by["图书馆"]["locked"], 0)
        self.assertIn("已添加", rpg.bulk_summary(pc, ps, pe))

    def test_attrs_clamp_and_item_use_charges(self):
        self.assertTrue(rpg.save_attr_def("体力", 0, 10, 5, "")[0])
        attrs.set_attrs(self.a, [("体力", 99)])
        self.assertEqual(attrs.get_attr(self.a, "体力"), 10)
        self.assertTrue(rpg.save_item("ITEM_001", "药水", effects="体力-3", max_uses=2)[0])
        self.assertTrue(rpg.adjust(self.a, "药水", 2)[0])
        self.assertTrue(rpg.use_item(self.a, "ITEM_001", 3)[0])
        self.assertEqual(attrs.get_attr(self.a, "体力"), 1)  # 10-9，仍受下限保护
        inv = rpg.inventory(self.a)
        self.assertEqual([(x["count"], x["remaining_uses"]) for x in inv], [(1, 1)])
        self.assertFalse(rpg.use_item(self.a, "药水", 2)[0])
        self.assertEqual(rpg.inventory(self.a)[0]["remaining_uses"], 1)  # 失败不部分扣次数

    def test_shop_atomic_and_give(self):
        rpg.save_item("COIN", "金币", kind="currency", max_uses=-1)
        rpg.save_item("TEA", "茶", max_uses=1)
        rpg.set_listing("茶", 3, "金币")
        rpg.adjust(self.a, "金币", 5)
        self.assertFalse(rpg.buy(self.a, "茶", 2)[0])
        self.assertEqual(rpg.inventory(self.a)[0]["count"], 5)
        self.assertTrue(rpg.buy(self.a, "茶", 1)[0])
        self.assertTrue(rpg.give(self.a, self.b, "茶", 1)[0])
        self.assertEqual([x["name"] for x in rpg.inventory(self.b)], ["茶"])

    def test_used_and_old_stacks_can_be_taken(self):
        """用过一次的多次数物品、改次数上限以前发的旧存货：管理员能扣、能当材料、扣光以后物品能删（以前都提示「只有 0 件」）。"""
        rpg.save_attr_def("体力", 0, 100, 50, "")
        rpg.save_item("POT", "药水", effects="体力+5", max_uses=3)
        rpg.adjust(self.a, "POT", 2)
        self.assertTrue(rpg.use_item(self.a, "药水")[0])                          # 一瓶剩 2 次，一瓶全新
        self.assertEqual(sorted((x["count"], x["remaining_uses"]) for x in rpg.inventory(self.a)), [(1, 2), (1, 3)])
        self.assertTrue(rpg.adjust(self.a, "POT", -1)[0])                           # 先扣用过的那瓶
        self.assertEqual([(x["count"], x["remaining_uses"]) for x in rpg.inventory(self.a)], [(1, 3)])
        rpg.save_item("POT", "药水", effects="体力+5", max_uses=5)                  # 改了次数上限：旧的那瓶照样能扣
        self.assertTrue(rpg.save_recipe("熬汤", [("POT", 1)], "GOLD", 1)[0])
        self.assertTrue(rpg.craft(self.a, "熬汤")[0])
        self.assertEqual([x["item_code"] for x in rpg.inventory(self.a)], ["GOLD"])
        ok, why = rpg.delete_item("POT")                                           # 还是「熬汤」的材料：不让删，说清楚
        self.assertFalse(ok); self.assertIn("熬汤", why)
        rpg.delete_recipe(rpg.recipes()[0]["id"])
        self.assertTrue(rpg.delete_item("POT")[0])
        self.assertFalse(rpg.adjust(self.a, "GOLD", -2)[0])                         # 不够照样拒绝，什么都不动
        self.assertEqual(rpg.inventory(self.a)[0]["count"], 1)

    def test_use_is_logged(self):
        """消耗型物品用掉也记一笔（以前只记「不消耗」的）。"""
        rpg.save_attr_def("体力", 0, 100, 50, "")
        rpg.save_item("POT", "药水", effects="体力+5", max_uses=1)
        rpg.adjust(self.a, "POT", 1)
        rpg.use_item(self.a, "药水")
        with get_conn() as c:
            row = c.execute("SELECT * FROM rpg_item_log WHERE action='use'").fetchone()
        self.assertEqual((row["item_code"], row["count"]), ("POT", 1))
        self.assertIn("体力 50→55", row["detail"])

    def test_attr_def_in_use_cannot_be_deleted(self):
        rpg.save_attr_def("体力", 0, 100, 50, "")
        rpg.save_item("POT", "药水", effects="体力+5")
        ok, why = rpg.delete_attr_def("体力")
        self.assertFalse(ok)
        self.assertIn("药水", why)
        rpg.save_item("POT", "药水", effects="")
        self.assertTrue(rpg.delete_attr_def("体力")[0])

    def test_places(self):
        rpg.save_place("图书馆", "", True)
        set_config("place_system_enabled", "1")
        self.assertFalse(rpg.check_place(self.a, "图书馆")[0])
        pid = rpg.places()[0]["id"]
        rpg.set_key(self.a, pid, True)
        self.assertTrue(rpg.check_place(self.a, "图书馆")[0])
        self.assertTrue(rpg.check_place(self.a, "乙的房间")[0])
        set_config("allow_private_rooms", "0")
        self.assertFalse(rpg.check_place(self.a, "乙的房间")[0])
        self.assertTrue(rpg.check_place(self.a, " 图书馆 ")[0])           # 多打的空格不算
        self.assertFalse(rpg.check_place(self.b, "图书馆")[0])            # 乙没有钥匙
        set_config("ext:places", "0")                                     # 「地点」扩展关了，就不再按预设地点拦
        self.assertTrue(rpg.check_place(self.b, "随便哪里")[0])

    def test_delete_item_guards(self):
        """物品还在哪里用着就不让删，删了不留悬空的引用。"""
        rpg.save_item("GOLD", "金币", kind="currency")
        rpg.save_item("POT", "药水")
        rpg.save_item("GEM", "宝石")
        rpg.set_listing("POT", 10, "GOLD")
        ok, why = rpg.delete_item("GOLD")
        self.assertFalse(ok); self.assertIn("药水", why)                    # 商城里用金币标价
        ok, _ = rpg.delete_item("POT")                                      # 它自己的上架一起撤掉
        self.assertTrue(ok)
        with get_conn() as c:
            self.assertEqual(c.execute("SELECT COUNT(*) FROM rpg_shop").fetchone()[0], 0)
        rpg.adjust(self.a, "GEM", 1)
        ok, why = rpg.delete_item("GEM")
        self.assertFalse(ok); self.assertIn("背包", why)
        rpg.adjust(self.a, "GEM", -1)
        with get_conn() as c:
            c.execute("INSERT INTO reward_rules(name, fixed, created_ts) VALUES('结戏', ?, 0)", ('[{"type":"item","ref":"GEM","n":1}]',))
        ok, why = rpg.delete_item("GEM")
        self.assertFalse(ok); self.assertIn("结戏", why)
        with get_conn() as c:
            c.execute("DELETE FROM reward_rules")
        self.assertTrue(rpg.delete_item("GEM")[0])
        self.assertFalse(rpg.delete_item("GEM")[0])

    def test_delete_item_exchange_gacha_currency(self):
        """兑换、抽取池里用着的物品不让删；货币没人用了能删。删完物品库、商城、兑换里都不留它。"""
        from changri.core import gacha
        rpg.save_item("GOLD", "金币", kind="currency")
        rpg.save_item("SILVER", "银币", kind="currency")
        rpg.save_item("GEM", "宝石")
        self.assertTrue(rpg.save_exchange("银币", 10, "金币", 1)[0])
        ok, why = rpg.delete_item("SILVER")
        self.assertFalse(ok); self.assertIn("兑换", why)
        with get_conn() as c:
            c.execute("DELETE FROM rpg_exchanges")
        self.assertTrue(rpg.delete_item("SILVER")[0])                      # 货币没人用了：能删
        self.assertIsNone(rpg.find_item("SILVER"))
        with get_conn() as c:
            c.execute("DELETE FROM gacha_prizes"); c.execute("DELETE FROM gacha_pools")
        self.assertTrue(gacha.save_pool("新年池")[0])
        pid = gacha.find_pool("新年池")[0]["id"]
        self.assertTrue(gacha.add_prize(pid, "宝石")[0])
        ok, why = rpg.delete_item("GEM")
        self.assertFalse(ok); self.assertIn("新年池", why)
        with get_conn() as c:
            self.assertEqual(c.execute("SELECT COUNT(*) FROM gacha_prizes").fetchone()[0], 1)   # 奖品没被悄悄删掉

    def test_delete_attr_guards(self):
        """属性：结戏奖励用到不让删；删了以后角色身上已有的数值留着。"""
        from changri.core import attrs
        rpg.save_attr_def("体力", 0, 100, 50, "")
        attrs.set_attrs(self.a, [("体力", 30)])
        with get_conn() as c:
            c.execute("INSERT INTO reward_rules(name, fixed, created_ts) VALUES('认真演', ?, 0)", ('[{"type":"attr","ref":"体力","n":2}]',))
        ok, why = rpg.delete_attr_def("体力")
        self.assertFalse(ok); self.assertIn("认真演", why)
        with get_conn() as c:
            c.execute("DELETE FROM reward_rules")
        self.assertTrue(rpg.delete_attr_def("体力")[0])
        self.assertNotIn("体力", [d["name"] for d in rpg.attr_defs()])
        self.assertEqual(attrs.get_attr(self.a, "体力"), 30)
        self.assertFalse(rpg.delete_attr_def("体力")[0])                    # 再删一次：说已经不在了

    def test_place_rename_and_delete(self):
        self.assertTrue(rpg.save_place("图书管", "写错了", True)[0])
        self.assertTrue(rpg.save_place("天台")[0])
        pid = {p["name"]: p["id"] for p in rpg.places()}["图书管"]
        rpg.set_key(self.a, pid, True)
        # 新建时撞名（不分大小写、多余空格）：拦下，不覆盖原来那处
        ok, why = rpg.save_place(" 天台 ", "别的描述")
        self.assertFalse(ok); self.assertIn("编辑", why)
        self.assertEqual([p["description"] for p in rpg.places() if p["name"] == "天台"], [""])
        # 还在用这个地点的心愿、进行中的房间（存的是文字）
        import time as _t
        now = int(_t.time())
        with get_conn() as c:
            c.execute("INSERT INTO wishes(poster_id, place, content, status, created_ts) VALUES(?,?,?,?,?)", (self.a, "图书管", "等人", "open", now))
            c.execute("INSERT INTO wishes(poster_id, place, content, status, created_ts) VALUES(?,?,?,?,?)", (self.a, "图书管", "老的", "taken", now))
            c.execute("INSERT INTO rooms(kind, creator_id, place, status, created_ts) VALUES('私约',?,?,'open',?)", (self.a, "图书管", now))
            c.execute("INSERT INTO rooms(kind, creator_id, place, status, created_ts) VALUES('私约',?,?,'ended',?)", (self.a, "图书管", now))
        # 改名：还是原来那一处，不另建；钥匙跟着走；没被接的心愿、进行中的房间跟着改，结束的留作记录
        ok, msg = rpg.save_place("图书馆", "安静", True, place_id=pid)
        self.assertTrue(ok); self.assertIn("1 条还没被接的心愿", msg); self.assertIn("1 个正在进行的房间", msg)
        with get_conn() as c:
            self.assertEqual(sorted(r[0] + r[1] for r in c.execute("SELECT status, place FROM wishes")), ["open图书馆", "taken图书管"])
            self.assertEqual(sorted(r[0] + r[1] for r in c.execute("SELECT status, place FROM rooms")), ["ended图书管", "open图书馆"])
        names = [p["name"] for p in rpg.places()]
        self.assertEqual(sorted(names), ["图书馆", "天台"])
        self.assertEqual({p["name"]: p["id"] for p in rpg.places()}["图书馆"], pid)
        self.assertEqual([k["name"] for k in rpg.keys(self.a)], ["图书馆"])
        # 改成别处已有的名字：拦下
        ok, why = rpg.save_place("天台", "", False, place_id=pid)
        self.assertFalse(ok); self.assertIn("天台", why)
        # 只改大小写、只改描述：可以
        self.assertTrue(rpg.save_place("图书馆", "改了描述", False, place_id=pid)[0])
        # 还有没被接的心愿约在这里：不让删，说清楚
        ok, why = rpg.delete_place(pid)
        self.assertFalse(ok); self.assertIn("心愿", why)
        with get_conn() as c:
            c.execute("UPDATE wishes SET status='withdrawn'")
        # 删除：地点和钥匙一起没了
        self.assertTrue(rpg.delete_place(pid)[0])
        self.assertEqual([p["name"] for p in rpg.places()], ["天台"])
        self.assertEqual(rpg.keys(self.a), [])
        self.assertFalse(rpg.delete_place(pid)[0])
        ok, why = rpg.save_place("图书馆", "", False, place_id=pid)
        self.assertFalse(ok); self.assertIn("不在了", why)


if __name__ == "__main__":
    unittest.main()
