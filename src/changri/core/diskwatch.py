"""硬盘看守：每 5 分钟看一眼放资料的那块硬盘还剩多少（跟内存一起，core/memwatch.py 的线程），快满了就在本机后台提前提醒。只存本机，不发给作者。
起因：2026-12-29 一台 Windows 装机硬盘满了，一分多钟里什么都存不进去：指令没回应，群里说的话没记进复盘，装的人事先完全不知道。
两档：low 快满了（剩下不到 2GB；硬盘本来就小的，不到总共的十分之一）、full 满了（不到 300MB）。
腾出来以后要比那条线多出一截才算好，免得在线上来回跳、反复通知。
现在满不满直接看硬盘，不看报错日志里记没记：真满了的时候日志也写不进去。
"""
from __future__ import annotations

import shutil
import sys

from ..paths import DATA_DIR

MB = 1024 * 1024
LOW_MB = 2048
FULL_MB = 300
_last = ""                       # 上次看的结果，判断「腾够了没有」用


def usage_of(path) -> dict | None:
    """{"total": 总共, "free": 还能用的}，MB。看不了返回 None。"""
    try:
        u = shutil.disk_usage(path)
    except (OSError, ValueError):
        return None
    return {"total": u.total // MB, "free": u.free // MB} if u.total else None


def space() -> dict | None:
    return usage_of(DATA_DIR)


def level(d: dict | None, before: str = "") -> str:
    """"" 够用 / low 快满了 / full 满了。before 是上一次的结果。"""
    if not d or not d.get("total"):
        return ""
    line = min(LOW_MB, d["total"] // 10)
    if d["free"] < (FULL_MB * 2 if before == "full" else FULL_MB):
        return "full"
    return "low" if d["free"] < (line * 3 // 2 if before else line) else ""


def state() -> str:
    global _last
    _last = level(space(), _last)
    return _last


def _size(mb: int) -> str:
    return f"{mb / 1024:.1f}".removesuffix(".0") + "GB" if mb >= 1024 else f"{mb}MB"


def where() -> str:
    """「C 盘」；不是 Windows 就叫「硬盘」。"""
    drive = DATA_DIR.drive.rstrip(":")
    return f"{drive.upper()} 盘" if len(drive) == 1 else "硬盘"


def title(st: str) -> str:
    return f"{where()}{'满了' if st == 'full' else '快满了'}，请清理出一些空间"


def status_text() -> str:
    d = space()
    return f"{where()}现在只剩 {_size(d['free'])}（一共 {_size(d['total'])}）。" if d else ""


def what(st: str) -> str:
    return ("长日bot 存不进东西了：指令可能没回应，群里说的话也可能记不进复盘。" if st == "full" else
            "真满了以后，长日bot 就存不进东西：指令会没回应，群里说的话也记不进复盘。")


def steps() -> list[str]:
    win = sys.platform.startswith("win")
    return [("清空回收站，再删掉不用的大文件（下载的视频、安装包、压缩包之类），腾出 5GB 以上" if win else
             "删掉这台服务器上不用的大文件和旧备份，腾出 5GB 以上；不会删的话，到你买服务器的地方（比如腾讯云、阿里云的控制台）把硬盘加大一点"),
            "这台机器上挂着 QQ 小号的，QQ 收到的图片和视频很占地方，可以在 QQ 的设置里清理",
            "不要删长日bot 的文件夹，你们的记录都在里面",
            "腾出来以后机器人还是没反应，就把长日bot 关掉再重新打开"]


def how() -> str:
    return "怎么办：" + "；".join(f"{i}. {x}" for i, x in enumerate(steps(), 1)) + "。"


def check_once() -> bool:
    """看一次；快满了就记一条提醒。返回这次有没有记。"""
    from . import errlog
    st = state()
    return errlog.note_disk(st) if st else False
