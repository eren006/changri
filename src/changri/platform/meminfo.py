"""内存：这台机器总共多少、还剩多少，长日bot 自己占多少，谁占得最多。只用标准库（看门进程也要用，不能拖进别的东西）。

起因：2026-12-18～19 三台 Windows 装机报 MemoryError（整机内存用光）。Windows 系统自己就占 1.5G 左右，2G 的服务器很挤，
同一台上常常还开着海豹骰、挂着 QQ 的程序（NapCat 之类）。用途：
- 使用情况上报带上总内存 / 还剩多少 / 长日bot 占多少（core/usage.py），作者能看出哪些机器紧；
- 内存快用光时在本机后台用大白话提醒，列出占得最多的几个程序（core/memwatch.py）；
- 看门进程看着长日bot 自己占多少，太大就挑半夜重启一次（platform/supervisor.py）。
拿不到的一律返回 None / 空，不报错。数字都是 MB。
"""
from __future__ import annotations

import os
import subprocess
import sys

WIN = sys.platform.startswith("win")
MB = 1024 * 1024


# ---------- 整台机器 ----------

def machine() -> dict | None:
    """{"total": 总内存, "avail": 还能用的}；Windows 另有 commit_total / commit_avail（内存 + 虚拟内存的总额度，
    MemoryError 就是这个用光了）。拿不到返回 None。"""
    try:
        return _machine_win() if WIN else _machine_linux()
    except Exception:  # noqa: BLE001
        return None


def _machine_linux() -> dict | None:
    info = {}
    with open("/proc/meminfo", encoding="ascii", errors="replace") as f:
        for line in f:
            k, _, v = line.partition(":")
            parts = v.split()
            if parts and parts[0].isdigit():
                info[k.strip()] = int(parts[0]) // 1024          # kB → MB
    if "MemTotal" not in info:
        return None
    avail = info.get("MemAvailable", info.get("MemFree", 0) + info.get("Cached", 0))
    return {"total": info["MemTotal"], "avail": avail}


def _machine_win() -> dict | None:
    import ctypes
    from ctypes import wintypes

    class MEMORYSTATUSEX(ctypes.Structure):
        _fields_ = [("dwLength", wintypes.DWORD), ("dwMemoryLoad", wintypes.DWORD),
                    ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]
    st = MEMORYSTATUSEX()
    st.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
    if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(st)):
        return None
    return {"total": st.ullTotalPhys // MB, "avail": st.ullAvailPhys // MB,
            "commit_total": st.ullTotalPageFile // MB, "commit_avail": st.ullAvailPageFile // MB}


# ---------- 某个进程 ----------

def process(pid: int | None = None) -> int | None:
    """这个进程占了多少内存（MB）。Windows 报「专用内存」（算进总额度里的那部分，MemoryError 看的就是它），Linux 报常驻内存。
    pid 不填就是自己。拿不到返回 None。"""
    try:
        return _process_win(pid) if WIN else _process_linux(pid)
    except Exception:  # noqa: BLE001
        return None


def _process_linux(pid: int | None) -> int | None:
    with open(f"/proc/{pid or 'self'}/status", encoding="ascii", errors="replace") as f:
        for line in f:
            if line.startswith("VmRSS:"):
                return int(line.split()[1]) // 1024
    return None


def _process_win(pid: int | None) -> int | None:
    import ctypes
    from ctypes import wintypes

    class PMC(ctypes.Structure):
        _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD),
                    ("PeakWorkingSetSize", ctypes.c_size_t), ("WorkingSetSize", ctypes.c_size_t),
                    ("QuotaPeakPagedPoolUsage", ctypes.c_size_t), ("QuotaPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t), ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                    ("PagefileUsage", ctypes.c_size_t), ("PeakPagefileUsage", ctypes.c_size_t),
                    ("PrivateUsage", ctypes.c_size_t)]
    k32 = ctypes.windll.kernel32
    k32.OpenProcess.restype = wintypes.HANDLE
    k32.GetCurrentProcess.restype = wintypes.HANDLE
    own = not pid or pid == os.getpid()
    h = k32.GetCurrentProcess() if own else k32.OpenProcess(0x1000 | 0x0010, False, int(pid))   # QUERY_LIMITED_INFORMATION | VM_READ
    if not h:
        return None
    try:
        c = PMC()
        c.cb = ctypes.sizeof(PMC)
        fn = getattr(k32, "K32GetProcessMemoryInfo", None) or ctypes.windll.psapi.GetProcessMemoryInfo
        if not fn(wintypes.HANDLE(h), ctypes.byref(c), c.cb):
            return None
        return (c.PrivateUsage or c.WorkingSetSize) // MB
    finally:
        if not own:
            k32.CloseHandle(wintypes.HANDLE(h))


# ---------- 谁占得最多（只给本机后台看，不上报） ----------

# 常见程序换成大家认得的名字
FRIENDLY = (("sealdice", "海豹骰"), ("napcat", "NapCat（挂 QQ 的程序）"), ("lagrange", "Lagrange（挂 QQ 的程序）"),
            ("llonebot", "LLOneBot（挂 QQ 的程序）"), ("qq.exe", "QQ"), ("qq", "QQ"), ("go-cqhttp", "go-cqhttp（挂 QQ 的程序）"),
            ("msedge", "Edge 浏览器"), ("chrome", "Chrome 浏览器"), ("firefox", "火狐浏览器"), ("mysqld", "MySQL 数据库"),
            ("java", "Java 程序（比如我的世界服务器）"), ("node", "Node 程序"), ("docker", "Docker"), ("bt", "宝塔面板"),
            ("baota", "宝塔面板"), ("explorer.exe", "Windows 资源管理器"), ("msmpeng", "Windows 自带的杀毒软件"),
            ("svchost.exe", "Windows 系统服务"), ("w3wp", "IIS 网站"))


def friendly(name: str) -> str:
    low = name.lower()
    for mark, nice in FRIENDLY:
        if low == mark or low.startswith(mark):
            return nice
    return name


def top_processes(n: int = 5, mine: set[int] | None = None) -> list[tuple[str, int]]:
    """占内存最多的几个程序（同名的合在一起）：[(名字, MB)]。长日bot 自己（mine 里的进程号）叫「长日bot」。拿不到返回空。"""
    mine = set(mine or ()) | {os.getpid(), os.getppid()}
    try:
        rows = _ps_win() if WIN else _ps_linux()
    except Exception:  # noqa: BLE001
        return []
    agg: dict[str, int] = {}
    for pid, name, mb in rows:
        key = "长日bot" if pid in mine else friendly(name)
        agg[key] = agg.get(key, 0) + mb
    return sorted(((k, v) for k, v in agg.items() if v >= 20), key=lambda kv: -kv[1])[:n]


def _ps_linux() -> list[tuple[int, str, int]]:
    out = []
    for d in os.listdir("/proc"):
        if not d.isdigit():
            continue
        name, rss = "", 0
        try:
            with open(f"/proc/{d}/status", encoding="utf-8", errors="replace") as f:
                for line in f:
                    if line.startswith("Name:"):
                        name = line.split(None, 1)[1].strip()
                    elif line.startswith("VmRSS:"):
                        rss = int(line.split()[1]) // 1024
                        break
        except OSError:
            continue
        if name and rss:
            out.append((int(d), name, rss))
    return out


def _ps_win() -> list[tuple[int, str, int]]:
    """tasklist 的「内存使用」是工作集，各语言的 Windows 都是「数字 + K」，中间可能有逗号或点。"""
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    raw = subprocess.run(["tasklist", "/fo", "csv", "/nh"], capture_output=True, timeout=15, creationflags=flags).stdout
    text = raw.decode("mbcs" if sys.platform.startswith("win") else "utf-8", errors="replace")   # 中文 Windows 的程序名是本机编码
    out = []
    for line in text.splitlines():
        cols = [c.strip().strip('"') for c in line.split('","')]
        if len(cols) < 5 or not cols[1].strip('"').isdigit():
            continue
        digits = "".join(ch for ch in cols[4] if ch.isdigit())
        if digits:
            out.append((int(cols[1].strip('"')), cols[0].strip('"'), int(digits) // 1024))
    return out
