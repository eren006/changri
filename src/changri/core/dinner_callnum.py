"""晚餐叫号：只管轮到谁，不收正文、不判内容，配什么游戏都行（接龙、真心话、轮流说话……）。

· 在座的人（或管理员）在晚餐群发「开始叫号 座位 / 随机 / 每轮随机 [5分钟 / 不限时]」，机器人 @ 第一位。
  座位：按座位号，一圈完了从头；随机：开局打乱一次，之后每轮照这个顺序；每轮随机：每轮重新打乱，同一个人不会连着两次。
· 轮到的人说完发「下一位」；管理员、发起人「跳过」；到点自动叫下一位（不补、不记欠）。
· 时长：开局写了的、「叫号时长」改的只管这一局，没写用后台的 dinner_callnum_wait_min。改了都从下一位起生效。
  dinner_callnum_auto 关掉就都不自动叫，再打开给正轮到的人重新计时。
· 中途入座：座位模式轮到那个座就叫；随机排到队尾；每轮随机下一轮加入。座位模式换座，这一轮没叫过的不漏，叫过的不重复叫。
· 连续一整圈都超时就暂停，「继续叫号」恢复。

状态存在 config 的 callnum_game（JSON），每个机器人一份，跟晚餐走；计时也在里面，重启后接着算。
要发的消息先存 pending，发成功才清；没发出去不计时，隔一阵重试，或者借下一条叫号指令的回复补发（同 core/dinner_ihave.py）。
@ 人用的 openid 是入座时（dinner.note_openid）和发叫号指令时记在晚餐里的。"""
import json
import random
import re
import time
import uuid

from . import dinner
from .db import get_config, get_int, set_config

PENDING_LEASE = 30                       # 正在发的那条，这么久没结果才允许重发
RETRY_MAX = 600
OVERDUE_GRACE = 60                       # 停机期间过了点的：回来后再给这么多秒
SKIP_GAP = 3                             # 刚叫到人这么多秒内的「跳过」多半是冲着上一位发的（两个人同时发、正好碰上到点）
MAX_MIN = 60
SEAT, RANDOM, RESHUFFLE = "座位", "随机", "每轮随机"
USAGE = "用法：开始叫号 座位、开始叫号 随机、开始叫号 每轮随机\n后面可以写时长：5分钟、不限时"
NONE = "现在没有进行中的叫号。"
PAUSED = "叫号暂停了，发「继续叫号」接着叫。"


def auto() -> bool:
    return get_config("dinner_callnum_auto", "1") == "1"


def default_min() -> int:
    return min(MAX_MIN, max(1, get_int("dinner_callnum_wait_min", 3)))


def active() -> dict | None:
    try:
        g = json.loads(get_config("callnum_game", "") or "null")
    except ValueError:
        return None
    return g if isinstance(g, dict) and g.get("mode") else None


def _save(g: dict) -> None:
    set_config("callnum_game", json.dumps(g, ensure_ascii=False))


def reset() -> None:
    set_config("callnum_game", "")


def _seats() -> list:
    return (dinner.state() or {}).get("seats") or []


def _seated() -> list[str]:
    return [n for n in _seats() if n]


def parse_min(text: str) -> int | None:
    """「5分钟」「5」→ 5，「不限时」→ 0，看不懂或超出 1～60 → None。"""
    t = text.strip()
    if t in ("不限时", "不限"):
        return 0
    m = re.fullmatch(r"(\d{1,3})\s*(?:分钟|分)?", t)
    n = int(m.group(1)) if m else 0
    return n if 1 <= n <= MAX_MIN else None


def parse_start(text: str) -> tuple[str, int | None] | None:
    """返回 (模式, 分钟；None = 用后台的)，看不懂返回 None。时长写在模式前后都行。"""
    t = " ".join(text.split())
    m = re.search(f"{RESHUFFLE}|{RANDOM}|{SEAT}", t)
    if not m:
        return None
    rest = (t[:m.start()] + " " + t[m.end():]).strip()
    if not rest:
        return m.group(0), None
    n = parse_min(rest)
    return None if n is None else (m.group(0), n)


def _minutes(g: dict) -> int:
    return default_min() if g["minutes"] is None else g["minutes"]


def _min_text(n: int) -> str:
    return f"每人 {n} 分钟" if n else "不限时"


# ---------- 要发到群里的消息 ----------

def _queue(g: dict, text: str, at: list[str]) -> dict:
    """存成待发；已经有一条没发出去的就接在前面，不丢。"""
    old = g["pending"]
    if old and old["tries"]:
        text = old["text"] + "\n\n" + text
    ids = (dinner.state() or {}).get("openids") or {}
    g["pending"] = {"id": uuid.uuid4().hex, "text": text, "at": [[n, ids.get(n, "")] for n in at],
                    "tries": 0, "next": time.time() + PENDING_LEASE}
    _save(g)
    return _msg(g)


def _msg(g: dict) -> dict:
    p = g["pending"]
    return {"id": p["id"], "group": g["group"], "text": p["text"], "at": [(n, o) for n, o in p["at"]]}


def unsent(group: str) -> dict | None:
    """上次没发出去的那条（正在发的不算），借回复补发；取走先占住，免得定时任务同时重发。"""
    g = active()
    if not g or g["group"] != group or not g["pending"] or not g["pending"]["tries"]:
        return None
    g["pending"]["next"] = time.time() + PENDING_LEASE
    _save(g)
    return _msg(g)


def delivered(msg_id: str) -> None:
    """发出去了：计时从现在开始。"""
    g = active()
    if not g or (g["pending"] or {}).get("id") != msg_id:
        return
    g["pending"] = None
    g["called_at"] = time.time()
    _restart_clock(g)
    _save(g)


def undelivered(msg_id: str) -> None:
    g = active()
    p = g and g["pending"]
    if not p or p["id"] != msg_id:
        return
    p["next"] = time.time() + min(RETRY_MAX, 30 * 2 ** min(p["tries"], 10))
    p["tries"] += 1
    _save(g)


# ---------- 叫下一位 ----------

def _restart_clock(g: dict, now: float | None = None) -> None:
    g["due"] = (now or time.time()) + g["limit"] if g["limit"] and not g["paused"] else 0


def _pick_seat(g: dict, seats: list) -> int | None:
    """这一轮下一个座位：当前座位往后没叫过的；往后没有了，再找本轮开始就在座、换到前面去了还没叫到的。"""
    done = g["called"]
    for i in range(g["pos"] + 1, len(seats)):
        if seats[i] and seats[i] not in done:
            return i
    return next((i for i, n in enumerate(seats) if n in g["members"] and n not in done), None)


def _new_round(g: dict, people: list[str]) -> None:
    g["round"] += 1
    g["called"], g["members"], g["pos"] = [], list(people), -1
    if g["mode"] == RESHUFFLE or (g["mode"] == RANDOM and not g["order"]):
        order = random.sample(people, len(people))
        if len(order) > 1 and order[0] == g["cur"]:                    # 上一轮最后一个不排在这一轮第一个
            order[0], order[-1] = order[-1], order[0]
        g["order"] = order


def _advance(g: dict) -> None:
    seats, people = _seats(), _seated()
    if g["mode"] == RANDOM and g["round"]:
        g["order"] += [n for n in people if n not in g["order"]]        # 中途入座的排到队尾
    for _ in range(2):                                                  # 这一轮叫完了就开下一轮再找
        if g["mode"] == SEAT:
            i = _pick_seat(g, seats) if g["round"] else None
            who = None if i is None else seats[i]
            if who:
                g["pos"] = max(i, g["pos"])
        else:
            who = next((n for n in g["order"] if n in people and n not in g["called"]), None) if g["round"] else None
        if who:
            break
        _new_round(g, people)
    g["cur"] = who
    g["called"].append(who)
    g["limit"] = _minutes(g) * 60
    g["called_at"] = time.time()
    _restart_clock(g)


def _call(g: dict, head: str = "") -> dict:
    _advance(g)
    return _queue(g, (head + "\n" if head else "") + f"第 {g['round']} 轮 · {g['cur']}，到你了", [g["cur"]])


def start(name: str, is_admin: bool, bot_id: str, group: str, args: str) -> tuple[bool, dict | str]:
    s = dinner.state()
    if not s:
        return False, "现在没有进行中的晚餐，等管理员「开始晚餐」。"
    if s.get("group") and s["group"] != group:
        return False, "叫号在晚餐那个群里用，回那个群再开。"
    g = active()
    if g:
        return False, f"已经在叫号了，现在轮到 {g['cur']}。" + ("\n" + PAUSED if g["paused"] else "")
    people = _seated()
    if not is_admin and name not in people:
        return False, "入座的人才能开始叫号，先「入座 座位号」。"
    if len(people) < 2:
        return False, "至少要 2 个人入座才能叫号。"
    want = parse_start(args)
    if not want:
        return False, USAGE + f"（1～{MAX_MIN} 分钟）"
    mode, minutes = want
    g = {"bot": bot_id, "group": group, "by": name, "mode": mode, "minutes": minutes, "round": 0, "order": [], "members": [],
         "called": [], "pos": -1, "cur": "", "limit": 0, "due": 0, "called_at": 0, "idle": 0, "paused": False, "pending": None}
    how = _min_text(_minutes(g)) if auto() else "不限时"
    note = "\n后台关了「到点自动叫下一位」，时长先不起作用" if minutes and not auto() else ""
    return True, _call(g, f"叫号开始：{mode}，{how}，说完发「下一位」{note}")


def next_one(name: str) -> tuple[bool, dict | str]:
    g = active()
    if not g:
        return False, NONE
    if g["paused"]:
        return False, PAUSED
    if name != g["cur"]:
        return False, f"现在轮到 {g['cur']}。"
    g["idle"] = 0
    return True, _call(g)


def _can_manage(g: dict, name: str, is_admin: bool) -> bool:
    return is_admin or bool(name and name == g["by"])


def skip(name: str, is_admin: bool) -> tuple[bool, dict | str]:
    g = active()
    if not g:
        return False, NONE
    if not _can_manage(g, name, is_admin):
        return False, "只有管理员或发起叫号的人能「跳过」。"
    if g["paused"]:
        return False, PAUSED
    if time.time() - g["called_at"] < SKIP_GAP:
        return False, f"刚叫到 {g['cur']}，要跳过 TA 就再发一次。"
    g["idle"] = 0
    return True, _call(g, f"跳过{g['cur']}")


def set_minutes(name: str, is_admin: bool, args: str) -> tuple[bool, str]:
    g = active()
    if not g:
        return False, NONE
    if not _can_manage(g, name, is_admin):
        return False, "只有管理员或发起叫号的人能改时长。"
    n = parse_min(args)
    if n is None:
        return False, f"用法：叫号时长 5分钟（1～{MAX_MIN}），或 叫号时长 不限时"
    g["minutes"] = n
    _save(g)
    return True, f"从下一位起{_min_text(n)}。" + ("" if auto() or not n else "\n后台关了「到点自动叫下一位」，时长先不起作用。")


def resume(name: str, is_admin: bool) -> tuple[bool, dict | str]:
    g = active()
    if not g:
        return False, NONE
    if not is_admin and name not in _seated():
        return False, "入座的人才能继续叫号。"
    if not g["paused"]:
        return False, f"叫号没有暂停，现在轮到 {g['cur']}。"
    g["paused"], g["idle"] = False, 0
    return True, _call(g, "继续叫号")


def end(name: str, is_admin: bool) -> tuple[bool, str]:
    g = active()
    if not g:
        return False, NONE
    if not _can_manage(g, name, is_admin):
        return False, "只有管理员或发起叫号的人能「结束叫号」。"
    reset()
    return True, "叫号结束。"


def tick(now: float | None = None) -> dict | None:
    """定时任务：返回这会儿要主动发的一条（重试、到点叫下一位、暂停），没有是 None。"""
    now = now or time.time()
    g = active()
    if not g:
        return None
    p = g["pending"]
    if p:                                                               # 上一条还没发出去：不计时，先重试
        if now < p["next"]:
            return None
        p["next"] = now + PENDING_LEASE
        _save(g)
        return _msg(g)
    if g["paused"] or not g["limit"]:
        return None
    if not auto():
        if g["due"]:                                                    # 后台关了：停表
            g["due"] = 0
            _save(g)
        return None
    if not g["due"]:                                                    # 又打开了：给正轮到的人重新计时
        _restart_clock(g, now)
        _save(g)
        return None
    if now < g["due"]:
        return None
    if now - g["due"] > OVERDUE_GRACE:
        g["due"] = now + OVERDUE_GRACE
        _save(g)
        return None
    g["idle"] += 1
    if g["idle"] >= len(_seated()):
        g["paused"], g["due"] = True, 0
        return _queue(g, f"{g['cur']}超时\n一整圈都没人说完，叫号先暂停，发「继续叫号」接着叫", [])
    return _call(g, f"{g['cur']}超时")
