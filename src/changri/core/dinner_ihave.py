"""晚餐小游戏：我有你没有。

· 入座的人（或管理员）在晚餐群发「开始我有你没有」开局：开局时在座的人参加，每人 10 根手指，按座位顺序每人出一次题。
· 轮到的人「发言 一句话」说一件自己做过的事（可以重发改内容）。其他人里没做过的「折手指」，做过的「不折」：
  机器人不回执（消息多，官方机器人扛不住），这轮结算前可以改，以最后一次为准。
· 结算：折了的扣一根，扣到 0 出局，公布还剩几根、谁哪一轮未选择（欠着的轮次每次都列，直到补上），请下一位出题。
  出局的人不再出题、不再表态、也不用再补。管理员或这轮出题的人随时可以「下一轮」手动结算。
· 自动（设置 dinner_ihave_auto，默认开，时长 dinner_ihave_wait_min 分钟）：
  题目发出后到点结算；所有人都表态了立刻结算；轮到的人到点没出题先提醒一次，再到点就跳过。
· 补选：「补折 轮次 折/不折」，补任何一轮未选择的；补完就从未选择里划掉，所以同一轮不会扣两次。
· 所有人都出完题：还有人欠着（且开着自动）就再留一段时间补（phase = closing），补齐、到点或「下一轮」就发最终统计；
  没人欠就直接发。管理员「结束我有你没有」可以提前收。结束后留着 over 标记，只为了有人再补时告诉 TA 已经结束。

状态存在 config 的 ihave_game（JSON），每个机器人各一份，计时也存在里面（due 是时间戳），所以重启后接着算。
按角色名记（跟晚餐座位一样）；openid 是玩家在这个群发指令时记下的，@ 人用。
要发到群里的结算、提醒先存进 pending，发成功才清：定时发的是主动消息，群里没打开「机器人主动在群聊内发言」、限频、掉线都可能发不出去。
没发出去时不计时，隔一阵重试；有人在群里发这个游戏的指令，就借回复（不算主动消息）先补发出来（见 plugins/dinner.py）。"""
import json
import re
import time
import uuid

from . import dinner
from .db import get_config, get_int, set_config

FINGERS = 10
PENDING_LEASE = 30                       # 正在发的那条，这么久没结果（比如发到一半重启）才允许重发
RETRY_MAX = 600                          # 发不出去时最久隔多少秒重试一次
OVERDUE_GRACE = 60                       # 机器人停机 / 掉线期间过了点的：回来后再给这么多秒，不一上线就结算


def auto() -> bool:
    return get_config("dinner_ihave_auto", "1") == "1"


def wait_sec() -> int:
    return max(1, get_int("dinner_ihave_wait_min", 3)) * 60


def _wait_text() -> str:
    return f"{wait_sec() // 60} 分钟"


def _raw() -> dict | None:
    try:
        g = json.loads(get_config("ihave_game", "") or "null")
    except ValueError:
        return None
    return g if isinstance(g, dict) and g.get("order") else None


def _load() -> dict | None:
    g = _raw()
    if not g or g.get("over"):
        return None
    if "hist" not in g:                  # 老版本开的局：只记了上一轮，计时从现在起算
        p = g.pop("prev", None)
        g["hist"] = {str(p["round"]): {"speaker": "", "said": "", "missing": list(p["missing"])}} if p else {}
        g.update(phase="play", due=time.time() + wait_sec(), reminded=False, pending=None)
    return g


def _save(g: dict | None) -> None:
    set_config("ihave_game", json.dumps(g, ensure_ascii=False) if g else "")


def _finish(g: dict) -> None:
    g["over"] = True
    _save(g)


def active() -> dict | None:
    return _load()


def over_in(group: str) -> bool:
    """这个群的上一局已经结束了（有人还来补，要告诉 TA）。"""
    g = _raw()
    return bool(g and g.get("over") and g["group"] == group)


def unsent_game() -> dict | None:
    """已经结束、但最终统计还没发出去的局。"""
    g = _raw()
    return g if g and g.get("over") and g.get("pending") else None


def reset() -> None:
    _save(None)


def _alive(g: dict) -> list[str]:
    return [n for n in g["order"] if g["fingers"][n] > 0]


def _speaker(g: dict) -> str:
    return g["order"][g["idx"]]


def _owed(g: dict) -> dict[str, list[int]]:
    """还在场的人各欠哪几轮，按座位顺序。"""
    out: dict[str, list[int]] = {}
    for n in _alive(g):
        rounds = [int(r) for r, h in g["hist"].items() if n in h["missing"]]
        if rounds:
            out[n] = sorted(rounds)
    return out


def _voters(g: dict) -> list[str]:
    return [n for n in _alive(g) if n != _speaker(g)]


def note_openid(name: str, openid: str) -> None:
    g = _load()
    if g and name in g["fingers"] and openid and g["openids"].get(name) != openid:
        g["openids"][name] = openid
        _save(g)


# ---------- 要发到群里的消息（结算、提醒） ----------

def _queue(g: dict, text: str, at: list[str]) -> dict:
    """存成待发。已经有一条没发出去的就接在前面一起发，不丢。"""
    old = g.get("pending")
    if old and old["tries"]:
        text = old["text"] + "\n\n" + text
        at = [n for n, _ in old["at"] if n not in at] + at
    g["pending"] = {"id": uuid.uuid4().hex, "text": text, "at": [[n, g["openids"].get(n, "")] for n in at],
                    "tries": 0, "next": time.time() + PENDING_LEASE}
    return _msg(g)


def _msg(g: dict) -> dict:
    p = g["pending"]
    return {"id": p["id"], "bot": g["bot"], "group": g["group"], "text": p["text"],
            "at": [(n, o) for n, o in p["at"]], "ended": bool(g.get("over"))}


def unsent(group: str) -> dict | None:
    """上次主动发没发出去的那条（正在发的不算），借回复补发用。取走后先占住，免得定时任务同时重发。"""
    g = _raw()
    p = g and g.get("pending")
    if not p or not p["tries"] or g["group"] != group:
        return None
    p["next"] = time.time() + PENDING_LEASE
    _save(g)
    return _msg(g)


def delivered(msg_id: str) -> None:
    """发出去了：清掉待发，计时从现在开始。"""
    g = _raw()
    if not g or (g.get("pending") or {}).get("id") != msg_id:
        return
    g["pending"] = None
    g["due"] = time.time() + wait_sec()
    _save(g)


def undelivered(msg_id: str) -> None:
    """没发出去：记一次，隔一阵再试（30 秒起，每次翻倍，最多 10 分钟）。"""
    g = _raw()
    p = g and g.get("pending")
    if not p or p["id"] != msg_id:
        return
    p["next"] = time.time() + min(RETRY_MAX, 30 * 2 ** min(p["tries"], 10))
    p["tries"] += 1
    _save(g)


# ---------- 开局、出题、表态 ----------

def start(name: str, is_admin: bool, bot_id: str, group: str) -> tuple[bool, str]:
    s = dinner.state()
    if not s:
        return False, "现在没有进行中的晚餐，等管理员「开始晚餐」。"
    if s.get("group") and s["group"] != group:
        return False, "我有你没有在晚餐那个群里玩，回那个群再开。"
    if _load():
        return False, "已经有一局我有你没有在进行，玩完或管理员「结束我有你没有」再开。"
    order = [x for x in s["seats"] if x]
    if not is_admin and name not in order:
        return False, "入座的人才能开局，先「入座 座位号」。"
    if len(order) < 2:
        return False, "至少要 2 个人入座才能玩。"
    _save({"bot": bot_id, "group": group, "order": order, "fingers": {n: FINGERS for n in order}, "openids": {},
           "idx": 0, "round": 1, "said": "", "votes": {}, "hist": {}, "phase": "play",
           "due": time.time() + wait_sec(), "reminded": False, "pending": None})
    how = (f"题目发出后 {_wait_text()}自动结算，全员表态就提前结算；漏了的「补折 轮次 折」或「补折 轮次 不折」。\n"
           if auto() else "管理员或出题的人「下一轮」结算；漏了的「补折 轮次 折」或「补折 轮次 不折」。\n")
    return True, (f"✋ 我有你没有开局！{len(order)} 人参加，每人 {FINGERS} 根手指，按座位顺序：{'、'.join(order)}。\n"
                  f"轮到的人「发言 一句话」说一件自己做过的事；其他人里没做过的发「折手指」，做过的发「不折」（不回执，结算前能改）。\n"
                  f"{how}手指折完就出局。\n\n👉 第 1 轮，请 {order[0]} 发言。")


def speak(name: str, text: str) -> tuple[bool, str]:
    g = _load()
    if not g:
        return False, "现在没有进行中的我有你没有。"
    if g["phase"] == "closing":
        return False, "题都出完了，等大家补完就公布最终统计。"
    if name != _speaker(g):
        return False, f"现在轮到 {_speaker(g)} 发言。"
    text = text.strip()
    if not text:
        return False, "用法：发言 一句话（说一件你做过的事）"
    again = bool(g["said"])
    g["said"] = text[:200]
    if not again:                        # 改题目不重新计时
        g["due"] = time.time() + wait_sec()
    _save(g)
    tail = f"{_wait_text()}后自动结算。" if auto() and not again else ""
    return True, (f"🗣️ {name}{'（改了）' if again else ''}：{g['said']}\n"
                  f"没做过的发「折手指」，做过的发「不折」。{tail}")


def _late_hint(g: dict, name: str, fold: bool) -> str:
    """表态晚了一步、上一轮已经结算：告诉 TA 怎么补。"""
    mine = _owed(g).get(name)
    return f"\n要补第 {mine[-1]} 轮的话发「补折 {mine[-1]} {'折' if fold else '不折'}」。" if mine else ""


def vote(name: str, fold: bool) -> str:
    """表态。成功返回 ""（插件不回执），不行返回原因。"""
    g = _load()
    if not g:
        return "现在没有进行中的我有你没有。"
    if name not in g["fingers"]:
        return "你不在这局里（开局时入座的人才参加）。"
    if g["fingers"][name] <= 0:
        return "你的手指已经折完出局了。"
    if g["phase"] == "closing":
        return "题都出完了。漏了哪一轮，发「补折 轮次 折」或「补折 轮次 不折」。"
    if name == _speaker(g):
        return "这一轮是你出题，不用表态。" + _late_hint(g, name, fold)
    if not g["said"]:
        return f"{_speaker(g)} 还没发言，等题目出来再表态。" + _late_hint(g, name, fold)
    g["votes"][name] = fold
    _save(g)
    return ""


# 「补折」后面的写法：补折 3 折 / 补折 第3轮 不折 / 补折 3不折 / 补折 不折 / 补折（＝折）/ 补折 3（＝折）
_MAKE_UP = re.compile(r"(?:第?\s*(\d{1,3})\s*轮?)?\s*(折手指|折|不折)?")


def parse_make_up(args: str, fold: bool = True) -> tuple[int | None, bool] | None:
    """返回 (轮次或 None, 折不折)，看不懂返回 None。fold：没写折 / 不折时按哪个（「补不折」是 False）。"""
    m = _MAKE_UP.fullmatch(args.strip())
    if not m:
        return None
    said = m.group(2)
    if said and not fold and said != "不折":        # 「补不折 3 折」自相矛盾
        return None
    return (int(m.group(1)) if m.group(1) else None), (said != "不折" if said else fold)


MAKE_UP_HELP = "用法：补折 轮次 折，或 补折 轮次 不折（例：补折 3 不折）"


def make_up(name: str, fold: bool, rnd: int | None = None) -> tuple[bool, str]:
    """补某一轮的表态。不写轮次：只欠一轮就是那一轮，欠好几轮要写清楚。"""
    g = _load()
    if not g:
        r = _raw()
        return False, "这一局已经结束了，手指数不再改。" if r and r.get("over") else "现在没有进行中的我有你没有。"
    if name not in g["fingers"]:
        return False, "你不在这局里（开局时入座的人才参加）。"
    if g["fingers"][name] <= 0:
        return False, "你的手指已经折完出局了。"
    mine = _owed(g).get(name, [])
    if rnd is None:
        if not mine:
            return False, "你没有要补的轮次。"
        if len(mine) > 1:
            return False, f"你第 {'、'.join(map(str, mine))} 轮都未选择，写清楚补哪一轮。{MAKE_UP_HELP}"
        rnd = mine[0]
    elif rnd not in mine:
        if rnd == g["round"] and g["phase"] == "play":
            return False, f"第 {rnd} 轮还没结算，直接发「折手指」或「不折」。"
        h = g["hist"].get(str(rnd))
        if not h:
            return False, f"第 {rnd} 轮没有题目可以补。"
        if h["speaker"] == name:
            return False, f"第 {rnd} 轮是你出题，不用表态。"
        return False, f"你第 {rnd} 轮已经选过了，不能再改。"
    g["hist"][str(rnd)]["missing"].remove(name)
    if fold:
        g["fingers"][name] -= 1
    _save(g)
    left = g["fingers"][name]
    return True, (f"📝 {name} 补上第 {rnd} 轮：{'折' if fold else '不折'}，"
                  + (f"还剩 {left} 根。" if left else "手指折完，出局。"))


# ---------- 结算 ----------

def _stats(g: dict) -> list[str]:
    """同样根数的写在一行，多的在前。"""
    by: dict[int, list[str]] = {}
    for n in g["order"]:
        by.setdefault(max(0, g["fingers"][n]), []).append(n)
    return [(f"{k} 根｜" if k else "出局｜") + "、".join(by[k]) for k in sorted(by, reverse=True)]


def _owed_lines(g: dict) -> list[str]:
    return [f"{n} 第 {'、'.join(map(str, rs))} 轮 未选择" for n, rs in _owed(g).items()]


def _make_up_hint(g: dict) -> str:
    r = max(r for rs in _owed(g).values() for r in rs)
    return f"补选：发「补折 {r} 折」或「补折 {r} 不折」，数字换成自己漏的那一轮"


def _final(g: dict, head: str) -> str:
    out = [head, "", "最后剩下的手指（越多越清白）"] + _stats(g)
    top = max(g["fingers"].values())
    if top > 0:
        out.append("🏆 剩得最多：" + "、".join(n for n in g["order"] if g["fingers"][n] == top) + f"（{top} 根）")
    owed = _owed_lines(g)
    if owed:
        out += ["", "一直没补的（按没折算）"] + owed
    return "\n".join(out)


def _ending(g: dict, lines: list[str]) -> dict:
    """发最终统计，这一局结束。"""
    alive = _alive(g)
    why = "所有人都出完题了" if len(alive) > 1 else (f"只剩 {alive[0]} 还有手指" if alive else "大家的手指都折完了")
    at = list(_owed(g))
    text = _final(g, "\n".join(lines + ([""] if lines else []) + [f"🏁 {why}，本局结束"]))
    g["phase"] = "over"
    msg = _queue(g, text, at if lines else [])
    _finish(g)
    return {**msg, "ended": True}


def _settle(g: dict) -> dict:
    """结算这一轮、进下一轮（或收尾），返回要发的消息（已存成待发）。"""
    if g["phase"] == "closing":
        return _ending(g, [])
    speaker, rnd = _speaker(g), g["round"]
    if g["said"]:
        voters = _voters(g)
        folded = [n for n in voters if g["votes"].get(n)]
        for n in folded:
            g["fingers"][n] -= 1
        g["hist"][str(rnd)] = {"speaker": speaker, "said": g["said"], "missing": [n for n in voters if n not in g["votes"]]}
        lines = [f"✋ 第 {rnd} 轮，收手", f"「{g['said']}」—— {speaker} 做过", ""]
        lines += [f"没做过，折一根（{len(folded)} 人）", "、".join(folded)] if folded else ["这一轮没人折手指"]
        gone = [n for n in folded if g["fingers"][n] <= 0]
        if gone:
            lines.append(f"十根折完，离场：{'、'.join(gone)}")
    else:
        lines = [f"✋ 第 {rnd} 轮，跳过", f"{speaker} " + ("已经出局，不出题了" if g["fingers"][speaker] <= 0 else "这一轮没发言")]
    # 找下一个还在场、还没出过题的人
    nxt = next((i for i in range(g["idx"] + 1, len(g["order"])) if g["fingers"][g["order"][i]] > 0), None)
    owed = _owed(g)
    if len(_alive(g)) < 2 or (nxt is None and not (owed and auto())):
        return _ending(g, lines)
    lines += ["", "各人余下"] + _stats(g)
    if owed:
        lines += ["", "还没选的"] + _owed_lines(g) + [_make_up_hint(g)]
    at = list(owed)
    g["said"], g["votes"], g["reminded"], g["due"] = "", {}, False, time.time() + wait_sec()
    if nxt is None:
        g["phase"] = "closing"
        lines += ["", f"题都出完了，再留 {_wait_text()}补选，到点公布最终统计"]
    else:
        g["idx"], g["round"] = nxt, rnd + 1
        who = _speaker(g)
        lines += ["", f"➡️ 第 {rnd + 1} 轮轮到 {who}，发「发言 一句话」出题" + (f"（{_wait_text()}内）" if auto() else "")]
        if who not in at:
            at.append(who)
    msg = _queue(g, "\n".join(lines), at)
    _save(g)
    return msg


def next_round(name: str, is_admin: bool) -> tuple[bool, dict | str]:
    """手动结算这一轮。返回 (成功, {id, text, at: [(名字, openid)], ended})。"""
    g = _load()
    if not g:
        return False, "现在没有进行中的我有你没有。"
    if not is_admin and name != _speaker(g):
        return False, "只有管理员或这一轮出题的人能「下一轮」。"
    return True, _settle(g)


def settle_if_ready() -> dict | None:
    """有人表态、补选之后调：不用等到点就能往下走的，直接走。没到就返回 None。"""
    g = _load()
    if not g:
        return None
    if len(_alive(g)) < 2:                                              # 补折把人补出局了，只剩一个
        return _ending(g, [])
    if g["phase"] == "closing":
        return _settle(g) if not _owed(g) else None
    if not g["said"]:
        return _settle(g) if g["fingers"][_speaker(g)] <= 0 else None   # 正轮到的人补折出局：跳过
    return _settle(g) if auto() and all(n in g["votes"] for n in _voters(g)) else None


def tick(now: float | None = None) -> dict | None:
    """定时任务：返回这会儿要主动发到群里的一条（没发出去的重试、到点结算、提醒出题），没有是 None。"""
    now = now or time.time()
    g = _raw()
    if not g:
        return None
    p = g.get("pending")
    if p:                                                               # 上一条还没发出去：不计时，先重试
        if now < p["next"]:
            return None
        p["next"] = now + PENDING_LEASE
        _save(g)
        return _msg(g)
    if g.get("over") or not auto():
        return None
    fresh = "hist" not in g
    g = _load()
    if fresh:
        _save(g)
    if now < g["due"]:
        return None
    if now - g["due"] > OVERDUE_GRACE:
        g["due"] = now + OVERDUE_GRACE
        _save(g)
        return None
    if g["phase"] == "play" and not g["said"] and not g["reminded"]:
        g["reminded"] = True
        g["due"] = now + wait_sec()
        who = _speaker(g)
        msg = _queue(g, f"✋ 第 {g['round']} 轮还在等 {who} 出题\n发「发言 一句话」；再过 {_wait_text()}没出就跳到下一位", [who])
        _save(g)
        return msg
    return _settle(g)


def status() -> str:
    g = _load()
    if not g:
        return "现在没有进行中的我有你没有。"
    if g["phase"] == "closing":
        out = ["✋ 我有你没有 · 题都出完了，等补选"]
    else:
        done = [n for n in _voters(g) if n in g["votes"]]
        wait = [n for n in _voters(g) if n not in g["votes"]]
        out = [f"✋ 我有你没有 · 第 {g['round']} 轮", f"出题：{_speaker(g)}" + (f"「{g['said']}」" if g["said"] else "（还没发言）"),
               f"已表态（{len(done)}）：{'、'.join(done) or '——'}", f"还没表态（{len(wait)}）：{'、'.join(wait) or '——'}"]
    left = int(g["due"] - time.time())
    if auto() and not g["pending"] and left > 0:
        what = "公布最终统计" if g["phase"] == "closing" else "自动结算" if g["said"] else "跳过" if g["reminded"] else "提醒出题"
        out.append(f"还有 {left // 60} 分 {left % 60} 秒{what}")
    out += ["", "手指"] + _stats(g)
    owed = _owed_lines(g)
    if owed:
        out += ["", "还没选的"] + owed + [_make_up_hint(g)]
    return "\n".join(out)


def end() -> tuple[bool, str]:
    g = _load()
    if not g:
        return False, "现在没有进行中的我有你没有。"
    g["pending"] = None
    _finish(g)
    return True, _final(g, "🏁 我有你没有提前结束。")
