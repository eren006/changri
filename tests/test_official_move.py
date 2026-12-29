import os
import re
import sqlite3
from contextlib import closing
import shutil
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

os.environ["QQ_BOTS"] = "[]"
from changri.core import (
    db,
    botconf,
    roles,
    season,
    seasonstore,
    admins,
    messaging,
    seasonroute,
    official_move as move,
)

OLD, NEW = "111111", "222222"


class Move(unittest.TestCase):
    def setUp(self):
        from changri.core import official_check
        self.enterContext(patch.object(botconf, "test_credentials", return_value={"ok": True}))
        self.enterContext(patch.object(official_check, "connected", return_value=object()))
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        settings = patch.multiple(
            db,
            DB_PATH=root / "changri.db",
            BOTS_DIR=root / "bots",
            LEGACY_SINGLE=False,
            _default_bot=None,
            _inited=set(),
        )
        settings.start()
        self.addCleanup(settings.stop)
        self.enterContext(patch.object(move, "_pending", set()))
        db.init_db()
        self.assertTrue(botconf.add_account(OLD, "a" * 20)[0])
        db.init_db()
        self.key = seasonstore.create_store()
        for n, ctx in enumerate((seasonstore.original(), seasonstore.use_store(self.key))):
            with ctx:
                name = ("春日", "海边")[n]
                season.book(name, "2026-01-01", "2026-01-20")
                self.assertTrue(season.start(name, now="2026-01-03")[0])
                self.assertTrue(
                    roles.create_role("小林", OLD, "g" + str(n), "m" + str(n), "12345" + str(n))[0]
                )
                admins.claim(admins.make_code(), OLD, "m" + str(n))
                self.assertEqual(messaging.queue_message("sms", 1, 1, "", name), 1)
                with db.get_conn() as c:
                    c.execute(
                        "INSERT INTO person_qq(member_openid,qq,created_ts) VALUES(?,?,0)",
                        ("m" + str(n), "67890" + str(n)),
                    )
        botconf.set_enabled(OLD, False)
        self.before = move.digest(db.workspace_path(OLD).parent)
        move.start(OLD, NEW, "b" * 20)
        self.ticket = move.state()["ticket"]

    def pair(self):
        for i, r in enumerate(move.state()["rows"]):
            code = move.issue(self.ticket, r["id"])
            args = [NEW, "恢复角色 " + code, "newg" + str(i), "newm" + str(i), "u" + str(i)]
            response = move.receive(*args)
            self.assertRaises(move.Stop, move.receive, *args)
            move.receive(OLD, args[1], r["gid"], r["qq"], small=True)
            self.assertRaises(move.Stop, move.review, self.ticket)
            from types import SimpleNamespace

            move.observe(OLD, SimpleNamespace(plain=response, group_id=r["gid"], user_id="333333"))
            self.assertRaises(move.Stop, move.review, self.ticket)
            move.confirm(self.ticket, r["id"], re.search(r"[0-9]{8}", response)[0])
            self.assertRaises(move.Stop, move.receive, *args)
        move.review(self.ticket, accepted=True)

    def interrupt(self):
        self.pair()
        p = move.state()
        target = db.workspace_path(NEW).parent
        move.stage(p).rename(target)
        db.forget_bots()
        db.init_db()
        move.transport([])
        self.assertEqual(move.digest(db.workspace_path(OLD).parent), self.before)
        return target

    def test_automatic_backup_and_retention(self):
        from changri.core import move_guard
        from changri.platform import backup
        vault = move_guard.folder(self.ticket)
        root = db.DB_PATH.parent
        self.assertEqual(move.digest(vault / "bots" / OLD), self.before)
        self.assertRaises(move.Stop, move_guard.remove, self.ticket, OLD)
        self.pair()
        move.finish(self.ticket, True)
        self.assertRaises(move.Stop, move_guard.remove, self.ticket, OLD)
        move.undo(self.ticket)
        for i in range(3):
            backup.make("daily", str(i), root, keep=1)
        self.assertEqual(len(list((root / "backups").iterdir())), 1)
        self.assertEqual(move.digest(vault / "bots" / OLD), self.before)
        with db.get_global_conn() as c:
            entry = move_guard.history(c)[0]
        self.assertEqual(entry["result"], "已回退")
        self.assertEqual(len(entry["reports"]), 2)
        self.assertEqual(entry["reports"][1]["counts"][0], ["玩家角色", 1, 1])
        self.assertRaises(move.Stop, move_guard.remove, self.ticket, NEW)
        move_guard.remove(self.ticket, OLD)
        self.assertFalse(vault.exists())
        self.assertEqual(move.digest(db.workspace_path(OLD).parent), self.before)
        with db.get_global_conn() as c:
            self.assertTrue(move_guard.history(c)[0]["removed"])

    def test_broken_backup_and_full_disk(self):
        from changri.core import move_guard
        self.pair()
        (move_guard.folder(self.ticket) / "bots" / OLD / "changri.db").unlink()
        self.assertRaises(move.Stop, move.finish, self.ticket, True)
        move.finish(self.ticket, False)
        with patch.object(move_guard.backup, "snapshot", side_effect=OSError()):
            self.assertRaises(OSError, move.start, OLD, NEW, "b" * 20)
        self.assertFalse(move.state())
        self.assertFalse(db.workspace_path(NEW).exists())
        self.assertEqual(move.digest(db.workspace_path(OLD).parent), self.before)

    def test_equal_counts_different_message(self):
        actual = move.rewrite

        def corrupt(conn, plan, key):
            actual(conn, plan, key)
            if key:
                conn.execute("UPDATE messages SET content='改动'")

        with patch.object(move, "rewrite", corrupt), self.assertRaisesRegex(move.Stop, "玩家资料"):
            self.pair()
        self.assertFalse(move.state().get("review"))
        self.assertEqual(move.digest(db.workspace_path(OLD).parent), self.before)

    def test_trials_pause_only_this_bot(self):
        import asyncio
        from changri.core import seasonwork, extensions
        self.pair()
        move.finish(self.ticket, True)
        self.assertTrue(botconf.add_account("333333", "c" * 20)[0])
        db.init_db()
        seen = []

        async def job():
            seen.append(db.current_bot())

        with patch.object(extensions, "module_allowed", return_value=True):
            asyncio.run(seasonwork.tick(job, (), {}))
            self.assertEqual(seen, ["333333"])
            self.assertNotIn(NEW, [b["id"] for b in botconf.qq_bots_config()])
            move.undo(self.ticket, keep=True)
            seen.clear()
            asyncio.run(seasonwork.tick(job, (), {}))
            self.assertCountEqual(seen, [NEW, NEW, "333333"])

    def test_history_owner_only_and_restore(self):
        from changri.core import move_guard
        from changri.platform import backup
        move.finish(self.ticket, False)
        cli, get, token = self.owner_client()
        move.start(OLD, NEW, "b" * 20)
        self.ticket = move.state()["ticket"]
        self.pair()
        move.finish(self.ticket, True)
        move.undo(self.ticket, keep=True)
        vault = move_guard.folder(self.ticket)
        with tempfile.TemporaryDirectory() as restored:
            backup.restore(vault, Path(restored))
            self.assertEqual(move.digest(Path(restored) / "bots" / OLD),
                             move.digest(db.workspace_path(OLD).parent))
        page = get("/bots/replace")
        for label in ("更换记录与备份", "已保留", "背包物品", "春日", "海边"):
            self.assertIn(label, page)
        form = {"_csrf": token(page), "ticket": self.ticket, "action": "remove_backup", "confirm_old": OLD}
        from changri.core import webusers
        self.assertTrue(webusers.create_user("helper", "longenough1")[0])
        helper = cli.application.test_client()
        helper.post("/login", data={"username": "helper", "password": "longenough1",
                                    "_csrf": token(helper.get("/login").get_data(as_text=True))})
        self.assertEqual(helper.get("/bots/replace").status_code, 403)
        with helper.session_transaction() as session:
            helper_token = session.setdefault("csrf", "helper-form")
        self.assertEqual(helper.post("/bots/replace", data=dict(form, _csrf=helper_token)).status_code, 403)
        self.assertTrue(vault.exists())
        self.assertEqual(cli.post("/bots/replace", data=form).status_code, 302)
        self.assertFalse(vault.exists())
        self.assertIn("这份备份已由主账号删除", get("/bots/replace"))

    def test_restart_and_small_account_during_trial(self):
        from changri.core import qqmanager
        self.pair()
        with patch.object(move, "_watching", None), patch.object(qqmanager, "start") as start, \
                patch.object(qqmanager, "stop") as stop:
            move.sync_links()
            start.assert_called_once_with(OLD, verify_only=True)
            move.finish(self.ticket, True)
            move.sync_links()
            stop.assert_called_with(OLD)
            start.reset_mock()
            move._watching = None
            move.sync_links()
            start.assert_not_called()
            move.undo(self.ticket, keep=True)
            move.sync_links()
            start.assert_called_once_with(NEW)

    def test_restart_activate(self):
        self.interrupt()
        move.finish(self.ticket, True)
        self.assertRaises(move.Stop, move.finish, self.ticket, True)
        db.init_db()
        move.undo(self.ticket)
        self.assertEqual(move.digest(db.workspace_path(OLD).parent), self.before)

    def test_restart_cancel(self):
        target = self.interrupt()
        move.finish(self.ticket, False)
        self.assertFalse(target.exists())
        move.start(OLD, NEW, "c" * 20)

    def test_restart_changed_copy(self):
        target = self.interrupt()
        (target / "new.txt").write_text("keep")
        for activate in (False, True):
            self.assertRaises(move.Stop, move.finish, self.ticket, activate)
            self.assertEqual((target / "new.txt").read_text(), "keep")
        self.assertEqual(move.digest(db.workspace_path(OLD).parent), self.before)

    def test_new_sms_in_extra(self):
        self.pair()
        move.finish(self.ticket, True)
        with db.use_bot(NEW), seasonstore.use_store(self.key):
            self.assertTrue(messaging.queue_message("sms", 1, 1, "", "第二季新短信"))
        self.assertRaises(move.Stop, move.undo, self.ticket)
        self.assertEqual(move.digest(db.workspace_path(OLD).parent), self.before)
        self.assertEqual(db.list_bot_ids(), [])
        self.assertEqual(db.list_bot_ids(False), [NEW])

    def test_auxiliary_members_and_groups(self):
        from changri.core import longterm, trpg, trpglog, paidan

        move.finish(self.ticket, False)
        with db.use_bot(OLD), seasonstore.use_store(self.key):
            gid, _ = longterm.create_group("海岛")
            longterm.bind("lt", gid)
            with db.get_conn() as c:
                c.executemany("INSERT INTO lt_members(group_id,member_openid,name,coins,created_ts) VALUES(1,?,?,?,0)",
                              [("m1", "小林", 55), ("standalone", "夏天", 91)])
                c.execute("INSERT INTO pd_clients(name,group_openid,member_openid,created_ts) VALUES('客户','client','cm',0)")
                c.execute("INSERT INTO pd_businesses(letter,name,group_openid,created_ts) VALUES('A','测试','work',0)")
                c.execute("INSERT INTO pd_orders(no,business_id,orderer_openid,deadline,created_ts) VALUES('A1',1,'buyer','2026-10-01',0)")
            db.set_config("pd_sandan_group", "orders")
            db.set_config("pd_owner_openid", "m1")
            db.set_config("dice_rule:" + OLD + "|table", "coc")
            db.set_config("link_code:test", "old")
            trpg.set_mode("table", "trpg")
            pid = trpg.player_for("actor", "table")
            trpg.set_player_name(pid, "小林")
            card, _ = trpg.new_card(pid, "角色卡")
            trpg.set_active("table", pid, card["id"])
            trpg.team_add("table", "小队", [pid])
            trpglog.toggle_observer("table", pid)
            log, _ = trpglog.new_log("table", "记录", "keeper")
            trpglog.add_line(log["id"], "actor", "小林", "say", "table 原文不变")
        cli, get, token = self.owner_client()
        before = move.digest(db.workspace_path(OLD).parent)
        move.start(OLD, NEW, "b" * 20)
        p = move.state()
        for i, r in enumerate(p["rows"]):
            cmd = "恢复身份" if r.get("personal") else "恢复角色" if r["role"] else "恢复群"
            code = move.issue(p["ticket"], r["id"])
            if r.get("personal"):
                page = get("/bots/replace")
                self.assertIn(cmd + " " + code, page)
                self.assertIn(r["where"], page)
                self.assertRaises(move.Stop, move.receive, NEW, "恢复群 " + code, "wrong", "wrong")
            ans = move.receive(NEW, cmd + " " + code, "new-" + r["group"], "new-" + (r["member"] or str(i)))
            move.confirm(p["ticket"], r["id"], re.search(r"[0-9]{8}", ans)[0])
        move.review(p["ticket"], accepted=True)
        move.finish(p["ticket"], True)
        with db.use_bot(NEW):
            for g in ("table", "lt", "client", "work", "orders"):
                self.assertEqual(seasonroute.resolve("new-" + g, "我的", [self.key]), self.key)
                self.assertIsNone(seasonroute.resolve(g, "我的", [self.key]))
            self.assertIsNone(trpg.player_for("new-actor", create=False))
            with seasonstore.use_store(self.key):
                self.assertEqual(longterm.member_of(gid, "new-m1")["coins"], 55)
                self.assertEqual(longterm.member_of(gid, "new-standalone")["coins"], 91)
                self.assertEqual(longterm.bound_group("new-lt")["id"], gid)
                self.assertEqual(trpg.player_for("new-actor", create=False), pid)
                self.assertEqual(trpg.get_mode("new-table"), "trpg")
                self.assertEqual(trpg.active_card("new-table", pid)["name"], "角色卡")
                self.assertEqual(trpg.team_members(trpg.find_team("new-table", "小队")["id"]), [pid])
                self.assertTrue(trpglog.is_observer("new-table", pid))
                self.assertEqual(trpglog.current("new-table")["started_by"], "new-keeper")
                self.assertEqual(trpglog.lines(log["id"])[0]["text"], "table 原文不变")
                self.assertEqual(db.get_config("dice_rule:" + NEW + "|new-table"), "coc")
                self.assertFalse(db.get_config("link_code:test", ""))
                self.assertFalse(paidan.owner_openid())
                self.assertTrue(paidan.is_sandan_group("new-orders"))
                self.assertEqual(paidan.client_by_group("new-client")["member_openid"], "new-cm")
                self.assertEqual(paidan.business_by_group("new-work")["name"], "测试")
                with db.get_conn() as c:
                    self.assertEqual(c.execute("SELECT orderer_openid FROM pd_orders").fetchone()[0], "new-buyer")
        move.undo(p["ticket"])
        self.assertEqual(move.digest(db.workspace_path(OLD).parent), before)

    def test_missing_group_stops_instead_of_guessing(self):
        move.finish(self.ticket, False)
        with db.use_bot(OLD), db.get_conn() as c:
            c.execute("INSERT INTO lt_groups(name,created_ts) VALUES('长期',0)")
            c.execute("INSERT INTO lt_members(group_id,member_openid,name,created_ts) VALUES(1,'unmatched','小林',0)")
        with self.assertRaisesRegex(move.Stop, "缺少明确的原群"):
            move.start(OLD, NEW, "b" * 20)
        self.assertFalse(move.state())

    def test_registration_after_keep(self):
        move.finish(self.ticket, False)
        cli, get, token = self.owner_client()
        move.start(OLD, NEW, "b" * 20)
        self.ticket = move.state()["ticket"]
        url = "/bots/replace"
        self.pair()
        move.finish(self.ticket, True)
        self.assertIsNone(move.registration(NEW, issue_tag="x", ticket=self.ticket))
        page = get(url)
        self.assertNotIn("生成管理员码</button>", page)
        response = cli.post(url, data={"_csrf":token(page), "action":"keep","ticket":self.ticket,"bot":NEW})
        reg = response.location
        page = get(reg)
        self.assertIn("重新登记群里的管理员",page)
        self.assertIn("原来 1 人",page)
        self.assertNotIn("检查并回退",page)
        row = move.registration(NEW)["rows"][1]
        with db.use_bot(NEW), seasonstore.use_store(self.key):
            db.set_config("backstage_group", NEW + "|newg1")
        form = {"_csrf":token(page),"action":"register","ticket":self.ticket,"row":row["tag"],"bot":NEW}
        cli.post(url,data=form)
        code = move.registration(NEW)["rows"][1]["code"]
        self.assertRegex(code, r"^\d{6}$")
        cli.post(url,data=form)
        self.assertIn("认管理员 " + code, get(reg))
        with db.use_bot(NEW):
            self.assertIsNone(seasonroute.resolve("newg0", "认管理员 " + code, [self.key]))
            self.assertEqual(seasonroute.resolve("newg1", "认管理员 " + code, [self.key]), self.key)
            self.assertFalse(admins.claim(code, NEW, "admin", "newg0")[0])
            with seasonstore.use_store(self.key):
                self.assertFalse(admins.claim(code, NEW, "admin", "wrong")[0])
                self.assertTrue(admins.claim(code, NEW, "admin", "newg1")[0])
                self.assertFalse(admins.claim(code, NEW, "again", "newg1")[0])
            self.assertFalse(admins.is_admin(NEW,"admin"))
        self.assertIn("已登记 1 人",get(reg))
        first = move.registration(NEW)["rows"][0]
        cli.post(url, data={**form, "row":first["tag"]})
        first_code = move.registration(NEW)["rows"][0]["code"]
        with db.use_bot(NEW):
            self.assertFalse(admins.claim(first_code, NEW, "someone", "unknown")[0])
            self.assertTrue(admins.claim(first_code, NEW, "someone", "newg0")[0])
        self.assertRaises(move.Stop,move.undo,self.ticket)

    def test_credentials_and_offline_block(self):
        from changri.core import official_check
        move.finish(self.ticket, False)
        with patch.object(botconf, "test_credentials", return_value={"ok": False, "step": "whitelist"}):
            with self.assertRaisesRegex(move.Stop,"白名单"):
                move.start(OLD, NEW, "b" * 20)
        self.assertFalse(move.state())
        move.start(OLD, NEW, "b" * 20)
        self.ticket = move.state()["ticket"]
        self.pair()
        with patch.object(official_check, "connected", return_value=None):
            self.assertRaises(move.Stop, move.finish, self.ticket, True)
        self.assertFalse(db.workspace_path(NEW).exists())
        self.assertEqual(move.digest(db.workspace_path(OLD).parent), self.before)

    def test_group_readiness(self):
        import asyncio
        from types import SimpleNamespace
        from unittest.mock import AsyncMock
        from changri.core import official_check
        p = move.state()
        for i, r in enumerate(p["rows"]):
            cmd = "恢复角色 " + move.issue(self.ticket, r["id"])
            reply = move.receive(NEW, cmd, "test" + str(i), "who" + str(i))
            move.confirm(self.ticket, r["id"], re.search(r"[0-9]{8}", reply)[0])
        with self.assertRaisesRegex(move.Stop, "没测完"):
            move.review(self.ticket)
        official_check.ordinary(OLD, "test0")
        official_check.ordinary(NEW, "unknown")
        self.assertFalse(move.state().get("checks"))
        official_check.ordinary(NEW, "test0")
        first, second = p["rows"]
        with patch.object(official_check, "test_message", new_callable=AsyncMock) as send:
            send.side_effect = OSError()
            self.assertRaises(move.Stop, asyncio.run, official_check.probe(self.ticket, first["id"]))
            self.assertRaises(move.Stop, move.review, self.ticket)
            send.side_effect = None
            send.return_value = SimpleNamespace(id="ok")
            asyncio.run(official_check.probe(self.ticket, first["id"]))
            self.assertRaises(move.Stop, asyncio.run, official_check.probe(self.ticket, first["id"]))
            self.assertEqual(send.await_count, 2)
            self.assertEqual(send.await_args.args[1], "test0")
            self.assertRaises(move.Stop, move.review, self.ticket)
            official_check.ordinary(NEW, "test1")
            asyncio.run(official_check.probe(self.ticket, second["id"]))
        move.review(self.ticket)
        self.assertFalse(move.state()["accepted"])

    def test_transfer_undo(self):
        self.pair()
        move.finish(self.ticket, True)
        self.assertEqual(db.list_bot_ids(), [])
        self.assertEqual(db.list_bot_ids(False), [NEW])
        self.assertFalse(botconf.add_account(OLD, "a" * 20)[0])
        with db.use_bot(NEW):
            for n, ctx in enumerate((seasonstore.original(), seasonstore.use_store(self.key))):
                with ctx:
                    self.assertEqual(season.running()["name"], ("春日", "海边")[n])
                    self.assertEqual(
                        roles.find_role_for_sender(NEW, "newg" + str(n), "newm" + str(n))["name"], "小林"
                    )
                    self.assertIsNone(roles.find_role_for_sender(NEW, "newg" + str(n), "newm" + str(1 - n)))
                    with db.get_conn() as c:
                        self.assertEqual(
                            c.execute("SELECT content FROM messages WHERE id=1").fetchone()[0],
                            ("春日", "海边")[n],
                        )
                        self.assertTrue(seasonroute.can_deliver(c, 1, notice=False))
                        self.assertEqual(
                            c.execute(
                                "SELECT workspace FROM delivery_origin WHERE message_id=1"
                            ).fetchone()[0],
                            db.workspace_key(),
                        )
                    self.assertFalse(admins.is_admin(NEW, "newm" + str(n)))
        move.undo(self.ticket)
        self.assertEqual(db.list_bot_ids(False), [OLD])
        self.assertEqual(move.digest(db.workspace_path(OLD).parent), self.before)

    def test_new_writes(self):
        self.pair()
        move.finish(self.ticket, True)
        with db.use_bot(NEW):
            db.set_config("new_progress", "42")
        self.assertRaises(move.Stop, move.undo, self.ticket)
        self.assertEqual(db.get_config("new_progress"), "42")

    def test_cancel_and_conflict(self):
        self.assertFalse(botconf.add_account(NEW, "b" * 20)[0])
        for i, r in enumerate(move.state()["rows"]):
            cmd = "恢复角色 " + move.issue(self.ticket, r["id"])
            if i:
                self.assertRaises(move.Stop, move.receive, NEW, cmd, "same", "another")
                self.assertRaises(move.Stop, move.receive, NEW, cmd, "other", "sameuser")
            else:
                move.receive(NEW, cmd, "same", "sameuser")
        self.assertRaises(move.Stop, move.review, self.ticket)
        move.finish(self.ticket, False)
        self.assertFalse(db.workspace_path(NEW).exists())
        self.assertEqual(move.digest(db.workspace_path(OLD).parent), self.before)

    def owner_client(self):
        from changri.admin import create_app
        from changri.core import webusers

        app = create_app()
        app.testing = True
        cli = app.test_client()
        webusers.create_user("boss", "longenough1", "owner")

        def get(url):
            res = cli.get(url)
            self.assertEqual(res.status_code, 200)
            return res.get_data(as_text=True)

        def token(html):
            return re.search(r'name="_csrf" value="([^"]+)"', html)[1]

        cli.post(
            "/login", data={"username": "boss", "password": "longenough1", "_csrf": token(get("/login"))}
        )
        return cli, get, token

    def test_owner_page(self):
        cli, get, token = self.owner_client()
        url = "/bots/replace"
        page = get(url)
        self.assertIn("小林", page)
        self.assertNotIn("b" * 20, page)
        row = move.state()["rows"][0]
        form = {"_csrf": token(page), "ticket": self.ticket, "row": row["id"], "action": "issue"}
        cli.post(url, data=form)
        code = move.state()["rows"][0]["code"]
        self.assertIn(code, get(url))
        ans = move.receive(NEW, "恢复角色 " + code, "gx", "mx")
        receipt = re.search(r"[0-9]{8}", ans)[0]
        page = get(url)
        self.assertNotIn(receipt, page)
        self.assertIn("输入新官骰", page)
        form.update(action="confirm", receipt=receipt, _csrf=token(page))
        cli.post(url, data=form)
        self.assertIn("已核对 1 / 2", get(url))
        self.assertRaises(move.Stop, move.confirm, self.ticket, row["id"], receipt)

    def test_owner_walkthrough_with_separate_settings(self):
        from changri.core import smskinds

        move.finish(self.ticket, False)
        botconf.set_enabled(OLD, True)
        for n, ctx in enumerate((seasonstore.original(), seasonstore.use_store(self.key))):
            with ctx:
                smskinds.forget()
                db.set_config("room_expire_enabled", "1")
                db.set_config("room_expire_hours", str(6 + 6 * n))
                self.assertFalse(smskinds.save([{"name": ("明信片", "小纸条")[n], "n": 2, "use": 1}]))
        self.addCleanup(smskinds.forget)
        # 首次登录会初始化登录失败记录表。登录完成后、操作原官骰前留存基线。
        cli, get, token = self.owner_client()
        before = move.digest(db.workspace_path(OLD).parent)
        url = "/bots/replace"
        page = get(url)
        self.assertIn("第 1 步", page)
        self.assertIn("千万不要删除原官骰", page)
        resp = cli.post(f"/bots/{OLD}/toggle", data={"on": "0", "replace": "1", "_csrf": token(page)})
        page = get(resp.location)
        self.assertIn("第 2 步", page)

        def submit(action, **kwargs):
            nonlocal page
            res = cli.post(url, data={"action": action, "_csrf": token(page), **kwargs})
            self.assertEqual(res.status_code, 302)
            page = get(res.location)

        submit("start", old=OLD, new=NEW, secret="b" * 20)
        self.assertIn("第 3 步", page)
        self.assertNotIn("在副本上试迁移", page)
        ticket = move.state()["ticket"]
        for i, r in enumerate(move.state()["rows"]):
            submit("issue", ticket=ticket, row=r["id"])
            self.assertIn("复制指令", page)
            code = move.state()["rows"][i]["code"]
            move.receive(NEW, "恢复角色 " + code, "ng" + str(i), "nm" + str(i))
            page = get(url)
            self.assertIn("八位核对码", page)
            submit("confirm", ticket=ticket, row=r["id"], receipt=move.state()["rows"][i]["receipt"])
        self.assertIn("第 4 步", page)
        self.assertNotIn('value="activate"', page)
        self.assertIn("测试发言", page)
        from changri.core import official_check
        with move.edit(ticket) as (_, plan):
            plan["checks"] = {"ng0": {"plain": True, "push": False}}
        self.assertEqual(len(official_check.warnings(move.state())), 2)
        submit("review", ticket=ticket)
        self.assertIn("第 4 步", page)
        submit("review", ticket=ticket, untested="yes")
        self.assertIn("第 5 步", page)
        self.assertIn("明信片", page)
        self.assertIn("小纸条", page)
        self.assertIn("12 小时后", page)
        self.assertEqual([r["hours"] for r in move.state()["reports"]], [6, 12])
        submit("activate", ticket=ticket)
        self.assertIn("第 6 步", page)
        self.assertIn("检查并回退", page)
        self.assertIn("未能确认发言成功", page)
        self.assertIn("尚未测试主动发言", page)
        self.assertIn("可能收不到消息", page)
        with db.use_bot(NEW):
            for n, ctx in enumerate((seasonstore.original(), seasonstore.use_store(self.key))):
                with ctx:
                    self.assertEqual(db.get_config("room_expire_hours"), str(6 + 6 * n))
                    self.assertEqual([x["name"] for x in smskinds.items()], [("明信片", "小纸条")[n]])
        move.undo(ticket)
        self.assertEqual(move.digest(db.workspace_path(OLD).parent), before)

    def test_setting_mismatch(self):
        from changri.core import official_move as m

        original = m.rewrite

        def corrupt(conn, plan, key):
            original(conn, plan, key)
            if key:
                conn.execute("INSERT OR REPLACE INTO config(key,value) VALUES('room_expire_hours','999')")

        with patch.object(m, "rewrite", corrupt), self.assertRaisesRegex(move.Stop, "设置和原资料不一致"):
            self.pair()
        self.assertFalse(move.state().get("review"))
        self.assertEqual(move.digest(db.workspace_path(OLD).parent), self.before)
        self.assertFalse(db.workspace_path(NEW).exists())

    def test_official_event(self):
        import asyncio

        with patch.dict(os.environ, CHANGRI_HOME=str(db.DB_PATH.parent), ADMIN_PASSWORD=""):
            from changri import app
            from nonebot.adapters.qq import GroupMessageCreateEvent
            from nonebot.adapters.qq.config import BotInfo
            from changri.core import qq_compat

            bot = app._QQBot(
                app.nonebot.get_adapter(app.QQAdapter), NEW, BotInfo(**botconf.qq_bots_config()[0])
            )
            self.assertFalse(qq_compat.wants_member_intent(NEW))

            async def say(text):
                ev = GroupMessageCreateEvent.model_validate(
                    {
                        "id": "test" + text,
                        "content": " " + text,
                        "timestamp": "2026-12-28T00:00:00+08:00",
                        "author": {"id": "m", "member_openid": "m", "union_openid": "union", "bot": False},
                        "group_id": "g",
                        "group_openid": "g",
                    }
                )
                await bot.handle_event(ev)

            with patch.object(app, "_original_group_send") as send:
                asyncio.run(say("我的"))
                send.assert_not_called()
                code = move.issue(self.ticket, move.state()["rows"][0]["id"])
                asyncio.run(say("恢复角色 " + code))
                send.assert_awaited_once()
                self.assertEqual(move.state()["rows"][0]["match"], ["g", "m", "union"])
                self.assertFalse(db.workspace_path(NEW).exists())

    def test_wrong_witness_and_expiry(self):
        r = move.state()["rows"][0]
        cmd = "恢复角色 " + move.issue(self.ticket, r["id"])
        move.receive(OLD, cmd, r["gid"], "wrong", small=True)
        move.receive(NEW, cmd, "gg", "mm")
        receipt = move.state()["rows"][0]["receipt"]
        self.assertRaises(move.Stop, move.confirm, self.ticket, r["id"], receipt)
        cmd = "恢复角色 " + move.issue(self.ticket, r["id"])
        with patch.object(move.time, "time", return_value=10**11):
            self.assertRaises(move.Stop, move.receive, NEW, cmd, "gg", "mm")

    def test_legacy_and_new_season_delivery(self):
        self.pair()
        move.finish(self.ticket, True)
        with db.use_bot(NEW):
            self.assertEqual(seasonroute.resolve("newg0", "我的", [self.key]), "")
            self.assertEqual(seasonroute.resolve("newg1", "我的", [self.key]), self.key)
            self.assertIsNone(seasonroute.resolve("unknown", "我的", [self.key]))
            for n, ctx in enumerate((seasonstore.original(), seasonstore.use_store(self.key))):
                with ctx, db.get_conn() as c:
                    c.execute("UPDATE delivery_origin SET workspace='wrong'")
                    self.assertFalse(seasonroute.can_deliver(c, 1, notice=False))
                    c.execute("DELETE FROM delivery_origin")
                    self.assertEqual(seasonroute.can_deliver(c, 1, notice=False), n == 0)
            with seasonstore.use_store(self.key), db.get_conn() as c:
                c.execute("UPDATE role_groups SET group_openid='newg0'")
            self.assertIsNone(seasonroute.resolve("newg0", "我的", [self.key]))

    def test_stale_preview(self):
        self.pair()
        with db.use_bot(OLD):
            db.set_config("new_progress", "42")
        self.assertRaises(move.Stop, move.finish, self.ticket, True)
        self.assertFalse(db.workspace_path(NEW).exists())
        move.finish(self.ticket, False)
        self.assertEqual(db.get_config("new_progress"), "42")


class Legacy(unittest.TestCase):
    def test_from_0243(self):
        from changri.storage.migrate import available, migrate

        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / "old"
            folder.mkdir()
            for i, path in available():
                if i <= 65:
                    shutil.copy(path, folder)
            path = Path(tmp) / "changri.db"
            self.assertEqual(migrate(path, folder=folder), 65)
            with closing(sqlite3.connect(path)) as c, c:
                c.execute("INSERT INTO roles(name,member_openid,created_ts) VALUES('小林','first',1)")
                c.execute(
                    "INSERT INTO messages(kind,from_role_id,to_role_id,content,created_ts) VALUES('sms',1,1,'原短信',1)"
                )
            shutil.copy(dict(available())[66], folder)
            for _ in range(2):
                self.assertEqual(migrate(path, folder=folder), 66)
                with closing(sqlite3.connect(path)) as c:
                    self.assertEqual(c.execute("SELECT name FROM roles").fetchall(), [("小林",)])
                    self.assertEqual(c.execute("SELECT content FROM messages").fetchall(), [("原短信",)])
                    self.assertEqual(c.execute("SELECT * FROM delivery_origin").fetchall(), [])
