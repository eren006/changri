"""「第 N 次记录」公告（照长日系统）：电话、约会、官约、心愿、短信、礼物、心动信、拉线、微信各自计数，
每满「公告触发频率」次，往公告群发一句「【第 N 次××记录】」。默认每 2 次发一句，频率填 0 = 不发。
计数每天从头数（照长日系统：换天时清零，作者 2026-12-15 发现 D 换了数字还接着往上加），开季、收尾时也清零。
每一类还可以在「高级」里单独填频率（announce_frequency_<英文名>），留空就跟着总频率。

计数发生在各功能的规则代码里（那里发不了群消息），所以先把要发的话放进待发箱，由定时任务（plugins/social.py）发出去。

另一种模式「定时汇总」（record_mode = digest，作者 2026-11-28 要的）：不再每满 N 次就发一句，
而是到了设定的时刻（record_digest_times，比如 12:00,18:00,23:00）把全服今天各类的数量汇总成一条发到公告群。
计数照常走，切回「每满 N 次」也能接着数。

每一类还有一个「播报」开关（announce_on_<英文名>，作者 2026-12-18 要的）：关着的那类照样计数，只是不往群里发。
约会、电话的小类（core/datekinds.py）也各数各的：计数存在「约会#编号」「电话#编号」下，开关存在小类自己身上，不跟着下面的自动开关走。
新季度开始（筹备期）时只开关系线，其他都关；进入 D0 时自动全部打开；中间管理员随时可以在后台点。"""
import json
from changri.core.terms import tr
import re
import time

from .db import get_config, get_int, set_config

LABELS = {"电话": ("☎️", "电话"), "约会": ("💫", "约会"), "官约": ("🏢", "官约"), "心愿": ("🌠", "心愿"),
          "短信": ("📮", "短信"), "礼物": ("🎁", "礼物赠送"), "心动信": ("💌", "心动信派送"), "拉线": ("🔗", "关系线"),
          "微信": ("💬", "微信")}
COUNTS, OUTBOX, DIGEST_SENT = "record_counts", "record_outbox", "record_digest_sent"
MODES = [("each", "每满 N 次发一句"), ("digest", "定时汇总今天的数量")]
DIGEST_GRACE = 30 * 60          # 到点后 30 分钟内还没发（机器人刚重启等）就补发；更晚的不补，免得一开机连发好几条旧汇总
# 每一类单独的频率存在 announce_frequency_<这里的英文名>，留空 = 跟总频率
KIND_KEYS = {"电话": "phone", "约会": "date", "官约": "official", "心愿": "wish",
             "短信": "sms", "礼物": "gift", "心动信": "lovemail", "拉线": "relation", "微信": "wechat"}
# 筹备期默认开着的（作者 2026-12-18 定：筹备期只播关系线）
PREP_ON = {"拉线"}


def switch_key(kind: str) -> str:
    return f"announce_on_{KIND_KEYS[kind]}"


def announce_on(kind: str) -> bool:
    """这一类开没开播报。没设过的（老版本升上来、季度跑到一半）算开着，跟以前一样。"""
    if "#" in kind:
        x = _sub_of(kind)
        return bool(x and x["on"])
    return kind not in KIND_KEYS or get_config(switch_key(kind), "1") != "0"


def switches_for_prep() -> None:
    """新季度开始、进入筹备期：只开 PREP_ON 里的，其他都关。"""
    for kind in KIND_KEYS:
        set_config(switch_key(kind), "1" if kind in PREP_ON else "0")


def switches_all_on() -> None:
    """进入 D0（自动到开始日、管理员手动开始、从筹备期手动设天数）：全部打开。"""
    for kind in KIND_KEYS:
        set_config(switch_key(kind), "1")


def sub_key(sub: int, kind: str = "约会") -> str:
    return f"{kind}#{sub}"


def _sub_of(kind: str) -> dict | None:
    """「约会#3」→ 那个小类；不是小类、已经删掉的返回 None。"""
    from . import datekinds
    head, _, n = kind.partition("#")
    return datekinds.get(int(n), head) if head in datekinds.KEYS and n.isdigit() else None


def label_of(kind: str) -> tuple[str, str] | None:
    """(表情, 名字)，含小类；不认识返回 None。"""
    if kind in LABELS:
        return LABELS[kind][0], tr(LABELS[kind][1])
    x = _sub_of(kind)
    return (LABELS[kind.partition("#")[0]][0], x["name"]) if x else None


def all_kinds() -> list[str]:
    """所有在数的类别，小类排在自己的大类后面。"""
    from . import datekinds
    out = []
    for k in LABELS:
        out.append(k)
        if k in datekinds.KEYS:
            out += [sub_key(x["id"], k) for x in datekinds.items(k)]
    return out


def frequency(kind: str = "") -> int:
    """kind 这一类的公告频率：单独填过就用单独的（0 = 这一类不发），没填就用总频率。"""
    kind = kind.partition("#")[0]            # 小类跟大类用同一个频率
    if kind in KIND_KEYS:
        own = get_config(f"announce_frequency_{KIND_KEYS[kind]}", "").strip()
        if own.lstrip("-").isdigit():
            return max(0, int(own))
    return max(0, get_int("announce_frequency", 2))


def _load(key: str, default):
    try:
        v = json.loads(get_config(key, "") or "null")
    except ValueError:
        v = None
    return v if isinstance(v, type(default)) else default


def counts() -> dict:
    return _load(COUNTS, {})


def bump(kind: str, n: int = 1, sub: int = 0) -> str:
    """kind 这类互动又发生了 n 次。正好跨过频率的整数倍就排一条公告（一次跨过好几个只报最后一个），返回排进去的那句话（没有返回空串）。
    频率是 0 时照样计数，只是不发：中途打开也能接着数。
    sub：约会、电话的小类编号，各数各的，不算进默认的里。"""
    if sub:
        kind = sub_key(sub, kind)
    named = label_of(kind)
    if not named or n <= 0:
        return ""
    c = counts()
    old = int(c.get(kind, 0))
    new = old + n
    c[kind] = new
    set_config(COUNTS, json.dumps(c, ensure_ascii=False))
    f = frequency(kind)
    if mode() == "digest" or not f or new // f == old // f or not announce_on(kind):
        return ""
    text = f"{named[0]} 【第{new // f * f}次{named[1]}记录】"
    set_config(OUTBOX, json.dumps(_load(OUTBOX, []) + [text], ensure_ascii=False))
    return text


def take() -> list[str]:
    """取出待发的公告（取了就清空）。"""
    out = _load(OUTBOX, [])
    if out:
        set_config(OUTBOX, "")
    return out


def reset() -> None:
    set_config(COUNTS, "")
    set_config(OUTBOX, "")


def new_day() -> None:
    """换天了（自动 23:59 推进、补推进，或管理员「设置天数」）：各类计数从 0 重新数。
    待发箱不清：换天前刚满的那句还没来得及发出去（每 15 秒发一次），照样要发。"""
    set_config(COUNTS, "")


def set_counts(new: dict) -> dict:
    """管理员在后台手动改「现在数到第几次」（作者 2026-12-15 要的：换天没清零时能紧急改回来）。
    只改公告用的这份计数：不排公告、不动每个人每天的次数上限，也不删任何记录。不认识的类别、不是数字的忽略，负数当 0。
    返回真正改了的 {类别: (原来, 现在)}。"""
    c = counts()
    changed = {}
    for kind, v in new.items():
        if not label_of(kind):
            continue
        try:
            n = max(0, int(str(v).strip()))
        except ValueError:
            continue
        old = int(c.get(kind, 0))
        if n != old:
            changed[kind] = (old, n)
            c[kind] = n
    if changed:
        set_config(COUNTS, json.dumps(c, ensure_ascii=False))
    return changed


def day_start_ts() -> int:
    """「今天」从什么时候算起：季度进行中按最近一次换天（天数改动的时间），否则按自然日零点。"""
    from . import season
    from .db import get_conn
    if season.running() and season.current_day() is not None:
        with get_conn() as c:
            row = c.execute("SELECT CAST(strftime('%s', updated_at, 'utc') AS INTEGER) FROM config WHERE key='game_day'").fetchone()
        if row and row[0]:
            return int(row[0])
    t = time.localtime()
    return int(time.mktime((t.tm_year, t.tm_mon, t.tm_mday, 0, 0, 0, 0, 0, -1)))


def real_today() -> dict:
    """按今天真实发生的记录重新数一遍，跟各处 bump() 数的口径一样：
    约会、电话、官约、心愿、微信数今天开的房间（提前排的官约到那天才算）；短信、礼物数今天发出、没被拉黑的；
    心动信数换天以后派送出去的；关系线数换天以后写的段数。"""
    from . import season
    from .db import get_conn
    key, since = season.day_key(), day_start_ts()
    out = {}
    with get_conn() as c:
        for kind in ("电话", "约会", "官约", "心愿", "微信"):
            out[kind] = c.execute("SELECT COUNT(*) FROM rooms WHERE kind=? AND dkey=?", (kind, key)).fetchone()[0]
        for kind, name in (("sms", "短信"), ("gift", "礼物")):
            out[name] = c.execute("SELECT COUNT(*) FROM messages WHERE kind=? AND day=? AND error NOT LIKE '被拉黑%'", (kind, key)).fetchone()[0]
        out["心动信"] = c.execute("SELECT COUNT(*) FROM lovemails WHERE status='sent' AND sent_ts>=?", (since,)).fetchone()[0]
        out["拉线"] = c.execute("SELECT COUNT(*) FROM rel_details WHERE created_ts>=?", (since,)).fetchone()[0]
    from . import datekinds
    for k in datekinds.KEYS:
        subs = datekinds.today_counts(cancelled=True, kind=k)
        out[k] -= sum(subs.values())                         # 小类单独数
        out.update({sub_key(x["id"], k): subs.get(x["id"], 0) for x in datekinds.items(k)})
    return {k: out[k] for k in all_kinds()}


def overview_rows() -> list[dict]:
    """后台「改记录次数」页每一行：类别、现在数到几、按今天记录该是几、下一句公告在第几次发。"""
    c, real = counts(), real_today()
    rows = []
    for kind in all_kinds():
        emoji, label = label_of(kind)
        cur, f = int(c.get(kind, 0)), frequency(kind)
        rows.append({"kind": kind, "emoji": emoji, "label": label, "count": cur, "real": real[kind],
                     "next": (cur // f + 1) * f if f else 0})
    return rows


def mode() -> str:
    m = get_config("record_mode", "each")
    return m if m in dict(MODES) else "each"


def digest_times() -> list[tuple[int, int]]:
    """「12:00, 18:00 23:30」这类写法 → [(12,0),(18,0),(23,30)]；写错的忽略。"""
    out = []
    for h, m in re.findall(r"(\d{1,2})\s*[:：点]\s*(\d{0,2})", get_config("record_digest_times", "22:00")):
        h, m = int(h), int(m or 0)
        if 0 <= h < 24 and 0 <= m < 60:
            out.append((h, m))
    return sorted(set(out))


def digest_text(now: time.struct_time | None = None) -> str:
    """全服今天的数量汇总（和「我的数量」最后一行用的是同一份 overview.day_totals）。"""
    from . import overview, season
    now = now or time.localtime()
    t = overview.day_totals()
    order = [("约会", "💫"), ("电话", "☎️"), ("官约", "🏢"), ("踩点", "👣"), ("短信", "📮"), ("礼物", "🎁"), ("心愿", "🌠"), ("微信", "💬")]
    from . import datekinds
    subs = {k: datekinds.today_counts(kind=k) for k in datekinds.KEYS}
    for k, n in subs.items():
        if n:
            t[k] = t.get(k, 0) - sum(n.values())              # 小类单独列；关了播报的小类整个不写，也不算进大类里
    parts = []
    for k, e in order:
        if (k in t or k in ("约会", "电话", "短信", "礼物", "心愿")) and announce_on(k):
            parts.append(f"{e} {tr(k)} {t.get(k, 0)}")
        if k in subs:
            parts += [f"{e} {x['name']} {subs[k].get(x['id'], 0)}" for x in datekinds.items(k) if x["on"]]
    if not parts:                       # 播报开关全关着：这次不发
        return ""
    day = season.day_label() if season.running() else "今天"
    return f"📊 {day} 截至 {now.tm_hour:02d}:{now.tm_min:02d} 的全服数量\n" + " · ".join(parts)


def due_digest(now: time.struct_time | None = None) -> str:
    """定时汇总模式下，到了某个时刻且这个时刻今天还没发过：记下已发并返回要发的话；否则空串。只在季度进行中发。"""
    from . import season
    if mode() != "digest" or not season.running():
        return ""
    now = now or time.localtime()
    cur = time.mktime(now)
    sent = _load(DIGEST_SENT, [])
    for h, m in digest_times():
        at = time.mktime(time.struct_time((now.tm_year, now.tm_mon, now.tm_mday, h, m, 0, 0, 0, now.tm_isdst)))
        key = time.strftime("%Y-%m-%d ", now) + f"{h:02d}:{m:02d}"
        if at <= cur < at + DIGEST_GRACE and key not in sent:
            set_config(DIGEST_SENT, json.dumps((sent + [key])[-20:], ensure_ascii=False))
            return digest_text(now)
    return ""


def queue_due_digest(now: time.struct_time | None = None) -> None:
    """23:59 换天之前叫一次：已经到点、还没发的汇总先按旧的一天算好，放进待发（下一轮 flush 发出去）。"""
    while text := due_digest(now):
        set_config(OUTBOX, json.dumps(_load(OUTBOX, []) + [text], ensure_ascii=False))


def targets() -> list[tuple[str, str]]:
    """数量公告发到哪：默认公告群（跟以前一样），可改戏群或都发。选的群没设就不发，不退到别的群。"""
    from .announce import get_announce, get_stage
    mode = get_config("record_target", "announce")
    picked = {"stage": [get_stage()], "both": [get_stage(), get_announce()]}.get(mode, [get_announce()])
    return list(dict.fromkeys(g for g in picked if g))


async def flush(send) -> int:
    """把待发的公告发到 targets()（定时汇总模式下到点了也在这里发）。没设群就丢掉（不退到别的群）。返回发了几条。"""
    texts = take()
    d = due_digest()
    if d:
        texts.append(d)
    groups = targets()
    if not texts or not groups:
        return 0
    n = 0
    for t in texts:
        sent = False
        for bot_id, gid in groups:
            try:
                await send(bot_id, gid, t)
                sent = True
            except Exception:  # noqa: BLE001 公告发不出去就算了，不重试、不影响互动本身
                pass
        n += sent
    return n
