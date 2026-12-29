"""在线更新：从发布者的主页拉新版本，校验签名后装到新的版本目录，切换 current，看门进程重启后生效；新版本起不来就自动切回。

latest.json（发布者用 packaging/build.py 生成并签名）：
  version / notes
  app       {url, sha256, signature, size}            只有程序代码（几百 KB）
  runtime   运行环境编号（Python + 依赖 + 字体）
  runtimes  {平台: {url, sha256, signature, size}}     这台机器上还没有这个运行环境时才下载
  full      {平台: {url, sha256, size}}                全新安装用的完整包（get.sh 和下载页用）

流程：下载 → 校验 sha256 和 Ed25519 签名（公钥内置，主页被改也推不进恶意代码）→ 解压到 versions/<版本>/
→ 备份所有数据库 → 写「待确认」标记 → 改写 current → 进程退出，看门进程用新版本拉起。
新版本 90 秒内连续崩溃 3 次：看门进程把数据库恢复成更新前的备份、current 改回旧版本（见 rollback_if_failing）。
新版本跑起来了但升级后检查没通过（core/autoupdate.post_check）：子进程退出码 4，看门进程同样回滚（rollback_now）。
data/ 永远不碰；下载的包装完就删，旧版本只留最近 3 个。开发时（直接从源码运行）不能在线更新。
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import shutil
import ssl
import tarfile
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path

import logging

from ..paths import DATA_DIR
from ..platform import layout

DEFAULT_URL = "https://system.changri.work/latest.json"
MAX_APP = 30 * 1024 * 1024
MAX_RUNTIME = 250 * 1024 * 1024
MAX_ATTEMPTS = 3
HEALTHY_AFTER = 90           # 新版本连续跑这么多秒就算成功
RESTART_CODE = 3             # 「请重启我」：看门进程重新拉起（current 变了就换新版本）
ROLLBACK_CODE = 4            # 「升级后检查没通过，请回滚」：看门进程恢复数据库、切回旧版本

_lock = threading.Lock()


class UpdateError(Exception):
    """带着中文说明，可以直接显示给用户。"""


# ---------- 版本 ----------

def current_version() -> str:
    """装好的：current 文件里写的那个版本（刚装完更新、还没重启时就已经是新版本）；开发时：包里的 VERSION。"""
    return (layout.read_current() if layout.INSTALLED else "") or layout.package_version()


def parse_version(v: str) -> tuple[int, ...]:
    return tuple(int(x) for x in v.split(".")) if layout.VERSION_RE.match(v or "") else ()


def is_newer(latest: str, current: str) -> bool:
    a, b = parse_version(latest), parse_version(current)
    return bool(a) and a > b


# ---------- 签名 ----------

def sign_message(version: str, sha256: str) -> bytes:
    return f"changri-bot-update\n{version}\n{sha256}".encode()


def repair_message(version, runtime, sha, reason):
    """单独授权本次修复。旧版仍然能核对原来的程序包签名。"""
    return json.dumps(["changri-repair-v1", version, runtime, sha, reason], separators=(",", ":")).encode()


def verified_repair(manifest):
    permit = manifest.get("repair")
    if not isinstance(permit, dict):
        return ""
    reason = permit.get("reason")
    if not isinstance(reason, str) or not 1 <= len(reason.strip()) <= 160:
        return ""
    msg = repair_message(manifest["version"], manifest["runtime"], manifest["app"]["sha256"], reason)
    sig = permit.get("signature")
    return reason if isinstance(sig, str) and _verify(msg, sig) else ""


def runtime_sign_message(runtime: str, plat: str, sha256: str) -> bytes:
    return f"changri-bot-runtime\n{runtime}\n{plat}\n{sha256}".encode()


def _verify(message: bytes, signature_b64: str, pubkey_b64: str | None = None) -> bool:
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    if pubkey_b64 is None:
        from .update_pubkey import PUBLIC_KEY_B64 as pubkey_b64
    try:
        Ed25519PublicKey.from_public_bytes(base64.b64decode(pubkey_b64)).verify(base64.b64decode(signature_b64), message)
        return True
    except (InvalidSignature, ValueError):
        return False


def verify_signature(version: str, sha256: str, signature_b64: str, pubkey_b64: str | None = None) -> bool:
    return _verify(sign_message(version, sha256), signature_b64, pubkey_b64)


# ---------- 取清单 ----------

def _allow_insecure() -> bool:
    return os.environ.get("CHANGRI_UPDATE_ALLOW_FILE") == "1"       # 只给测试用


def offline() -> bool:
    """跑测试 / 发版检查时（tests/run.py 设的）：不去问作者的服务器。
    不然开发机的 IP 会在作者的监控后台里冒出一台「版本不明」的老版本机器（作者 2026-12-13 见过两台）。本机地址和本地文件照常。"""
    return os.environ.get("CHANGRI_OFFLINE") == "1"


def _local(url: str) -> bool:
    u = urllib.parse.urlparse(url)
    return u.scheme == "file" or (u.hostname or "") in ("127.0.0.1", "localhost", "::1")


def _open(url: str, timeout: float, headers: dict | None = None):
    scheme = urllib.parse.urlparse(url).scheme
    if offline() and not _local(url):
        raise UpdateError("测试中，不联网检查更新。")
    if scheme != "https" and not (_allow_insecure() and scheme in ("file", "http")):
        raise UpdateError("更新地址必须是 https。")
    req = urllib.request.Request(url, headers={"User-Agent": "changri-bot-updater", **(headers or {})})
    return urllib.request.urlopen(req, timeout=timeout, context=_ssl_context())


def _ssl_context() -> ssl.SSLContext:
    """每次联网都现建一份：Python 3.12 起 urlopen 不传 context 时，进程里第一次联网建的那份会一直沿用。
    Windows 服务器上缺的根证书后来被装上了（比如用浏览器打开过一次主页），不现建的话要重启长日bot 才认。"""
    return ssl.create_default_context()


def manifest_url() -> str:
    return os.environ.get("CHANGRI_UPDATE_URL") or DEFAULT_URL


def _item(base_url: str, d, signed: bool = True) -> dict:
    if not isinstance(d, dict):
        raise UpdateError("更新信息不完整，已忽略。")
    sha, sig = str(d.get("sha256", "")).lower(), str(d.get("signature", ""))
    if not re.fullmatch(r"[0-9a-f]{64}", sha) or (signed and not sig):
        raise UpdateError("更新信息不完整，已忽略。")
    url = urllib.parse.urljoin(base_url, str(d.get("url", "")))
    if urllib.parse.urlparse(url).netloc != urllib.parse.urlparse(base_url).netloc and not _allow_insecure():
        raise UpdateError("更新包不在同一个站点上，已拒绝。")
    return {"url": url, "sha256": sha, "signature": sig, "size": int(d.get("size") or 0)}


def fetch_manifest(url: str | None = None) -> dict:
    url = url or manifest_url()
    try:
        with _open(url, 10) as r:
            data = json.loads(r.read(500_000).decode("utf-8"))
    except UpdateError:
        raise
    except Exception as e:  # noqa: BLE001
        why = str(getattr(e, "reason", "") or e)[:200]
        logging.getLogger("changri.updater").info("连不上更新服务器：%s：%s", type(e).__name__, why)   # 原文留给日志，页面上只说人话
        raise UpdateError("连不上更新服务器，可能是网络暂时不通。过几分钟再点一次；一直不行就检查这台服务器能不能上网。") from e
    if not isinstance(data, dict):
        raise UpdateError("更新信息的格式不对。")
    version, runtime = str(data.get("version", "")), str(data.get("runtime", ""))
    if not parse_version(version) or not layout.RUNTIME_RE.match(runtime):
        raise UpdateError("更新信息不完整，已忽略。")
    runtimes = {k: _item(url, v) for k, v in (data.get("runtimes") or {}).items()}
    return {"repair": verified_repair(data), "version": version, "notes": str(data.get("notes", ""))[:2000], "app": _item(url, data.get("app")),
            "runtime": runtime, "runtimes": runtimes, "size": int((data.get("app") or {}).get("size") or 0),
            "changes": parse_changes(data.get("changes"))}


# ---------- 测试通道 ----------
# 作者在监控后台把几台机器标成「测试用户」（作者 2026-12-02 定）：这些机器除了 latest.json，还看一份 latest-beta.json，
# 哪份的版本新就装哪份。作者先发到测试通道，测好了在发版日把同一个包原样推给所有人（tools/ship.py）。
# 名单在作者那边，这台机器是不是测试用户由使用情况上报的回复告诉它（core/usage.report），存在全局设置 update_beta。

BETA_KEY = "update_beta"


def is_beta() -> bool:
    try:
        from .db import get_config
        return get_config(BETA_KEY, "") == "1"
    except Exception:  # noqa: BLE001  库还没建好（刚装、测试里）：当不是测试用户
        return False


def set_beta(on: bool) -> None:
    from .db import get_config, set_config
    if (get_config(BETA_KEY, "") == "1") != bool(on):
        set_config(BETA_KEY, "1" if on else "")


def flag(name):
    from .db import get_config
    try:
        return get_config("update_" + name, "") == "1"
    except Exception:
        return False


def paused():
    return flag("paused")


def set_policy(d):
    from .db import set_config
    channel = d.get("channel")
    valid = channel in ("gray", "beta", "stable") and type(d.get("paused")) is bool
    if not flag("managed") and (channel == "gray" or d.get("paused") or d.get("managed")):
        set_config("update_managed", "1")
    set_beta(valid and channel == "beta")
    for key, value in (("gray", valid and channel == "gray"), ("paused", not valid or d["paused"])):
        if flag(key) != value:
            set_config("update_" + key, "1" if value else "")
    return valid


def beta_url(url: str | None = None) -> str:
    """测试通道的清单：和正式清单同一个目录，叫 latest-beta.json。"""
    url = url or manifest_url()
    base, _, _name = url.rpartition("/")
    return f"{base}/latest-beta.json"


def fetch_best(url: str | None = None) -> dict:
    """按接收范围择新。同版本优先正式版，灰度包只从本机读取。"""
    m = fetch_manifest(url)
    gray = flag("gray")
    if not (gray or is_beta()):
        return m
    try:
        b = fetch_manifest(beta_url(url))
    except UpdateError:
        b = None
    if b and is_newer(b["version"], m["version"]):
        m = {**b, "beta": True}
    if gray:
        from .gray import candidate
        g = candidate()
        if g and is_newer(g["version"], m["version"]):
            return g
    return m


def parse_changes(raw) -> list[dict]:
    """latest.json 里的「changes」：最近几个版本各自的「新功能 / 修 bug」，新的在前（0.21.7 起才有）。格式不对的条目丢掉。"""
    out = []
    for e in (raw if isinstance(raw, list) else [])[:30]:
        if not isinstance(e, dict) or not parse_version(str(e.get("version", ""))):
            continue

        def items(k):
            v = e.get(k)
            return [str(x).strip()[:300] for x in (v if isinstance(v, list) else [])[:30] if str(x).strip()]
        out.append({"version": str(e["version"]), "date": str(e.get("date", ""))[:10], "features": items("features"), "fixes": items("fixes"),
                    "auto": e.get("auto") is not False,          # 作者标了 "auto": false：这一版不自动更新，只能主人手动点
                    "urgent": e.get("urgent") is True})          # 作者标了 "urgent": true：不等落后几个版本，空闲时就自动更新
    return out


def pending_changes(changes: list[dict], current: str, latest: str) -> list[dict]:
    """从当前版本到最新版本之间（不含当前、含最新）每个版本的改动，新的在前。"""
    cur, top = parse_version(current), parse_version(latest)
    rows = [c for c in changes if cur < parse_version(c["version"]) <= top]
    return sorted(rows, key=lambda c: parse_version(c["version"]), reverse=True)


def remember_changes(changes: list[dict]) -> None:
    """每次检查更新都把各版本的「更新了什么」存一份（全局设置 update_changes）。
    更新装好以后就没有「新版本」了，「更新」页靠这份说明「现在这一版更新了什么」（以前更新完就看不到了）。"""
    import json
    from .db import set_config
    if changes:
        set_config("update_changes", json.dumps(changes[:30], ensure_ascii=False))


def installed_changes(current: str, since: str = "") -> list[dict]:
    """现在这一版更新了什么：since（上一次自动更新前的版本）比当前旧，就列出 since 之后到当前的每一版；否则只列当前这一版。新的在前。"""
    import json
    from .db import get_config
    try:
        changes = parse_changes(json.loads(get_config("update_changes", "") or "[]"))
    except ValueError:
        return []
    cur = parse_version(current)
    low = parse_version(since) if since and is_newer(current, since) else None
    rows = [c for c in changes if (low < parse_version(c["version"]) <= cur if low else parse_version(c["version"]) == cur)]
    return sorted(rows, key=lambda c: parse_version(c["version"]), reverse=True)


def update_badge() -> str:
    """设置平台「更新」入口要不要出小红点：有比当前新的版本、而且主人没点过「这个版本先不更新」，返回那个版本号；否则空。"""
    from .db import get_config
    latest = get_config("update_latest", "")
    if not latest or not is_newer(latest, current_version()):
        return ""
    return "" if get_config("update_skip", "") == latest else latest


def check(url: str | None = None) -> dict:
    m = fetch_best(url)
    cur = current_version()
    rt_needed = layout.INSTALLED and not (layout.RUNTIMES / m["runtime"]).is_dir()
    size = m["app"]["size"] + (m["runtimes"].get(layout.platform_tag(), {}).get("size", 0) if rt_needed else 0)
    pend = pending_changes(m["changes"], cur, m["version"])
    remember_changes(m["changes"])
    feats = [x for c in pend for x in c["features"]]           # 跳过了几个版本的，合成一份列出来，不按版本分
    fixes = [x for c in pend for x in c["fixes"]]
    return {**m, "current": cur, "newer": is_newer(m["version"], cur), "size": size, "runtime_needed": rt_needed, "pending": pend,
            "features": feats, "fixes": fixes, "beta": bool(m.get("beta"))}


# ---------- 下载 / 解压 ----------

class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None


# 主页把下载跳转到某个 GitHub 加速站（地址形如 https://<加速站>/https://github.com/...）；加速站不稳时改走 GitHub 直连。
# 不写死是哪个加速站：2026-12-18 ghfast.top 挂了换成 gh-proxy.com，以后也可能再换。


def _direct_url(url: str) -> str | None:
    """主页的下载地址若跳转到镜像，返回去掉镜像前缀的直连地址；否则 None。"""
    try:
        opener = urllib.request.build_opener(_NoRedirect, urllib.request.HTTPSHandler(context=_ssl_context()))
        opener.open(urllib.request.Request(url, headers={"User-Agent": "changri-bot-updater"}), timeout=15)
    except urllib.error.HTTPError as e:
        loc = e.headers.get("Location", "")
        i = loc.find("https://github.com/")
        if i > 0 and loc[:i].startswith("https://"):
            return loc[i:]
    except Exception:  # noqa: BLE001
        pass
    return None


STALL_TRIES = 3         # 同一个地址连续这么多次一个字节都没多下到，就换下一个地址（GitHub 直连）
MAX_TRIES = 40          # 一个包总共最多请求这么多次（服务器不认 Range、每次都从头下又断在半路时不至于没完没了）


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(1 << 20):
            h.update(chunk)
    return h.hexdigest()


def _fetch_to(url: str, dest: Path, limit: int) -> None:
    """下载到 dest。dest 里已经有一截（上次断了）就用 Range 从断的地方接着下；服务器不认 Range（回 200）就从头下。"""
    have = dest.stat().st_size if dest.exists() else 0
    try:
        r = _open(url, 60, {"Range": f"bytes={have}-"} if have else None)
    except urllib.error.HTTPError as e:
        if e.code == 416:              # 要的范围不存在（本地那截比服务器上的文件还长）：丢掉从头来
            dest.unlink(missing_ok=True)
        raise
    with r:
        resumed = have and getattr(r, "status", 200) == 206 and \
            (r.headers.get("Content-Range") or "").startswith(f"bytes {have}-")
        size = have if resumed else 0
        got, expect = 0, r.headers.get("Content-Length") or ""
        with open(dest, "ab" if resumed else "wb") as f:
            while chunk := r.read(1 << 16):
                size += len(chunk)
                got += len(chunk)
                if size > limit:
                    raise UpdateError("更新包太大，已拒绝。")
                f.write(chunk)
        if expect.isdigit() and got < int(expect):    # 对方半路挂断时 read 不报错，只是提前读完
            raise ConnectionError(f"下载到一半断了（{got}/{expect}）")


def _download(item: dict, dest: Path, limit: int, message: bytes | None) -> Path:
    """断了就从断的地方接着下（断点续传），一直有进展就一直续；同一个地址连续 STALL_TRIES 次没进展，
    再试 GitHub 直连（主页跳转到镜像时），也是接着已经下到的部分。最后校验 sha256 / 签名，对不上就丢掉。"""
    dest.unlink(missing_ok=True)
    urls, last = [item["url"]], None
    if "local" in item:
        source = Path(item["local"])
        if not source.is_file() or source.stat().st_size > limit:
            raise UpdateError("灰度包不完整，请重新送到这台机器。")
        shutil.copyfile(source, dest)
        urls = []
    direct_tried, tries = False, 0
    while urls:
        url, stalls = urls.pop(0), 0
        while stalls < STALL_TRIES and tries < MAX_TRIES:
            tries += 1
            before = dest.stat().st_size if dest.exists() else 0
            try:
                _fetch_to(url, dest, limit)
                last = None
                break
            except UpdateError:
                dest.unlink(missing_ok=True)
                raise
            except Exception as e:  # noqa: BLE001
                last = e
                now = dest.stat().st_size if dest.exists() else 0
                stalls = 0 if now > before else stalls + 1
                if stalls < STALL_TRIES:
                    time.sleep(2 * max(stalls, 1))
        if last is None:
            break
        if not direct_tried:
            direct_tried = True
            if d := _direct_url(item["url"]):
                urls.append(d)
    if last is not None:
        dest.unlink(missing_ok=True)
        logging.getLogger("changri.updater").info("更新包下载失败：%s：%s", type(last).__name__, str(last)[:200])
        raise UpdateError("更新包没下载下来（已经自动重试了好几次）。原来的版本没有被改动，过一会儿再点一次；一直不行就检查这台服务器的网络。") from last
    if _sha256_file(dest) != item["sha256"]:
        dest.unlink(missing_ok=True)
        raise UpdateError("下载下来的文件和清单对不上（可能传输出错），已丢弃。")
    if message is not None and not _verify(message, item["signature"]):
        dest.unlink(missing_ok=True)
        raise UpdateError("签名校验没通过，这个更新包不是官方发布的，已拒绝。")
    return dest


def _safe_name(name: str) -> str:
    n = name.replace("\\", "/")
    if n.startswith("/") or re.match(r"^[A-Za-z]:", n) or ".." in n.split("/"):
        raise UpdateError(f"更新包里有不安全的路径：{name}")
    return n


def _extract_app(zip_path: Path, version: str, runtime: str, versions_dir: Path) -> Path:
    target = versions_dir / version
    if target.is_dir():
        return target                       # 以前装过（比如回滚过），直接用
    tmp = versions_dir / f"{version}.tmp"
    shutil.rmtree(tmp, ignore_errors=True)
    with zipfile.ZipFile(zip_path) as z:
        names = [_safe_name(n) for n in z.namelist()]
        if "changri/__init__.py" not in names or "changri/VERSION" not in names:
            raise UpdateError("更新包不完整，已拒绝。")
        if z.read("changri/VERSION").decode().strip() != version:
            raise UpdateError("更新包里的版本号和清单不一致，已拒绝。")
        if z.read("RUNTIME").decode().strip() != runtime:
            raise UpdateError("更新包要的运行环境和清单不一致，已拒绝。")
        z.extractall(tmp)
    _move_into_place(tmp, target)
    return target


def _extract_runtime(tar_path: Path, runtime: str, runtimes_dir: Path) -> Path:
    target = runtimes_dir / runtime
    if target.is_dir():
        return target
    tmp = runtimes_dir / f"{runtime}.tmp"
    shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir(parents=True)
    with tarfile.open(tar_path) as t:
        t.extractall(tmp, filter="data")          # 拒绝绝对路径、.. 和指向外面的链接
    _move_into_place(tmp, target)
    return target


MOVE_WAITS = (0.5, 1, 2, 3, 5, 8)      # 改名被拒时，每次等几秒再试（加起来约 20 秒）


def _move_into_place(tmp: Path, target: Path) -> None:
    """把解压好的 xxx.tmp 改名成正式目录。
    Windows 上刚解压出来的一大堆文件，杀毒软件 / 系统搜索索引会马上去扫，扫的时候整个目录改不了名，
    报 [WinError 5] 拒绝访问（12-18 一台 Windows 服务器自动更新就这样没装上）。所以：
    1. 被拒就等一会儿再试，一般几秒内就扫完了；
    2. 一直被拒，改成把文件复制过去（复制只要能读，扫描时也能读），复制出错就把复制了一半的删掉，
       免得下次把半成品当成装好的版本。"""
    log = logging.getLogger("changri.updater")
    last: OSError | None = None
    for wait in (*MOVE_WAITS, None):
        try:
            os.replace(tmp, target)
            return
        except PermissionError as e:
            last = e
            if wait is not None:
                time.sleep(wait)
    log.info("改名一直被拒（%s），改成复制过去", last)
    try:
        shutil.copytree(tmp, target)
    except Exception as e:
        shutil.rmtree(target, ignore_errors=True)
        log.info("复制也没成功：%s：%s", type(e).__name__, str(e)[:200])
        raise UpdateError("新版本的文件被这台服务器上的杀毒软件或别的程序占着，没装上。原来的版本没有被改动，"
                          "过一会儿会自动再试；一直不行的话，把长日bot 的文件夹加进杀毒软件的「信任 / 排除」名单。") from e
    shutil.rmtree(tmp, ignore_errors=True)       # 删不掉也没关系，下次清理时会删（layout.prune）


# ---------- 更新 ----------

def update_now(data_dir: Path | None = None, extra: dict | None = None, *, confirm: str = "") -> dict:
    """检查 → 下载校验 → 装到新目录 → 备份 → 切换。成功后调用方负责 restart()。
    extra 一起写进 update_pending.json：更新前的样子（几个机器人在线、有哪些定时任务……），新版本起来后拿来对照检查。"""
    data_dir = data_dir or DATA_DIR
    if not layout.INSTALLED:
        raise UpdateError("现在是直接从源码运行的（开发环境），不能在线更新。")
    if not _lock.acquire(blocking=False):
        raise UpdateError("正在更新中，请稍等。")
    try:
        from . import repair, updateguard
        if _pending_path(data_dir).exists():
            raise UpdateError("上次更新还没结束，请稍后再检查。")
        if not confirm or (extra or {}).get("auto"):
            updateguard.check(data_dir)
        info = check()
        if confirm:
            if (extra or {}).get("auto"):
                raise UpdateError("季度中途请由主账号手动确认。")
            repair.authorize(info, data_dir, confirm)
        if not info["newer"]:
            raise UpdateError("已经是最新版本。")
        from .gray import guard
        auto = bool((extra or {}).get("auto"))
        guard(info, auto)
        v, rt, plat = info["version"], info["runtime"], layout.platform_tag()
        if info["runtime_needed"] and plat not in info["runtimes"]:
            raise UpdateError("这个新版本暂时还没有适合这台服务器的安装包，等发布者补上后再更新就好，现在什么都不用做。")
        with tempfile.TemporaryDirectory(dir=layout.APP_ROOT, prefix=".download_") as tmp:     # 下载的包用完就删
            app_zip = _download(info["app"], Path(tmp) / "app.zip", MAX_APP, sign_message(v, info["app"]["sha256"]))
            if confirm:
                with zipfile.ZipFile(app_zip) as archive:
                    if "changri/core/repair.py" not in archive.namelist():
                        raise UpdateError("这个版本不支持安全暂停，请等季度收尾后再更新。")
                    installed = layout.VERSIONS / v
                    if installed.exists() and any(not (installed / _safe_name(n)).is_file() or
                            (installed / n).read_bytes() != archive.read(n) for n in archive.namelist() if not n.endswith("/")):
                        raise UpdateError("本机已有的版本与修复包不一致，请联系维护者。")
            _extract_app(app_zip, v, rt, layout.VERSIONS)
            if info["runtime_needed"]:
                item = info["runtimes"][plat]
                rt_tar = _download(item, Path(tmp) / "runtime.tar.gz", MAX_RUNTIME, runtime_sign_message(rt, plat, item["sha256"]))
                _extract_runtime(rt_tar, rt, layout.RUNTIMES)
        cur = layout.read_current() or current_version()
        if confirm or repair._scheduler is not None:
            return repair.cutover(data_dir, info, confirm, extra or {}, cur)
        from ..platform import backup
        bdir = backup.make("update", f"{cur}_to_{v}", data_dir=data_dir)
        if info.get("gray"):
            from .gray import check_backup
            check_backup(data_dir, bdir)
        guard(info, auto)
        with updateguard.gate(data_dir):
            updateguard.check(data_dir)
            _pending_path(data_dir).write_text(json.dumps({**(extra or {}), "from": cur, "to": v, "backup": str(bdir), "attempts": 0, "ts": int(time.time())}),
                                       encoding="utf-8")
            layout.write_current(v)
        layout.prune(keep_also=(cur,))
        return {"from": cur, "to": v, "backup": str(bdir)}
    finally:
        _lock.release()


# ---------- 回滚（看门进程调用） ----------

def _pending_path(data_dir: Path = DATA_DIR) -> Path:
    return data_dir / "update_pending.json"


def write_pending(data_dir, info):
    path = _pending_path(data_dir)
    tmp = path.with_suffix(".tmp")
    with tmp.open("w", encoding="utf-8") as out:
        json.dump(info, out, ensure_ascii=False)
        out.flush()
        os.fsync(out.fileno())
    os.replace(tmp, path)


def read_pending(data_dir: Path = DATA_DIR) -> dict | None:
    """刚更新完、还没确认成功时的记录（update_pending.json）；没有就是 None。"""
    p = _pending_path(data_dir)
    if not p.exists():
        return None
    try:
        info = json.loads(p.read_text(encoding="utf-8"))
    except ValueError:
        p.unlink(missing_ok=True)
        return None
    return info if isinstance(info, dict) else None


NO_BACKUP = "更新前的那份备份没找到，所以数据没有动，还是现在的样子。"


def _rollback(info: dict, msg: str, data_dir: Path, restored_note: str = "") -> str:
    """恢复更新前备份的数据库、current 改回旧版本，留下给人看的说明。程序必须是停着的（看门进程调用）。
    restored_note：数据库真的恢复了才接在后面说；备份不在就照实说没动数据。"""
    from ..platform import backup
    bdir = Path(info["backup"]) if info.get("backup") else None
    if info.get("protected"):
        from . import repair
        if not (layout.VERSIONS / info["from"]).is_dir():
            raise UpdateError("原版程序找不到，已暂停恢复。请保留资料并联系维护者。")
        repair.validate_backup(info, data_dir)
        # 失败现场另存，保留第三方扩展或外部程序在等待期间写入的内容。
        if not info.get("restoring"):
            rescue = backup.make("rescue", str(info["to"]), data_dir=data_dir)
            if set(repair.fingerprint(rescue)) != set(info["inventory"]):
                raise UpdateError("现场资料未能完整保存，请暂停操作并联系维护者。")
            info["restoring"] = str(rescue)
            write_pending(data_dir, info)
    restored = bool(bdir and bdir.is_dir() and backup.databases(bdir))
    if restored:
        backup.restore(bdir, data_dir)
        if info.get("protected") and repair.fingerprint(data_dir) != info["inventory"]:
            raise UpdateError("恢复后的资料与备份不一致，已暂停服务。请保留两份资料并联系维护者。")
    msg += restored_note if restored else NO_BACKUP
    old = str(info.get("from", ""))
    if old and (layout.VERSIONS / old).is_dir():
        layout.write_current(old)
    (data_dir / "update_failed.txt").write_text(msg, encoding="utf-8")
    to, tries = str(info.get("to", "")), 1
    try:                                   # 同一个版本第几次没装上（自动更新隔一天会再试一次，见 autoupdate.decide）
        prev = json.loads((data_dir / "update_failed.json").read_text(encoding="utf-8"))
        if isinstance(prev, dict) and str(prev.get("to", "")) == to:
            tries = int(prev.get("tries") or 1) + 1
    except (OSError, ValueError, TypeError):
        pass
    (data_dir / "update_failed.json").write_text(json.dumps({"from": old, "to": to, "auto": bool(info.get("auto")), "tries": tries, "restored": restored,
                                                              "ts": int(time.time()), "message": msg}, ensure_ascii=False), encoding="utf-8")
    _pending_path(data_dir).unlink(missing_ok=True)
    return msg


def rollback_if_failing(data_dir: Path = DATA_DIR) -> str | None:
    """新版本又一次很快就退出了：记一次；满 MAX_ATTEMPTS 次就恢复数据库、切回旧版本。返回给人看的一句话（没回滚就是 None）。"""
    info = read_pending(data_dir)
    if info is None:
        return None
    info["attempts"] = int(info.get("attempts", 0)) + 1
    if info["attempts"] < MAX_ATTEMPTS:
        write_pending(data_dir, info)
        return None
    old = str(info.get("from", ""))
    return _rollback(info, f"新版本 {info.get('to')} 连续 {MAX_ATTEMPTS} 次没能启动，已自动回到 {old}。", data_dir, "数据也恢复到了更新前。")


def rollback_now(data_dir: Path = DATA_DIR) -> str | None:
    """子进程用退出码 4 说「升级后检查没通过」：马上回滚（看门进程调用）。没有待确认的更新就什么也不做。"""
    info = read_pending(data_dir)
    if info is None:
        return None
    why = str(info.get("check_failed") or "升级后检查没通过")
    return _rollback(info, f"更新到 {info.get('to')} 后检查没通过（{why}），已自动回到 {info.get('from')}。",
                     data_dir, "数据恢复到了更新前，更新后这几分钟里新写的内容没有保留。")


def request_rollback(reason: str, data_dir: Path = DATA_DIR) -> None:
    """新版本自己发现不对（升级后检查没通过）：把原因记进待确认记录，退出码 4 让看门进程回滚。"""
    info = read_pending(data_dir)
    if info is None:
        return
    info["check_failed"] = reason[:300]
    write_pending(data_dir, info)
    try:
        from . import errlog
        errlog.mark_clean_exit()
    except Exception:  # noqa: BLE001
        pass
    os._exit(ROLLBACK_CODE)


def confirm_healthy(data_dir: Path = DATA_DIR) -> None:
    """新版本通过了检查：删掉待确认记录；自动更新的另外记一笔，后台顶上告诉主人「已自动更新」。"""
    info = read_pending(data_dir)
    if info and info.get("auto"):
        (data_dir / "update_auto.json").write_text(json.dumps({"from": info.get("from"), "to": info.get("to"), "ts": int(time.time())},
                                                              ensure_ascii=False), encoding="utf-8")
    if info:
        (data_dir / "update_failed.json").unlink(missing_ok=True)
    _pending_path(data_dir).unlink(missing_ok=True)


# ---------- 重启 ----------

def restart(delay: float = 1.5) -> None:
    """让进程退出，由看门进程重新拉起（current 变了就是新版本）。延迟一下，好让页面先返回。"""
    from . import repair
    if repair._locks:  # 资料库已锁定，不再写扩展设置
        threading.Timer(delay, _exit_for_restart).start()
        return
    try:
        from . import extensions as _e
        _e.confirm_boot()      # 更新重启不是崩溃
    except Exception:  # noqa: BLE001
        pass
    threading.Timer(delay, _exit_for_restart).start()


def _exit_for_restart() -> None:
    """人为重启（点了「重启」、更新完成）：先把「正常退出」标记写好，再用退出码 3 让看门进程拉起；
    否则 os._exit 跳过收尾，下次启动会把这次重启记成崩溃。"""
    try:
        from . import errlog
        errlog.mark_clean_exit()
    except Exception:  # noqa: BLE001
        pass
    os._exit(RESTART_CODE)
