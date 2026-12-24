"""房间类型的叫法（core/terms.py）：改一个词，指令和显示一起变；默认词一直能用；收尾回到默认。"""
import ast
import asyncio
import os
import re
import tempfile
import unittest
import unittest.mock
from pathlib import Path
from unittest.mock import MagicMock

os.environ["CHANGRI_DB_PATH"] = os.path.join(tempfile.mkdtemp(), "t.db")
import nonebot  # noqa: E402

nonebot.init(command_start={"/", ".", "。", ""}, log_level="ERROR")
from changri.core import autoreply, datepick, db, formats, godmode, qqpool, roomlog, season, seasonarchive, terms  # noqa: E402

db.init_db()
SRC = Path(terms.__file__).resolve().parents[1]


class Base(unittest.TestCase):
    def setUp(self):
        terms.reset()
        self.assertEqual(terms.save({"约会": "密会"}), "")

    def tearDown(self):
        terms.reset()


class Words(Base):
    def test_tr(self):
        self.assertEqual(terms.tr("结束约会 / 私约 / 电话"), "结束密会 / 密会 / 电话")
        terms.save({"电话": "传音"})
        self.assertEqual(terms.tr("前置电话、电话"), "前置电话、传音")
        terms.save({"微信": "飞鸽"})
        self.assertEqual(terms.tr("微信名 微信"), "微信名 飞鸽")

    def test_not_twice(self):
        self.assertEqual(terms.save({"约会": "深夜约会"}), "")
        self.assertEqual(terms.tr(terms.tr("约会")), "深夜约会")

    def test_to_base(self):
        for new, old in (("密会 1400 a b", "约会 1400 a b"), ("/密会 1", "/约会 1"), ("结束密会", "结束约会"), ("结束密会R12", "结束约会R12"), ("密会1400-1500 a b", "约会1400-1500 a b"), ("密会D2 1", "约会D2 1"), ("密会乙", "密会乙"),
                         ("拒绝密会 R1", "拒绝约会 R1"), ("密会真好玩", "密会真好玩"), ("约会 1", "约会 1")):
            self.assertEqual(terms.to_base(new), old)

    def test_validate(self):
        for bad in ("电话", "短信", "时间线", "a b", "R12", "123", "太长太长太长了", "{x}", "私约", "约", "结束"):
            self.assertTrue(terms.save({"约会": bad}), bad)
        self.assertEqual(terms.custom(), {"约会": "密会"})
        self.assertTrue(terms.save({"电话": "密会"}))
        from changri.core import roles
        self.assertTrue(roles.create_role("小满", "B1", "G9", "M9")[0])
        self.assertTrue(terms.save({"约会": "小满"}))
        ok, _ = autoreply.save_rule({"words": "幽会", "mode": "exact", "replies": "嗯", "who": "all", "send": "random", "place": "all", "enabled": 1})
        if ok:
            self.assertTrue(terms.save({"约会": "幽会"}))
        self.assertEqual(terms.save({"约会": ""}), "")
        self.assertEqual(terms.custom(), {})

    def test_shown(self):
        self.assertIn("密会 对方 地点 时间", formats.template("密会")[1])
        self.assertEqual(formats.template("约会"), formats.template("密会"))
        self.assertEqual(formats.fill("密会"), "密会 ")
        self.assertIn("密会", formats.available())
        self.assertTrue(datepick.fill_for("约会", "张三").startswith("密会 "))
        self.assertIn("密会", godmode.feature_name("约会"))
        self.assertTrue(qqpool.room_name({"id": 1, "kind": "约会"}, ["甲"]).startswith("密会"))

    def test_item_desc(self):
        """自带道具的说明跟着换；管理员自己写的不动。"""
        from changri.core import specials
        self.assertIn("密会", specials.shown_desc(specials.SPECIALS[0][2]))
        self.assertEqual(specials.shown_desc("约会用的花"), "约会用的花")

    def test_room_cmd_not_recorded(self):
        self.assertTrue(roomlog._is_cmd("结束密会"))
        self.assertTrue(roomlog._is_cmd("@卡拉 结束密会 R1"))
        self.assertFalse(roomlog._is_cmd("我们的密会结束了"))

    def test_command_list_matches_code(self):
        """COMMANDS 里的指令代码里都有；代码里带类型词的指令 COMMANDS 里也都有。"""
        from changri.core import extensions
        real = extensions.reserved_commands()
        mine = {c for v in terms.COMMANDS.values() for c in v}
        self.assertEqual(mine - real, set())
        pat = re.compile("|".join(terms.WORDS))
        self.assertEqual({c for c in real if pat.search(c) and "前置电话" not in c} - mine, set())


class AdminStays(Base):
    def test_admin_uses_default_words(self):
        """后台（设置、手册、菜单）只显示默认词，改叫法只影响玩家看到的（作者定）。"""
        from changri.admin.common import SECTIONS, field_view
        for k, (label, default) in dict(SECTIONS)["约会房间"].items():
            f = field_view(k, label, default, default)
            self.assertNotIn("密会", f["label"] + f["hint"])
        self.assertEqual(godmode.shown_features()["约会"], "约会")
        for t in (SRC / "admin" / "templates").glob("*.html"):
            if t.name != "_rooms_block.html":                    # 里面有一句填好要发给玩家的话
                self.assertNotIn("tr(", re.sub(r"\w+tr\(|[.]tr\(", "", t.read_text(encoding="utf-8")).replace("querySelector('tr(", ""), t.name)


class Announce(Base):
    def test_announcements(self):
        """发到公告群、戏群的：第 N 次记录、定时汇总、换天汇总、心愿播报。"""
        from changri.core import milestone, wishes
        self.assertEqual(terms.save({"电话": "传音", "心愿": "花笺"}), "")
        db.set_config("announce_frequency", "1")
        self.assertIn("密会记录", milestone.bump("约会"))
        self.assertIn("传音记录", milestone.bump("电话"))
        w = {"id": 1, "poster_id": 0, "start_hm": "14:00", "end_hm": "15:00", "place": "花园", "content": "想约会", "sign": "", "bounty": "", "created_ts": 1}
        texts = [milestone.digest_text(), season.day_summary_line()]
        for t in texts:
            self.assertIn("密会", t)
            self.assertIn("传音", t)
            self.assertIsNone(re.search("约会|电话", t), t)
        with unittest.mock.patch.object(wishes, "label", lambda w: "♀"):
            t = wishes.block(w) if not hasattr(wishes, "broadcast_text") else wishes.broadcast_text(w)
        self.assertIn("花笺", t)
        self.assertIn("想约会", t)                 # 玩家自己写的字不动


class Season(Base):
    def test_wipe_resets_and_archive_keeps(self):
        with db.get_conn() as c:
            c.execute("DELETE FROM roles")
            sid = c.execute("INSERT INTO seasons(name, start_date, end_date, status) VALUES('一','2026-01-01','2026-01-02','ended')").lastrowid
            c.execute("INSERT INTO rooms(kind, creator_id, start_hm, end_hm, place, status, dkey, created_ts) VALUES('约会',0,'14:00','15:00','','ended','',1)")
        seasonarchive.snapshot(sid)
        season.wipe()
        self.assertEqual(terms.custom(), {})
        room = seasonarchive.get(sid)["rooms"][0]
        self.assertEqual((room["kind"], room["kind_name"]), ("约会", "密会"))
        self.assertIn("密会", seasonarchive.room_text("一", room))


class Bots(unittest.TestCase):
    def setUp(self):
        d = Path(tempfile.mkdtemp())
        self.saved = (db.DB_PATH, db.BOTS_DIR, db.LEGACY_SINGLE, set(db._inited))
        db.DB_PATH, db.BOTS_DIR, db.LEGACY_SINGLE = d / "changri.db", d / "bots", False
        db._inited.clear()
        db.forget_bots()
        terms.forget()
        db.init_db()

    def tearDown(self):
        db.DB_PATH, db.BOTS_DIR, db.LEGACY_SINGLE = self.saved[:3]
        db._inited.clear()
        db._inited.update(self.saved[3])
        db.forget_bots()
        terms.forget()

    def test_each_bot_own(self):
        with db.use_bot("1900000001"):
            db.init_db()
            self.assertEqual(terms.save({"约会": "密会"}), "")
            self.assertEqual(terms.tr("约会"), "密会")
        with db.use_bot("1900000002"):
            db.init_db()
            self.assertEqual(terms.tr("约会"), "约会")
            self.assertEqual(terms.to_base("密会 1"), "密会 1")


class Matching(Base):
    def test_nonebot(self):
        from nonebot import on_command, on_message
        from nonebot.adapters import Event
        from nonebot.adapters.qq import Message
        from nonebot.message import handle_event
        from nonebot.params import CommandArg
        terms.install()
        hits = []

        class Ev(Event):
            message: Message
            def get_type(self): return "message"
            def get_event_name(self): return "x"
            def get_event_description(self): return "x"
            def get_message(self): return self.message
            def get_user_id(self): return "u"
            def get_session_id(self): return "s"
            def is_tome(self): return True

        cmd, raw = on_command("约会", priority=10, block=True), on_message(priority=1, block=False)

        @cmd.handle()
        async def _(a=CommandArg()):
            hits.append(str(a))

        @raw.handle()
        async def _(event: Event):
            hits.append("原文 " + str(event.get_message()))

        def say(t):
            hits.clear()
            bot = MagicMock(); bot.type = "QQ"; bot.self_id = "1"
            asyncio.run(handle_event(bot, Ev(message=Message(t))))
            return list(hits)
        self.assertEqual(say("密会 1400 甲"), ["原文 密会 1400 甲", "1400 甲"])
        self.assertEqual(say("/约会 1400 甲"), ["原文 /约会 1400 甲", "1400 甲"])
        self.assertEqual(say("密会真好玩"), ["原文 密会真好玩"])


# 群里、小手机里的文案不许写死类型词：要么 tr(...)，要么整句是在别处过 tr 的常量。新加的文案忘了换，这里会报出来。
# 整个文件不查的：词表、说明书（页面上统一过 tr）、前置电话、跟房间类型无关的
SKIP = {"core/terms.py", "core/dicefun.py", "core/madness_tables.py", "core/extensions.py", "core/precall.py", "core/profiles.py",
        "core/render/forward_image.py", "features/modhelp/guide.py", "features/manual/admin.py", "admin/common.py",
        "features/precall/phone.py", "core/phoneunread.py", "core/phoneview.py"}


class NoHardcoded(unittest.TestCase):
    def test_functions(self):
        """函数里带类型词的句子（不是单独一个词、不是 SQL、不是设置键）都要过 tr。"""
        bad = []
        for f in sorted(SRC.rglob("*.py")):
            rel = f.relative_to(SRC).as_posix()
            if rel in SKIP or rel.startswith("admin/") or rel.endswith("/admin.py"):      # 后台一律用默认词
                continue
            tree = ast.parse(f.read_text(encoding="utf-8"))
            ok = set()
            for n in ast.walk(tree):
                if isinstance(n, ast.Call) and getattr(n.func, "id", getattr(n.func, "attr", "")) in ("tr", "_cmd", "get_int", "get_config", "_gate", "warning", "fullmatch"):
                    ok |= {id(x) for x in ast.walk(n)}
                if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.body and isinstance(n.body[0], ast.Expr):
                    ok.add(id(n.body[0].value))
            for fn in ast.walk(tree):
                if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    continue
                for n in ast.walk(fn):
                    if isinstance(n, ast.Constant) and isinstance(n.value, str) and id(n) not in ok:
                        v = n.value
                        if v in terms.WORDS or re.search(r"SELECT|WHERE|kind *(=|!=|IN|NOT IN)|^limit_|^约会,心愿$|^约会#$|私约 约会|^[看挂摘]心愿$|^微信（QQ 群）$|前置电话 滑卡|挂心愿 摘心愿 悬赏|小满", v):
                            continue
                        if any(m[1] for m in terms._PAT.finditer(v)):
                            bad.append(f"{rel}:{n.lineno} {v[:50]}")
        self.assertEqual(sorted(set(bad)), [])


if __name__ == "__main__":
    unittest.main()
