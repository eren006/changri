"""晚餐小游戏：偏执狂。

· 入座的人（或管理员）在晚餐群发「开始偏执狂」：在座的人随机排成一圈，每人问一次下一位，问完一圈结束。至少 3 人。
· 轮到的人在自己的个人群「提问 内容」，问题只送到下一位的个人群；群里只说谁问了谁。
· 被问的人在晚餐群或个人群「回答 内容」，回答公开发到群里，接着就轮到 TA 去问下一位。
· 其他人在晚餐群或个人群「喝酒」，问题会悄悄送到自己的个人群，群里播一句谁喝了一杯。默认是最近答出来的那一问，
  「喝酒 第 2 问」补喝前面的；同一问只喝一次，问的人和答的人不用喝。喝酒不挡着下一问。
· 到点（dinner_paranoia_wait_min，默认 4 分钟）没提问、没回答就跳到下一位；没答的那一问不公开，也不能喝。
  最后一问答完再留同样久给人喝酒，喝完（或到点）公布每人喝了几杯。dinner_paranoia_auto 关了就等管理员「偏执狂下一位」。

问题不会出现在晚餐群的任何消息里。没推送到个人群的，本人发「看问题」自己取。
状态在 config 的 paranoia_game（JSON，每个机器人一份），计时（due）也在里面，重启后接着算。
要发到群里的先放进 out，发成功才拿掉（道理同 core/dinner_ihave.py）：发不出去就停表、隔一阵重试，或借下一条回复补发。"""
import json
import random
import re
import time
import uuid

from . import dinner
from .db import get_config, get_int, set_config

KEY = "paranoia_game"
MIN_PLAYERS = 3
LEASE = 30                # 正在发的消息，这么久没结果（比如发到一半重启）才允许重发
RETRY_MAX = 600
OVERDUE_GRACE = 60        # 停机期间过了点的，回来后再给这么多秒


def auto() -> bool:
    return get_config("dinner_paranoia_auto", "1") == "1"


def wait_sec() -> int:
    return max(1, get_int("dinner_paranoia_wait_min", 4)) * 60


def _wait_text() -> str:
    return f"{wait_sec() // 60} 分钟"


def _within() -> str:
    return f"（{_wait_text()}内）" if auto() else ""


def _raw() -> dict | None:
    try:
        g = json.loads(get_config(KEY, "") or "null")
    except ValueError:
        return None
    return g if isinstance(g, dict) and g.get("order") else None


def _save(g: dict) -> None:
    set_config(KEY, json.dumps(g, ensure_ascii=False))


def active() -> dict | None:
    g = _raw()
    return g if g and g["phase"] != "over" else None


def game_bot() -> str:
    """定时任务用：有局在进行、或者还有消息没发出去时，返回开局的机器人。"""
    g = _raw()
    return g["bot"] if g and (g["phase"] != "over" or g["out"]) else ""


def group_of_last() -> str:
    """最近一局（包括已经结束的）开在哪个群。"""
    g = _raw()
    return g["group"] if g else ""


def asker(g: dict) -> str:
    return g["order"][g["idx"]]


def target(g: dict) -> str:
    return g["order"][(g["idx"] + 1) % len(g["order"])]


def note_openid(name: str, openid: str) -> None:
    g = active()
    if g and name in g["order"] and openid and g["openids"].get(name) != openid:
        g["openids"][name] = openid
        _save(g)


# ---------- 要发到群里的消息 ----------

def _post(g: dict, text: str, at: tuple[str, ...] = ()) -> None:
    g["out"].append({"id": uuid.uuid4().hex, "text": text, "at": list(at), "tries": 0, "next": 0, "busy": 0})


def take(now: float | None = None, force: bool = False) -> dict | None:
    """取出现在该发的（好几条合成一条），占住一会儿。force：不等重试的间隔（借回复补发）。"""
    now = now or time.time()
    g = _raw()
    items = [x for x in (g["out"] if g else []) if x["busy"] <= now and (force or x["next"] <= now)]
    if not items:
        return None
    for x in items:
        x["busy"] = now + LEASE
    _save(g)
    names = list(dict.fromkeys(n for x in items for n in x["at"]))
    return {"id": [x["id"] for x in items], "group": g["group"], "text": "\n\n".join(x["text"] for x in items),
            "at": [(n, g["openids"].get(n, "")) for n in names]}


def delivered(ids: list[str]) -> None:
    g = _raw()
    if not g:
        return
    late = any(x["tries"] for x in g["out"] if x["id"] in ids)
    g["out"] = [x for x in g["out"] if x["id"] not in ids]
    if late:                                   # 停过表：从发出来这会儿重新计时
        g["due"] = time.time() + wait_sec()
    _save(g)


def undelivered(ids: list[str]) -> None:
    g = _raw()
    if not g:
        return
    for x in g["out"]:
        if x["id"] in ids:
            x["next"] = time.time() + min(RETRY_MAX, 30 * 2 ** min(x["tries"], 10))
            x["tries"] += 1
            x["busy"] = 0
    _save(g)


# ---------- 玩 ----------

def start(name: str, is_admin: bool, bot_id: str, group: str) -> tuple[bool, str]:
    s = dinner.state()
    if not s:
        return False, "现在没有进行中的晚餐，等管理员「开始晚餐」。"
    if s.get("group") and s["group"] != group:
        return False, "偏执狂在晚餐那个群里玩，回那个群再开。"
    if active():
        return False, "已经有一局偏执狂在进行，玩完或管理员「结束偏执狂」再开。"
    order = [x for x in s["seats"] if x]
    if not is_admin and name not in order:
        return False, "入座的人才能开局，先「入座 座位号」。"
    if len(order) < MIN_PLAYERS:
        return False, f"至少要 {MIN_PLAYERS} 个人入座才能玩。"
    random.shuffle(order)
    _save({"bot": bot_id, "group": group, "order": order, "openids": {}, "idx": 0, "phase": "ask", "turns": [],
           "due": time.time() + wait_sec(), "out": []})
    return True, (f"🤫 偏执狂开局，顺序随机排好了：\n{' → '.join(order)} → {order[0]}\n\n"
                  "轮到的人在自己的个人群「提问 内容」，问题只有下一位看得到；被问的人在这里或个人群「回答 内容」，回答大家都看得到。\n"
                  "想知道问的是什么，在这里或个人群发「喝酒」，问题会悄悄送到你的个人群。\n\n"
                  f"➡️ 第 1 问：请 {order[0]} 去个人群提问 {order[1]}{_within()}")


def ask(name: str, text: str) -> tuple[bool, str, str]:
    """（在个人群）提问。返回 (成功, 给提问人的回执, 被问的人)。"""
    g = active()
    if not g:
        return False, "现在没有进行中的偏执狂。", ""
    if g["phase"] != "ask" or name != asker(g):
        if g["phase"] == "answer" and name == asker(g):
            return False, f"你已经问过了，等 {target(g)} 回答。", ""
        return False, f"现在轮到 {asker(g)} 提问。" if g["phase"] == "ask" else "现在不是提问的时候。", ""
    text = text.strip()[:300]
    if not text:
        return False, f"用法：提问 内容（只有 {target(g)} 看得到）", ""
    to = target(g)
    g["turns"].append({"no": g["idx"] + 1, "asker": name, "target": to, "q": text, "a": "", "drunk": []})
    g["phase"], g["due"] = "answer", time.time() + wait_sec()
    _post(g, f"🤫 第 {g['idx'] + 1} 问：{name} 悄悄问了 {to} 一个问题\n"
             f"请 {to} 在这里或个人群「回答 内容」{_within()}。没收到问题的话，在个人群发「看问题」", (to,))
    _save(g)
    return True, f"已经悄悄问了 {to}。", to


def question_text(g: dict | None = None) -> str:
    """送到被问的人个人群的那条。"""
    g = g or active()
    t = g["turns"][-1]
    return f"🤫 偏执狂第 {t['no']} 问，{t['asker']} 问你：\n「{t['q']}」\n\n在这里或晚餐群发「回答 内容」{_within()}，回答所有人都看得到，问题只有喝了酒的人知道。"


def answer(name: str, text: str) -> tuple[bool, str]:
    g = active()
    if not g:
        return False, "现在没有进行中的偏执狂。"
    if g["phase"] != "answer" or name != target(g):
        return False, "现在没有问你的问题。"
    text = text.strip()[:300]
    if not text:
        return False, "用法：回答 内容（大家都看得到）"
    t = g["turns"][-1]
    t["a"] = text
    _advance(g, f"💬 第 {t['no']} 问，{name} 的回答\n「{text}」\n\n想知道 {t['asker']} 问了什么，发「喝酒」")
    _save(g)
    return True, "回答已经发到晚餐群。"


def _can_drink(g: dict, t: dict) -> list[str]:
    return [n for n in g["order"] if n not in (t["asker"], t["target"]) and n not in t["drunk"]]


def _advance(g: dict, head: str) -> None:
    """轮到下一位提问；一圈问完就留时间喝酒，再公布。"""
    g["due"] = time.time() + wait_sec()
    if g["idx"] + 1 < len(g["order"]):
        g["idx"] += 1
        g["phase"] = "ask"
        _post(g, f"{head}\n\n➡️ 第 {g['idx'] + 1} 问：请 {asker(g)} 去个人群提问 {target(g)}{_within()}", (asker(g),))
    elif any(t["a"] for t in g["turns"]):
        g["phase"] = "closing"
        _post(g, f"{head}\n\n一圈问完了。" + (f"再过 {_wait_text()}散场，" if auto() else "") + "还想知道哪一问，发「喝酒 第 几 问」")
    else:
        _finish(g, head)


def _finish(g: dict, head: str = "") -> str:
    g["phase"] = "over"
    cups = {n: sum(n in t["drunk"] for t in g["turns"]) for n in g["order"]}
    lines = [f"{n}：{c} 杯" for n, c in sorted(cups.items(), key=lambda x: -x[1]) if c]
    text = "\n".join(([head, ""] if head else []) + ["🤫 偏执狂散场"] + (["谁喝了几杯"] + lines if lines else ["没有人喝酒。"]))
    _post(g, text)
    _save(g)
    return text


# 「喝酒」「喝酒 第 2 问」「喝酒 2 问」。只写数字（喝酒 7）是喝酒游戏的，不归这里
DRINK_RE = re.compile(r"\s*[/.。]?\s*喝酒\s*(?:第\s*(\d{1,2})\s*[问轮]?|(\d{1,2})\s*[问轮])?\s*")


def drink(name: str, no: int | None = None) -> tuple[bool, str, dict | None]:
    """喝一杯。成功返回 (True, 送到个人群的问题, 那一问)，失败 (False, 原因, None)。"""
    g = active()
    if not g:
        return False, "现在没有进行中的偏执狂。", None
    if name not in g["order"]:
        return False, "你不在这局里（开局时入座的人才参加）。", None
    done = [t for t in g["turns"] if t["a"]]
    if not done:
        return False, "还没有人回答，等答案出来再喝。", None
    t = done[-1] if no is None else next((x for x in done if x["no"] == no), None)
    if not t:
        return False, f"第 {no} 问还没有回答，或者跳过了。", None
    if name in (t["asker"], t["target"]):
        return False, f"第 {t['no']} 问是你{'问' if name == t['asker'] else '答'}的，不用喝就知道。", None
    if name in t["drunk"]:
        return False, f"第 {t['no']} 问的酒你已经喝过了，在个人群发「看问题」能再看一遍。", None
    t["drunk"].append(name)
    _post(g, f"🍷 {name} 喝了一杯酒，知道了第 {t['no']} 问")
    if g["phase"] == "closing" and not any(_can_drink(g, x) for x in done):
        _finish(g)
    _save(g)
    return True, _secret(t), t


def _secret(t: dict) -> str:
    return f"🍷 第 {t['no']} 问，{t['asker']} 问 {t['target']}：\n「{t['q']}」" + (f"\n{t['target']} 的回答：「{t['a']}」" if t["a"] else "")


def my_questions(name: str) -> str:
    """「看问题」：自己要答的、喝酒换来的。刚结束的那局也能看。"""
    g = _raw()
    if not g or name not in g["order"]:
        return "你没有能看的问题。"
    out = [_secret(t) for t in g["turns"] if name in t["drunk"]]
    if g["phase"] == "answer" and name == target(g):
        out.append(question_text(g))
    return "\n\n".join(out) or "你没有能看的问题。"


def _skip(g: dict) -> None:
    if g["phase"] == "closing":
        _finish(g)
        return
    who, what = (asker(g), "没有提问") if g["phase"] == "ask" else (target(g), "没有回答")
    _advance(g, f"⏭️ 第 {g['idx'] + 1} 问跳过：{who} {what}")
    _save(g)


def skip() -> bool:
    """管理员「偏执狂下一位」。"""
    g = active()
    if g:
        _skip(g)
    return bool(g)


def tick(now: float | None = None) -> None:
    """到点就跳到下一位（消息放进 out，另外取）。有消息发不出去时停表。"""
    now = now or time.time()
    g = active()
    if not g or not auto() or any(x["tries"] for x in g["out"]) or now < g["due"]:
        return
    if now - g["due"] > OVERDUE_GRACE:
        g["due"] = now + OVERDUE_GRACE
        _save(g)
        return
    _skip(g)


def status() -> str:
    g = active()
    if not g:
        return "现在没有进行中的偏执狂。"
    out = ["🤫 偏执狂", " → ".join(g["order"]) + f" → {g['order'][0]}"]
    if g["phase"] == "closing":
        out.append("一圈问完了，等大家喝酒。")
    else:
        out.append(f"第 {g['idx'] + 1} 问：" + (f"等 {asker(g)} 提问 {target(g)}" if g["phase"] == "ask" else f"等 {target(g)} 回答 {asker(g)}"))
    left = int(g["due"] - time.time())
    if auto() and left > 0 and not any(x["tries"] for x in g["out"]):
        out.append(f"还剩 {left // 60} 分 {left % 60} 秒")
    return "\n".join(out)


def end() -> tuple[bool, str]:
    g = active()
    if not g:
        return False, "现在没有进行中的偏执狂。"
    g["out"] = []
    text = _finish(g)
    g["out"] = []                # 这条由指令回复发出去
    _save(g)
    return True, text
