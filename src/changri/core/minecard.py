"""「我的」：看到就能办的一张卡片（作者 2026-12-26 看过示意图定的）。

· 个人群里：等你办的事（最多列 3 件，能当场办的给按钮）→ 下一场 → 今天的数量（自己的和全场的）。没事的时候给「找人」「看心愿」。
· 筹备期：开始前要做的，做完一样勾一样。
· 大家都看得到的群里：只写全场的数量，不写和谁有约、谁在等。
· 别的自查（角色卡、我的群……）收在「更多」里，见 formats.mine。
只管内容和排版，不依赖 nonebot；发送在 plugins/social.py。
"""
from __future__ import annotations

import datetime
import time

from . import formats, overview, rooms, season
from .buttons import Btn, card
from .db import get_conn
from .dicecard import md_escape
from .terms import room_kind, tr

SHOW = 3                     # 等你办的事最多列几件，再多写「还有几件」
SMS_WAIT = 48 * 3600         # 多久以内收到的短信还算「没回」：再早的多半是聊完了
UNITS = {"约会": "场", "电话": "通", "短信": "条", "礼物": "份"}
MORE = "我的更多"


def unanswered_sms(role_id: int, now: float | None = None) -> list[tuple[str, Btn]]:
    """还没回的短信：[(一句话, 回短信的按钮)]，新来的在前，一个人只算一次。匿名的只写匿名；没法回的（自定义署名）不列。"""
    from . import aliases, messaging
    since = int((time.time() if now is None else now) - SMS_WAIT)
    out, seen = [], set()
    with get_conn() as c:
        rows = c.execute("SELECT m.*, r.name AS from_name FROM messages m JOIN roles r ON r.id=m.from_role_id "
                         "WHERE m.to_role_id=? AND m.kind='sms' AND m.status='sent' AND m.error!='已撤回' AND m.created_ts>=? ORDER BY m.id DESC",
                         (role_id, since)).fetchall()
        for m in rows:
            k = ("a", m["alias_id"]) if m["alias_id"] else ("r", m["from_role_id"])
            if k in seen:
                continue
            btn = next(iter(messaging.reply_buttons(m)), None)
            if btn is None:
                continue
            seen.add(k)
            # 我后来发过给 TA 的（短信、礼物都算回了）；发错人的按原本写的那个人算
            to = ("COALESCE(alias_id, orig_alias)=?" if m["alias_id"] else "alias_id IS NULL AND COALESCE(orig_alias, 0)=0 AND COALESCE(NULLIF(orig_to, 0), to_role_id)=?")
            if c.execute(f"SELECT 1 FROM messages WHERE from_role_id=? AND id>? AND error!='已撤回' AND {to} LIMIT 1",
                         (role_id, m["id"], m["alias_id"] or m["from_role_id"])).fetchone():
                continue
            a = aliases.get(m["alias_id"]) if m["alias_id"] else None
            if a and aliases.side(a, role_id) == "owner":
                out.append((f"{a['target_name']} 回了你的匿名「{a['alias']}」", btn))
            else:
                name = a["alias"] if a else m["from_name"]
                out.append((f"{name} 的短信还没回", Btn(f"回 {_short(name)}", btn.cmd, enter=False)))
    return out


def _short(name: str) -> str:
    from .charprofile import btn_name_of
    return btn_name_of(name)


def waits(role) -> list[tuple[str, Btn | None]]:
    """要你动手的事：[(一句话, 能当场办的按钮)]。跟「我的待回」同一份（overview.todo_rows），去掉只是在等别人的，改成短句；最后加上没回的短信。"""
    out: list[tuple[str, Btn | None]] = []
    for key, text, c in overview.todo_rows(role):
        kind, rid = key.split(":", 1)[0], c.get("room")
        if kind == "err" or c.get("tone") == "off":
            continue
        if kind == "t":
            late = "已超时，" if c["tone"] == "over" else ""
            out.append((f"R{rid} {c['title']}该你写了，{late}" + c["note"].replace(" 说完到现在 ", "等了 "), None))
        elif kind == "e":
            out.append((f"R{rid} {c['title']}的群你还没进", Btn("看群号", "我的待回")))
        elif kind == "c":
            out.append((f"R{rid} 有人想改时间", Btn("同意改时间", f"同意时间线 R{rid}")))
        elif kind == "j":
            out.append((f"{c['face']} 想加入 R{rid}", Btn(f"同意 {_short(c['face'])}", f"同意加入 {key[2:]}")))
        elif kind == "rel":
            out.append((f"和 {c['other']} 的关系线轮到你", Btn(f"写给 {_short(c['other'])}", f"拉线 {c['other']} ", enter=False)))
        elif c.get("goto") == "pairpick":
            out.append(("双选在等你选人", Btn("去选人", "双选")))
        else:                                              # 扩展自己登记的（ext_api），原样写
            out.append((overview._LEAD.sub("", text).split("\n")[0], None))
    return out + unanswered_sms(role["id"])


def next_room(role_id: int, now: time.struct_time | None = None) -> str:
    """下一场：今天还没到点的、或者以后几天已经排好的，最近的一场。没有返回空。"""
    day = season.current_day()
    if day is None:
        return ""
    hm = time.strftime("%H:%M", now or time.localtime())
    r = next((r for r in rooms.timeline(role_id) if r["status"] == "open" and (r["day"], r["start_hm"]) > (day, hm)), None)
    if not r:
        return ""
    who = "、".join(m["name"] for m in rooms.members(r["id"]) if m["role_id"] != role_id)
    what = f"和 {who}" if who and r["kind"] == "约会" else room_kind(r) + (f"，和 {who}" if who else "")
    return (f"D{r['day']} " if r["day"] != day else "") + f"{r['start_hm']} {what}" + (f"，{r['place']}" if r["place"] else "")


def counts(role_id: int, public: bool = False) -> list[str]:
    """今天的数量，一行一种。public：只写全场的。约会、电话关着又没人用过的不列。"""
    from . import datekinds, smskinds
    mine, totals = overview.my_counts(role_id)
    used = {label: (n, lim) for label, n, lim in mine}
    total = dict(totals)
    out = []
    for kind, unit in UNITS.items():
        name = tr(kind)
        n, lim = used.get("送礼" if kind == "礼物" else name, (0, 0))
        t = total.get(name, 0)
        if kind in datekinds.KEYS and not (n or t) and not datekinds.open_names(kind, role_id):
            continue
        if public:
            out.append(f"{name} {t} {unit}")
            continue
        out.append(f"{name}　你 {n}" + (f"/{lim}" if lim > 0 else "") + f"，全场 {t} {unit}")
        if kind == "短信":                                  # 管理员加的种类（小纸条）各有各的次数；全场的数已经算在短信里
            out += [f"{x}　你 {used[x][0]}" + (f"/{used[x][1]}" if used[x][1] > 0 else "") for x in (k["name"] for k in smskinds.items()) if x in used]
    return out


def _due(which: str) -> str:
    """截止时间说成「，明天 22:00 截止」；没设就不写。"""
    from . import deadlines
    at = deadlines.get(which)
    if not at:
        return ""
    try:
        d = datetime.datetime.strptime(at, deadlines.FMT)
    except ValueError:
        return ""
    n = (d.date() - datetime.date.today()).days
    return f"，{ {0: '今天', 1: '明天', 2: '后天'}.get(n) or f'{d.month}月{d.day}日' } {d:%H:%M} 截止"


def prep_steps(role) -> list[tuple[bool, str, Btn | None]]:
    """筹备期要做的：[(做好了没, 一句话, 按钮)]。没开的功能、已经截止不能再交的不列。"""
    from . import charprofile, deadlines, extensions, relations, roles, sheets
    rid, out = role["id"], []
    if extensions.is_enabled("relations"):
        for k in deadlines.NAG_KINDS:
            name = deadlines.NAMES[k]
            if not sheets.enabled(k):
                continue
            if sheets.get(rid, k):
                out.append((True, name, None))
            elif not sheets.closed(k):
                out.append((False, f"交{name}{_due(k)}", Btn(f"交{name}", f"提交{name} ", enter=False)))
        lines = relations.list_for(rid)
        left = [x["other_name"] for x in lines if not x["confirmed"]]
        if lines and not left:
            out.append((True, "关系线都确认了", None))
        elif left and not relations.closed_note():
            names = "、".join(left[:SHOW]) + (f" 等 {len(left)} 人" if len(left) > SHOW else "")
            out.append((False, f"确认关系线，还差 {names}{_due('rel')}",
                        Btn("确认关系线", f"确认关系线 {left[0]}", enter=False) if len(left) == 1 else Btn("确认关系线", "查看关系线")))
    with get_conn() as c:
        p = c.execute("SELECT look FROM role_profiles WHERE role_id=?", (rid,)).fetchone()
    out.append((True, "角色资料", None) if p and p["look"] else
               (False, "角色资料，皮相还没填", Btn("填皮相", charprofile.PREFIXES[3] + " ", enter=False)))
    out.append((True, "绑定 QQ", None) if roles.qqs_of_role(rid) else (False, "绑定 QQ", Btn("绑定QQ", "绑定QQ ", enter=False)))
    return sorted(out, key=lambda x: x[0])                    # 没做的排前面


def _days_left() -> str:
    s = season.running()
    try:
        n = (datetime.date.fromisoformat(s["start_date"]) - datetime.date.fromisoformat(season.today())).days
    except (TypeError, ValueError):
        return "筹备期"
    return f"还有 {n} 天开始" if n > 0 else "快开始了"


def nav() -> list[Btn]:
    """最下面固定的几个：时间线、关系、物品、小手机、我的数量、更多。只列开着的。「我的数量」放在外面：很多玩家不知道有它（作者 2026-12-26 要）。"""
    on = {cmd for _l, cmd in formats.mine()}
    items = [("时间线", "时间线"), ("关系", "查看关系线"), ("物品", "背包"), ("小手机", "手机码"), ("看数量", "我的数量")]
    return [Btn(label, cmd, style="secondary") for label, cmd in items if cmd in on] + [Btn("更多", MORE, style="secondary")]


def _how(b: Btn | None) -> str:
    """发不了按钮时，跟在那件事后面教怎么打。"""
    return "" if b is None else f"（发「{b.cmd.strip()}{' …' if b.cmd.endswith(' ') else ''}」）"


def _block(head: str, lines: list[str]) -> str:
    """引用块：小标题加粗，下面一行一条。"""
    return "  \n".join("> " + x for x in ([f"**{head}**"] if head else []) + [md_escape(x) for x in lines])


def build(role, own: bool) -> tuple[str, str, list[Btn]]:
    """(发不了按钮时的文字, 排好的 Markdown, 按钮)。own：是不是在自己的个人群里。"""
    phase = season.phase()
    label = _days_left() if phase == "prep" else season.day_label() if phase in ("playing", "over") else ""
    if not own:
        title, note = f"{label} · 今天全场" if label else "今天全场", "你自己的情况，回个人群发「我的」看。"
        lines = counts(role["id"], public=True)
        return "\n".join([title, *lines, note, f"发「{MORE}」看别的自查。"]), card(title, lines, [], note), nav()

    title = f"{role['name']} · {label}" if label else role["name"]
    acts: list[Btn] = []
    parts: list[tuple[str, list[str], list[str]]] = []          # (小标题, 几行, 发不了按钮时的几行)
    todo = waits(role)
    if phase == "prep":
        todo = [x for x in todo if not (x[1] and x[1].cmd.startswith("拉线 "))]      # 关系线在下面的清单里
    if todo:
        top = todo[:SHOW]
        rest = [f"还有 {len(todo) - SHOW} 件，办完这几件再发「我的」看"] if len(todo) > SHOW else []
        nums = [f"{i}　{t}" for i, (t, _b) in enumerate(top, 1)]
        parts.append((f"等你 {len(todo)} 件", nums + rest, [n + _how(b) for n, (_t, b) in zip(nums, top)] + rest))
        for _t, b in top:
            if b and b.cmd not in {x.cmd for x in acts}:
                acts.append(b)
    if phase == "prep":
        steps = prep_steps(role)
        if any(not done for done, _t, _b in steps):
            parts.append(("开始前要做的", [("✓　" if done else "○　") + t for done, t, _b in steps],
                          [("✓　" if done else "○　") + t + _how(b) for done, t, b in steps]))
            acts += [b for done, _t, b in steps if not done and b]
        elif not todo:
            parts.append(("", ["要做的都做完了，等开始就行"], []))
        acts = acts[:4]
    else:
        nxt = next_room(role["id"])
        if not todo:
            quiet = ["没有要回的" + ("" if nxt else "，今天也没有安排")]
            acts.append(Btn("找人", "好友列表"))
            from . import extensions, wishes
            if extensions.is_enabled("wishes"):
                n = sum(1 for w in wishes.list_open() if w["poster_id"] != role["id"])
                if n:
                    quiet.append(f"现在挂着 {n} 个{tr('心愿')}，可以去看看")
                acts.append(Btn(tr("看心愿"), tr("看心愿")))
            parts.append(("", quiet, []))
        if nxt:
            parts.append(("下一场", [nxt], []))
        parts.append(("今天", counts(role["id"]), []))
    md = "\n\n".join([f"**{md_escape(title)}**"] + [_block(h, ls) for h, ls, _p in parts])
    text = "\n".join([title] + [x for h, ls, pl in parts for x in ["", *([h] if h else []), *(pl or ls)]] + ["", f"发「{MORE}」看角色卡、我的群这些。"])
    return text, md, acts + nav()
