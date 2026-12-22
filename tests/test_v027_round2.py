"""0.23.27 第二轮找出来的显示和文字问题：跨年档期、结束后没回复、撤回心动信、没有天数的场次、帮助里的叫法、海报时间段、后台发言重复。"""
import os
import re
import tempfile
import unittest
import unittest.mock
from pathlib import Path

os.environ.setdefault("CHANGRI_DB_PATH", str(Path(tempfile.mkdtemp()) / "e.db"))
os.environ.setdefault("ADMIN_PASSWORD", "")

from tests import test_play_e2e as e2e  # noqa: E402
from changri.core import extensions, godmode, lovemail, roles, rooms, season  # noqa: E402
from changri.core.db import get_conn, set_config  # noqa: E402
from changri.core.render import season_poster  # noqa: E402

SRC = Path(__file__).resolve().parents[1] / "src/changri"


class RangeYear(unittest.TestCase):
    def test_book_picks_next_one_not_over(self):
        self.assertEqual(season.parse_range("0101-0110", "2026-12-22"), ("2027-01-01", "2027-01-10"))
        self.assertEqual(season.parse_range("1220-1225", "2026-12-22"), ("2026-12-20", "2026-12-25"))
        self.assertEqual(season.parse_range("1228-0110", "2027-01-03"), ("2026-12-28", "2027-01-10"))
        self.assertIsNone(season.parse_range("0230-0301", "2026-12-22"))
        self.assertEqual(season.parse_range("0229-0301", "2028-01-01"), ("2028-02-29", "2028-03-01"))

    def test_reschedule_stays_near_running_season(self):
        self.assertEqual(season.parse_range("1228-0115", "2027-01-20", near="2026-12-28"), ("2026-12-28", "2027-01-15"))
        self.assertEqual(season.parse_range("0101-0110", "2026-12-22", near="2026-12-20"), ("2027-01-01", "2027-01-10"))


class Base(e2e.PlayE2E):
    """借 PlayE2E 的场景，它自己的用例不在这里重跑。"""


for _n in [n for n in dir(e2e.PlayE2E) if n.startswith("test_")]:
    setattr(Base, _n, None)


class Groups(Base):
    def setUp(self):
        super().setUp()
        self.add_pool(2)
        self.me, self.you = roles.get_role_by_name("甲"), roles.get_role_by_name("乙")

    def _room(self, day=1, status="open"):
        rid, why = 0, ""
        with get_conn() as c:
            g = c.execute("SELECT id FROM pool_groups WHERE state='free' LIMIT 1").fetchone()
            rid = c.execute("INSERT INTO rooms(kind, day, start_hm, end_hm, place, status, pool_id, created_ts) VALUES('约会',?,?,?,'',?,?,1)",
                            (day, "10:00" if day else "", "11:00" if day else "", status, g["id"])).lastrowid
            c.execute("UPDATE pool_groups SET state='occupied', room_id=? WHERE id=?", (rid, g["id"]))
            c.execute("INSERT INTO room_members(room_id, role_id) VALUES(?,?)", (rid, self.me["id"]))
        return rid

    def test_end_from_own_group_replies(self):
        rid = self._room()
        out = self.say(f"结束约会 R{rid}")
        self.assertEqual(rooms.get(rid)["status"], "ended")
        self.assertTrue(any(f"R{rid}" in o and "已经结束了" in o and not o.startswith("[") for o in out), out)

    def test_end_inside_room_group_no_extra(self):
        rid = self._room()
        gid = rooms.group_info(rooms.get(rid))[1]
        out = self.say("结束约会", group=gid)
        self.assertEqual(rooms.get(rid)["status"], "ended")
        self.assertFalse(any("已经在那个群里" in o for o in out), out)

    def test_alone_has_no_dangling_with(self):
        self._room()
        out = "\n".join(self.say("时间线"))
        self.assertIn("进行中", out)
        self.assertNotIn("与 （", out)

    def test_no_day_is_not_none(self):
        from changri.plugins.play.timeline import _when
        rid = self._room(day=None)
        self.assertEqual(_when(rooms.get(rid)), "不占时间线")
        ok, msg = godmode.delete_slot(self.me["id"], rid)
        self.assertTrue(ok)
        self.assertNotIn("None", msg)
        self.assertIn(f"R{rid}", msg)

    def test_help_button_words_are_commands(self):
        extensions.load_all()
        for ext in ("relations", "forum"):
            set_config(f"ext:{ext}", "1")
        for word in ("看公知", "看关系线", "看帖子"):
            out = "\n".join(self.say(word))
            self.assertTrue(out, word)
            self.assertNotIn("没有这个帖子", out)

    def test_revoke_without_number(self):
        extensions.load_all()
        set_config("ext:lovemail", "1")
        with get_conn() as c:
            c.execute("DELETE FROM lovemails")
        self.assertIn("没有还没派送", "\n".join(self.say("撤回心动信")))
        for text in ("第一封", "第二封"):
            with get_conn() as c:
                c.execute("INSERT INTO lovemails(from_role_id, to_role_id, signature, content, day, status, created_ts) VALUES(?,?,'匿名',?,?,'pool',1)",
                          (self.me["id"], self.you["id"], text, lovemail.post_key()))
        out = "\n".join(self.say("撤回心动信"))
        self.assertIn("1. 给「乙」：第一封", out)
        self.assertEqual(len(lovemail.my_pool(self.me["id"])), 2)          # 有两封时只列出来，不替人撤
        self.say("撤回心动信 1")
        self.assertIn("撤回了", "\n".join(self.say("撤回心动信")))           # 只剩一封直接撤
        self.assertEqual(lovemail.my_pool(self.me["id"]), [])

    def test_status_has_no_file_names(self):
        out = "\n".join(self.say("季度状态", member="ADMIN", group="ADM"))
        self.assertIn("机器人的时钟", out)
        self.assertNotIn("toml", out)


class Shown(unittest.TestCase):
    def test_poster_slot_not_cut(self):
        for sid in season_poster.SKINS:
            seen = []
            real = season_poster._Painter.put

            def put(p, s, x, y, size, color, *a, **k):
                if s == season_poster.SAMPLE["peak_slot"]:
                    seen.append(season_poster.fit(season_poster._font(size, False, "serif"), s, k["width"]))
                return real(p, s, x, y, size, color, *a, **k)
            with unittest.mock.patch.object(season_poster._Painter, "put", put):
                season_poster.render(season_poster.SAMPLE, sid)
            self.assertTrue(seen, sid)
            self.assertEqual(set(seen), {season_poster.SAMPLE["peak_slot"]}, sid)

    def test_nothing_before_extends(self):
        """写在 extends 前面的内容会被直接印到页面最上面（复盘页发言出现两遍就是这样来的）。"""
        for f in [*SRC.glob("admin/templates/*.html"), *SRC.glob("phone/templates/*.html")]:
            s = f.read_text(encoding="utf-8")
            if m := re.search(r"{%-?\s*extends", s):
                head = re.sub(r"{#.*?#}|{%.*?%}", "", s[:m.start()], flags=re.S)
                self.assertEqual(head.strip(), "", f.name)


if __name__ == "__main__":
    unittest.main()
