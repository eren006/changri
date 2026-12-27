"""双选：季末每个人悄悄选人，互相选了才算配成（作者 2026-12-26 看过示意图定的）。

· 管理员在后台点「开始双选」，每人的个人群收到一条，点名字选；也能在小手机里选（群里不留字）。每人最多选 1～3 个，按顺序排第几名。
· 两个人都在对方的名单里就算配成，不要求名次一样，所以一个人可能配成不止一对。
· 可以谁都不选；截止前都能重新选。管理员能催、能提前截止。
· 都选完以后看开始前定的开关「所有人选完自动公布」（作者 2026-12-27 要的）：开着就马上截止并公布；关着（默认）不截止，大家还能改，只提醒后台群一次，等管理员来公布。
· 结果发到后台群：只写配成的和没配成的名字，谁选了谁只在后台看得到。没设后台群就不发，不退回公告群。
· 公布以前，玩家不知道自己配没配成。公布时每人的个人群收到自己的结果。
跟「前置电话」的互选是两回事，数据各放各的。收尾时先把结果存进往季档案（archive，只有后台「往季」看得到），再清空（season.wipe）。

要发的消息都先记在表里，由定时任务 tick 发（plugins/pairpick.py），重启不丢。
"""
from __future__ import annotations

import time

from .buttons import CARD_PER_ROW, MAX_ROWS, Btn, Rows, card
from .db import current_bot, get_conn

MAX_PICKS = 3
CMD = "双选"
NONE, DONE, REDO = "谁都不选", "就选这些", "重新选"
NAMES_MAX = CARD_PER_ROW * MAX_ROWS - 1           # 一张卡片放得下几个名字，留一个位置给「谁都不选」
REF = "pair:"                                      # 没送到的先存着时用的记号（core/undelivered.py）
TABLES = ("pair_picks", "pair_members", "pair_rounds")


# ---------- 这一轮 ----------

def current():
    """最近的一轮，没有返回 None。"""
    with get_conn() as c:
        return c.execute("SELECT * FROM pair_rounds ORDER BY id DESC LIMIT 1").fetchone()


def is_open() -> bool:
    r = current()
    return bool(r and r["status"] == "open")


def players(with_npc: bool = False) -> list:
    """会参加的人。NPC 要参加的话，只算绑了个人群的：没有群的收不到消息，会一直等不齐。"""
    with get_conn() as c:
        return c.execute("SELECT id, name, is_npc FROM roles r WHERE is_npc=0 OR (? AND EXISTS("
                         "SELECT 1 FROM role_groups g WHERE g.role_id=r.id AND g.group_openid!='')) ORDER BY is_npc, id", (int(with_npc),)).fetchall()


def start(picks: int, with_npc: bool, auto_tell: bool = False) -> tuple[bool, str]:
    who = players(with_npc)
    if len(who) < 2:
        return False, "参加的人不到两个，没法双选。先让玩家建好角色。"
    picks = max(1, min(MAX_PICKS, picks))
    with get_conn() as c:
        c.execute("BEGIN IMMEDIATE")
        if c.execute("SELECT 1 FROM pair_rounds WHERE status='open'").fetchone():
            return False, "已经有一次双选正在进行。"
        for t in TABLES:                                       # 只留最近一轮
            c.execute(f"DELETE FROM {t}")
        c.execute("DELETE FROM waiting_notices WHERE ref LIKE ?", (REF + "%",))
        rid = c.execute("INSERT INTO pair_rounds(picks, with_npc, auto_tell, started_ts) VALUES(?,?,?,?)", (picks, int(with_npc), int(auto_tell), int(time.time()))).lastrowid
        c.executemany("INSERT INTO pair_members(round_id, role_id, todo) VALUES(?,?,'invite')", [(rid, r["id"]) for r in who])
    return True, f"双选开始了，正在往 {len(who)} 个人的个人群发消息。"


def close() -> bool:
    """管理员截止，先不公布。没选完的：已经点了几个就算几个。"""
    with get_conn() as c:
        return c.execute("UPDATE pair_rounds SET status='closed', closed_ts=? WHERE status='open'", (int(time.time()),)).rowcount > 0


def nag() -> int:
    """催还没选的人，返回几个。"""
    with get_conn() as c:
        return c.execute("UPDATE pair_members SET todo='nag' WHERE done=0 AND todo='' AND round_id IN (SELECT id FROM pair_rounds WHERE status='open')").rowcount


def tell() -> bool:
    """管理员点「公布结果」：还没截止的一起截止，每人发一次。"""
    with get_conn() as c:
        c.execute("BEGIN IMMEDIATE")
        c.execute("UPDATE pair_rounds SET status='closed', closed_ts=? WHERE status='open'", (int(time.time()),))
        return _publish(c)


def _publish(c) -> bool:
    ok = c.execute("UPDATE pair_rounds SET told=1 WHERE status='closed' AND told=0").rowcount > 0
    if ok:
        c.execute("UPDATE pair_members SET todo='result'")
    return ok


def seen(role_id: int) -> None:
    """TA 刚在群里看到自己的结果了（最后一个选完、自动公布的那个人）：不用再发一条一样的。"""
    with get_conn() as c:
        c.execute("UPDATE pair_members SET todo='' WHERE role_id=? AND todo='result'", (role_id,))


def repost() -> bool:
    with get_conn() as c:
        return c.execute("UPDATE pair_rounds SET posted=0 WHERE status='closed'").rowcount > 0


# ---------- 玩家选人 ----------

def _member(c, role_id: int):
    return c.execute("SELECT m.*, r.picks, r.status, r.told, r.auto_tell FROM pair_members m JOIN pair_rounds r ON r.id=m.round_id WHERE m.role_id=? ORDER BY r.id DESC LIMIT 1",
                     (role_id,)).fetchone()


def _picks(c, round_id: int, role_id: int) -> list:
    return c.execute("SELECT p.to_id, r.name FROM pair_picks p JOIN roles r ON r.id=p.to_id WHERE p.round_id=? AND p.from_id=? ORDER BY p.rank",
                     (round_id, role_id)).fetchall()


def _settle(c, round_id: int) -> bool:
    """开了「所有人选完自动公布」的：都选好了就截止、公布。和选人在同一个事务里，两个人同时点也只会截止一次。"""
    ok = c.execute("UPDATE pair_rounds SET status='closed', closed_ts=? WHERE id=? AND status='open' AND auto_tell=1 "
                     "AND NOT EXISTS(SELECT 1 FROM pair_members WHERE round_id=? AND done=0)", (int(time.time()), round_id, round_id)).rowcount > 0
    return ok and _publish(c)


def state(role_id: int) -> dict | None:
    """这个人现在选到哪了。没有双选、或者 TA 不参加，返回 None。"""
    with get_conn() as c:
        m = _member(c, role_id)
        if not m:
            return None
        mine = [r["name"] for r in _picks(c, m["round_id"], role_id)]
    return {"round": m["round_id"], "max": m["picks"], "open": m["status"] == "open", "told": bool(m["told"]), "auto": bool(m["auto_tell"]), "done": bool(m["done"]), "redo": bool(m["redo"]), "mine": mine}


def options(role_id: int) -> list[dict]:
    """还能选谁：这一轮参加的人，去掉自己和已经选了的；常联系的在前。"""
    from . import datepick
    st = state(role_id)
    if not st:
        return []
    with get_conn() as c:
        ids = {r["role_id"] for r in c.execute("SELECT role_id FROM pair_members WHERE round_id=?", (st["round"],))}
    taken = set() if st["redo"] else set(st["mine"])
    return [r for r in datepick.people(role_id, None)[0] if r["id"] in ids and r["name"] not in taken]


CLOSED = "双选已经截止，不能再选了。"
ABSENT = "现在没有双选，或者你没有参加这一次。"


def choose(role_id: int, name: str) -> tuple[bool, str]:
    """选下一名。返回 (成没成, 没成的原因)。"""
    from . import roles
    to = roles.get_role_by_name(name)
    if not to:
        return False, f"没有找到「{name}」，看看名字有没有写错。"
    if to["id"] == role_id:
        return False, "不能选自己。"
    with get_conn() as c:
        c.execute("BEGIN IMMEDIATE")
        m = _member(c, role_id)
        if not m:
            return False, ABSENT
        if m["status"] != "open":
            return False, CLOSED
        if not c.execute("SELECT 1 FROM pair_members WHERE round_id=? AND role_id=?", (m["round_id"], to["id"])).fetchone():
            return False, f"「{to['name']}」没有参加这次双选，换一个人。"
        have = _picks(c, m["round_id"], role_id)
        if m["done"] and have and m["picks"] > 1:              # 选完以后又点到以前的按钮：别把排好的弄乱
            return False, f"你已经选好了。想改的话，先点「{REDO}」。"
        if m["redo"] or m["done"]:
            c.execute("DELETE FROM pair_picks WHERE round_id=? AND from_id=?", (m["round_id"], role_id))
            have = []
        if any(p["to_id"] == to["id"] for p in have):
            return False, f"「{to['name']}」你已经选过了，换一个人。"
        c.execute("INSERT INTO pair_picks(round_id, from_id, to_id, rank) VALUES(?,?,?,?)", (m["round_id"], role_id, to["id"], len(have) + 1))
        others = c.execute("SELECT COUNT(*) FROM pair_members WHERE round_id=? AND role_id!=?", (m["round_id"], role_id)).fetchone()[0]
        full = len(have) + 1 >= min(m["picks"], others)
        c.execute("UPDATE pair_members SET done=?, redo=0 WHERE round_id=? AND role_id=?", (int(full), m["round_id"], role_id))
        _settle(c, m["round_id"])
    return True, ""


def finish(role_id: int, nobody: bool = False) -> tuple[bool, str]:
    """「就选这些」；nobody=True 是「谁都不选」。"""
    with get_conn() as c:
        c.execute("BEGIN IMMEDIATE")
        m = _member(c, role_id)
        if not m:
            return False, ABSENT
        if m["status"] != "open":
            return False, CLOSED
        have = _picks(c, m["round_id"], role_id)
        if nobody and m["done"] and have:                      # 选好以后点到第一条消息里的「谁都不选」：先问清楚
            return False, f"你已经选好了。想改的话，先点「{REDO}」。"
        if not nobody and not have:
            return False, f"你还没选人。不想选的话，点「{NONE}」。"
        if nobody:
            c.execute("DELETE FROM pair_picks WHERE round_id=? AND from_id=?", (m["round_id"], role_id))
        c.execute("UPDATE pair_members SET done=1, redo=0 WHERE round_id=? AND role_id=?", (m["round_id"], role_id))
        _settle(c, m["round_id"])
    return True, ""


def redo(role_id: int) -> tuple[bool, str]:
    """重新选：旧的先留着，点了第一个新的才清掉；中途截止的话旧的还算。"""
    with get_conn() as c:
        c.execute("BEGIN IMMEDIATE")
        m = _member(c, role_id)
        if not m:
            return False, ABSENT
        if m["status"] != "open":
            return False, CLOSED
        c.execute("UPDATE pair_members SET done=0, redo=1 WHERE round_id=? AND role_id=?", (m["round_id"], role_id))
    return True, ""


# ---------- 结果 ----------

def pairs() -> list[dict]:
    """配成的：[{a, b, ra, rb}]，ra = a 把 b 排第几。两边名次加起来小的在前。"""
    with get_conn() as c:
        rows = c.execute("SELECT p.from_id aid, p.to_id bid, p.rank ra, q.rank rb, a.name a, b.name b FROM pair_picks p "
                         "JOIN pair_picks q ON q.round_id=p.round_id AND q.from_id=p.to_id AND q.to_id=p.from_id "
                         "JOIN roles a ON a.id=p.from_id JOIN roles b ON b.id=p.to_id "
                         "WHERE p.from_id<p.to_id AND p.round_id=(SELECT MAX(id) FROM pair_rounds) ORDER BY p.rank+q.rank, p.from_id, p.to_id").fetchall()
    return [dict(r) for r in rows]


def board() -> list[dict]:
    """后台看的：每个人选了谁（配成的带 hit）、状态。"""
    r = current()
    if not r:
        return []
    hit = {(p["aid"], p["bid"]) for p in pairs()}
    hit |= {(b, a) for a, b in hit}
    out = []
    with get_conn() as c:
        late = {x["role_id"] for x in c.execute("SELECT role_id FROM waiting_notices WHERE ref LIKE ?", (REF + "%",))}
        for m in c.execute("SELECT m.*, r.name FROM pair_members m JOIN roles r ON r.id=m.role_id WHERE m.round_id=? ORDER BY r.is_npc, r.id", (r["id"],)).fetchall():
            ps = [{"name": p["name"], "hit": (m["role_id"], p["to_id"]) in hit} for p in _picks(c, r["id"], m["role_id"])]
            if m["done"]:
                text = "选好了" if ps else NONE
            elif r["status"] == "closed":
                text = "没选完就截止了，点过的都算" if ps else "一直没选"
            elif m["redo"]:
                text = "正在重新选"
            elif ps:
                text = "还没选完"
            else:
                text = "还没选"
            if m["role_id"] in late and (r["told"] or r["status"] == "open" and not m["done"]):      # 截止了、已经选好的不会再补
                text += "。消息没送到，TA 在自己群里一说话就补发"
            elif m["todo"]:
                text += "。消息正在发"
            out.append({"id": m["role_id"], "name": m["name"], "picks": ps, "done": bool(m["done"]), "text": text})
    return out


def archive() -> dict | None:
    """存进往季档案的一份（core/seasonarchive.py），只记名字。没开过双选返回 None。复盘网页谁都能打开，不要放进去。"""
    r = current()
    if not r:
        return None
    return {"picks": r["picks"], "with_npc": bool(r["with_npc"]), "closed": r["status"] == "closed", "told": bool(r["told"]), "started_ts": r["started_ts"],
            "pairs": [{k: p[k] for k in ("a", "b", "ra", "rb")} for p in pairs()],
            "rows": [{"name": b["name"], "picks": b["picks"], "done": b["done"]} for b in board()]}


def all_done() -> bool:
    """正在进行的这一轮，人都选好了。"""
    with get_conn() as c:
        return c.execute("SELECT COUNT(*) AS n, SUM(m.done) AS d FROM pair_members m JOIN pair_rounds r ON r.id=m.round_id WHERE r.status='open' HAVING n>0 AND n=d").fetchone() is not None


def unmatched() -> list[str]:
    ok = {x for p in pairs() for x in (p["aid"], p["bid"])}
    return [b["name"] for b in board() if b["id"] not in ok]


def matched_with(role_id: int) -> list[str]:
    return [p["b"] if p["aid"] == role_id else p["a"] for p in pairs() if role_id in (p["aid"], p["bid"])]


def _ranks(p: dict, n: int) -> str:
    if n == 1:
        return ""
    return f"（互相排第 {p['ra']}）" if p["ra"] == p["rb"] else f"（{p['a']}排的第 {p['ra']}，{p['b']}排的第 {p['rb']}）"


def report() -> str:
    """发到后台群的结果。只写配成的和没配成的名字。"""
    r, ps, no = current(), pairs(), unmatched()
    lines = [f"双选结束，配成 {len(ps)} 对。" if ps else "双选结束，这次没有人配成。"]
    lines += [f"{p['a']} 和 {p['b']}{_ranks(p, r['picks'])}" for p in ps]
    if no and ps:
        lines.append(f"没配成：{'、'.join(no)}")
    lines.append("每个人选了谁，只在后台「双选」页看得到。" + ("玩家的个人群里也会收到自己的结果。" if r["told"] else "玩家还不知道结果，在那一页点「公布结果」才会告诉他们。"))
    return "\n".join(lines)


READY = "双选：所有人都选完了。\n现在还没截止，大家还能改。去后台「双选」页点「截止并公布」，每个人的个人群就会收到自己的结果。"


def result_text(role_id: int) -> tuple[str, str]:
    """→ (标题, 正文)。没配成的不说谁选过 TA。"""
    who = matched_with(role_id)
    if who:
        return "双选结果出来了。", f"你已经和{'、'.join(who)}双选成功。"
    chose = (state(role_id) or {}).get("mine")
    return "双选结果出来了。", "这次没有配成。" + ("你选了谁，不会告诉别人。" if chose else "")


# ---------- 卡片 ----------

def when(auto: bool) -> str:
    """选好以后告诉 TA：什么时候出结果、能改到什么时候。"""
    return "所有人都选完就公布结果，在那之前都可以重新选。" if auto else "结果等管理员来公布，截止之前都可以重新选。"


def _phone_line() -> str:
    from . import extensions
    return "群里有别人的话，可以去小手机「发现 → 双选」里选，群里不会显示。" if extensions.phone_open() else ""


def _name_btns(role_id: int, last: Btn) -> tuple[Rows, list[str], int]:
    from . import charprofile
    opts = options(role_id)
    btns = Rows([Btn(charprofile.btn_name(r["name"], r["short"]), f"{CMD} {r['name']}") for r in opts[:NAMES_MAX]] + [last])
    btns.per_row = CARD_PER_ROW
    return btns, [r["name"] for r in opts], max(0, len(opts) - NAMES_MAX)


def view(role_id: int, head: str = "") -> tuple[str, str, Rows]:
    """TA 现在该看到的卡片 → (发不了按钮时的文字, 排好版的正文, 按钮)。head：开头那句（开始、催），不给就按进度写。"""
    st = state(role_id)
    if not st:
        return ABSENT, card(ABSENT, []), Rows()
    mine = [f"第 {i} 名：{n}" if st["max"] > 1 else f"你选的是：{n}" for i, n in enumerate(st["mine"], 1)]
    if not st["open"]:
        title = "双选已经截止。"
        if st["told"]:
            title, body = result_text(role_id)
        else:
            body = "结果等管理员来公布。"
        return "\n".join([title, *mine, body]), card(title, mine, [body]), Rows()
    if st["done"]:
        title = "你选好了。" if mine else "好，这次你谁都不选。"
        body = when(st["auto"])
        return ("\n".join([title, *mine, body + f"想改就发「{CMD} {REDO}」。"]), card(title, mine, [body]),
                Rows([Btn(REDO, f"{CMD} {REDO}", style="secondary")]))
    # 正在选
    picked = [] if st["redo"] else mine
    n = len(picked) + 1
    ask = f"第 {n} 名选谁？" if st["max"] > 1 else "选谁？"
    if st["redo"] and mine:
        last, last_note = Btn("不改了", f"{CMD} {DONE}", style="secondary"), f"不想改了就发「{CMD} {DONE}」。"
    elif picked:
        last, last_note = Btn(DONE, f"{CMD} {DONE}", style="secondary"), f"不想再选了就发「{CMD} {DONE}」。"
    else:
        last, last_note = Btn(NONE, f"{CMD} {NONE}", style="secondary"), f"谁都不想选就发「{CMD} {NONE}」。"
    btns, names, more = _name_btns(role_id, last)
    quote = list(picked)
    if head or not picked:
        quote = [f"选出你的前 {st['max']} 名，互相选了才算配成。" if st["max"] > 1 else "选一个人，互相选了才算配成。", "没配成的话，对方不会知道你选过 TA。"]
        if st["redo"] and mine:
            quote = ["之前选的：" + "、".join(st["mine"]), "点了新的名字，之前的才会清掉。"]
        elif picked:
            quote += picked
    title = head or ("重新选。" if st["redo"] else picked and f"记下了，还能再选 {st['max'] - len(picked)} 个。" or "双选正在进行，请选择你的对象。")
    body = [ask]
    if more:
        body.append(f"还有 {more} 个人放不下，直接发「{CMD} 名字」就能选。")
    note = _phone_line() if not picked else ""
    plain = "\n".join([title, *quote, ask, f"可以选：{'、'.join(names)}", f"发「{CMD} 名字」来选，{last_note}", *([note] if note else [])])
    return plain, card(title, quote, body, note), btns


# ---------- 发消息（定时任务） ----------

HEADS = {"invite": "双选已经开启，请选择你的对象。", "nag": "双选还在等你。"}
_busy: set[str] = set()


def notice_ok(ref: str, role_id: int) -> bool:
    """没送到、先存着的那条还要不要补（core/undelivered.py）。功能关了、换了一轮、已经选好或截止的不补。"""
    from . import extensions
    st = state(role_id)
    if not st or not extensions.is_enabled("pairpick"):
        return False
    what, _, rid = ref[len(REF):].partition(":")
    if str(st["round"]) != rid:
        return False
    return st["told"] if what == "result" else st["open"] and not st["done"] and not st["mine"]


async def _send_one(send, round_id: int, role_id: int, what: str) -> bool:
    from . import messaging, undelivered
    from .errlog import is_content_error
    if what == "result":
        title, body = result_text(role_id)
        plain, md, btns = f"{title}\n{body}", card(title, [], [body]), None
        ref = f"{REF}result:{round_id}"
    else:
        st = state(role_id)
        if not st or not st["open"] or st["done"]:             # 等着发的工夫已经选好、截止了
            return False
        plain, md, btns = view(role_id, HEADS[what])
        ref = f"{REF}ask:{round_id}"
    with get_conn() as c:                                      # 上一条还没送到的不要了，免得一补补好几条
        c.execute("DELETE FROM waiting_notices WHERE role_id=? AND ref LIKE ?", (role_id, REF + "%"))
    ok, info = await messaging.push_to_role(role_id, plain, send, True, btns, md)
    if not ok and not is_content_error(info):
        undelivered.save(role_id, plain, ref, True, btns, md)
    return ok


async def tick(send) -> int:
    """把等着发的都发出去：请人选、催、告诉结果，还有给后台群的结果。返回发到了几条。先记再发，中途重启不会发两遍。"""
    from . import announce
    bot = current_bot() or ""
    if bot in _busy:
        return 0
    _busy.add(bot)
    n = 0
    try:
        with get_conn() as c:
            left = c.execute("SELECT id FROM pair_rounds WHERE status='open'").fetchone()
            if left:                                           # 最后一个没选的人被删了角色：剩下的都选好了，也算选完
                _settle(c, left["id"])
            todo = c.execute("SELECT * FROM pair_members WHERE todo!='' ORDER BY rowid").fetchall()
        for m in todo:
            with get_conn() as c:
                if not c.execute("UPDATE pair_members SET todo='' WHERE round_id=? AND role_id=? AND todo=?", (m["round_id"], m["role_id"], m["todo"])).rowcount:
                    continue
            n += await _send_one(send, m["round_id"], m["role_id"], m["todo"])
        r = current()
        if r and r["status"] == "open" and not r["ready"] and all_done() and (to := announce.get_backstage()):
            with get_conn() as c:
                c.execute("UPDATE pair_rounds SET ready=1 WHERE id=?", (r["id"],))
            try:
                await send(to[0], to[1], READY)
                n += 1
            except Exception as e:  # noqa: BLE001  后台页面上照样写着都选完了
                import logging
                logging.getLogger(__name__).warning("[双选] 都选完了，没能提醒后台群：%s", e)
                with get_conn() as c:
                    c.execute("UPDATE pair_rounds SET ready=-1 WHERE id=?", (r["id"],))
        if r and r["status"] == "closed" and not r["posted"]:
            to, ok = announce.get_backstage(), -1
            if to:
                with get_conn() as c:
                    c.execute("UPDATE pair_rounds SET posted=-1 WHERE id=?", (r["id"],))
                try:
                    await send(to[0], to[1], report())
                    ok, n = 1, n + 1
                except Exception as e:  # noqa: BLE001  群里没开主动发言、断网……：后台页面上说没发成，能再发
                    import logging
                    logging.getLogger(__name__).warning("[双选] 结果没发到后台群：%s", e)
            with get_conn() as c:
                c.execute("UPDATE pair_rounds SET posted=? WHERE id=?", (ok, r["id"]))
    finally:
        _busy.discard(bot)
    return n


def leftover() -> str:
    r = current()
    if not r or r["status"] != "open":
        return ""
    n = sum(1 for b in board() if not b["done"])
    return f"双选还没结束，还有 {n} 个人没选好" if n else "双选都选完了，还没公布结果"
