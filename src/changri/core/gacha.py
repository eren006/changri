"""抽取池（额外）：管理员在后台建池子、放奖品（物品库里的物品，带权重、可标「稀有」）、发抽取次数；玩家用「抽取」消耗次数，奖品直接进背包。
保底：池子设「N 抽必出稀有」，连续 N-1 次没出稀有，第 N 次一定从稀有里出。次数和保底进度按「玩家 × 池子」分开记。
池子分两种（老长日系统就有这两种）：权重池（mode='weight'，抽不完；每件填概率 %，存在 weight 里，加起来不到 / 超过 100 就按比例算）；数量池（mode='stock'，按份数放，每一份被抽中的机会一样，抽走一份少一份，抽完就没）。
另有「通用次数」（gacha_common，每人一份）：哪个池子都能用，抽的时候先用池子自己的次数，不够再用通用的。发的时候池子写「通用」。"""
import random
import re
import time

from . import rpg
from .db import get_conn, get_int

MAX_TIMES = 10
MODES = {"weight": "权重池", "stock": "数量池"}
COMMON = "通用"                                   # 发放时池子写这个 = 发通用次数
COMMON_KEYS = (COMMON, "通用次数", "所有池子", "全部池子")
NPC_OFF = "NPC 现在不能抽取。想让 NPC 也能抽，请管理员到后台「抽取池」的设置里打开「NPC 也能参加抽取」。"


def npc_on() -> bool:
    """NPC 能不能参加抽取（后台开关，默认关）。"""
    return get_int("gacha_npc", 0) == 1


def can_draw(role) -> bool:
    return not role["is_npc"] or npc_on()


def people(c) -> list[dict]:
    """能发抽取次数的人：玩家，开关开着时再加上 NPC。"""
    return [dict(r) for r in c.execute("SELECT id, name, is_npc FROM roles" + ("" if npc_on() else " WHERE is_npc=0") + " ORDER BY id")]


def pools(only_enabled: bool = False) -> list[dict]:
    with get_conn() as c:
        out = []
        for p in c.execute("SELECT * FROM gacha_pools" + (" WHERE enabled=1" if only_enabled else "") + " ORDER BY id"):
            d = dict(p)
            d["prizes"] = prizes(d["id"], c)
            d["stock_left"] = sum(z["stock"] for z in d["prizes"])
            d["pct_sum"] = round(sum(z["weight"] for z in d["prizes"]), 2)
            for z in d["prizes"]:
                z["real"] = (z["stock"] * 100 / d["stock_left"] if d["stock_left"] else 0) if d["mode"] == "stock" else (z["weight"] * 100 / d["pct_sum"] if d["pct_sum"] else 0)
            out.append(d)
        return out


def prizes(pool_id: int, c=None) -> list[dict]:
    own = c is None
    c = c or get_conn()
    try:
        return [dict(r) for r in c.execute(
            "SELECT g.*, i.name FROM gacha_prizes g JOIN rpg_items i ON i.code=g.item_code WHERE g.pool_id=? ORDER BY g.id", (pool_id,))]
    finally:
        if own:
            c.close()


def save_pool(name: str, note: str = "", pity_n=0, enabled: bool = True, pool_id: int | None = None, mode: str | None = None) -> tuple[bool, str]:
    name = name.strip()
    if not name or len(name) > 20:
        return False, "池子名要写，且不超过 20 字。"
    if name in COMMON_KEYS:
        return False, f"「{name}」留给通用次数用了，池子换个名字吧。"
    try:
        pity = max(0, int(pity_n or 0))
    except (TypeError, ValueError):
        return False, "保底次数要写整数（0 = 没有保底）。"
    if mode is not None and mode not in MODES:
        mode = "weight"
    with get_conn() as c:
        dup = c.execute("SELECT id FROM gacha_pools WHERE name=? COLLATE NOCASE", (name,)).fetchone()
        if dup and dup["id"] != pool_id:
            return False, f"已经有叫「{name}」的池子了。"
        if pool_id:
            c.execute("UPDATE gacha_pools SET name=?, note=?, pity_n=?, enabled=? WHERE id=?", (name, note.strip()[:200], pity, 1 if enabled else 0, pool_id))
            if mode:
                c.execute("UPDATE gacha_pools SET mode=? WHERE id=?", (mode, pool_id))
            return True, "已保存"
        c.execute("INSERT INTO gacha_pools(name, note, pity_n, enabled, created_ts, mode) VALUES(?,?,?,?,?,?)",
                  (name, note.strip()[:200], pity, 1 if enabled else 0, int(time.time()), mode or "weight"))
    return True, f"已创建池子「{name}」"


def delete_pool(pool_id: int) -> None:
    with get_conn() as c:
        c.execute("DELETE FROM gacha_pools WHERE id=?", (pool_id,))


def add_prize(pool_id: int, item_value: str, n=1, weight=1, rare: bool = False, copies=1) -> tuple[bool, str]:
    """权重池：加一条奖品（n = 抽中一次给几个，weight = 概率 %，可以带小数）。
    数量池：放 copies 份进去（每份抽中给 1 个）；同一件、同样稀有已经在池子里，就把份数加上去。"""
    try:
        n, copies = int(n), int(copies)
    except (TypeError, ValueError):
        return False, "「抽中一次给几个」和份数要写整数。"
    weight = _pct(weight)
    if weight is None:
        return False, "概率要写大于 0 的数字，比如 30 或者 0.5。"
    with get_conn() as c:
        pool = c.execute("SELECT * FROM gacha_pools WHERE id=?", (pool_id,)).fetchone()
        if not pool:
            return False, "找不到这个池子。"
        if pool["mode"] == "stock":
            if copies < 1:
                return False, "至少放 1 份。"
            item = rpg.find_item(item_value, c)
            if not item:
                return False, "物品库里找不到这个物品（先在「物品与商城」里建好）。"
            same = c.execute("SELECT id, stock FROM gacha_prizes WHERE pool_id=? AND item_code=? AND rare=?", (pool_id, item["code"], 1 if rare else 0)).fetchone()
            if same:
                c.execute("UPDATE gacha_prizes SET stock=stock+? WHERE id=?", (copies, same["id"]))
                return True, f"「{item['name']}」又放进去 {copies} 份，现在还剩 {same['stock'] + copies} 份"
            c.execute("INSERT INTO gacha_prizes(pool_id, item_code, n, weight, rare, stock) VALUES(?,?,1,1,?,?)", (pool_id, item["code"], 1 if rare else 0, copies))
            return True, f"已放进去 {copies} 份「{item['name']}」"
        if n < 1:
            return False, "「抽中一次给几个」至少是 1。"
        item = rpg.find_item(item_value, c)
        if not item:
            return False, "物品库里找不到这个物品（先在「物品与商城」里建好）。"
        # 同一件物品可以加好几份：每份单独算权重，抽一次只出一份（作者 2026-12-18 定）
        twice = c.execute("SELECT 1 FROM gacha_prizes WHERE pool_id=? AND item_code=?", (pool_id, item["code"])).fetchone()
        c.execute("INSERT INTO gacha_prizes(pool_id, item_code, n, weight, rare) VALUES(?,?,?,?,?)", (pool_id, item["code"], n, weight, 1 if rare else 0))
    return True, f"已再加一份「{item['name']}」，现在池子里有好几份，每份分开抽" if twice else f"已加入「{item['name']}」"


def _pct(v):
    """后台填的概率：「30」「0.5」「30%」都行；不是大于 0 的数字返回 None。"""
    try:
        x = float(str(v).strip().rstrip("%％"))
    except (TypeError, ValueError):
        return None
    return x if 0 < x <= 100 else None


def pct_text(x: float) -> str:
    """概率显示：去掉没用的 0，小于 1% 的多留一位。"""
    return f"{x:.2f}".rstrip("0").rstrip(".") if x < 1 else f"{x:.1f}".rstrip("0").rstrip(".")


def set_weight(prize_id: int, pct) -> tuple[bool, str]:
    """权重池：直接改某件奖品的概率 %。"""
    x = _pct(pct)
    if x is None:
        return False, "概率要写 0 到 100 之间、大于 0 的数字，比如 30 或者 0.5。"
    with get_conn() as c:
        row = c.execute("SELECT g.id, i.name FROM gacha_prizes g JOIN rpg_items i ON i.code=g.item_code WHERE g.id=?", (prize_id,)).fetchone()
        if not row:
            return False, "找不到这个奖品，可能已经被移除了。"
        c.execute("UPDATE gacha_prizes SET weight=? WHERE id=?", (x, prize_id))
    return True, f"「{row['name']}」的概率改成了 {pct_text(x)}%"


def set_stock(prize_id: int, stock) -> tuple[bool, str]:
    """数量池：把某个奖品的剩余份数直接改成 stock（补货或者减少）。"""
    try:
        stock = int(stock)
    except (TypeError, ValueError):
        return False, "份数要写整数。"
    if stock < 0:
        return False, "份数不能小于 0。"
    with get_conn() as c:
        row = c.execute("SELECT g.id, i.name FROM gacha_prizes g JOIN rpg_items i ON i.code=g.item_code WHERE g.id=?", (prize_id,)).fetchone()
        if not row:
            return False, "找不到这个奖品，可能已经被移除了。"
        c.execute("UPDATE gacha_prizes SET stock=? WHERE id=?", (stock, prize_id))
    return True, f"「{row['name']}」现在还剩 {stock} 份"


def remove_prize(prize_id: int) -> None:
    with get_conn() as c:
        c.execute("DELETE FROM gacha_prizes WHERE id=?", (prize_id,))


def find_pool(key: str):
    """按编号或名字找；没写时，只有一个开着的池子就是它。返回 (池子行 or None, 提示)。"""
    with get_conn() as c:
        key = (key or "").strip()
        if key:
            row = c.execute("SELECT * FROM gacha_pools WHERE id=? OR name=? COLLATE NOCASE", (int(key) if key.isdigit() else -1, key)).fetchone()
            return (row, "") if row else (None, f"没有叫「{key}」的池子（发「查看池子」看有哪些）。")
        rows = c.execute("SELECT * FROM gacha_pools WHERE enabled=1").fetchall()
        if len(rows) == 1:
            return rows[0], ""
        return None, "现在没有开放的池子。" if not rows else "有好几个池子，要写池子编号或名字（发「查看池子」看有哪些）。"


def _state(c, role_id: int, pool_id: int):
    c.execute("INSERT OR IGNORE INTO gacha_state(role_id, pool_id) VALUES(?,?)", (role_id, pool_id))
    return c.execute("SELECT * FROM gacha_state WHERE role_id=? AND pool_id=?", (role_id, pool_id)).fetchone()


def is_common(key) -> bool:
    return str(key or "").strip() in COMMON_KEYS


def _common(c, role_id: int) -> int:
    row = c.execute("SELECT tickets FROM gacha_common WHERE role_id=?", (role_id,)).fetchone()
    return row["tickets"] if row else 0


def common_tickets(role_id: int) -> int:
    with get_conn() as c:
        return _common(c, role_id)


def grant(role_id: int, pool_key: str, n) -> tuple[bool, str]:
    """给某人发抽取次数（可以是负数来扣）。池子写「通用」= 发哪个池子都能用的通用次数。"""
    try:
        n = int(n)
    except (TypeError, ValueError):
        return False, "次数要写整数。"
    if not n:
        return False, "次数不能是 0。"
    if is_common(pool_key):
        with get_conn() as c:
            have = _common(c, role_id)
            if have + n < 0:
                return False, f"对方只有 {have} 次通用次数。"
            c.execute("INSERT INTO gacha_common(role_id, tickets) VALUES(?,?) ON CONFLICT(role_id) DO UPDATE SET tickets=tickets+?", (role_id, n, n))
        return True, f"通用次数（哪个池子都能抽）{'+' if n > 0 else ''}{n} 次，现在有 {have + n} 次"
    pool, err = find_pool(pool_key)
    if not pool:
        return False, err
    with get_conn() as c:
        st = _state(c, role_id, pool["id"])
        if st["tickets"] + n < 0:
            return False, f"对方在「{pool['name']}」只有 {st['tickets']} 次。"
        c.execute("UPDATE gacha_state SET tickets=tickets+? WHERE role_id=? AND pool_id=?", (n, role_id, pool["id"]))
        left = st["tickets"] + n
    return True, f"「{pool['name']}」{'+' if n > 0 else ''}{n} 次，现在有 {left} 次"


def tickets(role_id: int) -> list[dict]:
    """这个人手里有抽取次数的池子（角色卡用）；有通用次数时排在最前面。"""
    with get_conn() as c:
        common = _common(c, role_id)
        return ([{"id": 0, "name": "通用（哪个池子都能抽）", "tickets": common}] if common > 0 else []) + [dict(r) for r in c.execute(
            "SELECT p.id, p.name, s.tickets FROM gacha_state s JOIN gacha_pools p ON p.id=s.pool_id WHERE s.role_id=? AND s.tickets>0 ORDER BY p.id", (role_id,))]


def my_status(role_id: int) -> list[dict]:
    """每个开放池子：次数、已抽几次、离保底还差几抽。"""
    with get_conn() as c:
        out = []
        for p in c.execute("SELECT * FROM gacha_pools WHERE enabled=1 ORDER BY id"):
            st = c.execute("SELECT * FROM gacha_state WHERE role_id=? AND pool_id=?", (role_id, p["id"])).fetchone()
            since = st["since_rare"] if st else 0
            out.append({"id": p["id"], "name": p["name"], "tickets": st["tickets"] if st else 0, "total": st["total"] if st else 0, "since": since,
                        "pity_n": p["pity_n"], "left": max(1, p["pity_n"] - since) if p["pity_n"] else 0,
                        "has_rare": bool(c.execute("SELECT 1 FROM gacha_prizes WHERE pool_id=? AND rare=1", (p["id"],)).fetchone())})
        return out


def draw(role_id: int, pool_key: str, times: int = 1) -> tuple[bool, str]:
    return draw_more(role_id, pool_key, times)[:2]


def pool_ref(pool) -> str:
    """按钮指令里怎么写这个池子：一般写名字；名字里最后是数字（会被当成抽几次）、或者连着几个空格的，写编号。"""
    name = pool["name"]
    return str(pool["id"]) if re.search(r"(^|\s)\d+$", name) or " ".join(name.split()) != name else name


def draw_more(role_id: int, pool_key: str, times: int = 1) -> tuple[bool, str, dict]:
    """跟 draw 一样，多返回排版和按钮要用的：title 标题、prizes 抽到的几行、tail 剩余次数那几行、ref 池子怎么写、again 还能不能再抽一次。没抽成是空的。"""
    if times < 1 or times > MAX_TIMES:
        return False, f"一次最多抽 {MAX_TIMES} 次，至少 1 次。", {}
    if is_common(pool_key):
        return False, "通用次数哪个池子都能用，抽的时候写想抽的池子，比如「抽取 池子名」（发「查看池子」看有哪些）。", {}
    pool, err = find_pool(pool_key)
    if not pool:
        return False, err, {}
    if not pool["enabled"]:
        return False, f"「{pool['name']}」现在没有开放。", {}
    with get_conn() as c:
        ps = prizes(pool["id"], c)
        if not ps:
            return False, f"「{pool['name']}」里还没有奖品。", {}
        stock_mode = pool["mode"] == "stock"
        if stock_mode:
            left_total = sum(p["stock"] for p in ps)
            if not left_total:
                return False, f"「{pool['name']}」里的奖品已经被抽完了，等管理员再放进去吧。", {}
            if left_total < times:
                return False, f"「{pool['name']}」只剩 {left_total} 份奖品了，最多再抽 {left_total} 次。", {}
        st = _state(c, role_id, pool["id"])
        common = _common(c, role_id)
        if st["tickets"] + common < times:
            have = f"「{pool['name']}」你只有 {st['tickets']} 次抽取" + (f"，加上通用次数 {common} 次也" if common else "，")
            return False, have + f"不够 {times} 次。", {}
        own_use = min(st["tickets"], times)          # 先用这个池子自己的，不够再用通用的
        common_use = times - own_use
        since, lines, got, long_desc = st["since_rare"], [], {}, False
        for i in range(times):
            since += 1
            live = [p for p in ps if p["stock"] > 0] if stock_mode else ps
            rares = [p for p in live if p["rare"]]
            pity = bool(pool["pity_n"] and rares and since >= pool["pity_n"])
            group = rares if pity else live
            pick = random.choices(group, weights=[(p["stock"] if stock_mode else p["weight"]) for p in group])[0]
            if stock_mode:
                pick["stock"] -= 1
                c.execute("UPDATE gacha_prizes SET stock=stock-1 WHERE id=?", (pick["id"],))
            if pick["rare"]:
                since = 0
            item = rpg._rowdict(c.execute("SELECT * FROM rpg_items WHERE code=?", (pick["item_code"],)).fetchone())
            rpg._change(c, role_id, item, pick["n"], "gacha", f"抽取 {pool['name']}")
            c.execute("INSERT INTO gacha_log(role_id, pool_id, item_code, n, pity, ts) VALUES(?,?,?,?,?,?)", (role_id, pool["id"], pick["item_code"], pick["n"], 1 if pity else 0, int(time.time())))
            lines.append(f"{'✨' if pick['rare'] else '·'} {pick['name']}×{pick['n']}" + ("（保底）" if pity else ""))
            if pick["name"] not in got:                  # 同一个东西只在第一次出现时带说明，十连也不会刷屏
                short, cut = _short_desc(item.get("description"))
                if short:
                    lines.append(f"　　{short}")
                    long_desc = long_desc or cut
            got[pick["name"]] = got.get(pick["name"], 0) + pick["n"]
        c.execute("UPDATE gacha_state SET tickets=tickets-?, total=total+?, since_rare=? WHERE role_id=? AND pool_id=?", (own_use, times, since, role_id, pool["id"]))
        if common_use:
            c.execute("UPDATE gacha_common SET tickets=tickets-? WHERE role_id=?", (common_use, role_id))
        left, common_left = st["tickets"] - own_use, common - common_use
        rares = [p for p in ps if p["rare"] and (p["stock"] > 0 or not stock_mode)]
    tail = f"\n剩余抽取次数 {left}。" if not common else f"\n剩余：这个池子 {left} 次，通用 {common_left} 次。"
    if common_use:
        tail = f"\n用了 {common_use} 次通用次数。" + tail
    tail += (f"保底：再 {max(1, pool['pity_n'] - since)} 抽必出稀有。" if pool["pity_n"] and rares else "") \
        + (f"\n池子里还剩 {sum(p['stock'] for p in ps)} 份奖品。" if stock_mode else "")
    if long_desc:
        tail += "\n看完整说明：背包 详情 物品名"
    more = {"title": f"🎰 {pool['name']} · 抽了 {times} 次", "prizes": [x.strip("　") for x in lines], "tail": tail.strip().split("\n"), "ref": pool_ref(pool),
            "again": left + common_left > 0 and (not stock_mode or any(p["stock"] for p in ps))}
    return True, f"🎰 「{pool['name']}」抽取 ×{times}\n" + "\n".join(lines) + tail, more


def pool_text(key: str = "") -> str:
    """查看池子：没写就列所有开放的池子，写了就看这个池子的奖品和概率。"""
    if not key.strip():
        ps = pools(True)
        if not ps:
            return "现在没有开放的抽取池。"
        return "🎰 抽取池\n" + "\n".join(f"{p['id']}. {p['name']}（" + (f"数量池，还剩 {p['stock_left']} 份" if p["mode"] == "stock" else f"{len(p['prizes'])} 种奖品")
                                         + (f"，{p['pity_n']} 抽保底" if p["pity_n"] else "") + "）" + (f"\n   {p['note']}" if p["note"] else "") for p in ps) \
            + "\n\n看奖品：查看池子 编号或名字；抽：抽取 池子 次数（都可以不写）\n通用次数哪个池子都能用，先用池子自己的次数，不够再用通用的。"
    pool, err = find_pool(key)
    if not pool:
        return err
    ps = prizes(pool["id"])
    if pool["mode"] == "stock":
        left = sum(p["stock"] for p in ps)
        lines = [f"{'✨' if p['rare'] else '·'} {p['name']}　还剩 {p['stock']} 份" for p in ps if p["stock"] > 0]
        head = f"🎰 「{pool['name']}」数量池：抽走一份少一份，一共还剩 {left} 份" + (f"\n{pool['pity_n']} 抽保底必出稀有（✨）" if pool["pity_n"] else "")
        return head + (f"\n{pool['note']}" if pool["note"] else "") + "\n" + ("\n".join(lines) if lines else "（已经抽完了）")
    total = sum(p["weight"] for p in ps) or 1
    lines = [f"{'✨' if p['rare'] else '·'} {p['name']}×{p['n']}　{pct_text(p['weight'] * 100 / total)}%" for p in ps]
    head = f"🎰 「{pool['name']}」" + (f"　{pool['pity_n']} 抽保底必出稀有（✨）" if pool["pity_n"] else "")
    return head + (f"\n{pool['note']}" if pool["note"] else "") + "\n" + ("\n".join(lines) if lines else "（还没有奖品）")


def recent_log(limit: int = 30) -> list[dict]:
    with get_conn() as c:
        return [dict(r) for r in c.execute(
            "SELECT l.*, r.name AS role_name, p.name AS pool_name, i.name AS item_name FROM gacha_log l JOIN roles r ON r.id=l.role_id "
            "JOIN gacha_pools p ON p.id=l.pool_id JOIN rpg_items i ON i.code=l.item_code ORDER BY l.id DESC LIMIT ?", (limit,))]


def history(role_id: int, limit: int = 20) -> list[dict]:
    """这个人最近的抽取结果（新的在前），小手机抽卡页用：name 是奖品名×数量，tier 稀有才有。"""
    with get_conn() as c:
        rows = c.execute(
            "SELECT l.*, p.name AS pool_name, i.name AS item_name, i.description AS item_desc, "
            "COALESCE((SELECT MAX(g.rare) FROM gacha_prizes g WHERE g.pool_id=l.pool_id AND g.item_code=l.item_code), 0) AS rare "
            "FROM gacha_log l JOIN gacha_pools p ON p.id=l.pool_id JOIN rpg_items i ON i.code=l.item_code WHERE l.role_id=? ORDER BY l.id DESC LIMIT ?", (role_id, limit)).fetchall()
    return [{"id": r["id"], "pool": r["pool_name"], "ok": True, "done": True, "name": f"{r['item_name']}×{r['n']}", "desc": _shown_desc(r["item_desc"]) or "",
             "tier": "稀有" if r["rare"] else "", "pity": bool(r["pity"]), "msg": ""} for r in rows]


DESC_MAX = 30


def _short_desc(text) -> tuple[str, bool]:
    """抽取结果里跟在奖品下面的一句说明：太长就截断，返回 (文字, 有没有截断)。"""
    d = " ".join((_shown_desc(text) or "").split())
    return (d[:DESC_MAX - 1] + "…", True) if len(d) > DESC_MAX else (d, False)


def _shown_desc(text) -> str:
    from .specials import shown_desc
    return shown_desc(text)
