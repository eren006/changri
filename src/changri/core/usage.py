"""匿名使用情况上报：告诉作者「这台机器装着长日bot、是哪个版本、最近有没有人在用」，作者那边好知道装了的人是不是真在用。

发出去的只有：实例编号（第一次运行时本机随机生成，和 QQ、群、服务器都没关系）、版本、系统平台、
配了几个机器人、几个连着、上次上报以来跑完了几季（「结束季度」的次数，作者那边只看这个好消息）、
每一季结束时的概况（季名、档期、每个玩家的角色名、字数、场次、弧长；玩家绑定的 QQ 号默认带、装的人能关，见 core/seasonshare.py）、处理了多少次指令（以及每个指令各几次，只有指令名，比如「ra 12」，
不带指令后面写的内容；只算长日bot 自带的指令，用户自己装的扩展不算）、开着哪些官方扩展、程序连续运行了多久、这台服务器总共多少内存 / 还剩多少 / 长日bot 自己占多少（不带别的程序的名字）、小手机开没开 / 在不在运行和它的端口号
（作者那边按这个从外面连一下，看玩家能不能打开小手机）。
不带群号、聊天内容；玩家绑定的 QQ 号随季度概况带（后台「季度概况带上玩家 QQ 号」能关）。后台「基础」设置里「匿名使用情况上报」关掉就不发。
启动 2 分钟后发一次，之后每小时一次；连着的机器人比上次报的多了（比如刚在后台加了机器人）也补报一次。
发不出去就留到下次，不另外重试、不影响别的。还没报出去的指令次数每几分钟存到 data/usage_pending.json，
重启不会丢。
作者那边的回复里会说这台机器在不在「测试名单」里（作者把自己和几个测试用户的机器标上，它们先收到新版，见 updater.fetch_best）；
上报关掉的机器收不到这个回复，也就不会进测试通道。
"""
from __future__ import annotations

import json
import platform
import secrets
import sys
import threading
import time
import urllib.error
import urllib.request

from ..paths import DATA_DIR

DEFAULT_URL = "https://system.changri.work/api/ping"
_started = time.time()
_lock = threading.Lock()
_cmds = 0
_seasons = 0               # 上次上报以来结束了几季（所有机器人合计）
_season_info: list[dict] = []   # 还没报出去的季度概况（core/seasonshare.build），每季一份
SEASON_INFO_MAX = 5        # 最多攒几季没报出去的概况（再多的丢最早的）
_by_name: dict[str, int] = {}
_loaded = False            # data/usage_pending.json（上次没报出去的数）读进来没有
_dirty = False             # 内存里的数和文件里的不一样，要存
_last_online = -1          # 上次报出去时连着几个机器人（还没报过是 -1）
CMD_NAME_MAX = 16          # 指令名最多几个字
CMD_KINDS_MAX = 80         # 一次最多报多少种指令（按次数取前面的）


def install_id() -> str:
    """这台机器的实例编号：data/install_id 里的 16 位随机十六进制，没有就生成一个。"""
    p = DATA_DIR / "install_id"
    try:
        v = p.read_text(encoding="utf-8").strip()
        if len(v) == 16 and all(c in "0123456789abcdef" for c in v):
            return v
    except OSError:
        pass
    v = secrets.token_hex(8)
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(v, encoding="utf-8")
    except OSError:
        pass
    return v


def _pending_path():
    return DATA_DIR / "usage_pending.json"


def _ensure_loaded() -> None:
    """第一次用到时把上次没报出去的数（data/usage_pending.json）并进来。调用方要拿着 _lock。"""
    global _loaded, _cmds, _seasons, _season_info
    if _loaded:
        return
    _loaded = True
    try:
        d = json.loads(_pending_path().read_text(encoding="utf-8"))
        _cmds += max(0, int(d.get("cmds", 0)))
        _seasons += max(0, int(d.get("seasons", 0)))
        _season_info = ([x for x in d.get("season_info") or [] if isinstance(x, dict)] + _season_info)[-SEASON_INFO_MAX:]
        for k, v in (d.get("by_cmd") or {}).items():
            k = str(k)[:CMD_NAME_MAX]
            if k and int(v) > 0:
                _by_name[k] = _by_name.get(k, 0) + int(v)
    except (OSError, ValueError, TypeError, AttributeError):
        pass


def save_pending() -> None:
    """把还没报出去的指令次数存进 data/usage_pending.json（没有就删掉文件），重启后接着算。定时调，出错就算了。"""
    global _dirty
    with _lock:
        _ensure_loaded()
        if not _dirty:
            return
        n, by, ns, si = _cmds, dict(_by_name), _seasons, list(_season_info)
        _dirty = False
    p = _pending_path()
    try:
        if n <= 0 and ns <= 0 and not si:
            p.unlink(missing_ok=True)
        else:
            p.parent.mkdir(parents=True, exist_ok=True)
            tmp = p.with_suffix(".tmp")
            tmp.write_text(json.dumps({"cmds": n, "by_cmd": by, **({"seasons": ns} if ns else {}), **({"season_info": si} if si else {})}, ensure_ascii=False), encoding="utf-8")
            tmp.replace(p)
    except OSError:
        with _lock:
            _dirty = True


def count_command(name: str = "") -> None:
    """name 是玩家用的指令词（注册过的主名字或别名，不是整句话）；空的只算总数。"""
    global _cmds, _dirty
    name = str(name or "").strip()[:CMD_NAME_MAX]
    with _lock:
        _ensure_loaded()
        _cmds += 1
        _dirty = True
        if name:
            _by_name[name] = _by_name.get(name, 0) + 1


def count_season(info: dict | None = None) -> None:
    """有一季结束了（season.end 调）；info 是这一季的概况（core/seasonshare.build）。
    重启不丢：和指令次数一起存在 data/usage_pending.json。上报关着就不攒概况（下次上报时数字也会被清掉）。"""
    global _seasons, _season_info, _dirty
    with _lock:
        _ensure_loaded()
        _seasons += 1
        if info:
            _season_info = (_season_info + [info])[-SEASON_INFO_MAX:]
        _dirty = True
    save_pending()


def _take_count() -> tuple[int, dict[str, int]]:
    global _cmds, _by_name, _dirty
    with _lock:
        _ensure_loaded()
        n, by, _cmds, _by_name = _cmds, _by_name, 0, {}
        _dirty = True
    return n, by


def _take_seasons() -> tuple[int, list[dict]]:
    global _seasons, _season_info, _dirty
    with _lock:
        _ensure_loaded()
        n, info, _seasons, _season_info = _seasons, _season_info, 0, []
        _dirty = True
    return n, info


def _put_back(n: int, by: dict[str, int], seasons: int = 0, info: list[dict] | None = None) -> None:
    global _cmds, _seasons, _season_info, _dirty
    with _lock:
        _cmds += n
        _seasons += seasons
        _season_info = (list(info or []) + _season_info)[-SEASON_INFO_MAX:]
        _dirty = True
        for k, v in by.items():
            _by_name[k] = _by_name.get(k, 0) + v


def last_online() -> int:
    """上次报出去时连着几个机器人；还没报成功过是 -1。"""
    return _last_online


def official_exts_on() -> list[str]:
    """每个机器人开着的官方扩展（名字，比如「跑团骰子」）合在一起；出错就当没有。"""
    try:
        from .db import list_bot_ids, use_bot
        from .extensions import enabled_official
        out: set[str] = set()
        for bid in list_bot_ids():
            with use_bot(bid):
                out |= {e["name"] for e in enabled_official()}
        return sorted(out)
    except Exception:  # noqa: BLE001
        return []


def enabled() -> bool:
    from .db import get_config
    return get_config("usage_report", "1") == "1"


def payload(bots: int, online: int, cmds: int, by_name: dict[str, int] | None = None,
            exts: list[str] | None = None, seasons: int = 0, season_info: list[dict] | None = None) -> dict:
    from . import updater
    top = sorted((by_name or {}).items(), key=lambda kv: -kv[1])[:CMD_KINDS_MAX]
    from ..platform import layout
    # 报正在跑的代码的版本（包里的 VERSION），不报 current 文件：装好新版还没重启时 current 已经是新版，
    # 控制台就会显示新版本号，其实跑的还是旧代码（2026-12-02 内测机：显示 0.23.12，论坛播报还是旧版的 40 字）
    return {"install": install_id(), "version": layout.package_version() or updater.current_version(),
            "plat": f"{sys.platform}-{platform.machine().lower()}"[:40],
            "bots": int(bots), "online": int(online), "cmds": int(cmds), "seasons": int(seasons),
            "by_cmd": dict(top), "exts": list(exts or []),
            "uptime": int(time.time() - _started), **({"season_info": list(season_info)} if season_info else {}), **phone_state(), **mem_state(), **update_state()}


def update_state():
    from . import updater
    if not updater.flag("managed"):
        return {}
    from . import autoupdate, gray
    d = {"channel_ready": True, "receiving": "gray" if updater.flag("gray") else "beta" if updater.is_beta() else "stable",
         "hold": updater.paused(), "automatic": autoupdate.enabled()}
    if d["receiving"] != "gray":
        return d
    try:
        from . import botconf, qqmanager
        links = [qqmanager.status(a["app_id"]) for a in botconf.list_accounts()]
        active = [s for s in links if s["running"]]
        if active:
            d["small"] = "up" if all(s["connected"] and s["online"] is not False for s in active) else "down"
        package = gray.candidate() if d["receiving"] == "gray" else None
        d["staged"] = package["version"] if package else ""
        backups = (DATA_DIR / "backups").glob("update_*/changri.db")
        d["backup_time"] = max((int(p.stat().st_mtime) for p in backups), default=0)
        d["result"] = "pending" if updater.read_pending(DATA_DIR) else "failed" if (
            DATA_DIR / "update_failed.txt").exists() else "ok" if (
            DATA_DIR / "update_auto.json").exists() else ""
    except Exception:
        pass  # 状态不明也不影响常规上报
    return d


def mem_state() -> dict:
    """内存（MB）：mem_total 总共、mem_avail 还剩、mem_rss 长日bot 自己占的；Windows 多一个 mem_commit（内存 + 虚拟内存的总额度还剩多少）。
    作者用来看哪些机器内存紧（2026-12 几台 2G 的 Windows 内存用光）。拿不到就不报。"""
    try:
        from ..platform import meminfo
        m = meminfo.machine() or {}
        out = {"mem_total": m["total"], "mem_avail": m["avail"]} if m.get("total") else {}
        if m.get("commit_avail") is not None:
            out["mem_commit"] = m["commit_avail"]
        rss = meminfo.process()
        if rss:
            out["mem_rss"] = rss
        return out
    except Exception:  # noqa: BLE001
        return {}


def phone_state() -> dict:
    """小手机：off = 没开（管理员关的，或还没有机器人）；down = 开着但没在运行；up = 在运行。查不了就不报。"""
    try:
        from . import phoneserver
        if not phoneserver.phone_bots():
            return {"phone": "off"}
        out = {"phone": "up" if phoneserver.running() else "down", "phone_port": phoneserver.port()}
        try:
            from . import httpsproxy
            if httpsproxy.enabled():                    # 开了 HTTPS：玩家走的是 https 端口（端口 + 1000），作者那边测这个
                out.update(phone_port=httpsproxy.phone_https_port(out["phone_port"]), phone_tls=1)
        except Exception:  # noqa: BLE001  查不了就按没开 HTTPS 报，小手机状态照样报
            pass
        return out
    except Exception:  # noqa: BLE001
        return {}


def _note_reply(resp) -> None:
    """作者那边的回复里带着「这台机器是不是测试用户」（beta）：记下来，检查更新时测试用户多看一份测试版清单。
    回复里没有这一项（作者那边还是旧的）、读不出来，就不动。"""
    try:
        d = json.loads(resp.read(4096).decode("utf-8"))
    except Exception:  # noqa: BLE001
        return
    if isinstance(d, dict) and "channel" in d:
        from . import updater
        updater.set_policy(d)
    elif isinstance(d, dict) and isinstance(d.get("beta"), bool):
        from . import updater
        updater.set_policy({"channel": "beta" if d["beta"] else "stable", "paused": updater.paused()})
    if isinstance(d, dict) and d.get("want_log") is True:      # 作者在后台点了「要运行记录」（core/runlog.py；装的人能关）
        from . import runlog
        if runlog.allowed():
            runlog.send_later("author")


def report(bots: int, online: int, url: str = DEFAULT_URL) -> bool:
    """发一次。关着、发不出去都返回 False；发不出去时这段时间的指令数并回去，下次一起报。"""
    global _last_online
    if not enabled():
        _take_count()
        _take_seasons()
        save_pending()
        return False
    cmds, by = _take_count()
    seasons, info = _take_seasons()
    body = json.dumps(payload(bots, online, cmds, by, official_exts_on(), seasons, info), ensure_ascii=False).encode()
    try:
        req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json", "User-Agent": "changri-bot"})
        with urllib.request.urlopen(req, timeout=8) as r:        # noqa: S310
            ok = 200 <= r.status < 300
            if ok:
                _note_reply(r)
    except urllib.error.HTTPError as e:
        if 400 <= e.code < 500 and e.code != 429:          # 主站不收（格式不对、太大）：这段的数就不要了，免得越攒越大
            return False
        ok = False
    except Exception:  # noqa: BLE001
        ok = False
    if ok:
        _last_online = int(online)
    else:
        _put_back(cmds, by, seasons, info)
    save_pending()
    return ok
