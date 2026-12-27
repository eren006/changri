"""约会的小类（core/datekinds.py）：名字、停用、哪几天能用、播报各数各的、删改不影响已经约好的、不泄密、换季清空、季中更新不动旧数据。"""
import os
import re
import shutil
import sqlite3
import tempfile
import unittest
import unittest.mock
from pathlib import Path

os.environ.setdefault("CHANGRI_DB_PATH", str(Path(tempfile.mkdtemp()) / "e.db"))
os.environ.setdefault("ADMIN_PASSWORD", "")

from tests import test_play_e2e as e2e  # noqa: E402
from changri.core import datekinds, formats, milestone, overview, roles, rooms, season, seasonarchive, terms  # noqa: E402
from changri.core.db import get_conn, set_config  # noqa: E402

terms.install()


def row(name, on=1, use=1, days="", id=0):
    return {"id": id, "name": name, "on": on, "use": use, "days": days}


class Base(e2e.PlayE2E):
    """借 PlayE2E 的场景（开着的季 D1、甲乙丙三个角色），它自己的用例不在这里重跑。"""

    def setUp(self):
        datekinds.forget()
        super().setUp()
        datekinds.forget()
        terms.forget()
        self.add_pool(6)
        self.assertEqual(datekinds.save([row("秘密约会", on=0), row("公开约会")]), "")
        self.secret, self.open = [x["id"] for x in datekinds.items()]
        self.ids = {n: roles.get_role_by_name(n)["id"] for n in "甲乙丙"}

    def last(self):
        with get_conn() as c:
            return c.execute("SELECT * FROM rooms ORDER BY id DESC LIMIT 1").fetchone()

    def all(self, out):
        return "\n".join(out)


for _n in [n for n in dir(e2e.PlayE2E) if n.startswith("test_")]:
    setattr(Base, _n, None)


class Play(Base):
    def test_contact_card(self):
        """好友列表里的约会按钮：今天能用的每种一个，停用的不出；太多就先选约哪一种。"""
        from changri.core import contacts
        me, you = roles.get_role_by_name("甲"), roles.get_role_by_name("乙")

        def card():
            return {b[0]: (b[1], b[2]) for b in contacts.person_card(me, you)[1]}
        got = card()
        self.assertEqual(got["约会"], ("约会 乙 ", False))
        self.assertEqual(got["秘密约会"], ("秘密约会 乙 ", False))
        self.assertEqual(datekinds.save([], base={"use": 0, "days": ""}), "")
        got = card()
        self.assertNotIn("约会", got)
        self.assertIn("公开约会", got)
        self.assertEqual(formats.fill("约会"), "秘密约会 ")                     # 「格式」里也不教停用了的写法
        text = formats.template("约会")[1]
        self.assertTrue(text.startswith("秘密约会 对方"), text)
        self.assertIn("还可以用：公开约会（", text)
        with unittest.mock.patch("changri.core.datepick.places_for", return_value=["花园"]):
            self.assertEqual(card()["秘密约会"], ("秘密约会 乙", True))
        self.assertEqual(datekinds.save([row(f"第{n}种约会") for n in "三四五"], base={"use": 1, "days": ""}), "")
        got = card()
        self.assertEqual(got["约会"], ("好友列表 乙 约会", True))
        self.assertNotIn("秘密约会", got)
        self.assertEqual([b[0] for b in contacts.date_card(me, you)[1]],
                         ["约会", "秘密约会", "公开约会", "第三种约会", "第四种约会", "第五种约会", "返回"])
        self.assertIn("和 乙 约哪一种", self.all(self.say("好友列表 乙 约会")))
        terms.store({"约会": "密会"})                                       # 改了叫法：按钮和指令一起变，原来的词照样认
        try:
            self.assertEqual(card()["密会"], ("好友列表 乙 密会", True))
            self.assertIn("和 乙 约哪一种", self.all(self.say("好友列表 乙 密会")))
            self.assertIn("和 乙 约哪一种", self.all(self.say("好友列表 乙 约会")))
        finally:
            terms.reset()
        self.assertEqual(datekinds.save([row(x["name"], use=0, id=x["id"]) for x in datekinds.items()], base={"use": 0, "days": ""}), "")
        self.assertFalse([k for k in card() if "约会" in k])
        self.assertIn("现在没有可以用的", contacts.date_card(me, you)[0])

    def test_launch_and_shown(self):
        out = self.all(self.say("秘密约会 乙 咖啡厅 2000-2100"))
        self.assertIn("秘密约会已发起", out)
        self.assertIn("甲 向你发起了秘密约会", out)
        self.assertIn("结束秘密约会", out)
        r = self.last()
        self.assertEqual((r["kind"], r["sub"], r["sub_id"]), ("约会", "秘密约会", self.secret))
        self.assertEqual(overview.timeline_days(self.ids["甲"])[0]["items"][0]["kind"], "秘密约会")
        self.say("约会 丙 花园 1400-1500")
        self.assertEqual((self.last()["sub"], self.last()["sub_id"]), ("", 0))
        self.say(f"结束秘密约会 R{r['id']}")
        self.assertEqual(rooms.get(r["id"])["status"], "ended")

    def test_usage_and_card_keep_the_name(self):
        self.assertIn("用法：秘密约会 对方", self.say("秘密约会 1400-1500")[0])
        self.assertIn("秘密约会 对方 地点 时间", formats.template("秘密约会")[1])
        self.assertIn("结束秘密约会", formats.template("秘密约会")[1])
        self.assertIn("还可以用：秘密约会、公开约会", formats.template("约会")[1])
        self.assertEqual(formats.fill("秘密约会"), "秘密约会 ")
        self.assertIn("秘密约会 对方 地点 时间", self.all(self.say("秘密约会")))

    def test_no_leak_to_others(self):
        self.say("秘密约会 乙 咖啡厅 2000-2100")
        out = self.all(self.say("公开约会 乙 花园 2030-2130", member="M2", group="P2"))
        mine = next(x for x in out.split("\n") if "这个时间约不了" in x)       # 发给丙看的
        self.assertNotIn("约会", mine)
        self.assertNotIn("秘密", mine)
        out = self.all(self.say("公开约会 丙 花园 2030-2130"))         # 自己撞自己的：写清楚是哪场
        self.assertIn("已经有安排（秘密约会）", out)

    def test_shared_limit(self):
        set_config("limit_约会", "1")
        self.say("秘密约会 乙 咖啡厅 2000-2100")
        self.assertIn("次数用完", self.all(self.say("约会 乙 花园 1400-1500")))

    def test_disable_and_days(self):
        self.say("秘密约会 乙 咖啡厅 2000-2100")
        rid = self.last()["id"]
        self.assertEqual(datekinds.save([row("秘密约会", use=0, id=self.secret), row("公开约会", days="D2-3", id=self.open)]), "")
        out = self.say("秘密约会 丙 花园 1400-1500")[0]
        self.assertIn("现在停用了", out)
        self.assertIn("可以用：约会", out)
        self.assertIn("开放的日子：D2-D3", self.say("公开约会 丙 花园 1400-1500")[0])
        self.assertEqual(self.last()["id"], rid)
        ok, why, _ = rooms.create("约会", self.ids["甲"], [self.ids["丙"]], "1400-1500", "花园", sub=self.secret)     # 不走群指令（小手机）也拦
        self.assertFalse(ok)
        self.assertIn("停用", why)
        set_config("game_day", "2")
        self.assertIn("公开约会已发起", self.all(self.say("公开约会 丙 花园 1400-1500")))
        self.say(f"结束秘密约会 R{rid}")                                # 停用不影响已经约好的
        self.assertEqual(rooms.get(rid)["status"], "ended")

    def test_default_can_pause_but_not_delete(self):
        self.assertEqual(datekinds.save(base={"use": 0, "days": ""}), "")
        self.assertIn("停用", self.say("约会 乙 花园 1400-1500")[0])
        self.assertIn("公开约会已发起", self.all(self.say("公开约会 乙 花园 1400-1500")))
        self.assertEqual(datekinds.save(base={"use": 1, "days": ""}, delete=0), "")
        self.assertEqual(datekinds.open_names()[0], "约会")
        self.assertIn("约会已发起", self.all(self.say("约会 乙 花园 1600-1700")))

    def test_delete_guard(self):
        self.say("秘密约会 乙 咖啡厅 2000-2100")
        r = self.last()
        self.assertIn("还有 1 场没结束", datekinds.save(delete=self.secret))           # 页面上没看到有没结束的：先拦
        self.assertTrue(datekinds.get(self.secret))
        self.assertEqual(datekinds.save(delete=self.secret, seen=1), "")
        self.assertIsNone(datekinds.get(self.secret))
        self.assertEqual(terms.room_kind(rooms.get(r["id"])), "秘密约会")
        self.assertIn("已经停用了", self.say("秘密约会 丙 花园 1400-1500")[0])
        self.assertEqual(overview.timeline_days(self.ids["乙"])[0]["items"][0]["kind"], "秘密约会")
        self.say(f"结束秘密约会 R{r['id']}")
        self.assertEqual(rooms.get(r["id"])["status"], "ended")
        self.assertEqual(datekinds.save([row("秘密约会")]), "")                       # 加回来还是原来那个
        self.assertEqual(datekinds.items()[-1]["id"], self.secret)

    def test_rename_keeps_old_rooms(self):
        self.say("秘密约会 乙 咖啡厅 2000-2100")
        rid = self.last()["id"]
        self.assertEqual(datekinds.save([row("地下约会", id=self.secret)]), "")
        self.assertEqual(rooms.get(rid)["sub"], "秘密约会")
        self.assertIn("已经停用了", self.say("秘密约会 丙 花园 1400-1500")[0])
        self.assertIn("地下约会已发起", self.all(self.say("地下约会 丙 花园 1400-1500")))
        self.assertEqual(terms.to_base("结束秘密约会"), "结束约会")

    def test_stale_page_does_not_undo(self):
        self.assertEqual(datekinds.save([row("夜谈")]), "")
        self.assertEqual(datekinds.save([row("公开约会", id=self.open)]), "")          # 旧页面上没有「夜谈」：不能冲掉
        self.assertIn("夜谈", datekinds.names())
        datekinds.save(delete=self.open)
        self.assertEqual(datekinds.save([row("公开约会", id=self.open)]), "")          # 旧页面上还有刚删掉的：不能变回来
        self.assertIsNone(datekinds.get(self.open))

    def test_counts_apart(self):
        set_config("announce_frequency", "1")
        for k in milestone.KIND_KEYS:
            set_config(milestone.switch_key(k), "1")
        milestone.reset()
        self.assertEqual(milestone.bump("约会", sub=self.secret), "")                   # 关了播报：照数不发
        self.assertIn("【第1次公开约会记录】", milestone.bump("约会", sub=self.open))
        self.assertIn("【第1次约会记录】", milestone.bump("约会"))
        self.assertEqual(milestone.counts()[f"约会#{self.secret}"], 1)
        milestone.switches_all_on()                                                    # 进 D0 自动全开：关掉的小类还是关着
        self.assertFalse(milestone.announce_on(f"约会#{self.secret}"))
        milestone.reset()
        self.say("秘密约会 乙 咖啡厅 2000-2100")
        self.say("公开约会 乙 花园 1400-1500")
        self.say("约会 乙 花园 1000-1100")
        real = milestone.real_today()
        self.assertEqual((real["约会"], real[f"约会#{self.secret}"], real[f"约会#{self.open}"]), (1, 1, 1))
        text = milestone.digest_text()
        self.assertIn("💫 约会 1", text)
        self.assertIn("💫 公开约会 1", text)
        self.assertNotIn("秘密", text)

    def test_all_room_commands(self):
        for cmd in ("拒绝秘密约会", "取消秘密约会", "结束秘密约会"):
            self.say("秘密约会 乙 咖啡厅 2000-2100")
            rid = self.last()["id"]
            datekinds.save([row("秘密约会", use=0, id=self.secret)])           # 停用了照样能结束、拒绝
            self.say(f"{cmd} R{rid}")
            self.assertNotEqual(rooms.get(rid)["status"], "open", cmd)
            datekinds.save([row("秘密约会", id=self.secret)])

    def test_overdue_reminder_says_the_name(self):
        from changri.core import overdue
        it = {"room_id": 1, "kind": "约会", "sub": "秘密约会", "others": ["乙"], "hours": 5}
        self.assertIn("R1 秘密约会", overdue.text_for([it]))
        self.assertIn("R1 约会", overdue.text_for([{**it, "sub": ""}]))

    def test_season_end(self):
        self.say("秘密约会 乙 咖啡厅 2000-2100")
        self.say(f"结束秘密约会 R{self.last()['id']}")
        sid = season.running()["id"]
        seasonarchive.snapshot(sid)
        season.wipe()
        self.assertEqual(datekinds.names(), [])
        self.assertEqual(datekinds.open_names(), ["约会"])
        self.assertEqual(seasonarchive.get(sid)["rooms"][0]["kind_name"], "秘密约会")

    def test_with_renamed_base(self):
        self.assertEqual(terms.save({"约会": "密会"}), "")
        try:
            self.assertEqual(terms.tr("秘密约会、约会"), "秘密约会、密会")
            self.assertIn("密会已发起", self.all(self.say("密会 乙 花园 1000-1100")))
            self.assertIn("秘密约会已发起", self.all(self.say("秘密约会 乙 咖啡厅 2000-2100")))
            self.assertTrue(terms.save({"电话": "公开约会"}))                             # 跟小类重名
        finally:
            terms.reset()


class Names(Base):
    def test_bad_names(self):
        for bad in ("电话", "约会", "私约", "短信约", "时间线", "a b", "R12", "约", "太长太长太长了", "约会1", "公开约会2", "约会R", "夜d", "甲甲甲甲甲甲甲", "公开约会"):
            self.assertTrue(datekinds.save([row(bad)]), bad)
        roles.create_role("小满", "B1", "G9", "M9")
        self.assertIn("角色", datekinds.save([row("小满")]))
        self.assertEqual(len(datekinds.items()), 2)

    def test_time_written_right_after(self):
        """时间连着写也认得对；叫「约会1」会把「约会1400-1500」认错，所以不让起。"""
        self.assertEqual(datekinds.match("约会1400-1500 花园 乙"), (0, ""))
        self.assertEqual(datekinds.match("公开约会1400-1500 花园 乙"), (self.open, ""))
        self.assertIn("公开约会 乙 花园 1400-1500", self.say("公开约会1400-1500 花园 乙")[0])      # 时间写在前面：不照办，教排好的写法，小类的名字还在
        self.say("公开约会 乙 花园1400-1500")
        self.assertEqual((self.last()["sub"], self.last()["start_hm"]), ("公开约会", "14:00"))
        self.assertTrue(terms.save({"电话": "电话2"}))
        set_config("term_电话", "传音2")                                   # 以前就这么起的：不拦着管理员改别的
        terms.forget()
        self.assertEqual(datekinds.save([row("夜谈")]), "")
        self.assertTrue(terms.save({"约会": "密会2"}))
        terms.reset()

    def test_later_role_does_not_block_other_changes(self):
        roles.create_role("公开约会", "B1", "G9", "M9")
        self.assertEqual(datekinds.save([row("公开约会", use=0, id=self.open)]), "")

    def test_days(self):
        for text, want in (("", ""), ("1-2", "1-2"), ("D1、D3-5", "1、3-5"), ("第1天，第2天", "1、2"), ("2 - 1", "1-2"), ("每天", "")):
            self.assertEqual(datekinds.parse_days(text), (want, ""), text)
        self.assertTrue(datekinds.parse_days("明天")[1])
        self.assertTrue(datekinds.day_ok("1、3-5", 4))
        self.assertFalse(datekinds.day_ok("1、3-5", 2))

    def test_broken_value_is_harmless(self):
        for bad in ("{", "[]", '{"items": 3, "base": 1}', '{"items": [{"id": "x"}, {"id": 5, "name": "夜谈"}], "next": "a"}'):
            set_config(datekinds.KEYS["约会"], bad)
            datekinds.forget()
            self.assertEqual(datekinds.closed(0), "")
        self.assertEqual(datekinds.state()["next"], 6)


class Page(Base):
    def setUp(self):
        super().setUp()
        from changri.admin import create_app
        from changri.core import webusers
        if not webusers.count():
            webusers.create_user("boss", "longenough1", "owner")
        self.c = create_app().test_client()
        self.post("/login", {"username": "boss", "password": "longenough1"}, "/login")

    def post(self, url, data, page="/terms"):
        tok = re.search(r'name="_csrf" value="([^"]+)"', self.c.get(page).get_data(as_text=True)).group(1)
        return self.c.post(url, data={**data, "_csrf": tok}, follow_redirects=True).get_data(as_text=True)

    def form(self, **more):
        return {"base_row": "1", "base_on": "1", "base_use": "1", "sub": [str(self.secret), str(self.open)],
                f"sub_name_{self.secret}": "秘密约会", f"sub_use_{self.secret}": "1",
                f"sub_name_{self.open}": "公开约会", f"sub_use_{self.open}": "1", f"sub_on_{self.open}": "1", **more}

    def test_page(self):
        html = self.c.get("/terms").get_data(as_text=True)
        self.assertIn("约会（默认）", html)
        self.assertIn("不能删", html)
        d = self.form(sub_name_new1="夜谈", sub_use_new1="1", sub_days_new1="1-2")
        d["sub"] = d["sub"] + ["new1"]
        self.assertIn("叫法已保存", self.post("/terms", d))
        self.assertEqual(datekinds.items()[-1]["days"], "1-2")
        html = self.post("/terms", {**self.form(), "约会": "公开约会"})
        self.assertIn("没有保存", html)
        self.assertEqual(terms.custom(), {})
        self.assertIn("叫法已保存", self.post("/terms", {"电话": "传音"}))             # 更新前开着的旧页面：小类不动
        self.assertEqual(len(datekinds.items()), 3)
        terms.reset()

    def test_delete(self):
        self.say("秘密约会 乙 咖啡厅 2000-2100")
        self.assertIn("还有 1 场没结束", self.post("/terms", self.form(sub_del=str(self.secret))))
        self.assertTrue(datekinds.get(self.secret))
        self.assertIn("叫法已保存", self.post("/terms", self.form(sub_del=str(self.secret), **{f"sub_seen_{self.secret}": "1"})))
        self.assertIsNone(datekinds.get(self.secret))
        self.assertIn("叫法已保存", self.post("/terms", {**self.form(), "sub_del": "0"}))        # 硬要删默认的约会：什么都不会发生
        self.assertEqual(datekinds.open_names()[0], "约会")

    def test_old_page_does_not_turn_announce_off(self):
        """筹备期开着这页，进 D0 播报自动打开了，再点保存：不能又关回去。"""
        k = milestone.switch_key("约会")
        d = {x: v for x, v in self.form(base_on_was="0").items() if x != "base_on"}
        set_config(k, "1")
        self.post("/terms", d)
        self.assertTrue(milestone.announce_on("约会"))
        self.post("/terms", {**d, "base_on_was": "1"})                         # 真的动过才存
        self.assertFalse(milestone.announce_on("约会"))
        set_config(k, "1")

    def test_mobile_admin(self):
        rows = [r for g in self.c.get("/m/page/settings/base").get_json()["groups"] for r in g.get("rows", [])]
        names = [r["t"] for r in rows]
        i = next(n for n, r in enumerate(rows) if (r.get("arg") or {}).get("key") == "announce_on_date")
        self.assertEqual(names[i + 1:i + 3], ["秘密约会", "公开约会"])
        self.assertFalse(rows[i + 1]["sw"])
        from changri.features.mapp import pages
        f = pages.field(f"date_sub_on_{self.secret}")
        pages.store(f["key"], pages.check(f, "1")[0])
        self.assertEqual(datekinds.get(self.secret)["on"], 1)
        self.assertIsNone(pages.field("date_sub_on_99"))

    def test_settings_grid(self):
        html = self.c.get("/extensions").get_data(as_text=True)
        self.assertIn(f'name="date_sub_on_{self.secret}"', html)
        self.post("/settings/基础", {f"date_sub_on_{self.secret}": "1"}, "/extensions")
        self.assertEqual(datekinds.get(self.secret)["on"], 1)
        self.assertIn("秘密约会", self.c.get("/record-counts").get_data(as_text=True))


class Upgrade(unittest.TestCase):
    def test_mid_season_update_keeps_everything(self):
        """季跑到一半、有没结束的约会时更新：老数据一格不变，新加的两列是空的。"""
        from changri.storage import migrate as M
        d = Path(tempfile.mkdtemp())
        old = d / "mig"
        old.mkdir()
        for n, p in M.available():
            if n <= 50:
                shutil.copy(p, old / p.name)
        path = d / "changri.db"
        conn = sqlite3.connect(path)
        for n, p in M.available(old):
            M._apply(conn, n, p)
        conn.execute("INSERT INTO seasons(name,start_date,end_date,status) VALUES('甲季','2026-12-01','2026-12-30','running')")
        conn.execute("INSERT INTO config(key,value) VALUES('record_counts','{\"约会\": 7}')")
        for i, st in enumerate(("ended", "open", "cancelled"), 1):
            conn.execute("INSERT INTO rooms(kind,creator_id,day,start_hm,end_hm,place,status,dkey,created_ts) VALUES('约会',1,3,'14:00','15:00','花园',?,'S1D3.0',?)", (st, i))
            conn.execute("INSERT INTO room_lines(room_id,ts,name,text,is_rp,chars) VALUES(?,1,'甲','甲：你好',1,2)", (i,))
        conn.commit()
        dump = lambda c: {t: c.execute(f"SELECT * FROM {t}").fetchall() for (t,) in c.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}     # noqa: E731
        before = dump(conn)
        conn.close()
        self.assertEqual(M.migrate(path), M.latest())
        conn = sqlite3.connect(path)
        after = dump(conn)
        conn.close()
        self.assertEqual([r[-2:] for r in after["rooms"]], [("", 0)] * 3)
        after["rooms"] = [r[:-2] for r in after["rooms"]]
        self.assertEqual([r[-1] for r in after["room_lines"]], [0] * 3)            # 万能 NPC 那一列：老发言都不是
        after["room_lines"] = [r[:-1] for r in after["room_lines"]]
        self.assertEqual(before, {t: after[t] for t in before})


if __name__ == "__main__":
    unittest.main()
