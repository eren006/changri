"""在线更新：装到新版本目录、切 current、连续起不来自动回滚；签名不对、路径不安全一律拒绝。"""
import base64
import hashlib
import io
import json
import os
import sqlite3
import sys
import tarfile
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
from cryptography.hazmat.primitives import serialization  # noqa: E402
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey  # noqa: E402

from changri.core import update_pubkey, updater  # noqa: E402
from changri.platform import layout  # noqa: E402

RT_OLD, RT_NEW = "r0000aaaa", "r1111bbbb"


def keypair():
    k = Ed25519PrivateKey.generate()
    pub = base64.b64encode(k.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)).decode()
    return k, pub


def db_value(path):
    c = sqlite3.connect(path)
    try:
        return c.execute("SELECT v FROM t").fetchone()[0]
    finally:
        c.close()


def deny_tmp_dirs():
    """假装杀毒软件一直占着：解压好的 xxx.tmp 目录怎么也改不了名，别的改名照常。"""
    real = os.replace

    def fake(src, dst):
        if str(src).endswith(".tmp") and Path(src).is_dir():
            raise PermissionError(13, "拒绝访问")
        return real(src, dst)
    return fake


class UpdaterTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.root, self.pub, self.data = self.tmp / "app", self.tmp / "pub", self.tmp / "app" / "data"
        (self.root / "versions" / "0.1.0" / "changri").mkdir(parents=True)
        (self.root / "versions" / "0.1.0" / "RUNTIME").write_text(RT_OLD)
        (self.root / "runtime" / RT_OLD).mkdir(parents=True)
        (self.root / "current").write_text("0.1.0\n")
        self.data.mkdir()
        (self.data / "config.toml").write_text("port = 5091\n")
        for db in (self.data / "changri.db", self.data / "bots" / "123456" / "changri.db"):
            db.parent.mkdir(parents=True, exist_ok=True)
            c = sqlite3.connect(db)
            c.executescript("CREATE TABLE bot_accounts(app_id); CREATE TABLE seasons(status); CREATE TABLE config(key,value);")
            if db.parent == self.data:
                c.execute("INSERT INTO bot_accounts VALUES('123456')")
            c.execute("create table t(v)"); c.execute("insert into t values('before')"); c.commit(); c.close()
        self.pub.mkdir()
        self.key, self.pubkey = keypair()
        self.patches = [
            mock.patch.object(update_pubkey, "PUBLIC_KEY_B64", self.pubkey),
            mock.patch.dict(os.environ, {"CHANGRI_UPDATE_ALLOW_FILE": "1", "CHANGRI_UPDATE_URL": (self.pub / "latest.json").as_uri()}),
            mock.patch.object(layout, "APP_ROOT", self.root), mock.patch.object(layout, "VERSIONS", self.root / "versions"),
            mock.patch.object(layout, "RUNTIMES", self.root / "runtime"), mock.patch.object(layout, "CURRENT", self.root / "current"),
            mock.patch.object(layout, "INSTALLED", True), mock.patch.object(layout, "platform_tag", return_value="linux-x64"),
        ]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in reversed(self.patches):
            p.stop()

    def sign(self, msg: bytes) -> str:
        return base64.b64encode(self.key.sign(msg)).decode()

    def release(self, version="0.2.0", runtime=RT_OLD, with_runtime=True, files=None, tamper=False, bad_sig=False, runtime_plats=("linux-x64",)):
        files = files if files is not None else {"changri/__init__.py": "", "changri/VERSION": version, "changri_api.py": "", "RUNTIME": runtime}
        app = self.pub / f"app-{version}.zip"
        with zipfile.ZipFile(app, "w") as z:
            for n, c in files.items():
                z.writestr(n, c)
        data = app.read_bytes()
        sha = hashlib.sha256(data).hexdigest()
        sig = self.sign(updater.sign_message(version if not bad_sig else "9.9.9", sha))
        if tamper:
            app.write_bytes(data + b"x")
        manifest = {"version": version, "notes": "n", "runtime": runtime,
                    "app": {"url": app.name, "sha256": sha, "signature": sig, "size": len(data)}, "runtimes": {}}
        if with_runtime:
            buf = io.BytesIO()
            with tarfile.open(fileobj=buf, mode="w:gz") as t:
                info = tarfile.TarInfo("bin/python3"); body = b"#!/bin/sh\n"; info.size = len(body); info.mode = 0o755
                t.addfile(info, io.BytesIO(body))
            rt = self.pub / f"runtime-{runtime}.tar.gz"
            rt.write_bytes(buf.getvalue())
            rsha = hashlib.sha256(buf.getvalue()).hexdigest()
            for plat in runtime_plats:
                manifest["runtimes"][plat] = {"url": rt.name, "sha256": rsha, "signature": self.sign(updater.runtime_sign_message(runtime, plat, rsha)),
                                              "size": len(buf.getvalue())}
        (self.pub / "latest.json").write_text(json.dumps(manifest))

    def assert_untouched(self):
        self.assertEqual((self.root / "current").read_text().strip(), "0.1.0")
        self.assertFalse((self.data / "update_pending.json").exists())
        self.assertEqual([p.name for p in (self.root / "versions").iterdir()], ["0.1.0"])

    def prepare_gray(self):
        from changri.core import gray
        target = "a" * 16
        (self.data / "install_id").write_text(target)
        for p in (mock.patch.object(updater, "DATA_DIR", self.data),
                  mock.patch.object(updater, "flag", side_effect=lambda name: name == "gray"),
                  mock.patch.object(updater, "set_policy"),
                  mock.patch.object(gray, "fresh_policy", return_value=dict(channel="gray", paused=False))):
            p.start()
            self.addCleanup(p.stop)
        self.release("0.4.0")
        digest = gray.stage(self.pub, target)
        self.assertFalse((self.root / "gray").exists())
        return gray, target, digest

    def test_season_blocks_all_updates(self):
        from changri.core import updateguard
        gray, k, digest = self.prepare_gray()
        q = self.data / "bots/123456/seasons" / ("a"*32) / "changri.db"
        q.parent.mkdir(parents=True)
        with self.assertRaises(updater.UpdateError):
            updateguard.check(self.data)
        self.assertFalse(q.exists())
        with sqlite3.connect(q) as c:
            c.executescript("CREATE TABLE seasons(status); CREATE TABLE config(key,value); INSERT INTO seasons VALUES('running');")
        for auto in (True, False):
            with self.assertRaisesRegex(updater.UpdateError, "收尾"):
                updater.update_now(self.data, extra={"auto":auto})
        with sqlite3.connect(q) as c:
            c.executescript("UPDATE seasons SET status='ended'; INSERT INTO config VALUES('season_wiped','0');")
        with self.assertRaisesRegex(updater.UpdateError, "收尾"):
            gray.stage(self.pub, k, digest, bootstrap=True)
        self.assert_untouched()
        with sqlite3.connect(q) as c:
            c.executescript("UPDATE config SET value='1'; INSERT INTO seasons VALUES('booked');")
        updateguard.check(self.data)

    def test_open_while_downloading(self):
        self.release()
        from changri.platform import backup
        make = backup.make
        def opening(*a, **kw):
            with sqlite3.connect(self.data / "bots/123456/changri.db") as c:
                c.execute("INSERT INTO seasons VALUES('running')")
            return make(*a, **kw)
        with mock.patch.object(backup, "make", opening), self.assertRaisesRegex(updater.UpdateError, "收尾"):
            updater.update_now(self.data)
        self.assertEqual(layout.read_current(), "0.1.0")
        self.assertFalse(updater.read_pending(self.data))

    def test_gray_bootstrap_rollback(self):
        gray, k, digest = self.prepare_gray()
        gray.stage(self.pub, k, digest, bootstrap=True)
        self.assertEqual(layout.read_current(), "0.4.0")
        with sqlite3.connect(self.data / "changri.db") as db:
            db.execute("UPDATE t SET v='after'")
        updater.rollback_now(self.data)
        self.assertEqual(layout.read_current(), "0.1.0")
        self.assertEqual(db_value(self.data / "changri.db"), "before")

    def test_gray_identity_and_damage(self):
        gray, k, digest = self.prepare_gray()
        with self.assertRaises(updater.UpdateError):
            gray.stage(self.pub, "b" * 16, digest)
        (self.pub / "app-0.4.0.zip").write_bytes(b"broken")
        with self.assertRaises(updater.UpdateError):
            gray.stage(self.pub, k, digest)
        self.assert_untouched()

    def test_gray_backup_required(self):
        gray, k, digest = self.prepare_gray()
        with mock.patch("changri.platform.backup.make", return_value=self.tmp / "missing"):
            with self.assertRaises(updater.UpdateError):
                gray.stage(self.pub, k, digest, bootstrap=True)
        self.assert_untouched()

    def test_gray_install_and_withdraw(self):
        gray, k, digest = self.prepare_gray()
        gray.stage(self.pub, k, digest)
        self.release()
        self.assertTrue(updater.check()["gray"])
        gray.fresh_policy.return_value = dict(channel="stable", paused=False)
        with self.assertRaises(updater.UpdateError):
            updater.update_now(self.data)
        self.assert_untouched()
        gray.fresh_policy.return_value = dict(channel="gray", paused=False)
        self.assertEqual(updater.update_now(self.data)["to"], "0.4.0")

    def test_gray_revoked_after_backup(self):
        gray, k, digest = self.prepare_gray()
        gray.stage(self.pub, k, digest)
        self.release()
        gray.fresh_policy.side_effect = [dict(channel="gray", paused=False), dict(channel="stable", paused=False)]
        with self.assertRaises(updater.UpdateError):
            updater.update_now(self.data)
        self.assertEqual(layout.read_current(), "0.1.0")
        self.assertFalse(updater.read_pending(self.data))
        self.assertEqual(db_value(self.data / "changri.db"), "before")

    def test_gray_pause_after_backup(self):
        gray, k, digest = self.prepare_gray()
        gray.stage(self.pub, k, digest)
        self.release()
        gray.fresh_policy.side_effect = [dict(channel="gray", paused=False), dict(channel="gray", paused=True)]
        with self.assertRaises(updater.UpdateError):
            updater.update_now(self.data, extra={"auto": True})
        self.assertEqual(layout.read_current(), "0.1.0")
        self.assertFalse(updater.read_pending(self.data))

    def test_gray_selection(self):
        self.release()
        (self.pub / "latest-beta.json").write_text('{"version":"0.3.0"}')
        with mock.patch.object(updater, "flag", return_value=True), mock.patch(
                "changri.core.gray.candidate", return_value={"version": "0.4.0", "gray": True}) as gray:
            self.assertTrue(updater.fetch_best()["gray"])
            gray.return_value = {"version": "0.2.0", "gray": True}
            self.assertFalse(updater.fetch_best().get("gray"))

    def test_beta_channel(self):
        """测试用户多看 latest-beta.json，比正式的新就用测试的；不是测试用户、测试清单拿不到、测试版比正式版旧，都照用正式的。"""
        self.release("0.3.0")
        (self.pub / "latest.json").rename(self.pub / "latest-beta.json")
        self.release("0.2.0")
        with mock.patch.object(updater, "is_beta", return_value=False):
            self.assertEqual(updater.check()["version"], "0.2.0")
        with mock.patch.object(updater, "is_beta", return_value=True):
            info = updater.check()
            self.assertEqual((info["version"], info["beta"]), ("0.3.0", True))
            res = updater.update_now(self.data)
            self.assertEqual(res["to"], "0.3.0")
            self.assertEqual((self.root / "versions" / "0.3.0" / "changri" / "VERSION").read_text(), "0.3.0")
            (self.pub / "latest-beta.json").unlink()
            self.assertEqual(updater.check()["version"], "0.2.0")
            self.release("0.4.0")                                  # 转正后正式版追上来了
            self.assertFalse(updater.check()["beta"])

    def test_repair_authorization(self):
        import runpy
        self.release()
        path = self.pub / "latest.json"
        m = json.loads(path.read_text())
        m["changes"] = [{"version": m["version"], "urgent": True}]
        path.write_text(json.dumps(m))
        self.assertFalse(updater.fetch_manifest()["repair"])
        reason = "修复无法结束约会的问题"
        sig = self.sign(updater.repair_message(m["version"], m["runtime"], m["app"]["sha256"], reason))
        m["repair"] = dict(reason=reason, signature=sig)
        path.write_text(json.dumps(m))
        self.assertEqual(updater.fetch_manifest()["repair"], reason)
        for damaged in (dict(m, version="0.2.1"), dict(m, runtime=RT_NEW),
                        dict(m, app=dict(m["app"], sha256="0"*64)),
                        dict(m, repair=dict(m["repair"], reason="其他原因"))):
            self.assertFalse(updater.verified_repair(damaged))
        build = runpy.run_path(str(Path(__file__).resolve().parents[1] / "packaging" / "build.py"))
        self.assertEqual(build["public_changes"]([dict(repair=reason, auto=True)]), [{"auto": False}])

    def test_beta_url(self):
        self.assertEqual(updater.beta_url("https://system.changri.work/latest.json"), "https://system.changri.work/latest-beta.json")

    def test_version_compare(self):
        self.assertTrue(updater.is_newer("0.10.0", "0.9.9"))
        self.assertFalse(updater.is_newer("0.3.0", "0.3.0"))
        self.assertFalse(updater.is_newer("abc", "0.1.0"))

    def test_https_required_in_production(self):
        with mock.patch.dict(os.environ, {"CHANGRI_UPDATE_ALLOW_FILE": "0"}):
            with self.assertRaises(updater.UpdateError):
                updater.fetch_manifest("http://example.com/latest.json")

    def test_dev_checkout_cannot_update(self):
        with mock.patch.object(layout, "INSTALLED", False):
            with self.assertRaisesRegex(updater.UpdateError, "开发环境"):
                updater.update_now(self.data)

    def test_wait_for_wipe_is_not_an_update_failure(self):
        from changri.core import autoupdate, updateguard
        with mock.patch.object(autoupdate, "enabled", return_value=True), mock.patch.object(
                updater, "check", return_value={}), mock.patch.object(
                autoupdate, "decide", return_value=(True, "")), mock.patch.object(
                autoupdate, "pre_check", return_value=""), mock.patch.object(
                updater, "update_now", side_effect=updateguard.SeasonBusy("等待收尾")):
            self.assertEqual(autoupdate.maybe_update({}), "")
        self.assert_untouched()

    def test_regular_package_includes_guard(self):
        """沿用原来的更新清单，不额外放工具或运行环境。"""
        import runpy
        build = runpy.run_path(str(Path(__file__).resolve().parents[1] / "packaging" / "build.py"))
        files = build["app_files"](RT_OLD, self.pubkey)
        version = files["changri/VERSION"].decode().strip()
        self.release(version=version, files=files, with_runtime=False)
        self.assertFalse(updater.check()["runtime_needed"])
        result = updater.update_now(self.data)
        dest = self.root / "versions" / version
        for name in ("updateguard", "gray", "updater"):
            path = f"changri/core/{name}.py"
            self.assertEqual((dest / path).read_bytes(), files[path])
        for path in ("changri.db", "bots/123456/changri.db"):
            self.assertEqual(db_value(self.data / path), "before")
            self.assertEqual(db_value(Path(result["backup"]) / path), "before")
        self.assertEqual([d.name for d in (self.root / "runtime").iterdir()], [RT_OLD])

    def test_full_update_same_runtime(self):
        self.release()
        info = updater.check()
        self.assertTrue(info["newer"])
        self.assertFalse(info["runtime_needed"])
        res = updater.update_now(self.data)
        self.assertEqual((res["from"], res["to"]), ("0.1.0", "0.2.0"))
        self.assertEqual((self.root / "current").read_text().strip(), "0.2.0")
        self.assertEqual((self.root / "versions" / "0.2.0" / "changri" / "VERSION").read_text(), "0.2.0")
        self.assertTrue((self.root / "versions" / "0.1.0").is_dir())                # 旧版本留着，回滚用
        self.assertEqual(json.loads((self.data / "update_pending.json").read_text(encoding="utf-8"))["to"], "0.2.0")
        bdir = Path(res["backup"])
        self.assertEqual(db_value(bdir / "changri.db"), "before")
        self.assertEqual(db_value(bdir / "bots" / "123456" / "changri.db"), "before")   # 每个机器人的库都备份了
        self.assertEqual(list(self.root.glob(".download_*")), [])                    # 下载的包装完就删
        self.assertEqual((self.data / "config.toml").read_text(), "port = 5091\n")  # data 不碰

    def test_rename_denied_for_a_while_then_ok(self):
        """Windows 上杀毒软件刚解压完就去扫，改名被拒几次（WinError 5），等一会儿就好了。"""
        self.release()
        real, calls = os.replace, []

        def flaky(src, dst):
            if not Path(src).is_dir():                  # 写 current 这类小文件的改名照常
                return real(src, dst)
            calls.append(src)
            if len(calls) <= 2:
                raise PermissionError(13, "拒绝访问")
            return real(src, dst)
        with mock.patch.object(updater.os, "replace", flaky), mock.patch.object(updater.time, "sleep") as sl:
            updater.update_now(self.data)
        self.assertEqual(len(calls), 3)
        self.assertEqual(sl.call_count, 2)
        self.assertEqual((self.root / "versions" / "0.2.0" / "changri" / "VERSION").read_text(), "0.2.0")
        self.assertEqual(list((self.root / "versions").glob("*.tmp")), [])

    def test_rename_always_denied_falls_back_to_copy(self):
        self.release()
        with mock.patch.object(updater.os, "replace", deny_tmp_dirs()), \
                mock.patch.object(updater.time, "sleep"):
            updater.update_now(self.data)
        self.assertEqual((self.root / "current").read_text().strip(), "0.2.0")
        self.assertEqual((self.root / "versions" / "0.2.0" / "changri" / "VERSION").read_text(), "0.2.0")
        self.assertEqual(list((self.root / "versions").glob("*.tmp")), [])

    def test_copy_fails_too_leaves_no_half_version(self):
        self.release()
        def half_copy(src, dst):
            Path(dst).mkdir(parents=True)
            (Path(dst) / "half").write_text("x")
            raise PermissionError(13, "拒绝访问")
        with mock.patch.object(updater.os, "replace", deny_tmp_dirs()), \
                mock.patch.object(updater.time, "sleep"), mock.patch.object(updater.shutil, "copytree", half_copy):
            with self.assertRaisesRegex(updater.UpdateError, "杀毒软件"):
                updater.update_now(self.data)
        self.assertFalse((self.root / "versions" / "0.2.0").exists())             # 半成品删掉了，下次重新装
        self.assertEqual((self.root / "current").read_text().strip(), "0.1.0")     # 原来的版本没动

    def test_new_runtime_downloaded_and_old_kept_while_in_use(self):
        self.release(runtime=RT_NEW)
        self.assertTrue(updater.check()["runtime_needed"])
        updater.update_now(self.data)
        self.assertTrue((self.root / "runtime" / RT_NEW / "bin" / "python3").exists())
        self.assertTrue(os.access(self.root / "runtime" / RT_NEW / "bin" / "python3", os.X_OK))
        self.assertTrue((self.root / "runtime" / RT_OLD).is_dir())                  # 旧版本还在用它，不删

    def test_no_runtime_for_this_platform(self):
        self.release(runtime=RT_NEW, runtime_plats=("windows-x64",))
        with self.assertRaisesRegex(updater.UpdateError, "没有适合这台服务器"):
            updater.update_now(self.data)
        self.assert_untouched()

    def test_tampered_or_wrong_signature_rejected(self):
        for kw in ({"tamper": True}, {"bad_sig": True}):
            self.release(**kw)
            with self.assertRaises(updater.UpdateError):
                updater.update_now(self.data)
            self.assert_untouched()

    def test_path_traversal_rejected(self):
        self.release(files={"changri/__init__.py": "", "changri/VERSION": "0.2.0", "RUNTIME": RT_OLD, "../evil.py": "x"})
        with self.assertRaisesRegex(updater.UpdateError, "不安全"):
            updater.update_now(self.data)
        self.assertFalse((self.root / "evil.py").exists())

    def test_version_mismatch_rejected(self):
        self.release(files={"changri/__init__.py": "", "changri/VERSION": "0.3.0", "RUNTIME": RT_OLD})
        with self.assertRaisesRegex(updater.UpdateError, "版本号"):
            updater.update_now(self.data)
        self.assert_untouched()

    def test_rollback_after_repeated_crashes(self):
        self.release()
        updater.update_now(self.data)
        for db in (self.data / "changri.db", self.data / "bots" / "123456" / "changri.db"):
            c = sqlite3.connect(db); c.execute("update t set v='migrated'"); c.commit(); c.close()     # 新版本改过库
        self.assertIsNone(updater.rollback_if_failing(self.data))
        self.assertIsNone(updater.rollback_if_failing(self.data))
        msg = updater.rollback_if_failing(self.data)                                      # 第 3 次：回滚
        self.assertIn("0.1.0", msg)
        self.assertEqual((self.root / "current").read_text().strip(), "0.1.0")
        self.assertEqual(db_value(self.data / "changri.db"), "before")
        self.assertEqual(db_value(self.data / "bots" / "123456" / "changri.db"), "before")
        self.assertTrue((self.data / "update_failed.txt").exists())
        self.assertFalse((self.data / "update_pending.json").exists())

    def test_confirm_healthy_clears_pending(self):
        self.release()
        updater.update_now(self.data)
        updater.confirm_healthy(self.data)
        self.assertIsNone(updater.rollback_if_failing(self.data))
        self.assertEqual((self.root / "current").read_text().strip(), "0.2.0")

    def test_extra_saved_in_pending(self):
        self.release()
        updater.update_now(self.data, extra={"bots_online": 2, "auto": True})
        info = updater.read_pending(self.data)
        self.assertEqual((info["bots_online"], info["auto"], info["from"], info["to"]), (2, True, "0.1.0", "0.2.0"))

    def test_rollback_now_after_failed_check(self):
        """新版本跑起来了但升级后检查没通过：看门进程用 rollback_now 马上回滚，原因写进提示，update_failed.json 记着失败的版本。"""
        self.release()
        updater.update_now(self.data, extra={"auto": True})
        c = sqlite3.connect(self.data / "changri.db"); c.execute("update t set v='migrated'"); c.commit(); c.close()
        with mock.patch.object(updater.os, "_exit") as ex, mock.patch.object(updater, "DATA_DIR", self.data):
            updater.request_rollback("机器人没全连上", self.data)
        ex.assert_called_once_with(updater.ROLLBACK_CODE)
        msg = updater.rollback_now(self.data)
        self.assertIn("机器人没全连上", msg)
        self.assertEqual((self.root / "current").read_text().strip(), "0.1.0")
        self.assertEqual(db_value(self.data / "changri.db"), "before")
        failed = json.loads((self.data / "update_failed.json").read_text(encoding="utf-8"))
        self.assertEqual((failed["to"], failed["auto"]), ("0.2.0", True))
        self.assertIsNone(updater.rollback_now(self.data))                 # 没有待确认的更新：什么也不做

    def test_backup_keeps_newest_by_time(self):
        """0.23.10 按字排在 0.23.9 前面：按目录名排会把刚做的备份删掉。"""
        from changri.platform import backup
        bdir = self.data / "backups"
        for i in range(5, 10):
            (bdir / f"update_0.23.{i}_to_0.23.{i + 1}_202612{i:02d}_120000").mkdir(parents=True)
        new = backup.make("update", "0.23.10_to_0.23.11", data_dir=self.data)
        self.assertEqual(db_value(new / "changri.db"), "before")
        left = sorted(d.name for d in bdir.iterdir())
        self.assertEqual(len(left), backup.KEEP)
        self.assertFalse(any(x.startswith("update_0.23.5_") for x in left))        # 删的是时间最早的那份

    def test_rollback_without_backup_says_so(self):
        """备份不在：退回旧版本，但不能说数据恢复了。"""
        (self.data / "update_pending.json").write_text(json.dumps({"from": "0.1.0", "to": "0.2.0", "backup": str(self.data / "no"), "check_failed": "小手机打不开"}))
        msg = updater.rollback_now(self.data)
        self.assertIn("备份没找到", msg)
        self.assertNotIn("恢复到了", msg)
        from changri.core import autoupdate
        failed = json.loads((self.data / "update_failed.json").read_text(encoding="utf-8"))
        self.assertIn("数据没有动", autoupdate.failed_text(failed))
        self.assertIn("恢复到了更新前", autoupdate.failed_text({**failed, "restored": True}))

    def test_rollback_counts_tries_per_version(self):
        """同一个版本第二次回滚记 tries=2，自动更新就不再试它；换了版本从 1 数起。"""
        miss = str(self.data / "no-backup")
        updater._rollback({"to": "0.2.0", "backup": miss}, "x", self.data)
        updater._rollback({"to": "0.2.0", "backup": miss}, "x", self.data)
        self.assertEqual(json.loads((self.data / "update_failed.json").read_text(encoding="utf-8"))["tries"], 2)
        updater._rollback({"to": "0.3.0", "backup": miss}, "x", self.data)
        self.assertEqual(json.loads((self.data / "update_failed.json").read_text(encoding="utf-8"))["tries"], 1)

    def test_confirm_records_auto_update(self):
        self.release()
        (self.data / "update_failed.json").write_text('{"to": "0.2.0"}')
        updater.update_now(self.data, extra={"auto": True})
        updater.confirm_healthy(self.data)
        done = json.loads((self.data / "update_auto.json").read_text(encoding="utf-8"))
        self.assertEqual((done["from"], done["to"]), ("0.1.0", "0.2.0"))
        self.assertFalse((self.data / "update_failed.json").exists())

    def test_manual_confirm_does_not_record_auto(self):
        self.release()
        updater.update_now(self.data)
        updater.confirm_healthy(self.data)
        self.assertFalse((self.data / "update_auto.json").exists())

    def test_prune_keeps_recent_versions(self):
        for v in ("0.0.1", "0.0.2", "0.0.3"):
            (self.root / "versions" / v).mkdir()
            (self.root / "versions" / v / "RUNTIME").write_text(RT_OLD)
        (self.root / "runtime" / "r2222cccc").mkdir()                                   # 没有版本在用
        removed = layout.prune()
        self.assertEqual(sorted(p.name for p in (self.root / "versions").iterdir()), ["0.0.2", "0.0.3", "0.1.0"])
        self.assertIn("runtime/r2222cccc", removed)
        self.assertTrue((self.root / "runtime" / RT_OLD).is_dir())



class ChangesTests(unittest.TestCase):
    def test_parse_and_pending(self):
        raw = [{"version": "0.21.9", "features": ["c"], "fixes": []}, {"version": "bad"}, "x",
               {"version": "0.21.8", "fixes": ["b", ""], "date": "2026-11-20"}, {"version": "0.21.7", "features": ["a"]}]
        ch = updater.parse_changes(raw)
        self.assertEqual([c["version"] for c in ch], ["0.21.9", "0.21.8", "0.21.7"])
        self.assertEqual(ch[1]["fixes"], ["b"])
        self.assertEqual(updater.parse_changes(None), [])
        self.assertEqual([c["version"] for c in updater.pending_changes(ch, "0.21.7", "0.21.9")], ["0.21.9", "0.21.8"])
        self.assertEqual([c["version"] for c in updater.pending_changes(ch, "0.21.6", "0.21.8")], ["0.21.8", "0.21.7"])

    def test_auto_and_urgent_flags(self):
        ch = updater.parse_changes([{"version": "0.3.0", "auto": False}, {"version": "0.2.0", "urgent": True}, {"version": "0.1.0", "urgent": "yes"}])
        self.assertEqual([(c["auto"], c["urgent"]) for c in ch], [(False, False), (True, True), (True, False)])


class FreshSSLContextTest(unittest.TestCase):
    """每次联网都现建 SSL context：缺的根证书后来装上了，不重启长日bot 也能认到（Python 3.12 的 urlopen 会沿用第一次建的）。"""

    def test_each_request_gets_new_context(self):
        seen = []

        def fake_urlopen(req, timeout=None, context=None):
            seen.append(context)
            return io.BytesIO(b"{}")

        with mock.patch.object(updater.urllib.request, "urlopen", fake_urlopen), mock.patch.dict(os.environ, {"CHANGRI_OFFLINE": ""}):
            updater._open("https://example.com/latest.json", 5)
            updater._open("https://example.com/latest.json", 5)
        self.assertEqual(len(seen), 2)
        self.assertTrue(all(c is not None for c in seen))
        self.assertIsNot(seen[0], seen[1])


if __name__ == "__main__":
    unittest.main()


class OfflineTest(unittest.TestCase):
    """跑测试时（CHANGRI_OFFLINE=1）不去问作者的服务器，免得开发机在监控后台里冒出一台「版本不明」的机器（作者 2026-12-13）。"""

    def test_offline_blocks_remote_only(self):
        with mock.patch.dict(os.environ, {"CHANGRI_OFFLINE": "1"}), \
                mock.patch.object(updater.urllib.request, "urlopen", return_value=io.BytesIO(b"{}")) as op:
            with self.assertRaises(updater.UpdateError):
                updater._open("https://system.changri.work/latest.json", 5)
            op.assert_not_called()
            with mock.patch.dict(os.environ, {"CHANGRI_UPDATE_ALLOW_FILE": "1"}):
                updater._open("http://127.0.0.1:1/latest.json", 5)
            op.assert_called_once()


class FilesGoneTest(unittest.TestCase):
    """程序文件被删了（没先关程序就删文件夹）：current 和这一版的 VERSION 都没了才算。"""

    def test_files_gone(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            cur, pkg = d / "current", d / "pkg"
            pkg.mkdir()
            cur.write_text("0.23.21")
            (pkg / "VERSION").write_text("0.23.21")
            with mock.patch.object(layout, "INSTALLED", True), mock.patch.object(layout, "CURRENT", cur), \
                    mock.patch.object(layout, "PKG_DIR", pkg):
                self.assertFalse(layout.files_gone())
                (pkg / "VERSION").unlink()
                self.assertFalse(layout.files_gone())          # 只少一样不算
                cur.unlink()
                self.assertTrue(layout.files_gone())
                with mock.patch.object(layout, "INSTALLED", False):
                    self.assertFalse(layout.files_gone())      # 开发时不管
