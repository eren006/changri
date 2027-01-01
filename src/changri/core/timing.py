"""本机最近一小时的粗粒度计数。不保存参数、消息或异常内容。"""
import functools
import threading
import time
from collections import deque
from contextlib import contextmanager

_lock = threading.Lock()
_minutes = deque(maxlen=60)
_labels = {"jobs": "定时任务", "queue": "发送等待", "official": "官骰发送", "small": "小号发送",
           "route": "核对群所属季度", "duplicate": "拦下重复操作"}


def record(kind, elapsed=0, failed=False):
    if kind not in _labels:
        return
    with _lock:
        now = int(time.monotonic() // 60)
        if not _minutes or _minutes[-1][0] != now:
            _minutes.append((now, {}))
        row = _minutes[-1][1].setdefault(kind, [0, 0, 0, 0])
        row[0] += 1
        row[1] += int(failed)
        row[2] += elapsed
        row[3] = max(row[3], elapsed)


@contextmanager
def measure(kind):
    start = time.monotonic()
    failed = True
    try:
        yield
        failed = False
    finally:
        record(kind, time.monotonic() - start, failed)


def _totals():
    totals = {}
    with _lock:
        now = int(time.monotonic() // 60)
        for minute, rows in _minutes:
            if now - minute >= 60:
                continue
            for kind, (n, errors, elapsed, longest) in rows.items():
                count, bad, total, peak = totals.get(kind, (0, 0, 0, 0))
                totals[kind] = (count+n, bad+errors, total+elapsed, max(peak, longest))
    return totals


def route_stats():
    row = _totals().get("route")
    if not row:
        return None
    count, failed, elapsed, peak = row
    return dict(count=count, failed=failed, average=round(elapsed*1000/count), peak=round(peak*1000))


def summary():
    return [f"近一小时 · {_labels[k]} {n} 次" + ("" if k == "duplicate" else
            f"，中断 {bad} 次，平均 {total*1000/n:.0f} 毫秒，最长 {peak*1000:.0f} 毫秒")
            for k, (n, bad, total, peak) in _totals().items()]


def monitor_jobs(decorate):
    """在进入每个工作区之后计时，不改变原任务的名字、参数和异常传播。"""
    @functools.wraps(decorate)
    def register(fn):
        @functools.wraps(fn)
        async def timed(*args, **kwargs):
            with measure("jobs"):
                return await fn(*args, **kwargs)
        return decorate(timed)
    return register
