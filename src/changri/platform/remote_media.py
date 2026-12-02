"""按需下载的大文件（匿名舞会的背景音乐、季末海报的皮肤图）：安装包里不带，第一次用到时从主页下载一次，校验后存进 data/media/。

哪些文件、校验值多少，写在 changri/remote_media.json（发布者改了文件就重新生成，见 packaging/build.py --refresh-remote-media）。
开发时文件就在包里，直接用；安装后：包里 → 运行环境的 changri-media/ → data/media/ → 下载。
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import threading
import time
import urllib.parse
import urllib.request
from pathlib import Path

from ..paths import DATA_DIR, PKG_DIR

MANIFEST = PKG_DIR / "remote_media.json"
DEFAULT_BASE = "https://system.changri.work/media/"
MAX_SIZE = 30 * 1024 * 1024

_locks: dict[str, threading.Lock] = {}
_locks_guard = threading.Lock()


class MediaError(Exception):
    pass


def manifest() -> dict[str, dict]:
    try:
        return json.loads(MANIFEST.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def cache_dir() -> Path:
    return DATA_DIR / "media"


def base_url() -> str:
    return os.environ.get("CHANGRI_MEDIA_URL") or DEFAULT_BASE


def is_remote(rel: str) -> bool:
    return rel in manifest()


def _lock_for(rel: str) -> threading.Lock:
    with _locks_guard:
        return _locks.setdefault(rel, threading.Lock())


def fetch(rel: str) -> Path:
    """确保 data/media/<rel> 在本地（没有就下载、校验）。返回本地路径；下载或校验失败抛 MediaError。"""
    item = manifest().get(rel)
    if not item:
        raise MediaError(f"{rel} 不是按需下载的文件")
    target = cache_dir() / rel
    if target.is_file():
        return target
    with _lock_for(rel):                       # 好几个人同时点开：只下载一次
        if target.is_file():
            return target
        url = urllib.parse.urljoin(base_url(), urllib.parse.quote(rel))
        scheme = urllib.parse.urlparse(url).scheme
        if scheme != "https" and not os.environ.get("CHANGRI_MEDIA_URL"):
            raise MediaError("下载地址必须是 https")
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_name(target.name + ".part")
        h, size = hashlib.sha256(), 0
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "changri-bot-media"})
            with urllib.request.urlopen(req, timeout=60) as r, open(tmp, "wb") as f:
                while chunk := r.read(1 << 16):
                    size += len(chunk)
                    if size > MAX_SIZE:
                        raise MediaError("文件太大，已拒绝")
                    h.update(chunk)
                    f.write(chunk)
        except MediaError:
            tmp.unlink(missing_ok=True)
            raise
        except Exception as e:  # noqa: BLE001
            tmp.unlink(missing_ok=True)
            logging.getLogger("changri.media").info("素材下载失败 %s：%s：%s", rel, type(e).__name__, str(e)[:200])
            raise MediaError("网络暂时不通，没下载下来") from e
        if h.hexdigest() != item["sha256"]:
            tmp.unlink(missing_ok=True)
            raise MediaError("下载的文件校验不对，已丢弃")
        os.replace(tmp, target)
        return target


# ---------- 提前下好：后台选了曲子、机器人启动后，先在后台把文件备好，第一个点播放的人不用干等 ----------

RETRY = (30, 120, 600, 1800)                 # 没下成，隔多久再试（秒）；还不行就等下一次 6 小时的检查
_prep: dict[str, str] = {}                    # rel → "loading" / "failed"


def ready(rel: str) -> Path | None:
    """本机已经有了就返回路径，没有不去下载。"""
    from .layout import MEDIA_DIR
    return next((p for p in (PKG_DIR / rel, MEDIA_DIR / rel, cache_dir() / rel) if p.is_file()), None)


def state(rel: str) -> str:
    """ready 备好了 / loading 正在下 / failed 没下成（会再试）/ none 还没开始。"""
    return "ready" if ready(rel) else _prep.get(rel, "none")


def version(rel: str) -> str:
    """文件的短校验值：放进网址里，换了文件网址就变，手机可以放心缓存。"""
    return str(manifest().get(rel, {}).get("sha256", ""))[:12]


def prefetch(rel: str) -> None:
    """在后台线程里备好，马上返回。已经有了、正在下的不重复。"""
    if not is_remote(rel) or ready(rel):
        return
    with _locks_guard:
        if _prep.get(rel) == "loading":
            return
        _prep[rel] = "loading"
    threading.Thread(target=_prepare, args=(rel,), daemon=True, name="media-prefetch").start()


def _prepare(rel: str) -> None:
    for wait in (0, *RETRY):
        if wait:
            time.sleep(wait)
        try:
            fetch(rel)
            _prep.pop(rel, None)
            return
        except Exception:  # noqa: BLE001  包括写不进磁盘：都等会儿再试
            _prep[rel] = "loading"
    _prep[rel] = "failed"


def local_path(rel: str) -> Path:
    """按需下载的文件在本机的位置：开发时在包里；安装后先找运行环境的 changri-media/、再找 data/media/，都没有就下载。
    失败抛 MediaError（调用方自己决定怎么退回）。"""
    from .layout import MEDIA_DIR
    for p in (PKG_DIR / rel, MEDIA_DIR / rel):
        if p.is_file():
            return p
    return fetch(rel)
