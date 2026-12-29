"""私下送到安装目录的包。只读指定目录内的普通文件，不从网络下载灰度内容。"""
import hashlib
import json
import re
import urllib.request
from pathlib import Path

from changri.core import updater as u, usage
from changri.platform import layout


def identity():
    return (u.DATA_DIR / "install_id").read_text(encoding="utf-8").strip()


def fresh_policy():
    if u.offline() or not usage.enabled():
        raise u.UpdateError("无法核对接收版本，请开启使用情况上报后重试。")
    try:
        body = json.dumps({"check_channel": True, "install": identity()}).encode()
        req = urllib.request.Request(usage.DEFAULT_URL, data=body, headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=8) as r:
            d = json.loads(r.read(4096))
        if d.get("ok") is True and d.get("channel") in ("stable", "beta", "gray") and type(d.get("paused")) is bool:
            return d
    except (OSError, ValueError, AttributeError):
        pass
    raise u.UpdateError("暂时核对不了接收版本，请稍后重试。")


def guard(info, auto):
    if not (info.get("gray") or u.flag("gray") or (u.flag("managed") and (auto or info.get("beta")))):
        return
    d = fresh_policy()
    u.set_policy(d)
    if auto and d["paused"]:
        raise u.UpdateError("已暂停自动更新，恢复后再试。")
    if info.get("gray"):
        latest = candidate()
        if d["channel"] != "gray" or not latest or latest["digest"] != info["digest"]:
            raise u.UpdateError("灰度版已变更，请重新检查更新。")
    elif info.get("beta") and d["channel"] == "stable":
        raise u.UpdateError("已退出内测，请重新检查更新。")


def read_bundle(root: Path, target: str):
    manifest = root / "latest.json"
    if not re.fullmatch("[0-9a-f]{16,32}", target) or manifest.stat().st_size > 500000:
        raise ValueError
    raw = manifest.read_bytes()
    m = json.loads(raw)
    v, rt = m["version"], m["runtime"]
    if not layout.VERSION_RE.fullmatch(v) or not layout.RUNTIME_RE.fullmatch(rt):
        raise ValueError

    def item(d):
        name = d["url"]
        if not re.fullmatch(r"(?:downloads/)?[A-Za-z0-9][A-Za-z0-9._-]*", name):
            raise ValueError
        path = (root / name).resolve()
        if not path.is_relative_to(root.resolve()) or path != root.resolve() / name:
            raise ValueError
        return {**u._item("https://private.invalid/", d), "local": str(path)}

    app = item(m["app"])
    if not u.verify_signature(v, app["sha256"], app["signature"]):
        raise ValueError
    return dict(version=v, runtime=rt, app=app, gray=True, repair=u.verified_repair(m) if hasattr(u, "verified_repair") else "", notes=str(m.get("notes", ""))[:2000],
                changes=u.parse_changes(m.get("changes")), digest=hashlib.sha256(raw).hexdigest(),
                runtimes={k: item(x) for k, x in m["runtimes"].items()})


def candidate():
    try:
        target = identity()
        root = layout.APP_ROOT / "gray"
        selector = (root / "active").read_text(encoding="utf-8").strip()
        if not re.fullmatch("[0-9a-f]{64}", selector):
            return None
        folder = root / selector
        if (folder / "target").read_text(encoding="utf-8").strip() == target:
            m = read_bundle(folder, target)
            if m["digest"] == selector:
                return m
    except (OSError, KeyError, ValueError, TypeError, AttributeError, u.UpdateError):
        pass
    return None


def check_backup(data, saved):
    import sqlite3
    from changri.platform import backup
    dbs = backup.databases(data)
    if not dbs:
        raise u.UpdateError("没找到原来的数据，请核对安装位置。")
    for db in dbs:
        path = saved / db.relative_to(data)
        if not path.is_file():
            raise u.UpdateError("备份不完整，请检查剩余空间后重试。")
        conn = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)
        try:
            if conn.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
                raise u.UpdateError("备份检查未通过，请检查原数据后重试。")
        finally:
            conn.close()


def checked_copy(item, dest, message, limit):
    import shutil
    source = Path(item["local"])
    if not source.is_file() or source.stat().st_size > limit:
        raise u.UpdateError("灰度包缺失或太大，请重新打包。")
    shutil.copyfile(source, dest)
    if u._sha256_file(dest) != item["sha256"] or not u._verify(message, item["signature"]):
        raise u.UpdateError("灰度包校验失败，请重新传送。")


def stage(source, target, confirm="", bootstrap=False):
    """在目标机用当前已安装程序的公钥验证，默认只预览。首次安装前必须停服。"""
    import tempfile
    from changri.platform import backup
    if not layout.INSTALLED or target != identity() or u.read_pending(u.DATA_DIR):
        raise u.UpdateError("机器不匹配或上次更新未完成，请核对后再试。")
    info = read_bundle(source, target)
    v, rt, plat = info["version"], info["runtime"], layout.platform_tag()
    cur = layout.read_current()
    if not u.is_newer(v, cur) or (layout.VERSIONS / v).exists():
        raise u.UpdateError("这个版本已经用过，请使用更高的新版本。")
    needed = not (layout.RUNTIMES / rt).is_dir()
    if needed and plat not in info["runtimes"]:
        raise u.UpdateError("缺少这台机器的运行环境，请重新打包。")
    digest = info["digest"]
    dbs = backup.databases(u.DATA_DIR)
    if not dbs or not (u.DATA_DIR / "changri.db").is_file():
        raise u.UpdateError("没有找到原数据，请核对数据目录。")
    print(f"只涉及一台机器 {target}，从 {cur} 更新至 {v}，涉及 {len(dbs)} 个资料库，全部官骰一起更新。")
    if not confirm:
        print("仅预览。核对机器和版本后再确认。", digest)
        return digest
    if __package__:
        from . import updateguard
    else:
        import updateguard  # 旧版首次接入，与本文件放在同一个受信目录。
    if bootstrap:  # 只放到本机待选目录不切换，实际安装仍要主账号确认。
        updateguard.check(u.DATA_DIR)
    if confirm != digest or fresh_policy()["channel"] != "gray":
        raise u.UpdateError("版本有变化或机器没有加入灰度名单，请重新核对。")
    root = layout.APP_ROOT / "gray"
    root.mkdir(mode=0o700, exist_ok=True)
    folder = root / digest
    with tempfile.TemporaryDirectory(dir=root) as tmp:
        work = Path(tmp)
        (work / "downloads").mkdir()
        (work / "target").write_text(target, encoding="utf-8")
        (work / "latest.json").write_bytes((source / "latest.json").read_bytes())
        if read_bundle(work, target)["digest"] != digest:
            raise u.UpdateError("准备期间版本有变化，请重新核对。")
        app = info["app"]
        app_path = work / Path(app["local"]).relative_to(source.resolve())
        checked_copy(app, app_path, u.sign_message(v, app["sha256"]), u.MAX_APP)
        if needed:
            item = info["runtimes"][plat]
            rt_path = work / Path(item["local"]).relative_to(source.resolve())
            checked_copy(item, rt_path, u.runtime_sign_message(rt, plat, item["sha256"]), u.MAX_RUNTIME)
        if bootstrap:
            saved = backup.make("update", f"{cur}_to_{v}", data_dir=u.DATA_DIR)
            check_backup(u.DATA_DIR, saved)
            if fresh_policy()["channel"] != "gray" or layout.read_current() != cur:
                raise u.UpdateError("接收版本已变更，请重新核对。")
            if needed:
                u._extract_runtime(rt_path, rt, layout.RUNTIMES)
            u._extract_app(app_path, v, rt, layout.VERSIONS)
            import time
            pending = dict(backup=str(saved), to=v, attempts=0, ts=int(time.time()))
            pending["from"] = cur
            with updateguard.gate(u.DATA_DIR):
                updateguard.check(u.DATA_DIR)
                u._pending_path(u.DATA_DIR).write_text(json.dumps(pending), encoding="utf-8")
                layout.write_current(v)
            return
        if folder.exists():
            raise u.UpdateError("这份灰度包已送过，请核对原包和当前版本。")
        work.rename(folder)
    with tempfile.NamedTemporaryFile(dir=root, delete=False) as f:
        f.write(digest.encode())
    Path(f.name).replace(root / "active")


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="在指定机器核对私下收到的灰度包")
    parser.add_argument("source", type=Path)
    parser.add_argument("install")
    parser.add_argument("--confirm", default="")
    parser.add_argument("--bootstrap-stopped", action="store_true", help="仅供首次安装，先停服并完整备份")
    args = parser.parse_args()
    stage(args.source, args.install, args.confirm, args.bootstrap_stopped)
