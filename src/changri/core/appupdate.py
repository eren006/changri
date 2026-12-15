"""团专属 App 的更新提示：1.3 以前的 App 自己不会查更新，玩家用它打开小手机时，页面顶上给一条「有新版 App」。
1.3 起 App 自己会查（见 packaging/android_app 的 Updater），这里不管。

只有真有人用老 App 打开小手机时才去问主页一次，之后 6 小时内不再问；问的时候只带小手机端口和 App 的代表色，
主页按请求来源 IP 认出是哪个团的，对不上就什么也不给。在后台线程里问，页面不等它。
"""
from __future__ import annotations

import json
import os
import re
import threading
import time
import urllib.request

BASE = "https://system.changri.work"
EVERY = 6 * 3600
_UA = re.compile(r"ChangriTeamApp/(\d{1,4})\.(\d{1,4})(?:\.(\d{1,4}))?(?![\d.])(?: Accent/([0-9a-fA-F]{6})(?![0-9a-zA-Z]))?")
_cache: dict[tuple[str, int], tuple[float, dict | None]] = {}
_lock = threading.Lock()
_last = [0.0]                       # 上次去问是什么时候：谁乱改 Host、User-Agent 也最多 20 秒问一次


def old_app(user_agent: str) -> tuple[tuple[int, int, int], str] | None:
    """1.3 以前的 App 打开的 → （版本, 代表色）；别的返回 None。"""
    m = _UA.search(user_agent or "")
    if not m:
        return None
    v = (int(m[1]), int(m[2]), int(m[3] or 0))
    return (v, (m[4] or "").lower()) if v < (1, 3, 0) else None


def clean(data) -> dict | None:
    f = data.get("found") if isinstance(data, dict) else None
    if not isinstance(f, dict) or not re.fullmatch(r"[A-Za-z0-9_-]{24,64}", str(f.get("key", ""))) or not re.fullmatch(r"\d{1,4}(\.\d{1,4}){1,3}", str(f.get("ver", ""))):
        return None
    return {"ver": f["ver"], "url": f"{BASE}/api/app/{f['key']}/"}


def _ask(accent: str, port: int) -> dict | None:
    if os.environ.get("CHANGRI_OFFLINE") == "1":            # 跑测试时不去问作者的服务器（见 updater.offline）
        return None
    req = urllib.request.Request(f"{BASE}/api/app-find?port={int(port)}&accent={accent}", headers={"User-Agent": "changri-bot"})
    with urllib.request.urlopen(req, timeout=8) as r:        # noqa: S310
        return clean(json.loads(r.read(4096).decode("utf-8")))


def _refresh(k: tuple[str, int]) -> None:
    try:
        got = _ask(*k)
    except Exception:  # noqa: BLE001  问不到就当没有，下次再问
        got = None
    _cache[k] = (time.time(), got)


def banner(user_agent: str, port: int) -> dict | None:
    """给页面用：要不要提示更新。第一次只是派人去问，下一页才会有。"""
    o = old_app(user_agent)
    if not o:
        return None
    k = (o[1], int(port))
    with _lock:
        ts, got = _cache.get(k, (0, None))
        if time.time() - ts > EVERY and time.time() - _last[0] > 20:
            _last[0] = time.time()
            _cache[k] = (time.time(), got)                 # 先占上，免得每个请求都去问
            if len(_cache) > 50:
                _cache.clear(); _cache[k] = (time.time(), got)
            threading.Thread(target=_refresh, args=(k,), daemon=True).start()
    return got if got and tuple(int(x) for x in got["ver"].split(".")) > o[0] else None
