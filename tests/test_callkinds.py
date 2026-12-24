"""多种电话（跟约会的小类同一套，core/datekinds.py）和限定条件（core/limits.py）：官电不受影响、名字不泄密、能不能窃听、七条限定、改时间线绕不过去、后台页面。"""
import re
import unittest

from tests import test_datekinds as dk
from changri.core import contacts, datekinds, formats, godmode, limits, milestone, overview, roles, rooms, season, seasonarchive, specials, terms
from changri.core.db import get_conn, set_config


def row(name, id=0, tap=1, lim=None, on=1, use=1):
    return {"id": id, "name": name, "on": on, "use": use, "tap": tap, "lim": lim or {}}


class Calls(dk.Base):
    def setUp(self):
        super().setUp()
        with get_conn() as c:                    # 角色编号每条用例都从头来，别的用例清过的次数不能算到这里
            c.execute("DELETE FROM count_resets")
        self.assertEqual(datekinds.save([row("深夜电话", on=0, tap=0), row("视频电话")], kind="电话"), "")
        self.night, self.video = [x["id"] for x in datekinds.items("电话")]

    def make(self, sub=0, who="甲", to="乙", when="2200-2300", kind="电话", **kw):
        return rooms.create(kind, self.ids[who], [self.ids[x] for x in to], when, "", sub=sub, **kw)

    def limit(self, lim, kind="电话", sub=None):
        x = datekinds.get(sub or self.night, kind)
        self.assertEqual(datekinds.save([row(x["name"], id=x["id"], lim=lim)], kind=kind), "")

    def test_launch_shown_and_end(self):
        out = self.all(self.say("深夜电话 2200-2300 乙"))
        self.assertIn("深夜电话已发起", out)
        self.assertIn("甲 向你发起了深夜电话", out)
        r = self.last()
        self.assertEqual((r["kind"], r["sub"], r["sub_id"]), ("电话", "深夜电话", self.night))
        self.assertEqual(overview.timeline_days(self.ids["甲"])[0]["items"][0]["kind"], "深夜电话")
        self.say(f"结束深夜电话 R{r['id']}")
        self.assertEqual(rooms.get(r["id"])["status"], "ended")
        self.say("电话 1000-1100 乙")
        self.assertEqual(self.last()["sub_id"], 0)
        self.assertIn("深夜电话 对方 时间", formats.template("深夜电话")[1])
        self.assertIn("还可以用：深夜电话、视频电话", formats.template("电话")[1])
        self.assertIn("深夜电话", [b[0] for b in contacts.date_card(roles.get_role_by_name("甲"), roles.get_role_by_name("乙"), kind="电话")[1]])

    def test_no_leak_when_busy(self):
        self.say("深夜电话 2200-2300 乙")
        out = self.all(self.say("公开约会 2230-2330 花园 乙", member="M2", group="P2"))
        mine = next(x for x in out.split("\n") if "这个时间已经有安排了，换个" in x)
        self.assertNotIn("电话", mine)
        self.assertNotIn("深夜", mine)

    def test_pause_does_not_touch_official_calls(self):
        self.assertEqual(datekinds.save(base={"use": 0, "tap": 0, "lim": {"hours": "01:00-02:00"}}, kind="电话"), "")
        self.assertIn("停用", self.say("电话 1400-1500 乙")[0])
        ok, why, rid = rooms.create("电话", self.ids["甲"], [self.ids["乙"]], "1400-1500", "", official=True, note="官电")
        self.assertTrue(ok, why)
        self.assertEqual(rooms.get(rid)["sub_id"], 0)

    def test_date_and_call_names_do_not_clash(self):
        self.assertTrue(datekinds.save([row("秘密约会")], kind="电话"))
        self.assertTrue(datekinds.save([row("深夜电话")]))
        self.assertTrue(terms.save({"约会": "深夜电话"}))
        self.assertEqual((datekinds.kind_of("深夜电话"), datekinds.kind_of("秘密约会"), datekinds.kind_of("电话")), ("电话", "约会", ""))
        self.assertIn("深夜电话", terms.used_names())

    def test_same_number_is_not_the_same_kind(self):
        """约会 1 号和电话 1 号是两回事：次数、播报各数各的。"""
        self.assertEqual(self.night, self.secret)
        set_config("announce_frequency", "1")
        for k in milestone.KIND_KEYS:
            set_config(milestone.switch_key(k), "1")
        milestone.reset()
        self.assertEqual(milestone.bump("电话", sub=self.night), "")
        self.assertIn("第1次视频电话记录", milestone.bump("电话", sub=self.video))
        self.assertNotIn(f"约会#{self.secret}", {k for k, n in milestone.counts().items() if n})
        self.make(self.night)
        self.assertEqual(datekinds.open_count(self.secret), 0)
        self.assertEqual(datekinds.open_count(self.night, "电话"), 1)

    def test_wiretap_switch(self):
        heard = []
        for sub in (0, self.night, self.video):
            ok, why, rid = self.make(sub, when={0: "1000-1100", self.night: "1200-1300", self.video: "1400-1500"}[sub])
            self.assertTrue(ok, why)
            heard.append(rid)
        a = self.ids["甲"]
        from changri.core import rpg
        rpg.items()
        rpg.adjust(self.ids["丙"], "窃听器", 1)
        self.assertTrue(specials.use(roles.get_role_by_name("丙"), rpg.find_item("窃听器"), ["甲"])[0])

        def hear(rid):
            specials.take_outbox()
            specials.on_room_line(rid, a, "甲", "喂，听得到吗")
            return [r["text"] for r in specials.take_outbox()]
        self.assertTrue(hear(heard[0]))
        self.assertFalse(hear(heard[1]))                                            # 关了「能被窃听」
        got = hear(heard[2])
        self.assertTrue(got)
        self.assertNotIn("视频", got[0])                                            # 抄给别人的只写「电话」
        self.assertEqual(datekinds.save(delete=self.night, seen=1, kind="电话"), "")
        self.assertFalse(hear(heard[1]))                                            # 删掉以后还没打完的那场，照旧听不到
        self.assertEqual(datekinds.save(base={"use": 1, "tap": 0}, kind="电话"), "")
        self.assertFalse(hear(heard[0]))
        with get_conn() as c:
            c.execute("UPDATE rooms SET note='官电' WHERE id=?", (heard[0],))
        self.assertTrue(hear(heard[0]))                                             # 官电不归这个开关管

    def test_season_end(self):
        self.make(self.night)
        rooms.end(self.last()["id"])
        sid = season.running()["id"]
        seasonarchive.snapshot(sid)
        season.wipe()
        self.assertEqual((datekinds.names(kind="电话"), datekinds.open_names("电话")), ([], ["电话"]))
        self.assertEqual(seasonarchive.get(sid)["rooms"][0]["kind_name"], "深夜电话")

    # ---------- 限定条件 ----------

    def test_hours_and_minutes(self):
        self.limit({"hours": "22:00-02:00", "minutes": 60})
        self.assertIn("只能约 22:00 到次日 02:00", self.make(self.night, when="1400-1500")[1])
        self.assertIn("只能约", self.make(self.night, when="0130-0230")[1])
        self.assertIn("至少要 1 小时", self.make(self.night, when="2200-2230")[1])
        self.assertTrue(self.make(self.night, when="2330-0030")[0])
        self.assertTrue(self.make(0, when="1400-1500")[0])                          # 别的电话不受影响

    def test_daily_total_and_reset(self):
        self.limit({"daily": 1, "total": 2})
        ok, _, first = self.make(self.night, when="1000-1100")
        self.assertTrue(ok)
        self.assertIn("每天最多 1 次", self.make(self.night, when="1200-1300")[1])
        self.assertTrue(self.make(self.night, who="丙", to="乙", when="1200-1300")[0])      # 各人数各人的
        rooms.end(first, "cancelled")
        self.assertTrue(self.make(self.night, when="1400-1500")[0])                 # 取消了的不算
        godmode.reset_today(self.ids["甲"], ["电话"])
        self.assertTrue(self.make(self.night, when="1600-1700")[0])                 # 管理员清了今天的次数，这一种的也清
        godmode.reset_today(self.ids["甲"])
        self.assertIn("一季最多 2 次", self.make(self.night, when="1800-1900")[1])

    def test_limits_do_not_give_extra(self):
        set_config("limit_电话", "1")
        self.limit({"daily": 5})
        self.assertTrue(self.make(self.night, when="1000-1100")[0])
        self.assertIn("次数用完", self.make(self.night, when="1200-1300")[1])

    def test_people_and_join(self):
        self.assertEqual(datekinds.save([row("秘密约会", id=self.secret, lim={"people": 2})]), "")
        self.assertIn("最多 2 个人", self.make(self.secret, to="乙丙", kind="约会")[1])
        ok, why, rid = self.make(self.secret, kind="约会")
        self.assertTrue(ok, why)
        self.assertIn("满了", rooms.join_problem(rooms.get(rid), self.ids["丙"]))
        self.assertFalse(rooms.join(rid, self.ids["丙"])[0])

    def test_roles(self):
        self.limit({"roles": [self.ids["丙"]]})
        self.assertIn("不是每个人都能用", self.say("深夜电话 2200-2300 乙")[0])
        self.assertNotIn("深夜电话", datekinds.open_names("电话", self.ids["甲"]))
        self.assertIn("深夜电话", datekinds.open_names("电话", self.ids["丙"]))
        self.assertTrue(self.make(self.night, who="丙", to="甲")[0])                # 被约的人不限

    def test_change_time_can_not_get_around(self):
        self.limit({"hours": "22:00-02:00", "days": "1-2"})
        ok, why, rid = self.make(self.night)
        self.assertTrue(ok, why)
        self.assertIn("只能约", rooms.propose_change(rid, self.ids["甲"], 1, "14:00", "15:00")[1])
        self.assertIn("不能改到 D3", rooms.propose_change(rid, self.ids["甲"], 3, "22:00", "23:00")[1])
        self.assertTrue(rooms.propose_change(rid, self.ids["甲"], 2, "22:00", "23:00")[0])

    def test_clean_and_odd(self):
        self.assertEqual(limits.clean({"days": "2-1", "hours": "25:00-01:00", "daily": "0", "total": "x", "people": 1, "roles": "3,3,a", "zz": 1}),
                         {"days": "1-2", "people": 2, "roles": [3]})
        for bad in (None, [], "x", {"hours": "10:00-10:00"}, {"roles": 5}):
            self.assertEqual(limits.clean(bad), {})
        self.assertIn("谁都约不成", datekinds.save([row("夜聊", lim={"hours": "22:00-23:00", "minutes": 120})], kind="电话"))
        self.assertTrue(limits.in_hours("22:00-02:00", "23:00", "02:00"))
        self.assertFalse(limits.in_hours("22:00-02:00", "02:30"))
        self.assertFalse(limits.in_hours("10:00-12:00", "11:00", "10:30"))

    def test_old_saves_keep_limits(self):
        """只给了哪几天的保存（老写法）不会把别的限定冲掉。"""
        self.limit({"daily": 1})
        self.assertEqual(datekinds.save([{"id": self.night, "name": "深夜电话", "on": 1, "use": 1, "days": "1"}], kind="电话"), "")
        self.assertEqual(datekinds.limits_of(self.night, "电话"), {"daily": 1, "days": "1"})
        self.assertTrue(datekinds.save([row("深夜电话", id=self.night)], kind="电话") == "" and datekinds.limits_of(self.night, "电话") == {})


class CallPage(dk.Page):
    def setUp(self):
        super().setUp()
        self.assertEqual(datekinds.save([row("深夜电话")], kind="电话"), "")
        self.night = datekinds.items("电话")[0]["id"]

    def calls(self, **more):
        n = self.night
        return {"call_base_row": "1", "call_base_use": "1", "call_base_on": "1", "call_base_on_was": "1", "call_base_tap": "1", "call_sub": [str(n)],
                f"call_sub_name_{n}": "深夜电话", f"call_sub_use_{n}": "1", f"call_sub_on_{n}": "1", **more}

    def test_save_calls(self):
        html = self.c.get("/terms").get_data(as_text=True)
        self.assertIn("电话（默认）", html)
        self.assertIn(f'name="call_sub_hours_{self.night}"', html)
        n = self.night
        self.assertIn("叫法已保存", self.post("/terms", self.calls(**{f"call_sub_days_{n}": "1-2", f"call_sub_hours_{n}": "22:00-02:00", f"call_sub_daily_{n}": "1",
                                                                     f"call_sub_roles_{n}": f"{self.ids['甲']},{self.ids['乙']}", "call_base_minutes": "60"})))
        x = datekinds.get(n, "电话")
        self.assertEqual((x["days"], x["tap"], x["lim"]), ("1-2", 0, {"hours": "22:00-02:00", "daily": 1, "roles": sorted([self.ids["甲"], self.ids["乙"]])}))
        self.assertEqual(datekinds.limits_of(0, "电话"), {"minutes": 60})
        self.assertEqual(len(datekinds.items()), 2)                                 # 只交了电话那一块：约会的不动
        html = self.c.get("/terms").get_data(as_text=True)
        self.assertIn('value="22:00-02:00"', html)

    def test_failed_save_keeps_what_was_typed(self):
        n = self.night
        html = self.post("/terms", self.calls(**{f"call_sub_name_{n}": "秘密约会", f"call_sub_daily_{n}": "3"}))
        self.assertIn("没有保存", html)
        self.assertIsNotNone(re.search(rf'name="call_sub_daily_{n}" value="3"', html))
        self.assertEqual(datekinds.limits_of(n, "电话"), {})

    def test_delete_call(self):
        self.assertIn("叫法已保存", self.post("/terms", self.calls(call_sub_del=str(self.night))))
        self.assertEqual(datekinds.items("电话"), [])
        self.assertEqual(len(datekinds.items()), 2)

    def test_link_to_the_wiretap(self):
        """「能被窃听」旁边指给管理员看窃听器在哪；被删了能加回来，「物品与商城」关着就指去打开。"""
        from changri.core import rpg
        self.assertIn('/rpg#i-SPEC_006"', self.c.get("/terms").get_data(as_text=True))
        self.assertIn('id="i-SPEC_006"', self.c.get("/rpg").get_data(as_text=True))
        rpg.delete_item("SPEC_006")
        try:
            self.assertIn("/rpg?need=SPEC_006", self.c.get("/terms").get_data(as_text=True))
            self.assertIn("把「窃听器」加回来", self.c.get("/rpg?need=SPEC_006").get_data(as_text=True))
        finally:
            self.assertIn("「窃听器」加回物品库了", self.post("/rpg/special/SPEC_006", {}, "/rpg"))
        self.assertNotIn("加回来", self.c.get("/rpg?need=SPEC_006").get_data(as_text=True))
        self.assertEqual(self.c.get("/rpg?need=x").status_code, 200)
        set_config("ext:rpg", "0")
        try:
            self.assertIn("#x-rpg", self.c.get("/terms").get_data(as_text=True))
        finally:
            set_config("ext:rpg", "1")

    def test_switches(self):
        self.assertIn(f'name="call_sub_on_{self.night}"', self.c.get("/extensions").get_data(as_text=True))
        rows = [r["t"] for g in self.c.get("/m/page/settings/base").get_json()["groups"] for r in g.get("rows", [])]
        self.assertIn("深夜电话", rows)


for _n in [n for n in dir(dk.Page) if n.startswith("test_")]:
    if _n in dk.Page.__dict__:
        setattr(CallPage, _n, None)

if __name__ == "__main__":
    unittest.main()
