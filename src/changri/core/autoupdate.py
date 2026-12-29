"""落后太多时自动更新，以及每次更新前后的检查。

什么时候自动更新（maybe_update，每 10 分钟由 plugins/botsync 调一次，只在后台已经发现有新版本时才往下走）：
- 主人没关「自动更新」（update 页的开关，auto_update_enabled，默认开）；
- 落后够多：中间差了 auto_update_behind 个版本（默认 3），或者最早没装的那版已经发布 auto_update_days 天（默认 14）；
  作者在 changelog 里标了 "urgent": true 的版本不等落后，也不等空闲时段：半小时没人写戏就更新（作者 2026-11-20 定：
  紧急修复要尽快到用户手里，等凌晨的话，像 Windows 3 天时限那种问题，等的这段时间里还会再坏一次）；
- 作者没给中间任何一版标 "auto": false（改动大、要主人自己看着更新的版本）；
- 主人没对这一版点过「这次先不更新」（urgent 的除外），这一版也没有自动更新失败过；
- 更新前检查都过（pre_check）：在空闲时段里（默认凌晨 04:00–06:00）、半小时内没人在房间里写戏、
  不在心动信派送前后半小时、没有待派送的「立即派送」、磁盘够。

更新后检查（post_check，新版本启动 90 秒后跑）：设置平台、小手机能打开，数据库能读，机器人在线数和定时任务不比更新前少，
启动后没有一下冒出很多报错。不过就 updater.request_rollback → 看门进程恢复数据库、切回旧版本。
手动点「立即更新」也走更新后检查，只有「什么时候自动更新」只管自动的。
"""
from __future__ import annotations

import datetime
import re
import shutil
import time
import urllib.request
from pathlib import Path

from ..paths import DATA_DIR
from ..platform import layout
from . import updater

DEFAULT_WINDOW = "04:00-06:00"
DEFAULT_BEHIND = 3
DEFAULT_DAYS = 14
QUIET_MINUTES = 30            # 这么久内有人在房间里写戏，就不算空闲
LOVEMAIL_MARGIN = 30          # 心动信派送时间前后这么多分钟不更新
ERROR_LIMIT = 20              # 新版本启动后到检查时报错超过这么多条，算没通过
SPARE_BYTES = 300 * 1024 * 1024

# 更新后检查等机器人重连：最多等这么久（秒），每隔 BOTS_RETRY 秒看一次
BOTS_WAIT = 240
BOTS_RETRY = 30


# ---------- 设置 ----------

def _cfg(key: str, default: str) -> str:
    from .db import get_config
    return (get_config(key, default) or default).strip()


def enabled() -> bool:
    return _cfg("auto_update_enabled", "1") != "0"


def _int(key: str, default: int, lo: int, hi: int) -> int:
    try:
        return max(lo, min(hi, int(_cfg(key, str(default)))))
    except ValueError:
        return default


def behind_limit() -> int:
    return _int("auto_update_behind", DEFAULT_BEHIND, 1, 50)


def days_limit() -> int:
    return _int("auto_update_days", DEFAULT_DAYS, 1, 365)


def _hm(text: str) -> int | None:
    try:
        h, m = text.strip().replace("：", ":").split(":")
        h, m = int(h), int(m)
    except ValueError:
        return None
    return h * 60 + m if 0 <= h <= 24 and 0 <= m < 60 and h * 60 + m <= 1440 else None


def parse_window(text: str) -> tuple[int, int] | None:
    """「04:00-06:00」→ (240, 360)，分钟。跨午夜的（23:00-02:00）也行。格式不对返回 None。"""
    parts = (text or "").replace("～", "-").replace("~", "-").replace("—", "-").split("-")
    if len(parts) != 2:
        return None
    a, b = _hm(parts[0]), _hm(parts[1])
    return (a, b % 1440) if a is not None and b is not None and a % 1440 != b % 1440 else None


def window() -> tuple[int, int]:
    return parse_window(_cfg("auto_update_window", DEFAULT_WINDOW)) or parse_window(DEFAULT_WINDOW)


def in_window(minute: int, win: tuple[int, int]) -> bool:
    a, b = win
    return a <= minute < b if a < b else (minute >= a or minute < b)


def window_text(win: tuple[int, int] | None = None) -> str:
    a, b = win or window()
    return f"{a // 60:02d}:{a % 60:02d}-{b // 60:02d}:{b % 60:02d}"


# ---------- 该不该自动更新 ----------

RETRY_AFTER = 24 * 3600       # 自动更新没通过检查回滚了：隔一天再自动试一次（多半是当时 QQ 那边连不上之类的偶然情况），再不行就等作者发下一版


def _failed_version(data_dir: Path, now: float | None = None) -> str:
    """不再自动试的版本：刚失败不到一天的，或者已经失败过两次的。"""
    import json
    p = data_dir / "update_failed.json"
    try:
        d = json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
        if not isinstance(d, dict):
            return ""
        if int(d.get("tries") or 1) < 2 and (now or time.time()) - int(d.get("ts") or 0) >= RETRY_AFTER:
            return ""
        return str(d.get("to", ""))
    except (ValueError, OSError, AttributeError, TypeError):
        return ""


def decide(info: dict, now: float | None = None, data_dir: Path | None = None) -> tuple[bool, str]:
    """只看版本：这次检查到的新版本该不该自动装。返回 (要不要, 原因)。不看空闲、磁盘（那些是 pre_check）。"""
    data_dir = data_dir or DATA_DIR
    if not enabled():
        return False, "主人关了自动更新"
    if updater.paused():
        return False, "已暂停自动更新"
    if not info.get("newer"):
        return False, "已经是最新版本"
    pend = info.get("pending") or []
    if any(not c.get("auto", True) for c in pend):
        return False, "中间有作者要求手动更新的版本"
    if _failed_version(data_dir, now) == info["version"]:
        return False, f"{info['version']} 自动更新失败过，不再自动试"
    if any(c.get("urgent") for c in pend):
        return True, "有重要更新，不等时段，半小时没人写戏就装"
    from .db import get_config
    if get_config("update_skip", "") == info["version"]:
        return False, "主人选了这个版本先不更新"
    if info.get("gray"):
        return True, "空闲时安装灰度版"
    if info.get("beta"):
        return True, "这台机器在测试名单里，测试版在空闲时段自动装"
    if len(pend) >= behind_limit():
        return True, f"落后 {len(pend)} 个版本"
    dates = [c.get("date", "") for c in pend if c.get("date")]
    if dates:
        try:
            oldest = datetime.date.fromisoformat(min(dates))
        except ValueError:
            oldest = None
        today = datetime.date.fromtimestamp(now or time.time())
        if oldest and (today - oldest).days >= days_limit():
            return True, f"最早没装的版本已经发布 {(today - oldest).days} 天"
    return False, f"只落后 {len(pend)} 个版本，还不用自动更新"


# ---------- 更新前检查 ----------

def _bot_ids() -> list[str]:
    from .db import list_bot_ids
    try:
        return list_bot_ids() or [""]
    except Exception:  # noqa: BLE001
        return [""]


def _recent_play(since: int) -> bool:
    """有没有哪个机器人在 since 之后有人在房间里写过戏。"""
    from .db import get_conn, use_bot
    for app_id in _bot_ids():
        with use_bot(app_id):
            try:
                with get_conn() as c:
                    if c.execute("SELECT 1 FROM room_lines WHERE ts>=? LIMIT 1", (since,)).fetchone():
                        return True
            except Exception:  # noqa: BLE001  某个机器人的库还没建好表：不算有人在写
                continue
    return False


def _lovemail_busy(minute: int) -> bool:
    """有机器人的心动信派送时间就在前后半小时内，或者后台点了「立即派送」还没派完。"""
    from .db import get_config, use_bot
    for app_id in _bot_ids():
        with use_bot(app_id):
            try:
                if get_config("lovemail_deliver_now", "0") == "1":
                    return True
                if get_config("lovemail_enabled", "1") == "0":
                    continue
                t = _hm(get_config("lovemail_delivery_time", "22:00").replace('"', "") or "22:00")
            except Exception:  # noqa: BLE001
                continue
            if t is not None and min((minute - t) % 1440, (t - minute) % 1440) <= LOVEMAIL_MARGIN:
                return True
    return False


def _data_bytes(data_dir: Path) -> int:
    total = 0
    for p in data_dir.rglob("changri.db*"):
        if "backups" in p.relative_to(data_dir).parts:
            continue
        try:
            total += p.stat().st_size
        except OSError:
            pass
    return total


def pre_check(info: dict, now: float | None = None, data_dir: Path | None = None) -> str:
    """自动更新前的检查。全过返回空字符串，否则返回没过的那条（下一个 10 分钟再看）。"""
    data_dir = data_dir or DATA_DIR
    t = time.localtime(now or time.time())
    minute = t.tm_hour * 60 + t.tm_min
    urgent = any(c.get("urgent") for c in info.get("pending") or [])
    if not urgent and not in_window(minute, window()):          # 紧急版本不等时段，下面几条照样要过
        return f"不在自动更新时段（{window_text()}）"
    if _recent_play(int(now or time.time()) - QUIET_MINUTES * 60):
        return f"{QUIET_MINUTES} 分钟内有人在房间里写戏"
    if _lovemail_busy(minute):
        return "心动信派送前后"
    need = int(info.get("size") or 0) * 3 + _data_bytes(data_dir) + SPARE_BYTES
    try:
        free = shutil.disk_usage(layout.APP_ROOT).free
    except OSError:
        free = need
    if free < need:
        return f"磁盘空间不够（剩 {free // 1048576} MB，需要约 {need // 1048576} MB）"
    return ""


# ---------- 更新前的样子（拿来跟更新后对照） ----------

# 更新前后对照定时任务时不算的：检查自己用的，和只跑一次、跑完就没了的。
# 后者如果在旧版刚启动、还没到点时记进去，新版起来时早跑完了，会被误判成「定时任务少了」而回滚。
# 名字写死一份是为了兼容旧版本记下的清单（旧版没按触发方式过滤）；新加只跑一次的任务，snapshot 会按触发方式自动排除。
SKIP_JOBS = ("update_confirm", "update_post_check", "auto_update",
             "usage_on_connect",     # 机器人连上后 1 分钟的一次性补报
             "ext_boot_confirm")     # 启动 90 秒后撤掉扩展的崩溃保护标记


def _job_key(job) -> str:
    """对照用的名字。没写 id 的定时任务（多半是用户自己装的扩展）每次启动会随机起一个 32 位 id，
    更新前后对不上，会被误判成「少了」；这种改用「模块:函数名」，重启前后不变。"""
    jid = str(job.id)
    if re.fullmatch(r"[0-9a-f]{32}", jid):
        return "fn:" + str(getattr(job, "func_ref", "") or jid)
    return jid


def _one_shot(job) -> bool:
    try:
        from apscheduler.triggers.date import DateTrigger
        return isinstance(job.trigger, DateTrigger)
    except Exception:  # noqa: BLE001
        return False


def snapshot() -> dict:
    """现在几个机器人在线、有哪些定时任务、小手机开没开。拿不到的就不记，更新后那一项也就不查。"""
    snap: dict = {}
    try:
        import nonebot
        snap["bots_online"] = len(nonebot.get_bots())
    except Exception:  # noqa: BLE001
        pass
    try:
        from nonebot_plugin_apscheduler import scheduler
        snap["jobs"] = sorted(_job_key(j) for j in scheduler.get_jobs() if j.id not in SKIP_JOBS and not _one_shot(j))
    except Exception:  # noqa: BLE001
        pass
    try:
        from . import phoneserver
        snap["phone"] = phoneserver.running()
    except Exception:  # noqa: BLE001
        pass
    return snap


# ---------- 更新后检查 ----------

def _http_ok(url: str) -> bool:
    try:
        with urllib.request.urlopen(url, timeout=5) as r:
            return r.status == 200
    except Exception:  # noqa: BLE001
        return False


def check_once(pending: dict, started: float) -> list[str]:
    """除机器人在线数以外的检查，一次跑完。返回没通过的项（空 = 全过）。"""
    bad = []
    from .. import config
    if not _http_ok(f"http://127.0.0.1:{config.admin_port()}/healthz"):
        bad.append("设置平台打不开")
    if pending.get("phone"):
        from . import phoneserver
        if not phoneserver.running() or not _http_ok(f"http://127.0.0.1:{phoneserver.port()}/p/health"):
            bad.append("小手机打不开")
    from .db import get_conn, use_bot
    for app_id in _bot_ids():
        with use_bot(app_id):
            try:
                with get_conn() as c:
                    c.execute("SELECT COUNT(*) FROM roles").fetchone()
                    c.execute("SELECT COUNT(*) FROM rooms").fetchone()
            except Exception as e:  # noqa: BLE001
                bad.append(f"数据库读不了（{type(e).__name__}）")
                break
    if "jobs" in pending:
        try:
            from nonebot_plugin_apscheduler import scheduler
            now_jobs = {_job_key(j) for j in scheduler.get_jobs()}
            gone = [j for j in pending["jobs"] if j not in now_jobs and j not in SKIP_JOBS
                    and not re.fullmatch(r"[0-9a-f]{32}", str(j))]     # 旧版本记下的随机 id，没法对，跳过
            if gone:
                bad.append("定时任务少了：" + "、".join(gone[:5]))
        except Exception:  # noqa: BLE001
            pass
    from . import errlog
    n = sum(1 for r in errlog.read_all() if r.get("kind") == "error" and int(r.get("ts", 0)) >= started)
    if n >= ERROR_LIMIT:
        bad.append(f"启动后已经报错 {n} 条")
    return bad


def _qq_refused(started: float) -> bool:
    """新版本启动后，QQ 那边明说了不让连（AppSecret 不对 / IP 白名单没加）：机器人连不上不怪这次更新，回滚也连不上，
    不能因为这个回滚，不然这台会一直卡在旧版本，连修这个问题的新版也装不上（作者 2026-12-02）。"""
    try:
        from . import errlog
        return any(r.get("kind") == "config" and r.get("source") in (errlog.AUTH_SOURCE, errlog.WHITELIST_SOURCE)
                   and int(r.get("ts", 0)) >= started for r in errlog.read_all())
    except Exception:  # noqa: BLE001
        return False


def bots_ok(pending: dict) -> bool:
    if "bots_online" not in pending:
        return True
    try:
        import nonebot
        return len(nonebot.get_bots()) >= int(pending["bots_online"])
    except Exception:  # noqa: BLE001
        return True


async def post_check(started: float, sleep=None) -> str:
    """新版本启动后调用（有待确认的更新才查）。通过就确认；没通过就请看门进程回滚（这个进程会退出）。返回结果说明（测试和日志用）。"""
    import asyncio
    sleep = sleep or asyncio.sleep
    pending = updater.read_pending()
    if pending is None:
        return "没有待确认的更新"
    waited = 0
    while not bots_ok(pending) and waited < BOTS_WAIT:      # QQ 重连要一会儿，多等几次
        await sleep(BOTS_RETRY)
        waited += BOTS_RETRY
    bad = [] if bots_ok(pending) or _qq_refused(started) else [f"机器人没全连上（更新前 {pending['bots_online']} 个在线）"]
    loop = asyncio.get_running_loop()
    bad += await loop.run_in_executor(None, check_once, pending, started)
    if pending.get("protected"):
        from . import repair
        await loop.run_in_executor(None, repair.compare, DATA_DIR, pending)
    if bad:
        updater.request_rollback("；".join(bad))
        return "没通过：" + "；".join(bad)
    updater.confirm_healthy()
    try:                                              # 告诉后台群一声：发不出去不影响这次更新算成功
        await tell_backstage(done_text(pending))
    except Exception as e:  # noqa: BLE001
        import logging
        logging.getLogger(__name__).warning(f"[更新] 后台群没通知到：{e}")
    return "通过"


# ---------- 更新完在后台群说一声（作者 2026-12-10 要：以前只在网页后台顶上提示，管理员常常不知道已经更新了、改了什么） ----------

LIST_MAX = 8          # 新功能、修好的各最多列这么多条，多的让人去「更新」页看


def done_text(pending: dict) -> str:
    """更新成功后发到后台群的话：更新到哪一版、怎么更新的，再列这次新加了什么、修好了什么（从 latest.json 存下的说明里取）。"""
    to, frm = str(pending.get("to", "")), str(pending.get("from", ""))
    how = "在空闲时自动更新" if pending.get("auto") else "更新"
    lines = [f"🔄 长日bot 已{how}到 {to}" + (f"（原来是 {frm}）" if frm else "") + "，更新后检查都正常，照常用就好。"]
    rows = updater.installed_changes(to, frm) if to else []
    more = 0
    for key, title in (("features", "这次新加的："), ("fixes", "这次修好的：")):
        items = [x for r in rows for x in r.get(key, [])]
        if items:
            lines.append("")
            lines.append(title)
            lines += [f"· {x}" for x in items[:LIST_MAX]]
            more += max(0, len(items) - LIST_MAX)
    if more:
        lines += ["", f"还有 {more} 条没列出来，去后台「更新」页能看到全部。"]
    elif not rows:
        lines += ["", "这次改了什么，可以去后台「更新」页看。"]
    return "\n".join(lines)


def failed_text(info: dict) -> str:
    """更新没装好、已经自动退回旧版本后，发到后台群的话。原因里可能有程序的字，不往群里发，只让人去「更新」页看。"""
    to, frm = str(info.get("to", "")), str(info.get("from", ""))
    again = ("过一天会自动再试一次" if info.get("auto") and int(info.get("tries") or 1) < 2
             else "可以等作者发下一版，或者过会儿去后台「更新」页再点一次")
    if not info.get("restored", True):                     # 更新前的备份不在，数据没动过
        return (f"⚠️ 长日bot 刚才更新到 {to} 没成功，已经自动退回到 {frm}。更新前的那份备份没找到，所以数据没有动，还是现在的样子。\n"
                f"请发几条指令试一下，要是用不了，到后台「更新」页看说明。{again}。")
    return (f"⚠️ 长日bot 刚才更新到 {to} 没成功，已经自动退回到 {frm}，现在照常能用，数据也恢复到了更新前。\n"
            f"更新后那几分钟里新写的内容可能没有保留，玩家要是发现少了，请他们再发一次。{again}。")


async def tell_backstage(text: str) -> int:
    """发到每个机器人设的后台群（没设后台群就不发，不退回公告群：作者定的，工作人员看的提醒只进后台群）。返回发到了几个群。"""
    import nonebot
    from . import announce, qqsend
    from .db import use_bot
    try:
        bots = nonebot.get_bots()
    except Exception:  # noqa: BLE001
        return 0
    done, sent = set(), 0
    for app_id in _bot_ids():
        with use_bot(app_id):
            staff = announce.get_backstage()
        if not staff or staff in done or staff[0] not in bots:
            continue
        done.add(staff)
        try:
            await qqsend.send_text_to_group(bots[staff[0]], staff[1], text)
            sent += 1
        except Exception as e:  # noqa: BLE001  群没开主动发言之类：记一笔就算了
            import logging
            logging.getLogger(__name__).warning(f"[更新] 后台群没通知到：{e}")
    return sent


FAILED_TELL_WITHIN = 24 * 3600     # 退回旧版本超过这么久才启动的，不再补说（早过时了）


async def tell_failed(data_dir: Path | None = None) -> bool:
    """更新没装好、看门进程退回了旧版本：旧版本起来后在后台群说一声（只说一次）。返回这次有没有去说。"""
    import json
    p = (data_dir or DATA_DIR) / "update_failed.json"
    try:
        d = json.loads(p.read_text(encoding="utf-8")) if p.exists() else None
    except (ValueError, OSError):
        return False
    if not isinstance(d, dict) or d.get("told") or time.time() - int(d.get("ts") or 0) > FAILED_TELL_WITHIN:
        return False
    d["told"] = True                     # 先记下来：发不出去也不在下次启动时再发一遍
    p.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
    await tell_backstage(failed_text(d))
    return True


# ---------- 自动更新 ----------

def maybe_update(snap: dict, now: float | None = None) -> str:
    """该自动更新就装上（调用方负责 restart）。返回空字符串 = 没装；否则是装好的新版本号。"""
    if not layout.INSTALLED or not enabled():
        return ""
    try:
        info = updater.check()
    except updater.UpdateError:
        return ""
    ok, _why = decide(info, now)
    if not ok or pre_check(info, now):
        return ""
    from .updateguard import SeasonBusy
    try:
        res = updater.update_now(extra={**snap, "auto": True})
    except SeasonBusy:
        return ""
    if res.get("protected"):
        return res["to"]
    from .db import set_config
    set_config("update_latest", "")
    (DATA_DIR / "update_failed.txt").unlink(missing_ok=True)
    return res["to"]


def status(info: dict | None = None) -> dict:
    """「更新」页显示用：开关、条件、上次自动更新的结果。"""
    import json
    last = None
    p = DATA_DIR / "update_auto.json"
    try:
        last = json.loads(p.read_text(encoding="utf-8")) if p.exists() else None
    except (ValueError, OSError):
        last = None
    out = {"enabled": enabled(), "behind": behind_limit(), "days": days_limit(), "window": window_text(), "last": last,
           "installed": layout.INSTALLED}
    if info and info.get("newer"):
        out["decision"] = decide(info)
    return out


# ---------- 后台顶上的提示 ----------

def note(data_dir: Path | None = None) -> dict | None:
    """主人打开后台时顶上要不要提示：自动更新成功了，或者更新没通过检查回滚了。点过「知道了」的不再提示。"""
    data_dir = data_dir or DATA_DIR
    import json
    for name, kind in (("update_failed.json", "failed"), ("update_auto.json", "done")):
        p = data_dir / name
        try:
            d = json.loads(p.read_text(encoding="utf-8")) if p.exists() else None
        except (ValueError, OSError):
            d = None
        if isinstance(d, dict) and not d.get("seen"):
            return {"kind": kind, "from": str(d.get("from", "")), "to": str(d.get("to", "")), "ts": int(d.get("ts") or 0),
                    "message": str(d.get("message", ""))}
    return None


def mark_seen(data_dir: Path | None = None) -> None:
    data_dir = data_dir or DATA_DIR
    import json
    for name in ("update_failed.json", "update_auto.json"):
        p = data_dir / name
        try:
            d = json.loads(p.read_text(encoding="utf-8")) if p.exists() else None
        except (ValueError, OSError):
            d = None
        if isinstance(d, dict):
            d["seen"] = True
            p.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
