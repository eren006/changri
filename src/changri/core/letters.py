"""写信综（个性化模块，默认关）：正式信件 + 写信币赏金 + 望远镜 / 羽毛笔。照搬老长日系统的「长日写信综」。
部分规则改编自「长日将尽」CC BY-NC-SA 作品。

- 发送信件：一行一栏，收件人、内容必填，日期、附件、署名选填；以前教的【收件人】写法照样认（署名默认是自己的角色名）。每天封数、冷却、
  赏金（每封给几个写信币）、拿赏金的最低字数在设置「写信综」里。「今天」按季度天数算（season.day_key）。
- 望远镜：用在某人身上，TA 寄出的下一封信抄一份给你。羽毛笔：用在某人身上，TA 的下一封信先截到你手里，
  你「羽毛笔修改 序号 新内容」改完才发出去（寄给你自己的信不截）。两种都有时，先用的先生效。
- 写信币、望远镜、羽毛笔第一次用到时自动在物品库里建好（ensure_items）。
- 回信（作者 2026-12-01 定）：每封信记一个随机暗号 reply_code，收到的信下面挂「回信」按钮（填进输入框「回信 暗号 」）。
  暗号是每封信一个、不是每个人一个，同一个人写的几封匿名信暗号都不一样，认不出是同一个人；只有收信人能用。
  回信算一封信（占封数、冷却，够字数给写信币）。回信里收件人一律写成原信的署名（to_label），回执、望远镜、
  羽毛笔都看不到真名；接着往回写时，默认署名沿用自己上一封的署名，不会一不小心署上真名。
  原信的人拉黑了回信人：明着拉黑直接拒；静默拉黑看着寄出去了，其实不送（status=failed）。"""
import random
import re
from changri.core.terms import tr
import time

from . import rpg, season
from .db import get_conn, get_int
from .textutil import form_fields

COIN, TELESCOPE, QUILL = "写信币", "望远镜", "羽毛笔"
LABELS = ("收件人", "发送对象", "内容", "日期", "附件", "署名")
LATE = ("日期", "附件", "署名")          # 格式里排在正文后面的


def ensure_items() -> None:
    """写信币 + 望远镜、羽毛笔（后两个是系统自带的特殊道具，core/specials.py；被删了这里补回来）。"""
    if not rpg.find_item(COIN):
        rpg.save_item("", COIN, "currency", "写信综：寄出够字数的信得到的赏金。")
    if not (rpg.find_item(TELESCOPE) and rpg.find_item(QUILL)):
        from . import specials
        specials.ensure(force=True)


def settings() -> dict:
    return {"limit": get_int("wl_daily_limit", 5), "reward": get_int("wl_reward", 0), "min_chars": get_int("wl_min_chars", 0),
            "cooldown": get_int("wl_cooldown_min", 0)}


def parse(text: str) -> dict:
    f = form_fields(text, LABELS, LATE) or {}
    return {"to": f.get("收件人") or f.get("发送对象", ""), "content": f.get("内容", ""), "date": f.get("日期", ""),
            "attachment": f.get("附件", ""), "sign": f.get("署名", "")}


FILL = "发送信件\n收件人：{name}\n内容：\n日期：\n附件：\n署名："      # 日期不写就用寄出那天（作者 2026-12-02 要求填进格式）


def pick_card(me_id: int) -> tuple[str, list[tuple[str, str, bool]], str]:
    """只发「发送信件」：选人卡片（照 datepick.form_card），点名字把格式填进输入框，收件人已经写好。
    返回 (正文, 按钮, 发不了按钮时的纯文字)。"""
    from . import charprofile, datepick
    shown, more = datepick.people(me_id)
    btns = [(charprofile.btn_name(r["name"], r["short"]), FILL.format(name=r["name"]), False) for r in shown]
    lines = ["写信 · 选一个人", "点名字会把格式填进输入框，收件人已经写好，写上内容再发。日期、附件可以空着；署名不写就是你自己的名字，想匿名就写「匿名」"]
    if more:
        lines.append(f"还有 {more} 位没放下：点「自己写」，收件人那里填名字")
    btns += [("自己写", FILL.format(name=""), False), ("帮助", "写信综指南", True)]
    plain = f"写信 · 写给谁\n可以写给：{datepick._all_names(me_id)}\n\n照这个格式发：\n{TEMPLATE}"
    return "\n".join(lines), btns, plain


TEMPLATE = "发送信件\n收件人：小明\n内容：亲爱的小明，今天天气真好……\n日期：2026年4月28日（选填）\n附件：随信附上一片银杏叶（选填）\n署名：小红（选填）"


def day_count(role_id: int) -> int:
    with get_conn() as c:
        return c.execute("SELECT COUNT(*) FROM letters WHERE from_id=? AND day=?", (role_id, season.day_key())).fetchone()[0]


COOLING = "⏳ 寄信冷却中"        # 群里靠这个开头决定要不要挂「放回输入框」


def cooldown_left(role_id: int) -> int:
    cd = settings()["cooldown"] * 60
    if cd <= 0:
        return 0
    with get_conn() as c:
        last = c.execute("SELECT MAX(ts) FROM letters WHERE from_id=?", (role_id,)).fetchone()[0] or 0
    return max(0, last + cd - int(time.time()))


QUOTE_RULE = "────────────"


def render(to_name: str, content: str, date_tag: str, attachment: str, sign: str, note: str = "", quote: str = "") -> str:
    """信的样子。抬头「寄给 某人 的信」会让出图时画成信纸。
    quote：回信时原信那一框（只给收信人看，见 reply_ref）；有它就是回信：抬头写「某某 寄给 某人 的回信」，原信框在正文上面（作者 2026-12-02 选的 A）。"""
    if quote:
        out = f"✉️ {sign} 寄给 {to_name} 的回信{note}\n"
        if date_tag:
            out += f"📅 {date_tag}\n"
        out += f"{QUOTE_RULE}\n{quote}\n{QUOTE_RULE}\n"
    else:
        out = f"✉️ 寄给 {to_name} 的信{note}\n"
        if date_tag:
            out += f"📅 {date_tag}\n"
    out += f"\n「{content}」\n\n—— {sign}"
    if attachment:
        out += f"\n\n附件：\n--------------------\n{attachment}"
    return out


# ---------- 回信暗号 ----------

CODE_CHARS = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"      # 去掉了容易看错的 0 O 1 I L
CODE_LEN = 4


def _new_code(c) -> str:
    for _ in range(50):
        code = "".join(random.choice(CODE_CHARS) for _ in range(CODE_LEN))
        if not c.execute("SELECT 1 FROM letters WHERE reply_code=?", (code,)).fetchone():
            return code
    return "".join(random.choice(CODE_CHARS) for _ in range(CODE_LEN + 2))     # 几乎不会走到：换长一点的


def norm_code(code: str) -> str:
    return re.sub(r"[\s#＃]", "", code or "").upper()


def reply_cmd(code: str) -> str:
    """「回信」按钮填进输入框的：跟写信一样的格式（作者 2026-12-02：回信也是信，不是短信）。"""
    return f"回信 {code}\n内容：\n日期：\n附件：\n署名："


def reply_hint(code: str) -> str:
    return f"\n\n💌 想回这封信：点下面的「回信」，或者发「回信 {code} 你的回信」。"


def _first_sentence(text: str, cap: int = 30) -> str:
    t = re.sub(r"\s+", " ", text or "").strip()
    m = re.match(r"(.+?[。！？!?…]+)", t)
    t = m.group(1) if m else t
    return t[:cap] + ("…" if len(t) > cap else "")


def _letter_date(r) -> str:
    """那封信的日期：写信人自己写的日期优先；没写就用寄出那天（季度里是 D几，季度外是几月几日）。"""
    if r["date_tag"]:
        return r["date_tag"]
    m = re.match(r"S\d+D(\d+)\.", r["day"] or "")
    if m:
        return f"D{m.group(1)}"
    m = re.match(r"\d{4}-(\d{2})-(\d{2})$", r["day"] or "")
    return f"{int(m.group(1))}月{int(m.group(2))}日" if m else ""


QUOTE_CAP = 40


def _excerpt(text: str, cap: int = QUOTE_CAP) -> str:
    t = re.sub(r"\s+", " ", text or "").strip()
    return t[:cap] + ("……" if len(t) > cap else "")


def reply_ref(parent) -> str:
    """回信里原信那一框：「你 D3 寄来的信里写：」+ 原信开头约 40 字（作者 2026-12-02 定；不写原信署名，匿名信也不露名字；
    不带表情符号，长信画成图时也不会出方块）。"""
    d = _letter_date(parent)
    return f"你{' ' + d + ' ' if d else ''}寄来的信里写：\n「{_excerpt(parent['content'])}」"


def _shown_to(r) -> str:
    return r["to_label"] or r["to_name"]


def delivery(lid: int) -> tuple[int, str, str] | None:
    """送到收信人手里的那一份：(收信人id, 文字, 回信暗号)。比给望远镜、羽毛笔看的多一句「回的是哪封」和回信提示。"""
    with get_conn() as c:
        r = c.execute("SELECT l.*, t.name AS to_name FROM letters l JOIN roles t ON t.id=l.to_id WHERE l.id=?", (lid,)).fetchone()
        parent = c.execute("SELECT * FROM letters WHERE id=?", (r["reply_to"],)).fetchone() if r and r["reply_to"] else None
    if not r:
        return None
    # 回信跟普通的信一个样子，只在抬头下面多一句回的是哪封：日期 + 第一句（作者 2026-12-02）
    text = render(_shown_to(r), r["content"], r["date_tag"], r["attachment"], r["signature"], quote=reply_ref(parent) if parent else "")
    if r["reply_code"]:
        text += reply_hint(r["reply_code"])
    return r["to_id"], text, r["reply_code"]


def find_for_reply(me_id: int, code: str):
    """收信人拿暗号找到那封信（别人的、还没送到的、找不到的都返回 None）。"""
    code = norm_code(code)
    if not code:
        return None
    with get_conn() as c:
        return c.execute("SELECT * FROM letters WHERE reply_code=? AND to_id=? AND status='sent'", (code, me_id)).fetchone()


def default_reply_sign(me, orig) -> str:
    """接着往回写时的默认署名：这封原信是回我哪封的，就沿用我那封的署名（匿名写的接着匿名）；否则用本名。"""
    if orig["reply_to"]:
        with get_conn() as c:
            mine = c.execute("SELECT signature FROM letters WHERE id=? AND from_id=?", (orig["reply_to"], me["id"])).fetchone()
        if mine and mine["signature"]:
            return mine["signature"]
    return me["name"]


def parse_reply(text: str) -> tuple[str, dict]:
    """「回信 暗号 内容」或「回信 暗号」后面一行一栏跟 内容：/日期：/附件：/署名：（【内容】这样的老写法也认）。返回 (暗号, parse 的结果)。"""
    text = (text or "").strip()
    m = re.match(r"[#＃]?([A-Za-z0-9]{3,8})(?![A-Za-z0-9])\s*", text)
    if not m:
        return "", parse("")
    rest = text[m.end():]
    p = parse(rest)
    if not p["content"] and form_fields(rest, ("内容",)) is None:      # 「回信 暗号 内容」一句话写完的
        cut = re.search(r"【(?:署名|日期|附件)】", rest) or re.search(r"^[ \t　]*(?:附件|署名)[ \t　]*[:：]", rest, re.M)
        p["content"] = (rest[:cut.start()] if cut else rest).strip()      # 后面也能接附件、署名（作者 2026-12-02）；「日期：」不接，多半是正文
        if cut:
            p.update({k: v for k, v in parse(rest[cut.start():]).items() if k in ("date", "attachment", "sign")})
    return m.group(1), p


REPLY_USAGE = "用法：点收到的信下面的「回信」按钮，接着写你想说的话再发出去。\n也可以照信末尾写的发：回信 暗号 你的回信"


def reply(me, code: str, p: dict) -> tuple[bool, str, dict]:
    """回信：找到原信，寄给原信的人。规则和普通寄信一样（compose），只是收件人用原信的署名称呼。"""
    from . import blocks, roles
    orig = find_for_reply(me["id"], code)
    if not orig:
        return False, "找不到这封信。回信要点你收到的那封信下面的「回信」按钮，或者照信末尾写的暗号发。", {}
    to = roles.get_role(orig["from_id"])
    if not to:
        return False, "写这封信的人已经不在了，回不了。", {}
    label = orig["signature"] or to["name"]
    if not (p.get("content") or "").strip():
        return False, f"回信要写内容：回信 {orig['reply_code']} 你想说的话", {}
    blk = blocks.get_block(to["id"], me["id"])
    if blk and not blk["silent"]:
        return False, f"「{label}」已拒绝你的联络。", {}
    p = dict(p)
    if not p.get("sign"):
        p["sign"] = default_reply_sign(me, orig)
    return compose(me, to, p, reply_to=orig["id"], to_label=label, swallow=bool(blk))


def _first_effect(c, target_id: int):
    return c.execute("SELECT * FROM letter_effects WHERE target_id=? ORDER BY ts, id LIMIT 1", (target_id,)).fetchone()


def compose(me, to, p: dict, reply_to: int = 0, to_label: str = "", swallow: bool = False) -> tuple[bool, str, dict]:
    """检查 + 记下一封信。返回 (成功, 给发件人的话, 要发的东西)。
    要发的东西：{"deliver": (收件人id, 文字, 回信暗号) or None, "copy": (望远镜的人id, 文字) or None, "held": (羽毛笔的人id, 文字) or None}
    reply_to / to_label：回信用（见 reply）；swallow：收件人静默拉黑了寄信人，看着寄出去了，其实不送。"""
    ensure_items()
    s = settings()
    if not p["content"]:
        return False, "信件内容不能为空。\n" + TEMPLATE, {}
    if to["id"] == me["id"]:
        return False, "不能寄给自己。", {}
    used = day_count(me["id"])
    if s["limit"] > 0 and used >= s["limit"]:
        return False, f"📪 今天已经寄了 {used}/{s['limit']} 封信。", {}
    left = cooldown_left(me["id"])
    if left:
        return False, f"{COOLING}，还要等 {(left + 59) // 60} 分钟。", {}
    sign = p["sign"][:20] or me["name"]
    shown_to = to_label or to["name"]
    text = render(shown_to, p["content"], p["date"], p["attachment"], sign, note="（回信）" if reply_to else "")
    out = {"deliver": None, "copy": None, "held": None}
    now = int(time.time())
    with get_conn() as c:
        eff = _first_effect(c, me["id"])
        status, held_by = "sent", None
        if swallow:
            status = "failed"
        elif eff and eff["kind"] == "quill" and eff["applier_id"] != to["id"]:
            status, held_by = "held", eff["applier_id"]
        lid = c.execute("INSERT INTO letters(from_id,to_id,content,date_tag,attachment,signature,day,status,held_by,ts,reply_code,reply_to,to_label) "
                        "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (me["id"], to["id"], p["content"], p["date"], p["attachment"], sign, season.day_key(), status, held_by, now,
                         _new_code(c), reply_to, to_label)).lastrowid
        if eff:
            c.execute("DELETE FROM letter_effects WHERE id=?", (eff["id"],))
        if status == "held":
            idx = c.execute("SELECT COUNT(*) FROM letters WHERE status='held' AND held_by=? AND id<=?", (held_by, lid)).fetchone()[0]
            out["held"] = (held_by, f"✏️【羽毛笔截获】第 {idx} 封：{me['name']} 寄给 {shown_to}\n{text}\n\n发「羽毛笔修改 {idx} 新内容」改好后才会送出去。")
        elif status == "sent":
            out["deliver"] = "later"
        if status != "held":
            if eff and eff["kind"] == "telescope":
                out["copy"] = (eff["applier_id"], f"🔭【望远镜抄录】{me['name']} 寄出了一封信：\n{text}")
    if out["deliver"] == "later":
        out["deliver"] = delivery(lid)
    reply = f"✉️ {'回信' if reply_to else '信件'}已寄给「{shown_to}」。\n🖋️ 落款：{sign}\n📅 {season.day_label() if season.running() else '今天'}（今天还能寄 "
    reply += (f"{s['limit'] - used - 1}/{s['limit']} 封）" if s["limit"] > 0 else "不限）")
    chars = len(re.sub(r"\s", "", p["content"]))
    if s["reward"] > 0:
        if chars >= s["min_chars"]:
            ok, _ = rpg.adjust(me["id"], COIN, s["reward"], f"写信综赏金 L{lid}")
            reply += f"\n💰 写信币 +{s['reward']}" if ok else "\n⚠️ 写信币没发出去，请管理员看看物品库里有没有「写信币」。"
        else:
            reply += f"\n📝 字数不到 {s['min_chars']}，这封没有赏金。"
    return True, reply, out


def apply_item(me, target, kind: str) -> tuple[bool, str]:
    """使用望远镜 / 羽毛笔：从背包扣一个，记下效果。"""
    ensure_items()
    name = TELESCOPE if kind == "telescope" else QUILL
    if target["id"] == me["id"]:
        return False, f"{name}不能用在自己身上。"
    ok, why = rpg.adjust(me["id"], name, -1, f"写信综：用在 {target['name']} 身上")
    if not ok:
        return False, f"你的背包里没有「{name}」。" if "不够" in why or "没有" in why else why
    with get_conn() as c:
        c.execute("INSERT INTO letter_effects(kind,target_id,applier_id,ts) VALUES(?,?,?,?)", (kind, target["id"], me["id"], int(time.time())))
    return True, (f"🔭 望远镜对准了 {target['name']}：TA 寄出的下一封信会抄一份给你。" if kind == "telescope"
                  else f"🪶 羽毛笔悄悄伸向了 {target['name']}：TA 的下一封信会先送到你手里，改完才寄出去。")


def held(role_id: int) -> list:
    with get_conn() as c:
        return c.execute("SELECT l.*, f.name AS from_name, COALESCE(NULLIF(l.to_label, ''), t.name) AS to_name FROM letters l "
                         "JOIN roles f ON f.id=l.from_id JOIN roles t ON t.id=l.to_id "
                         "WHERE l.status='held' AND l.held_by=? ORDER BY l.id", (role_id,)).fetchall()


def quill_edit(role_id: int, idx: int, new_content: str) -> tuple[bool, str, tuple | None]:
    """改好截下的第 idx 封信并放行。返回 (成功, 回复, (收件人id, 信的文字, 回信暗号))。"""
    rows = held(role_id)
    if not 1 <= idx <= len(rows):
        return False, f"序号不对，现在有 {len(rows)} 封待修改。" if rows else "没有待修改的信。", None
    new_content = new_content.strip()
    if not new_content:
        return False, "要写改好的内容：羽毛笔修改 序号 新内容", None
    r = rows[idx - 1]
    with get_conn() as c:
        c.execute("UPDATE letters SET content=?, status='sent', edited=1 WHERE id=?", (new_content, r["id"]))
    return True, f"✏️ 已改好，寄给 {r['to_name']} 的信放行了。", delivery(r["id"])


def held_list(role_id: int) -> str:
    rows = held(role_id)
    if not rows:
        return "✏️ 没有待修改的信。"
    return f"✏️ 待修改的信（{len(rows)} 封）：\n" + "\n".join(
        f"{i}. {r['from_name']} → {r['to_name']}：{r['content'][:20]}{'…' if len(r['content']) > 20 else ''}" for i, r in enumerate(rows, 1)
    ) + "\n\n发「羽毛笔修改 序号 新内容」改好后放行。"


def status(role_id: int) -> str:
    s = settings()
    used = day_count(role_id)
    left = cooldown_left(role_id)
    lines = ["📊 写信综", f"📅 {season.day_label() if season.running() else '今天'}",
             f"├ 每天能寄：{s['limit'] if s['limit'] > 0 else '不限'}" + (f"（今天已寄 {used}，还剩 {max(0, s['limit'] - used)}）" if s["limit"] > 0 else f"（今天已寄 {used}）"),
             f"├ 写信币赏金：{str(s['reward']) + ' 个/封' if s['reward'] > 0 else '不发'}" + (f"（至少 {s['min_chars']} 字）" if s["reward"] > 0 and s["min_chars"] else "")]
    lines.append(f"└ 寄信冷却：{s['cooldown']} 分钟（{'还要等 ' + str((left + 59) // 60) + ' 分钟' if left else '可以寄'}）" if s["cooldown"] > 0 else "└ 寄信冷却：无")
    n = len(held(role_id))
    if n:
        lines.append(f"✏️ 你截下了 {n} 封信待修改，发「羽毛笔修改」看看。")
    return "\n".join(lines)


GUIDE = ("📖 写信综\n"
         "① 寄信：在自己的个人群发\n" + TEMPLATE + "\n"
         "② 回信：点收到的信下面的「回信」，接着写内容发出去。匿名信也能回：回信会送到写信的人手里，但你不会知道 TA 是谁\n"
         "③ 看额度：信件状态\n"
         "④ 道具（物品库里的「望远镜」「羽毛笔」，可以在商城上架或由管理员发放）：\n"
         "· 使用望远镜 角色名：TA 寄出的下一封信抄一份给你\n"
         "· 使用羽毛笔 角色名：TA 的下一封信先送到你手里，「羽毛笔修改 序号 新内容」改完才寄出去；只发「羽毛笔修改」看清单\n"
         "⑤ 写信币：管理员可以设成挂心愿、发起约会要花写信币，寄信赚的写信币就有用处了。\n"
         "管理员在后台「功能与设置 → 写信综」调每天封数、冷却、写信币赏金、最低字数和心愿 / 约会的花费。")


# ---------- 花写信币才能挂心愿、发起约会（开着写信综、设置里填了数才收） ----------

COST_KEY = {"wish": ("wl_wish_cost", "挂心愿"), "date": ("wl_date_cost", "发起约会")}


def cost(kind: str) -> int:
    from . import extensions
    if not extensions.is_enabled("letters"):
        return 0
    return max(0, get_int(COST_KEY[kind][0], 0))


def coins(role_id: int) -> int:
    return sum(x["count"] for x in rpg.inventory(role_id) if x["name"] == COIN)


def check_cost(role_id: int, kind: str) -> str:
    """够付返回空串，不够返回原因（还没扣）。"""
    c = cost(kind)
    if c <= 0:
        return ""
    have = coins(role_id)
    return "" if have >= c else f"{tr(COST_KEY[kind][1])}要花 {c} 个写信币，你只有 {have} 个（寄信可以赚写信币）。"


def paid_note(role_id: int, kind: str) -> str:
    """刚付过之后给玩家看的一句（没收就是空串）。心愿是在 wishes.post 里扣的，回复在别处拼，用这个补提示。"""
    c = cost(kind)
    return f"（花了 {c} 个写信币，还剩 {coins(role_id)} 个）" if c > 0 else ""


def pay(role_id: int, kind: str, detail: str = "") -> str:
    """真正扣掉。返回给玩家看的一句（没收就是空串）。"""
    c = cost(kind)
    if c <= 0:
        return ""
    ok, _ = rpg.adjust(role_id, COIN, -c, detail or COST_KEY[kind][1])
    return f"（花了 {c} 个写信币，还剩 {coins(role_id)} 个）" if ok else ""
