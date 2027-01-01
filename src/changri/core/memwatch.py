"""内存看守：每 5 分钟看一眼这台机器还剩多少内存，快用光了就在本机后台提前提醒（errlog.note_low_memory，6 小时一条，不上报）。
起因：2026-12-18～19 三台 Windows 装机内存用光、报 MemoryError，装的人在后台看不出是怎么回事。
「快用光」：剩下的不到总内存的 5%（至少按 150MB 算）；Windows 上内存 + 虚拟内存的总额度（MemoryError 看的就是它）只剩不到 300MB 也算。
顺便每次把程序已经用完、但还攥在手里的内存还给系统（release_memory，作者 2026-12-19 定）：
Linux 上很多人同时打开网页以后，程序从 110MB 涨到 250MB 就不回落了，其实里面大半已经用完，只是没还；还一下能降回 120MB 左右。
"""
from __future__ import annotations

import threading
import time

CHECK_EVERY = 300
LOW_PCT = 0.05
LOW_MIN_MB = 150
COMMIT_LOW_MB = 300

_started = False


def is_low(m: dict | None) -> bool:
    if not m or not m.get("total"):
        return False
    if m.get("avail", 0) < max(LOW_MIN_MB, m["total"] * LOW_PCT):
        return True
    return m.get("commit_avail") is not None and m["commit_avail"] < COMMIT_LOW_MB


def is_fine(m: dict | None) -> bool:
    """明显松了：剩下的是「快用光」那条线的两倍以上。拿不到数字不算。"""
    if not m or not m.get("total") or m.get("avail", 0) < 2 * max(LOW_MIN_MB, m["total"] * LOW_PCT):
        return False
    return m.get("commit_avail") is None or m["commit_avail"] >= 2 * COMMIT_LOW_MB


def release_memory() -> None:
    """把用完的内存还给系统。Linux（glibc）用 malloc_trim，Windows 用 _heapmin；别的系统、拿不到这个函数就算了。"""
    import ctypes
    import sys
    try:
        if sys.platform.startswith("linux"):
            ctypes.CDLL("libc.so.6").malloc_trim(0)
        elif sys.platform.startswith("win"):
            ctypes.cdll.ucrtbase._heapmin()
    except (OSError, AttributeError):
        pass


def check_once() -> bool:
    """看一次；快用光了就提醒。返回这次有没有记提醒。"""
    from ..platform import meminfo
    from . import errlog
    if is_low(meminfo.machine()):
        return errlog.note_low_memory()
    return False


def _loop() -> None:
    time.sleep(60)                                  # 刚启动时内存还在涨，等一会儿再看
    while True:
        try:
            release_memory()
            check_once()
        except Exception:  # noqa: BLE001  看不了就算了，下次再看
            pass
        try:
            from . import diskwatch
            diskwatch.check_once()                  # 硬盘快满了也提前说（见 core/diskwatch.py）
        except Exception:  # noqa: BLE001
            pass
        time.sleep(CHECK_EVERY)


def start() -> None:
    global _started
    if _started:
        return
    _started = True
    threading.Thread(target=_loop, name="memwatch", daemon=True).start()
