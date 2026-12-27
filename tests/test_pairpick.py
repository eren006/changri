"""双选（core/pairpick.py，作者 2026-12-26 看图定的）。"""
import asyncio
import os
import re
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("CHANGRI_DB_PATH", str(Path(tempfile.mkdtemp()) / "pairpick.db"))

from changri.core import announce, buttons, leftovers, pairpick as pp, roles, season, undelivered  # noqa: E402
from changri.core.db import get_conn, init_db, set_config  # noqa: E402


def run(x):
    return asyncio.run(x)


class PairPickTests(unittest.TestCase):
    def setUp(self):
        init_db()
        with get_conn() as c:
            for t in ("pair_picks", "pair_members", "pair_rounds", "waiting_notices", "role_groups", "roles", "seasons", "config"):
                c.execute(f"DELETE FROM {t}")
        set_config("ext:pairpick", "1")
        announce.set_backstage("B1", "BACK")
        self.ids = {}
        for i, n in enumerate(["甲", "乙", "丙", "丁"]):
            roles.create_role(n, "B1", f"P{i}", f"M{i}")
            self.ids[n] = roles.get_role_by_name(n)["id"]
        self.sent, self.shut = [], set()

        async def send(bot, group, text, buttons=None, md=""):
            if group in self.shut:
                raise RuntimeError("主动消息失败, 无权限")
            self.sent.append((group, text, buttons, md))
        send.buttons_ok = True
        self.send = send

    def tick(self):
        self.sent.clear()
        run(pp.tick(self.send))
        return {g: t for g, t, _b, _m in self.sent}

    def pick(self, who, *names):
        for n in names:
            self.assertEqual(pp.choose(self.ids[who], n), (True, ""), (who, n))

    def test_whole_round(self):
        self.assertTrue(pp.start(3, False, True)[0])
        self.assertFalse(pp.start(1, False)[0])                                # 正在选，不能再开一轮
        got = self.tick()
        self.assertEqual(set(got), {"P0", "P1", "P2", "P3"})
        self.assertIn("双选已经开启，请选择你的对象", got["P0"]); self.assertIn("第 1 名选谁", got["P0"])
        btns = self.sent[0][2]
        self.assertEqual([b.cmd for b in btns], ["双选 乙", "双选 丙", "双选 丁", "双选 谁都不选"])
        self.assertEqual(self.tick(), {})                                      # 只发一次
        self.pick("甲", "乙", "丙", "丁")                                       # 选满自动算选好
        self.assertTrue(pp.state(self.ids["甲"])["done"])
        self.pick("乙", "甲"); self.assertFalse(pp.state(self.ids["乙"])["done"])
        self.assertTrue(pp.finish(self.ids["乙"])[0])
        self.pick("丁", "丙", "甲"); pp.finish(self.ids["丁"])
        self.assertTrue(pp.is_open())
        self.assertTrue(pp.finish(self.ids["丙"], nobody=True)[0])
        self.assertFalse(pp.is_open())                                         # 最后一个选完自动截止
        self.assertEqual([(p["a"], p["b"], p["ra"], p["rb"]) for p in pp.pairs()], [("甲", "乙", 1, 1), ("甲", "丁", 3, 2)])
        got = self.tick()
        self.assertEqual(set(got), {"BACK", "P0", "P1", "P2", "P3"})           # 自动公布：每人一条，后台群一条
        self.assertIn("玩家的个人群里也会收到", got["BACK"])
        self.assertIn("你已经和乙、丁双选成功", got["P0"]); self.assertIn("没有配成", got["P2"]); self.assertNotIn("丁", got["P2"])
        self.assertIn("配成 2 对", got["BACK"]); self.assertIn("甲 和 乙（互相排第 1）", got["BACK"]); self.assertIn("没配成：丙", got["BACK"])
        self.assertNotIn("丁排的第 1", got["BACK"])                              # 没配成的选择不写出来
        self.assertEqual(self.tick(), {})
        self.assertEqual(pp.choose(self.ids["乙"], "丙"), (False, pp.CLOSED))
        self.assertFalse(pp.tell())

    def test_manual_publish(self):
        """默认：都选完了不截止、还能改，后台群提醒一次；公布以前玩家什么都不知道。"""
        pp.start(1, False); self.tick()
        self.pick("甲", "乙"); self.pick("乙", "甲"); self.pick("丙", "丁")
        self.assertEqual(self.tick(), {})
        self.pick("丁", "丙")
        self.assertTrue(pp.is_open())
        got = self.tick()
        self.assertEqual(set(got), {"BACK"}); self.assertIn("所有人都选完了", got["BACK"])
        self.assertNotIn("甲", got["BACK"])
        self.assertNotIn("双选成功", pp.view(self.ids["甲"])[0])
        self.assertIn("等管理员来公布", pp.view(self.ids["甲"])[0])
        self.assertIn("还没公布结果", leftovers.note("pairpick"))
        pp.redo(self.ids["丁"]); self.pick("丁", "甲")                            # 还能改；改完不再提醒第二次
        self.assertEqual(self.tick(), {})
        self.assertTrue(pp.tell()); self.assertFalse(pp.is_open())               # 没截止的一起截止
        got = self.tick()
        self.assertEqual(set(got), {"BACK", "P0", "P1", "P2", "P3"})
        self.assertIn("你已经和乙双选成功", got["P0"]); self.assertIn("没有配成", got["P2"])

    def test_close_without_publish(self):
        pp.start(1, False); self.tick()
        self.pick("甲", "乙"); self.pick("乙", "甲")
        self.assertTrue(pp.close())
        got = self.tick()
        self.assertEqual(set(got), {"BACK"}); self.assertIn("玩家还不知道结果", got["BACK"])
        self.assertTrue(pp.tell())
        self.assertEqual(set(self.tick()), {"P0", "P1", "P2", "P3"})

    def test_bad_picks_and_stale_buttons(self):
        me = self.ids["甲"]
        self.assertEqual(pp.choose(me, "乙"), (False, pp.ABSENT))
        roles.create_role("管家", "B1", "N", "MN")
        with get_conn() as c:
            c.execute("UPDATE roles SET is_npc=1 WHERE name='管家'")
        pp.start(2, False)
        for name in ("甲", "没这个人", "管家"):
            self.assertFalse(pp.choose(me, name)[0], name)
        self.assertFalse(pp.finish(me)[0])                                     # 一个都没选，不能「就选这些」
        self.pick("甲", "乙"); self.assertFalse(pp.choose(me, "乙")[0])
        self.pick("甲", "丙")
        self.assertFalse(pp.choose(me, "丁")[0]); self.assertFalse(pp.finish(me, nobody=True)[0])      # 选好以后点到旧按钮，不动已经排好的
        self.assertEqual(pp.state(me)["mine"], ["乙", "丙"])

    def test_single_pick_can_switch_directly(self):
        pp.start(1, False)
        self.pick("甲", "乙", "丙")
        self.assertEqual(pp.state(self.ids["甲"])["mine"], ["丙"])

    def test_redo_keeps_old_until_new_pick(self):
        me = self.ids["甲"]
        pp.start(3, False)
        self.pick("甲", "乙", "丙", "丁")
        self.assertTrue(pp.redo(me)[0])
        plain, _md, btns = pp.view(me)
        self.assertIn("之前选的：乙、丙、丁", plain); self.assertEqual(btns[-1].label, "不改了"); self.assertEqual(len(btns), 4)
        for n in "乙丙丁":
            pp.finish(self.ids[n], nobody=True)
        self.assertTrue(pp.is_open())                                          # 正在重新选的人没选好，不截止
        self.assertEqual(pp.state(me)["mine"], ["乙", "丙", "丁"])
        self.pick("甲", "丁"); self.assertEqual(pp.state(me)["mine"], ["丁"])

    def test_nag_and_early_close(self):
        pp.start(3, False); self.tick()
        self.pick("甲", "乙"); self.pick("乙", "甲"); pp.finish(self.ids["乙"])
        self.assertEqual(pp.nag(), 3); self.assertEqual(pp.nag(), 0)
        got = self.tick()
        self.assertEqual(set(got), {"P0", "P2", "P3"}); self.assertIn("第 2 名选谁", got["P0"]); self.assertIn("还在等你", got["P2"])
        self.assertTrue(pp.close())
        self.assertEqual(len(pp.pairs()), 1)                                   # 甲没点完，点过的也算
        self.assertEqual({x["name"]: x["text"] for x in pp.board()}["丙"], "一直没选")

    def test_undelivered_then_flushed(self):
        pp.start(1, False); self.shut = {"P1", "P2"}
        self.assertEqual(set(self.tick()), {"P0", "P3"})
        self.assertIn("没送到", {x["name"]: x["text"] for x in pp.board()}["乙"])
        self.shut = set()
        self.pick("丙", "甲")                                                    # 在小手机里选了：不用再补
        self.sent.clear()
        self.assertEqual(run(undelivered.flush(self.ids["丙"], self.send)), 0)
        self.assertEqual(run(undelivered.flush(self.ids["乙"], self.send)), 1)
        set_config("ext:pairpick", "0")                                        # 功能关了：不再打扰
        undelivered.save(self.ids["乙"], "x", f"pair:ask:{pp.current()['id']}")
        self.assertEqual(undelivered.notices(self.ids["乙"]), [])

    def test_no_backstage(self):
        announce.set_backstage("", ""); announce.set_announce("B1", "ANN")
        pp.start(1, False); self.tick(); pp.close()
        self.assertEqual(self.tick(), {})                                      # 不退回公告群
        self.assertEqual(pp.current()["posted"], -1)
        announce.set_backstage("B1", "BACK"); pp.repost()
        self.assertEqual(set(self.tick()), {"BACK"})

    def test_npc_joins_only_with_group(self):
        roles.create_role("管家", "B1", "N", "MN")
        with get_conn() as c:
            c.execute("UPDATE roles SET is_npc=1 WHERE name='管家'")
            c.execute("INSERT INTO roles(name, member_openid, is_npc, created_ts) VALUES('旁白', '', 1, 1)")
        self.assertEqual([r["name"] for r in pp.players(True)], ["甲", "乙", "丙", "丁", "管家"])

    def test_many_people_fit_one_card(self):
        for i in range(25):
            roles.create_role(f"路人{i:02d}", "B1", f"X{i}", f"Y{i}")
        pp.start(3, False)
        plain, md, btns = pp.view(self.ids["甲"], pp.HEADS["invite"])
        rows, more = buttons.fitted(btns, btns.per_row)
        self.assertEqual(more, 0); self.assertLessEqual(len(rows), 5)
        self.assertEqual(btns[-1].label, "谁都不选"); self.assertIn("还有 9 个人放不下", md); self.assertIn("路人24", plain)

    def test_deleted_role_does_not_block(self):
        pp.start(1, False, True); self.tick()
        for n in "甲乙丙":
            pp.finish(self.ids[n], nobody=True)
        roles.delete_role(self.ids["丁"])
        self.tick()
        self.assertFalse(pp.is_open())

    def test_wipe_and_leftover(self):
        pp.start(1, False); self.pick("甲", "乙")
        self.assertIn("还有 3 个人没选好", leftovers.note("pairpick"))
        self.assertIn("双选（结果已存档）", season.wipe_preview())
        season.wipe()
        self.assertIsNone(pp.current())


    def test_archived_for_admin_only(self):
        from changri.admin import create_app
        from changri.core import seasonarchive, seasonview, webusers
        season.book("甲季", "2026-11-10", "2026-11-20")
        ok, msg = season.start(clear=True, now="2026-11-12")
        self.assertTrue(ok, msg)
        for i, n in enumerate(["甲", "乙", "丙", "丁"]):                             # 开始新一季会清掉旧角色，重新建
            roles.create_role(n, "B1", f"P{i}", f"M{i}")
            self.ids[n] = roles.get_role_by_name(n)["id"]
        pp.start(2, False)
        self.pick("甲", "乙", "丙"); self.pick("乙", "甲"); pp.finish(self.ids["丁"], nobody=True)
        season.end()
        self.pick("丙", "丁")                                                     # 结束以后、收尾之前选的也要存到
        pp.close(); season.wipe()
        self.assertIsNone(pp.current())
        sid = season.latest_ended()["id"]
        got = seasonarchive.get(sid)["summary"]["pairpick"]
        self.assertEqual(got["pairs"], [{"a": "甲", "b": "乙", "ra": 1, "rb": 1}])
        self.assertEqual({x["name"]: [p["name"] for p in x["picks"]] for x in got["rows"]}, {"甲": ["乙", "丙"], "乙": ["甲"], "丙": ["丁"], "丁": []})
        self.assertNotIn("pairpick", {e["type"] for e in seasonview.load(sid)})     # 复盘网页谁都能打开，不能有
        with get_conn() as c:
            c.execute("DELETE FROM web_users")
        webusers.create_user("boss", "longenough1", "owner")
        app = create_app(); app.testing = True
        c = app.test_client()
        tok = re.search(r'name="_csrf" value="([0-9a-f]+)"', c.get("/login").get_data(as_text=True)).group(1)
        c.post("/login", data={"username": "boss", "password": "longenough1", "_csrf": tok})
        h = c.get(f"/season/{sid}").get_data(as_text=True)
        self.assertIn("甲 ♥ 乙", h); self.assertIn("谁都不选", h)


class PairPickPages(unittest.TestCase):
    def setUp(self):
        PairPickTests.setUp(self)

    def _csrf(self, c, path):
        return re.search(r'name="_csrf" value="([^"]+)"', c.get(path).get_data(as_text=True)).group(1)

    def test_phone(self):
        from changri.core import phonecodes
        from changri.phone.app import create_phone_app
        set_config("phone_enabled", "1"); set_config("ext:phone", "1")
        c = create_phone_app("k").test_client()
        code = phonecodes.code_for_role(self.ids["甲"])
        c.post("/p", data={"code": code, "_csrf": self._csrf(c, "/p")})
        self.assertNotIn("双选", c.get("/p/me/discover").get_data(as_text=True))       # 没开始：不出现
        self.assertIn("现在没有双选", c.get("/p/me/pairpick").get_data(as_text=True))
        pp.start(2, False)
        self.assertIn("等你选人", c.get("/p/me/discover").get_data(as_text=True))
        self.assertIn("双选", c.get("/p/me/desktop").get_data(as_text=True))
        tok = self._csrf(c, "/p/me/pairpick")
        c.post("/p/me/pairpick", data={"to": "乙", "_csrf": tok}); c.post("/p/me/pairpick", data={"do": "done", "_csrf": tok})
        self.assertIn("你选好了", c.get("/p/me/pairpick").get_data(as_text=True))
        self.pick("乙", "甲"); pp.close()
        h = c.get("/p/me/pairpick").get_data(as_text=True)
        self.assertIn("等管理员来公布", h); self.assertNotIn("互相选了对方", h)
        pp.tell()
        self.assertIn("互相选了对方", c.get("/p/me/pairpick").get_data(as_text=True))
        set_config("ext:pairpick", "0")
        self.assertEqual(c.get("/p/me/pairpick").status_code, 404)
        self.assertNotIn("双选", c.get("/p/me/discover").get_data(as_text=True))

    pick = PairPickTests.pick


if __name__ == "__main__":
    unittest.main()
