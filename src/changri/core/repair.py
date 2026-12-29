"""紧急修复期间停止接单。先等在途操作，再锁定全部资料库，直至旧进程退出。"""
import asyncio
import contextlib
import functools
import hashlib
import json
import sqlite3
import threading
import time
from pathlib import Path

from . import updater
from ..platform import backup

_condition = threading.Condition()
_closed = False
_work = 0
_locks = []
_scheduler = None
_pending_task = None


def enter():
    global _work
    with _condition:
        if _closed:
            return False
        _work += 1
        return True


def leave(*_):
    global _work
    with _condition:
        _work -= 1
        _condition.notify_all()


def operation(fn):
    @functools.wraps(fn)
    async def guarded(*args, **kwargs):
        if not enter():
            return
        try:
            return await fn(*args, **kwargs)
        finally:
            leave()
    return guarded


def web(app, health):
    from flask import request, g

    @app.before_request
    def check_window():
        if request.path == health:
            return
        if not enter():
            return "正在更新，暂时不能操作。请稍后刷新页面，再核对刚才的操作是否成功。", 503, {"Retry-After": "5", "Cache-Control": "no-store"}
        g.repair_counted = True

    @app.teardown_request
    def finished(exc):
        if g.pop("repair_counted", False):
            leave()


def release():
    global _closed
    for c in _locks:
        c.close()
    _locks.clear()
    with _condition:
        _closed = False
    if _scheduler and _scheduler.running:
        _scheduler.resume()


def freeze(timeout=25):
    """安装由后台线程发起。当前请求本身不必等自己退出。"""
    from flask import has_request_context, g
    global _closed
    own = int(has_request_context() and g.get("repair_counted", False))
    with _condition:
        if _closed:
            raise updater.UpdateError("正在更新，请稍后刷新确认结果。")
        _closed = True
    try:
        if _scheduler and _scheduler.running:
            _scheduler.pause()
        until = time.monotonic() + timeout
        while True:
            busy = False
            if _scheduler:
                # 已交给执行器的任务即使还在等待，也必须完成。
                for executor in _scheduler._executors.values():
                    with executor._lock:
                        busy |= any(n for job,n in executor._instances.items() if job != "auto_update")
            with _condition:
                if not busy and _work <= own:
                    return
                if time.monotonic() >= until:
                    raise updater.UpdateError("还有操作没有完成，本次未更新。请等操作完成后再试。")
                _condition.wait(.1)
    except BaseException:
        release()
        raise


def inventory(data):
    files = backup.databases(data)
    if not files or data / "changri.db" not in files or not set((data/"bots").glob("*/seasons/*/changri.db")).issubset(files):
        raise updater.UpdateError("有季度资料无法备份，请先检查各季度资料是否齐全。")
    return files


def lock_files(data):
    for path in inventory(data):
        c = sqlite3.connect(path.resolve().as_uri()+"?mode=rw", uri=True, timeout=2, check_same_thread=False)
        _locks.append(c)
        c.execute("BEGIN IMMEDIATE")


def fingerprint(data):
    manifest = {}
    for path in inventory(data):
        with contextlib.closing(sqlite3.connect(path.resolve().as_uri()+"?mode=ro", uri=True)) as c:
            if not path.stat().st_size or c.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
                raise updater.UpdateError("资料检查未通过，请保留原版并联系维护者。")
        manifest[path.relative_to(data).as_posix()] = updater._sha256_file(path)
    return manifest


def validate_backup(pending, data):
    saved = Path(pending["backup"])
    if fingerprint(saved) != pending["inventory"] or set(pending["inventory"]) != {
            p.relative_to(data).as_posix() for p in inventory(data)}:
        raise updater.UpdateError("备份与本次更新不一致，已停止恢复。请保留现有资料并联系维护者。")
    return saved


def ticket(info, rows):
    return hashlib.sha256(json.dumps([info["version"], info["app"]["sha256"],
                          info.get("repair"), info.get("digest"), rows], ensure_ascii=True).encode()).hexdigest()


def authorize(info, data, confirm):
    from . import updateguard
    if not (info.get("repair") or info.get("gray")) or confirm != ticket(info, updateguard.review(data)):
        raise updater.UpdateError("版本或季度有变化，请重新检查更新，再核对受影响的季度。")


def arm(data):
    """新进程在任何入口开放前读取待确认记录。"""
    global _closed
    pending = updater.read_pending(data)
    if updater._pending_path(data).exists() and not pending:
        raise updater.UpdateError("更新记录无法读取，请保留资料并联系维护者。")
    if pending and pending.get("protected"):
        if pending.get("restoring"):
            raise updater.UpdateError("资料仍在恢复，请等待恢复完成。")
        _closed = True
        validate_backup(pending, data)
        return True
    return False


def install(driver):
    global _scheduler
    from nonebot_plugin_apscheduler import scheduler
    _scheduler = scheduler
    if not _closed:
        return

    from apscheduler.events import EVENT_SCHEDULER_STARTED
    scheduler.add_listener(lambda event: scheduler.pause(), EVENT_SCHEDULER_STARTED)
    if scheduler.running:
        scheduler.pause()

    async def verify():
        from . import autoupdate
        started = time.time()
        try:
            await asyncio.sleep(5)
            await asyncio.wait_for(autoupdate.post_check(started), timeout=360)
        except Exception:
            pass
        if updater.read_pending() is None:
            release()
            return
        updater.request_rollback("更新后的检查未完成，请稍后重试。")

    @driver.on_startup
    async def start_check():
        global _pending_task
        _pending_task = asyncio.create_task(verify())


def cutover(data, info, confirm, extra, old):
    """仅主账号确认过的目标，或空闲时普通更新。最后的写锁一直持有至进程退出。"""
    from . import updateguard
    from .gray import guard
    version = info["version"]
    guard(info, bool(extra.get("auto")))
    freeze()
    try:
        with updateguard.gate(data):
            if updater._pending_path(data).exists() or updater.layout.read_current() != old:
                raise updater.UpdateError("上次更新还没结束，请稍后再检查。")
            lock_files(data)
            if confirm:
                authorize(info, data, confirm)
            else:
                updateguard.check(data)
            import uuid
            saved = backup.make("update", f"{old}_to_{version}_{uuid.uuid4().hex[:8]}", data_dir=data)
            pending = dict(extra, protected=True, backup=str(saved), inventory=fingerprint(saved),
                           to=version, attempts=0, ts=int(time.time()))
            pending["from"] = old
            validate_backup(pending, data)
            if confirm:
                authorize(info, data, confirm)
            else:
                updateguard.check(data)
            if info.get("gray"):
                from .gray import fresh_policy, candidate
                selected = candidate()
                policy = fresh_policy()
                if (policy["channel"] != "gray" or not selected or selected["digest"] != info["digest"]
                        or (extra.get("auto") and policy["paused"])):
                    raise updater.UpdateError("灰度版本或接收范围变了，请重新检查更新。")
            updater.write_pending(data, pending)
            try:
                updater.layout.write_current(version)
            except BaseException:
                updater._pending_path(data).unlink(missing_ok=True)
                raise
        return {"from": old, "to": version, "backup": str(saved), "protected": True}
    except BaseException:
        release()
        raise


def compare(data, pending):
    """所有季逐表比对旧字段。运行中会更新的设置和内部计数单独处理。"""
    saved = validate_backup(pending, data)
    for rel in pending["inventory"]:
        with contextlib.closing(sqlite3.connect((data/rel).resolve().as_uri()+"?mode=ro", uri=True)) as c:
            c.execute("ATTACH DATABASE ? AS old", ((saved/rel).resolve().as_uri()+"?mode=ro",))
            if c.execute("PRAGMA main.quick_check").fetchall() != [("ok",)]:
                raise updater.UpdateError("更新后的资料无法读取，已停止开放。")
            for (name,) in c.execute("SELECT name FROM old.sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"):
                table = '"' + name.replace('"','""') + '"'
                fields = ','.join('"'+r[1].replace('"','""')+'"' for r in c.execute(f"PRAGMA old.table_info({table})"))
                where = ""
                if name == "config":
                    where = "WHERE key NOT GLOB 'update_*' AND key NOT GLOB 'heartbeat:*' AND key NOT GLOB 'ext_*'"
                query = f"SELECT {fields},count(*) FROM {{}}.{table} {where} GROUP BY {fields}"
                if c.execute(query.format("old")+" EXCEPT "+query.format("main")+" LIMIT 1").fetchone():
                    raise updater.UpdateError("有原来的资料未能完整保留，已停止开放。")
