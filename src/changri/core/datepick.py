"""「约会」「电话」后面什么都不写：出一张选人卡片。时间玩家自己填（作者定，2026-11-23），写在最后（作者定，2026-12-24）。

· 时间也能点（作者定，2026-12-27）：人和地点都有了、只差时间，就回一张时间卡片（slot_card），列几个大家都空着的时间，点了直接约成；
  想约久一点、约别的钟点，点「自己写时间」填进输入框。挑哪几个见 rooms.suggest_slots。
  不按钟点约的（故事历填了日期的那天）、现在本来就约不了的（can_slot 为假）没有时间卡片，照旧自己写。
· 电话：点名字直接发「电话 张三」，回时间卡片。没有预设地点的约会：点名字把「约会 张三 」填进输入框，写上地点发出去，再点时间。
· 有预设地点的约会（「地点」扩展开着、后台录了地点）分两步：点名字直接发「约会 张三」，机器人回一张地点卡片，
  点地点发「约会 张三 咖啡厅」，回时间卡片。上了锁、自己没钥匙的地点不列；没开「只能使用预设地点」时多一个「别的地方」。
· 只认「对方 地点 时间」这一种写法（作者定，2026-12-26）。以前「时间 地点 对方」的写法不再照办，回一句排好顺序、能照抄的，下面的按钮点了就填好。
· 玩家只能约当天，不写天数；地点就叫 D1、D2 的，写在地点的位置就是地点（split_args）。
· 时间写错、撞了时间：回复下面也挂时间卡片的那排按钮；给不了时间卡片时挂「重新写时间」，把对方和地点放回输入框（time_problem、plugins/play/launch.py）。
  玩家自己复制那条消息的话，@机器人 会变成普通文字，机器人收不到。
· 常联系的人在前：有关系线的、跟自己互发过短信礼物的；然后是其他嘉宾，NPC 在最后。
· 一条消息最多 5 行按钮，卡片每行 4 个（buttons.CARD_PER_ROW），留两个给底下的按钮，放不下的在正文里说。
· 每张卡片同时给一段纯文字（第三个返回值）：按钮发不出去时（关了按钮、QQ 不收 Markdown）发这段，
  里面列出全部名字和要照抄的格式，不说「点」。
"""
from __future__ import annotations

import re
from typing import NamedTuple

from .buttons import CARD_PER_ROW, MAX_ROWS
from .db import get_config, get_conn
from changri.core.terms import tr

TIME_HOLDER = "时间"                           # 以前的按钮会填「约会 时间 地点 张三」，群里的旧按钮还点得到
FOOTER = 2                                   # 底下的「自己写」「帮助」（地点卡片是「别的地方」「换个人」）


def capacity(footer: int = FOOTER, per_row: int = CARD_PER_ROW) -> int:
    """一张卡片放得下几个名字 / 地点：按排版算（5 行 × 每行几个 − 底下的按钮），别写死。"""
    return max(1, MAX_ROWS * per_row - footer)


MAX_ITEMS = capacity()       # 5 × 4 − 2 = 18（以前写死 23，实际只放得下 20 个，「自己写」「帮助」被挤掉、「还有 N 位」也算错）


def _contacts(me_id: int) -> set[int]:
    with get_conn() as c:
        rows = c.execute("SELECT role_lo AS a, role_hi AS b FROM relations WHERE role_lo=? OR role_hi=? "
                         "UNION SELECT from_role_id AS a, to_role_id AS b FROM messages WHERE from_role_id=? OR (to_role_id=? AND sign='')",
                         (me_id, me_id, me_id, me_id)).fetchall()
    return {x for r in rows for x in (r["a"], r["b"]) if x != me_id}


def places_for(role_id: int) -> list[str]:
    """这个人能约的预设地点：「地点」扩展开着才算；上锁的要有钥匙。没有就是空列表（约会就一步填好）。"""
    from . import extensions, rpg
    if not extensions.is_enabled("places"):
        return []
    have = {p["id"] for p in rpg.keys(role_id)}
    return [p["name"] for p in rpg.places() if not p["locked"] or p["id"] in have]


def only_preset() -> bool:
    """后台开了「只能使用预设地点约会」：地点卡片上不给「别的地方」。"""
    return get_config("place_system_enabled", "0") == "1"


def fill_for(kind: str, name: str, place: str = "", word: str = "") -> str:
    """填进输入框的指令，最后留一个空格接着写时间。word：小类的名字（不给 = 现在的叫法）。踩点没有对方，name 给空串。"""
    return " ".join(x for x in (word or tr(kind), name, "" if kind == "电话" else place) if x) + " "


def sample(kind: str, name: str, place: str = "", word: str = "") -> str:
    """一条完整的例子（时间在最后）。没给地点的约会写「咖啡厅」。"""
    from . import storycal
    return fill_for(kind, name, place or ("咖啡厅" if kind == "约会" else ""), word) + storycal.example_time()


def timeish(tok: str) -> bool:
    """这个词是不是在写时间（钟点不对、日期不在这一天的也算，好让后面报「时间写错了」，而不是当成地点）。"""
    from . import rooms, storycal
    from .textutil import is_time_range
    return bool(is_time_range(tok) or rooms.parse_hm(tok) or storycal.parse_when(tok) != (None, ""))


class Args(NamedTuple):
    when: str                 # 没写的是空串
    place: str
    names: str                # 「张三/李四」
    day: str = ""             # 多写了天数（「D2」）：不能照办，交给调用的人说清楚
    moved: bool = False       # 时间没写在最后（或地点写到了对方前面、分不清）：不能照办，回一句排好顺序的


DAY_WORD = re.compile(r"[Dd]\d+")


def is_preset(place: str) -> bool:
    """是不是后台录过的地点（上了锁的也算）。"""
    from . import extensions, rpg
    return extensions.is_enabled("places") and any(p["name"] == place for p in rpg.places())


def _place_day(toks: list[str]) -> tuple[str, str]:
    """地点那几个词 → (地点, 多写的天数)。只有一个词、或者整个就是录过的地点：D1 也是地点。
    「咖啡厅 D2」「D2 咖啡厅」这样另外还有地点的，D2 当成天数。"""
    place = " ".join(toks)
    if len(toks) > 1 and not is_preset(place):
        for i in (0, -1):
            if DAY_WORD.fullmatch(toks[i]):
                day = toks.pop(i)
                return " ".join(toks), day.upper()
    return place, ""


def split_args(kind: str, text: str) -> Args | None:
    """「约会 张三 咖啡厅 1400-1500」「电话 张三 1400-1500」「踩点 图书馆 1400-1500」→ Args。
    时间只认最后一个词；写在别处的也拆出来，但标上 moved。看不出写的是谁时返回 None，由调用的人给用法。"""
    from . import roles
    from .textutil import spread_time
    toks = re.sub(r"\s*[/／]\s*", "/", spread_time(text)).split()
    when, moved = "", False
    if toks and toks[0] == TIME_HOLDER:                    # 群里的旧按钮填的「约会 时间 地点 张三」，没改就发出来了：都算没写
        toks = [x for x in toks[1:] if x != "地点"]
    else:
        at = next((i for i in range(len(toks) - 1, -1, -1) if timeish(toks[i])), None)
        if at is not None:
            moved = at != len(toks) - 1
            when = toks.pop(at)
    if not toks:
        return None
    if kind == "踩点":
        place, day = _place_day(toks)
        return Args(when, place, "", day, moved)

    def known(tok: str) -> bool:
        names = [x for x in re.split(r"[/／、,，]", tok) if x]
        return bool(names) and all(roles.get_role_by_name(x) for x in names)

    if kind == "电话":                                      # 电话没有地点：名字以外的 D2 只能是天数
        day = next((x for x in toks if DAY_WORD.fullmatch(x) and not known(x)), "") if len(toks) > 1 else ""
        if day:
            toks.remove(day)
        return Args(when, "", "/".join(toks), day.upper(), moved) if when or all(map(known, toks)) else None

    lead = toks.pop(0) if DAY_WORD.fullmatch(toks[0]) and not known(toks[0]) else ""       # 最前面的 D2：天数，或者写反了的地点
    if not toks:
        return None
    head = next((i for i, x in enumerate(toks) if not known(x)), len(toks))                # 开头连着几个都是角色名
    tail = next((i for i, x in enumerate(reversed(toks)) if not known(x)), len(toks))      # 顺序反了的「花园 张三 1400-1500」也认
    if head:
        names, rest = toks[:head], toks[head:]
    elif tail:
        names, rest = toks[-tail:], toks[:-tail]
    elif not when:
        return None
    elif moved:                                             # 名字写错了认不出：老写法里对方在最后
        names, rest = toks[-1:], toks[:-1]
    else:
        names, rest = toks[:1], toks[1:]
    if not rest and not lead and len(names) > 1 and is_preset(names[-1]):      # 录过的地点跟某个角色同名：写在地点的位置就是地点
        rest = [names.pop()]
    if lead and not rest:                                   # 「D1 张三 1400-1500」：没有别的地点，D1 多半是地点，排好顺序让玩家看一眼
        return Args(when, lead, "/".join(names), "", True)
    place, day = _place_day([lead] + rest if lead else rest)
    return Args(when, place, "/".join(names), day, moved)


def can_slot(kind: str) -> bool:
    """现在能不能给时间按钮：季度进行中、在开放时段里、这天是按钟点约的。"""
    from . import season, storycal, windows
    return kind in ("约会", "电话", "踩点") and season.phase() == "playing" and season.current_day() is not None \
        and not windows.check("date") and not storycal.exclusive()


_last: dict[tuple, list] = {}          # 上一批给过哪几个时间（「换一批」尽量不重复）：(机器人, 发起人, 天, 指令) → 时间


def slot_card(kind: str, role_ids: list[int], names: str, label: str, place: str = "", word: str = "", sub: int = 0,
              head: str = "") -> tuple[str, list[tuple[str, str, bool]], str] | None:
    """最后一步：几点。role_ids 第一个是发起的人。head：没约成的原因，给了就放在最前面代替标题。给不了时间（不按钟点约）返回 None。
    点时间直接发出；一个时间都没有时只说凑不出，不说是谁没空。"""
    from . import rooms, season
    from .seasonwork import key as workspace_key
    word = word or tr(kind)
    day = season.current_day()
    cmd = fill_for(kind, names, place, word)
    key = (workspace_key(), role_ids[0], day, cmd)
    got = rooms.suggest_slots(role_ids, day, kind, sub, _last.get(key, ()))
    if got is None:
        return None
    slots, more = got
    if not slots:
        solo = kind == "踩点"
        text = (head + "\n" if head else "") + (rooms.NO_SLOT_SOLO if solo else rooms.NO_SLOT)
        return text, [] if solo else [("换个人", word, True)], text
    if len(_last) > 500:
        _last.clear()
    _last[key] = slots
    title = {"电话": f"{word} · 打给 {label}", "踩点": f"{word} · 去{place}"}.get(kind, f"{word} · 和 {label} 去{place}")
    ask = {"电话": "几点打？", "踩点": "几点去？"}.get(kind, "几点见？")
    btns = [(f"{a}-{b}", cmd + f"{a}-{b}".replace(":", ""), True) for a, b in slots]
    if more:
        btns.append(("换一批", cmd.strip(), True))
    btns.append(("自己写时间", cmd, False))
    text = f"{head}\n点一个时间就约好了" if head else f"{title}\n{ask}点一个就约好了"
    plain = f"{head or title}\n可以试试：{'、'.join(x[0] for x in btns[:len(slots)])}\n\n照这样发（时间写在最后）：\n{btns[0][1]}"
    return text, btns, plain


_LOOSE_TIME = re.compile(r"(今天|今晚|今夜|凌晨|清晨|早上|上午|中午|下午|傍晚|晚上|夜里|半夜)\S*|[\d零一二两三四五六七八九十]+(点|时|[:：-])\S*")


def drop_loose_time(place: str) -> str:
    """「咖啡厅 下午」「咖啡厅 3点」：后面那个词是没写成钟点的时间，不是地点，去掉（反正接下来要点时间）。录过的地点、只有一个词的不动。"""
    head, _, tail = place.rpartition(" ")
    return head if head and not is_preset(place) and _LOOSE_TIME.fullmatch(tail) else place


def start_cmd(kind: str, name: str, word: str = "") -> tuple[str, bool]:
    """点一个人去约：(指令, 点了是不是直接发出)。下一步还有卡片可点（地点、时间）的直接发出，不然填进输入框接着写。约会没有预设地点时要先写地点。"""
    if kind == "电话" and can_slot(kind):
        return f"{word or tr(kind)} {name}", True
    return fill_for(kind, name, word=word), False


def time_problem(kind: str, role_ids: list[int], time_text: str, sub: int = 0) -> bool:
    """没约成是不是因为时间（写错、太短、撞了、那个钟点不让约）：是的话换个时间就行，回复下面挂「重新写时间」。
    role_ids 第一个是发起的人，别人挂着的心愿不算撞：按钮出不出来也会露出心愿是谁挂的（见 rooms.conflict）。"""
    from . import datekinds, limits, rooms, season, windows
    if season.phase() != "playing" or windows.check("wish" if kind == "心愿" else "date"):      # 现在根本不能约，改时间也没用
        return False
    hm = rooms.parse_hm(time_text)
    if not hm or rooms.too_short(kind, *hm):
        return True
    if kind in datekinds.KEYS and limits.why(datekinds.limits_of(sub, kind), "", start=hm[0], end=hm[1]):      # 这个小类自己的钟点、时长
        return True
    day = season.current_day()
    return day is not None and bool(rooms.blocked_hit(day, *hm) or any(rooms.conflict(r, day, *hm, wishes=i == 0) for i, r in enumerate(role_ids)))


def people(me_id: int, limit: int | None = MAX_ITEMS) -> tuple[list[dict], int]:
    """选人按钮的顺序：玩家在前、NPC 在后；各自里面常联系的（有关系线、互发过短信礼物）在前。不含自己。返回 (放得下的, 没放下的个数)。"""
    from . import charprofile
    contacts = _contacts(me_id)
    rows = [(bool(r["is_npc"]), r["id"] not in contacts, i, r) for i, r in enumerate(charprofile._all()) if r["id"] != me_id]   # NPC 一律在玩家后面（作者定，2026-11-23）
    rows.sort(key=lambda x: x[:3])
    if limit is None:
        return [x[3] for x in rows], 0
    return [x[3] for x in rows[:limit]], max(0, len(rows) - limit)


def _all_names(me_id: int) -> str:
    """纯文字卡片里列的名字：全部列出（不受按钮个数限制），顺序跟按钮一样。"""
    names = [r["name"] for r in people(me_id, None)[0]]
    return "、".join(names) if names else "（还没有别的角色）"


def form_card(kind: str, me_id: int) -> tuple[str, list[tuple[str, str, bool]], str]:
    """只发「短信」「送礼」「心动信」：选人卡片，点名字把竖着写的格式填进输入框，对象已经写好（formats.form_to）。
    返回 (正文, 按钮, 发不了按钮时的纯文字)。"""
    from . import charprofile, formats
    shown, more = people(me_id)
    btns = [(charprofile.btn_name(r["name"], r["short"]), formats.form_to(kind, r["name"]), False) for r in shown]
    rest = {"短信": "写上内容再发", "送礼": "写上礼物（留言选填）再发", "心动信": "写上内容再发；署名不写就是匿名"}.get(kind, "写上内容再发")
    lines = [f"{tr(kind)} · 选一个人", f"点名字会把格式填进输入框，对象已经写好，{rest}"]
    if more:
        lines.append(f"还有 {more} 位没放下：点「自己写」，对象那里填名字")
    btns += [("自己写", formats.fill(kind), False), ("帮助", "帮助", True)]
    plain = f"{tr(kind)} · 写给谁\n可以写给：{_all_names(me_id)}\n\n照这个格式发：\n{formats.template(kind)[1]}"
    return "\n".join(lines), btns, plain


def cmd_card(title: str, hint: str, me_id: int, prefix: str, usage: str = "") -> tuple[str, list[tuple[str, str, bool]], str]:
    """通用选人卡片：点名字把「prefix 名字 」填进输入框（拉线这类）。usage 是纯文字版里教的写法（不给就是「prefix 名字 …」）。"""
    from . import charprofile
    shown, more = people(me_id)
    btns = [(charprofile.btn_name(r["name"], r["short"]), f"{prefix} {r['name']} ", False) for r in shown]
    lines = [title, hint] + ([f"还有 {more} 位没放下：点「自己写」，后面接名字"] if more else [])
    btns += [("自己写", f"{prefix} ", False), ("帮助", "帮助", True)]
    head = title.split(" · ")[0]
    plain = f"{head} · 可以选：{_all_names(me_id)}\n\n照这样发：\n{usage or prefix + ' 名字 …'}"
    return "\n".join(lines), btns, plain


def card(kind: str, me_id: int, word: str = "") -> tuple[str, list[tuple[str, str, bool]], str]:
    """选人卡片：(正文, [(按钮上的字, 指令, 点了是不是直接发出)], 发不了按钮时的纯文字)。"""
    from . import charprofile, formats, storycal
    word = word or tr(kind)                 # 小类的卡片从头到尾写小类的名字，点出来的指令才还是那个小类
    two_step = kind == "约会" and bool(places_for(me_id))
    shown, more = people(me_id)
    if two_step:
        btns = [(charprofile.btn_name(r["name"], r["short"]), f"{word} {r['name']}", True) for r in shown]
        lines = [f"{word} · 选一个人", "点名字，下一步选地点"]
    else:
        slot = can_slot(kind)
        btns = [(charprofile.btn_name(r["name"], r["short"]), *start_cmd(kind, r["name"], word)) for r in shown]
        what = f"地点和时间，比如：咖啡厅 {storycal.example_time()}" if kind == "约会" else f"时间，比如：{storycal.example_time()}"
        if slot and kind == "电话":
            lines = [f"{word} · 选一个人", "点名字，下一步选时间"]
        elif slot:
            lines = [f"{word} · 选一个人", "点名字会填进输入框，后面写上地点再发", "下一步选时间"]
        else:
            lines = [f"{word} · 选一个人", "点名字会填进输入框，先别急着发", f"后面接着写{what}"]
    lines.append("想约好几个人：名字后面接 /李四")
    if more > 0:
        lines.append(f"还有 {more} 位没放下，直接照这样发：{sample(kind, '名字', word=word)}")
    btns += [("自己写", formats.fill(word), False), ("帮助", "帮助", True)]
    plain = [f"{word} · 可以约：{_all_names(me_id)}"]
    if two_step:
        plain.append("地点：" + "、".join(places_for(me_id)))
    plain += ["", "照这个格式发：", formats.template(word)[1]]
    if storycal.exclusive():
        plain.append(f"时间这样写：{storycal.example_time()}")
    return "\n".join(lines), btns, "\n".join(plain)


def place_card(me_id: int, names: str, label: str, word: str = "", when: str = "") -> tuple[str, list[tuple[str, str, bool]], str]:
    """约会第二步：和 names（「张三」或「张三/李四」）去哪儿。label 是给人看的对方称呼。when：时间已经写了（「约会 张三 1400-1500」只差地点），一起填好。"""
    from . import storycal
    word = word or tr("约会")
    ps = places_for(me_id)
    cap = capacity(1 if only_preset() else 2)         # 底下「换个人」，没限定预设地点时还有「别的地方」
    shown, more = ps[:cap], len(ps) - cap
    slot = not when and can_slot("约会")
    btns = [(p, fill_for("约会", names, p, word).strip() if slot else fill_for("约会", names, p, word) + when, slot) for p in shown]
    lines = [f"{word} · 和 {label} 去哪儿？", "点地点，下一步选时间"] if slot else [f"{word} · 和 {label} 去哪儿？", "点地点会填进输入框，时间已经写好，看一眼再发"] if when else [
             f"{word} · 和 {label} 去哪儿？", "点地点会填进输入框，先别急着发", f"最后接着写时间，比如：{storycal.example_time()}"]
    if more > 0:
        lines.append(f"还有 {more} 个地点没放下，发「地点 查看」看全部")
    if not only_preset():
        btns.append(("别的地方", fill_for("约会", names, word=word), False))
    btns.append(("换个人", word, True))
    plain = [f"{word} · 和 {label} 去哪儿？", "地点：" + "、".join(ps)]
    if not only_preset():
        plain.append("（别的地方也行）")
    plain += ["", "照这样发（时间写在最后）：", sample("约会", names, ps[0] if ps else "", word)]
    return "\n".join(lines), btns, "\n".join(plain)
