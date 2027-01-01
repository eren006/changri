"""房间复盘：房间群里的发言存下来，事后按房间、按人查看。两条路进来：QQ 号听到的（record），
官方机器人在房间群里收到的（record_official，大家默认开了「接收全部消息」）。一个群里只会有其中一个，都按 R 号存。
戏文格式跟长日系统一致：首行「角色名」+ 换行/空格/冒号（：或:）+ 正文才算戏文（计字数），其余是闲聊，只存不计。
电话里可以不写名字，直接冒号开头：记在发言的人名下，存的时候补上名字（with_name）。
只记正在进行的房间群；房间被清掉（季度收尾）时发言一起清掉，要留的话先在后台导出文本。"""
import re
from changri.core.terms import to_base, room_kind, tr
import time

from . import pool, rooms, storycal
from .db import get_conn, get_int
from .textutil import hm_text

NAME_LEN = 20              # 首行的名字最多认几个字，要跟 roles.NAME_MAX 一样（以前是 12，名字长的人整场都被当成闲聊）
_RP = re.compile(r"^\s*(\S{1,%d}?)\s*[：:\s]\s*(.+)$" % NAME_LEN, re.S)
_ROOM_CMD = re.compile(r"(?:@\S+\s*)*[/.。]?(结束(?:约会|私约|电话|官约|微信|心愿|前置电话|踩点)|修改时间线|同意时间线|不同意改时间|不同意时间线|拒绝时间线|拒绝约会|取消约会|绑定qq|绑定QQ|补录)\s*.*", re.S)

_RECALL = re.compile(r"(?:@\S+\s*)*[/.。]?撤回[。.！!]?")       # 只认单独两个字：「撤回了一条消息」是闲聊


def _is_cmd(text: str) -> bool:
    """房间指令，管理员改过的叫法（「结束密会」）也算。"""
    return bool(_RECALL.fullmatch(text) or _ROOM_CMD.fullmatch(text) or _ROOM_CMD.fullmatch(to_base(re.sub(r"^(?:@\S+\s*)+", "", text))))


def body_of(name: str, text: str) -> str:
    """戏文去掉开头的「名字：」只留正文（发言人已经单独写了，免得出现「小满：小满：……」）。不是这个名字开头的原样返回。"""
    p = parse_rp(text, {name}) if name else None
    return p[1] if p else text


_PAIRS = {"(": ")", "（": "）"}


def _cut(text: str, mixed: bool) -> tuple[str, str]:
    """去掉最外层配好对的括号，返回 (留下的文字, 从没闭合的那个左括号起的尾巴)。mixed：全角半角混着也算一对，「:)」这种笑脸不算右括号。"""
    out, stack, start = [], [], 0
    for i, ch in enumerate(text):
        if ch in _PAIRS:
            if not stack:
                out.append(text[start:i])
                start = i
            stack.append(_PAIRS[ch])
        elif stack and (ch == stack[-1] or mixed and ch in _PAIRS.values() and text[i - 1] not in ":：;；"):
            stack.pop()
            if not stack:
                start = i + 1
    return ("".join(out), text[start:]) if stack else ("".join(out) + text[start:], "")


def strip_ooc(text: str) -> str:
    """去掉最外层括号包着的场外话（半角、全角都认，连里面嵌套的一起）。先按同一种括号配对；配不上的再认「（等一下)」这种一边全角一边半角的。
    没打闭合的括号原样保留，免得漏打一个括号把正文删了。"""
    done, tail = _cut(text, False)
    if tail:
        done += "".join(_cut(tail, True))
    return re.sub(r"[ \t]+\n", "\n", done).strip()


def parse_rp(text: str, names) -> tuple[str, str] | None:
    """是戏文返回 (角色本名, 正文)；首行要是已知的角色（或参与者）名，否则算闲聊。
    names 可以是名字集合，也可以是 {首行能写的名字: 本名}（简称 → 本名）。正文里最外层括号的场外话已经去掉，去完没字了就不算戏文。"""
    m = _RP.match(text)
    if not m:
        return None
    name, body = m.group(1), strip_ooc(m.group(2))
    if name not in names or not body:
        return None
    return (names[name] if isinstance(names, dict) else name), body


def names_of(mem) -> dict[str, str]:
    """房间参与者首行能写的名字：本名，加上设了的简称（简称只用来认首行，记下来的还是本名）。"""
    out = {m["name"]: m["name"] for m in mem}
    ids = [m["role_id"] for m in mem]
    if ids:
        with get_conn() as c:
            for r in c.execute(f"SELECT role_id, short FROM role_profiles WHERE short!='' AND role_id IN ({','.join('?' * len(ids))})", ids):
                real = next(m["name"] for m in mem if m["role_id"] == r["role_id"])
                out.setdefault(r["short"], real)
    return out


def clean(text: str, names) -> tuple[str, tuple[str, str] | None]:
    """要存下来的文字和解析结果。戏文存成「本名 + 原来的分隔 + 去掉场外话的正文」，闲聊原样存。"""
    rp = parse_rp(text, names)
    if not rp:
        return text, None
    m = _RP.match(text)
    if rp[0] == m.group(1) and rp[1] == m.group(2).strip():      # 没有场外话、首行就是本名：原样存，不动排版（全角缩进、空行）
        return text, rp
    sep = "\n" if "\n" in text[m.end(1):m.start(2)] else "："
    return f"{rp[0]}{sep}{rp[1]}", rp


NARRATOR = "旁白"
_FREE_HEAD = re.compile(r"\s*([^\W_][\w·・\-]{0,%d})[ \t]*(?:[：:]|\n)\s*(.+)" % (NAME_LEN - 1), re.S)       # 名字里没有标点、没有空格
_FREE_NAME = 12            # 临时起的名字最多 12 个字，再长多半是一句话；建过的角色按 NAME_LEN
_NOT_NAME_END = "说道问答喊叫想写着了过"      # 「他低声说：」「夜深了⏎」：第一行是话，不是名字
_IMG_TAG = re.compile(r"\[(?:图片|表情|[a-z_]+)\]")     # 图、表情这些占位，不是话
_BOT_CMD = re.compile(r"\s*[/.。][^\W_]")    # 「/帮助」「.r」「。r」：发给机器人的


def parse_free(text: str, npc_names=(), players=()) -> tuple[str, str] | None:
    """万能 NPC 说的话 → (名字, 正文)；算闲聊返回 None。括号里的是场外话，去掉以后没字了就算闲聊（作者 2026-12-24 定）。
    · 「名字：正文」「名字⏎正文」：名字随便起。第一行没有标点、不超过 12 个字才当名字；npc_names（建过的 NPC）一定当名字。
    · 名字写成玩家的（players）：不能替玩家说话，算闲聊。
    · 其余没写名字的：旁白。"""
    if _BOT_CMD.match(text):
        return None
    body = strip_ooc(_IMG_TAG.sub("", text))
    if not re.search(r"\w", body):
        return None
    m = _FREE_HEAD.fullmatch(body)
    if m:
        name = m[1]
        if name in players:
            return None
        if name in npc_names or len(name) <= _FREE_NAME and name[-1] not in _NOT_NAME_END:
            return name, m[2].strip()
    return NARRATOR, body


def _free(text: str) -> tuple[str, str, int] | None:
    """按现在的角色表认一句万能 NPC 的话：(名字, 要存的文字, 字数)，闲聊返回 None。"""
    npcs, players = set(), set()
    with get_conn() as c:
        for r in c.execute("SELECT r.name, r.is_npc, p.short FROM roles r LEFT JOIN role_profiles p ON p.role_id=r.id"):
            (npcs if r["is_npc"] else players).update(x for x in (r["name"], r["short"]) if x)
    hit = parse_free(text, npcs, players)
    if not hit:
        return None
    name, body = hit
    return name, body if name == NARRATOR else f"{name}\n{body}", len(body)


def _free_line(room, mem, mine: set[int], text: str, universal: bool) -> tuple[str, str, int] | bool | None:
    """这句话要不要按万能 NPC 记：要记的返回 (名字, 文字, 字数)，是万能 NPC 的闲聊返回 False，不归这里管返回 None。这个人自己的玩家角色就在这场里：照平常记，免得把玩家的闲聊当成旁白；
    万能 NPC 自己也被邀请了、又写着自己的名字：也照平常记，算 TA 回了戏。"""
    if not universal:
        return None
    from . import npc
    here = [m for m in mem if m["role_id"] in mine]
    if any(not npc.is_npc(m["role_id"]) for m in here) or (here and parse_rp(text, names_of(here))):
        return None
    return _free(text) or False


COLON_KINDS = ("电话", "前置电话")          # 只有电话认「只写冒号」（作者 2026-11-28）
ALL_KINDS = ("微信",)                      # 说的话都进复盘，不用写名字、不用冒号，不分闲聊（作者 2026-12-25）；整句在括号里的、发给机器人的「/指令」、只有一张图的除外
_COLON = re.compile(r"^\s*[：:]\s*(.+)$", re.S)


def plain(text: str) -> str:
    """没写名字的一句话的正文：去掉开头的冒号；「:)」「:3」这种颜文字的冒号留着。"""
    m = _COLON.match(text)
    return m[1].strip() if m and (text.lstrip()[0] == "：" and not re.fullmatch(r"[）)（(]+", m[1].strip())
                                  or re.search(r"[^\W_]", m[1]) and not re.fullmatch(r"[A-Za-z0-9]", m[1].strip())) else text.strip()


def _named_all(room, text: str, speaker: str | None, names) -> str | None:
    """微信里的话补上名字；已经写了参与者名字的、不该记的返回 None（照平常的规则走）。"""
    if not speaker or not room or room["kind"] not in ALL_KINDS or parse_rp(text, names):
        return None
    m = _RP.match(text)
    if m and m[1] in names or re.match(r"\s*/", text) or not strip_ooc(_IMG_TAG.sub("", plain(text))):
        return None                          # 「名字：（场外话）」、「/指令」、只有图、整句都在括号里
    return f"{speaker}：{plain(text)}"


def with_name(room, text: str, speaker: str | None, names=()) -> str:
    """电话里「：在吗」→「小满：在吗」。不是电话、不知道是谁说的、只有符号或单个字母数字（:)、:D、:3 这类颜文字），原样返回。"""
    if (full := _named_all(room, text, speaker, names)) is not None:
        return full
    m = _COLON.match(text) if speaker and room and room["kind"] in COLON_KINDS else None
    if not m:
        return text
    body = strip_ooc(m[1])
    if not re.search(r"[^\W_]", body) or re.fullmatch(r"[A-Za-z0-9]", body):
        return text
    return f"{speaker}：{m[1]}"


def record(app_id: str, msg) -> bool:
    """听到一条房间群发言：房间在进行中、不是指令、不是官方机器人自己，就存下来。返回是否存了。"""
    from . import qqpool, roles
    text = (msg.text or "").strip()
    if not text or getattr(msg, "forward_ids", None):          # 合并转发本身不存（要补录就回复它发「补录」）
        return False
    room = rooms.room_of_group(app_id, pool.QQ_PREFIX + msg.group_id)
    if not room or _is_cmd(text) or msg.user_id in qqpool.skip_users() or msg.nickname in qqpool.skip_users():
        return False
    mem = rooms.members(room["id"])
    mine = {r["id"] for r in roles.roles_by_qq(msg.user_id)}
    here = [m for m in mem if m["role_id"] in mine]
    who = here[0] if here else None
    from . import npc
    free = _free_line(room, mem, mine, text, npc.universal_by_qq(msg.user_id))
    if free:
        return _save_free(room["id"], msg.user_id, free, msg.time, getattr(msg, "message_id", "") or "")
    text = with_name(room, text, who["name"] if len(here) == 1 else None, names_of(mem))      # 一个 QQ 有两个角色在场，分不清是谁，还是要写名字
    text, rp = (text, None) if free is False else clean(text, names_of(mem))
    name = who["name"] if who else (msg.nickname or msg.user_id)
    ts = msg.time or int(time.time())
    with get_conn() as c:
        _drop_near_duplicate(c, room["id"], msg.user_id, text, ts)
        c.execute("INSERT INTO room_lines(room_id, ts, qq, role_id, name, text, is_rp, chars, msg_id) VALUES(?,?,?,?,?,?,?,?,?)",
                  (room["id"], ts, msg.user_id, who["role_id"] if who else None, name, text,
                   int(bool(rp)), len(rp[1]) if rp else 0, getattr(msg, "message_id", "") or ""))
    from . import specials
    specials.on_room_line(room["id"], who["role_id"] if who else None, name, text)      # 窃听器
    return True


def _save_free(room_id: int, key: str, free: tuple[str, str, int], ts: int | None, msg_id: str) -> bool:
    """存一句万能 NPC 的话：不挂角色（role_id 空），所以不影响轮到谁回、不进谁的字数。"""
    name, text, chars = free
    ts = int(ts or time.time())
    with get_conn() as c:
        _drop_near_duplicate(c, room_id, key, text, ts)
        c.execute("INSERT INTO room_lines(room_id, ts, qq, role_id, name, text, is_rp, chars, msg_id, free) VALUES(?,?,?,NULL,?,?,1,?,?,1)",
                  (room_id, ts, key, name, text, chars, msg_id))
    return True


OFFICIAL = "o:"           # 官方机器人那条路记的行：qq 列存「o:member_openid」，msg_id 存「o:事件id」


def record_official(bot_id: str, group_openid: str, member_openid: str, text: str, event_id: str = "", ts: int | None = None) -> bool:
    """官方机器人在房间群里收到一条发言：房间在进行中、不是房间指令，就存下来。返回是否存了。
    发言人按 openid 认角色（每人同期只有一个活跃角色）。"""
    from . import qqpool, roles
    text = (text or "").strip()
    if not text or _is_cmd(text):
        return False
    room = rooms.room_of_group(bot_id, group_openid)
    if not room:
        return False
    skip = qqpool.skip_users()
    if skip:
        with get_conn() as c:
            if any(r["qq"] in skip for r in c.execute("SELECT qq FROM person_qq WHERE member_openid=?", (member_openid,))):
                return False
    mem = rooms.members(room["id"])
    r = roles.find_role_for_sender(bot_id, group_openid, member_openid)       # 每人同期只有一个活跃角色
    who = {"role_id": r["id"], "name": r["name"]} if r else None
    from . import npc
    free = _free_line(room, mem, {who["role_id"]} if who else set(), text, npc.universal_by_openid(bot_id, member_openid))
    if free:
        return _save_free(room["id"], OFFICIAL + member_openid, free, ts, (OFFICIAL + event_id) if event_id else "")
    text = with_name(room, text, who["name"] if who and any(m["role_id"] == who["role_id"] for m in mem) else None, names_of(mem))
    text, rp = (text, None) if free is False else clean(text, names_of(mem))
    name = who["name"] if who else "群友" + member_openid[-4:]
    key = OFFICIAL + member_openid
    ts = int(ts or time.time())
    with get_conn() as c:
        _drop_near_duplicate(c, room["id"], key, text, ts)
        c.execute("INSERT INTO room_lines(room_id, ts, qq, role_id, name, text, is_rp, chars, msg_id) VALUES(?,?,?,?,?,?,?,?,?)",
                  (room["id"], ts, key, who["role_id"] if who else None, name, text,
                   int(bool(rp)), len(rp[1]) if rp else 0, (OFFICIAL + event_id) if event_id else ""))
    from . import specials
    specials.on_room_line(room["id"], who["role_id"] if who else None, name, text)      # 窃听器
    return True


DEDUP_WINDOW = 600        # 同一个人 10 分钟内的相似发言才算「撤回重发」（跟长日系统一致）
DEDUP_MIN_LEN = 8         # 太短的（「好」「嗯嗯」）重复是正常说话，不处理


def similar(a: str, b: str) -> float:
    """两段话有多像（0–1）：按相邻两个字一组，看重合的占多少（Jaccard，跟长日系统同一个算法）。"""
    ga, gb = {a[i:i + 2] for i in range(len(a) - 1)}, {b[i:i + 2] for i in range(len(b) - 1)}
    if not ga or not gb:
        return 1.0 if a == b else 0.0
    return len(ga & gb) / len(ga | gb)


def _drop_near_duplicate(c, room_id: int, qq: str, text: str, ts: int) -> None:
    """同一个人 10 分钟内发了和自己上一条差不多的话（发错重发、修改后再发）：算替换，删掉前一条，只留这一条，字数按新的算。
    只比正文，不算开头的名字：名字长、话短的时候，光名字一样就够 60% 了，会把上一句误删。
    相似度阈值是设置里的 room_redo_similarity（默认 60），0 = 不处理。"""
    pct = get_int("room_redo_similarity", 60)
    if pct <= 0:
        return
    prev = c.execute("SELECT id, name, text, ts FROM room_lines WHERE room_id=? AND qq=? ORDER BY id DESC LIMIT 1", (room_id, qq)).fetchone()
    if not prev or ts - prev["ts"] > DEDUP_WINDOW:
        return
    old, new = body_of(prev["name"], prev["text"]), body_of(prev["name"], text)
    if min(len(old), len(new)) >= DEDUP_MIN_LEN and similar(old, new) * 100 >= pct:
        c.execute("DELETE FROM room_lines WHERE id=?", (prev["id"],))


def recall(message_id: str, room_gid: str = "") -> int:
    """QQ 里有人撤回了一条消息：复盘里同步删掉。返回删了几条。"""
    if not message_id:
        return 0
    with get_conn() as c:
        return c.execute("DELETE FROM room_lines WHERE msg_id=?", (str(message_id),)).rowcount


def sender_of(message_id: str) -> str:
    """复盘里这条消息是哪个 QQ 发的（小号听到的才有）；没记过返回空串。"""
    with get_conn() as c:
        r = c.execute("SELECT qq FROM room_lines WHERE msg_id=? ORDER BY id DESC LIMIT 1", (str(message_id),)).fetchone()
    return r["qq"] if r and r["qq"].isdigit() else ""


def lines(room_id: int, after: int = 0) -> list:
    """after：只要编号比它大的（小手机房间页轮询用，别每次都读整场）。"""
    with get_conn() as c:
        return c.execute("SELECT * FROM room_lines WHERE room_id=? AND id>? ORDER BY ts, id", (room_id, after)).fetchall()      # 按时间：补录的旧消息插回原位


def _classify(room_id: int, text: str, speaker: str | None = None) -> tuple[str, int, int]:
    """按房间参与者名判断是不是戏文：返回 (要存的文字, is_rp, 戏文字数)。"""
    names = names_of(rooms.members(room_id))
    text = with_name(rooms.get(room_id), text, speaker, names)
    text, rp = clean(text, names)
    return (text, 1, len(rp[1])) if rp else (text, 0, 0)


def add_line(room_id: int, role_id: int | None, text: str, ts: int | None = None) -> tuple[bool, str]:
    """后台手动补一条发言（role_id 是参与者之一）。"""
    text = (text or "").strip()
    if not text:
        return False, "发言内容不能为空。"
    mem = {m["role_id"]: m["name"] for m in rooms.members(room_id)}
    if role_id not in mem:
        return False, "说话的人要是这个房间的参与者。"
    text, is_rp, chars = _classify(room_id, text, mem[role_id])
    with get_conn() as c:
        c.execute("INSERT INTO room_lines(room_id, ts, qq, role_id, name, text, is_rp, chars) VALUES(?,?,?,?,?,?,?,?)",
                  (room_id, ts or int(time.time()), "", role_id, mem[role_id], text, is_rp, chars))
    return True, "已添加。"


def edit_line(room_id: int, line_id: int, text: str, role_id: int | None = None, ts: int | None = None) -> tuple[bool, str]:
    """改一条发言的内容（可以同时改说话的人、时间）；戏文/闲聊和字数按新内容重新判断。"""
    text = (text or "").strip()
    if not text:
        return False, "发言内容不能为空，要删掉请用「删除」。"
    with get_conn() as c:
        old = c.execute("SELECT * FROM room_lines WHERE id=? AND room_id=?", (line_id, room_id)).fetchone()
    if not old:
        return False, "找不到这条发言。"
    mem = {m["role_id"]: m["name"] for m in rooms.members(room_id)}
    rid, name = old["role_id"], old["name"]
    if role_id is not None and role_id != rid:
        if role_id not in mem:
            return False, "说话的人要是这个房间的参与者。"
        rid, name = role_id, mem[role_id]
    free = _free(text) if old["free"] and rid is None else None       # 万能 NPC 的话改完还是按万能 NPC 认（名字也能跟着改）
    if free:
        name, text, chars = free
        is_rp = 1
    else:
        text, is_rp, chars = _classify(room_id, text, mem.get(rid))
    with get_conn() as c:
        c.execute("UPDATE room_lines SET text=?, role_id=?, name=?, ts=?, is_rp=?, chars=?, free=? WHERE id=?", (text, rid, name, ts or old["ts"], is_rp, chars, int(bool(free)), line_id))
    return True, "已修改。"


def mark_lines(room_id: int, ids, rp: bool, role_id: int | None = None) -> tuple[bool, str]:
    """后台勾选几条，一起改成戏文（rp=True）或闲聊。管理员说是戏文就是，不看名字格式、名字多长、哪种房间。
    role_id：这几条都算谁说的，不填 = 各自原来的人。改成戏文时去掉括号里的话；整句都在括号里的、不知道是谁说的、补录重复补进来的不改，在回话里说明。"""
    ids = {int(i) for i in ids}
    mem = {m["role_id"]: m["name"] for m in rooms.members(room_id)}
    if role_id is not None and role_id not in mem:
        return False, "说话的人要是这个房间的参与者。"
    everything = lines(room_id)
    picked = [x for x in everything if x["id"] in ids]
    if not picked:
        return False, "还没有勾选发言。"
    done, same, ooc, nobody, dup = 0, 0, 0, 0, 0
    said = {_free_key(body_of(x["name"], x["text"])) for x in everything if x["is_rp"]}
    with get_conn() as c:
        for ln in sorted(picked, key=lambda x: x["role_id"] is None):          # 平时记到的先改，补录补进来的后改，重复的才认得出来
            if not rp:
                done += c.execute("UPDATE room_lines SET is_rp=0, chars=0 WHERE id=? AND is_rp=1", (ln["id"],)).rowcount
                continue
            if ln["is_rp"] and (role_id is None or role_id == ln["role_id"]):
                same += 1
                continue
            rid = ln["role_id"] if role_id is None else role_id
            name = ln["name"] if rid == ln["role_id"] else mem[rid]
            text = ln["text"].strip()
            for head in {ln["name"], name, *mem.values()}:                      # 去掉开头的「名字：」
                if m := re.match(re.escape(head) + r"[ \t]*(?:[：:]|\n)\s*(.+)", text, re.S):
                    text = m[1]
                    break
            body = strip_ooc(re.sub(r"^[：:]\s*", "", text))
            if not body:
                ooc += 1
                continue
            if not ln["is_rp"] and ln["role_id"] is None and not ln["free"] and not ln["qq"] and not ln["msg_id"] and _free_key(body) in said:
                dup += 1
                continue
            if rid is None and not ln["free"]:
                nobody += 1
                continue
            said.add(_free_key(body))
            keep = rid is None and name == NARRATOR                             # 旁白存的时候不写名字
            c.execute("UPDATE room_lines SET text=?, role_id=?, name=?, is_rp=1, chars=?, free=? WHERE id=?",
                      (body if keep else f"{name}：{body}", rid, name, len(body), int(rid is None), ln["id"]))
            done += 1
    out = f"已把 {done} 条改成{'戏文，会出现在复盘里，字数也算上了' if rp else '闲聊，复盘里不再显示'}。" if done else "没有改动。"
    if same:
        out += f"有 {same} 条本来就是戏文。"
    if ooc:
        out += f"有 {ooc} 条整句都在括号里，算场外话，没有改；真要放进复盘，点「编辑」把括号去掉。"
    if nobody:
        out += f"有 {nobody} 条不知道是谁说的，没有改：再勾上它们，在「算谁说的」里选好人，然后再点一次。"
    if dup:
        out += f"有 {dup} 条是补录重复补进来的，复盘里已经有同样的话，没有改，可以删掉。"
    return bool(done), out


def delete_line(room_id: int, line_id: int) -> bool:
    with get_conn() as c:
        return c.execute("DELETE FROM room_lines WHERE id=? AND room_id=?", (line_id, room_id)).rowcount > 0


def stats(room_id: int) -> list[dict]:
    """每个说过话的人：戏文几条、几个字，闲聊几条。"""
    with get_conn() as c:
        rows = c.execute("SELECT name, SUM(is_rp) AS rp, SUM(chars) AS chars, SUM(1-is_rp) AS chat, MIN(ts) AS first, MAX(ts) AS last "
                         "FROM room_lines WHERE room_id=? GROUP BY name ORDER BY MIN(id)", (room_id,)).fetchall()
    return [dict(r) for r in rows]


def search(role: str = "", kind: str = "", status: str = "", q: str = "", limit: int = 200) -> list[dict]:
    """复盘列表：所有房间，可按参与者、类型、状态、发言里的关键词过滤。"""
    sql = ("SELECT r.*, (SELECT COUNT(*) FROM room_lines l WHERE l.room_id=r.id) AS n, "
           "(SELECT COALESCE(SUM(chars),0) FROM room_lines l WHERE l.room_id=r.id) AS chars FROM rooms r WHERE 1=1")
    args: list = []
    if kind:
        sql += " AND r.kind=?"; args.append(kind)
    if status:
        sql += " AND r.status=?"; args.append(status)
    if role:
        sql += " AND EXISTS (SELECT 1 FROM room_members m JOIN roles ro ON ro.id=m.role_id WHERE m.room_id=r.id AND ro.name=?)"; args.append(role)
    if q:
        sql += " AND EXISTS (SELECT 1 FROM room_lines l WHERE l.room_id=r.id AND l.text LIKE ?)"; args.append(f"%{q}%")
    sql += " ORDER BY r.id DESC LIMIT ?"
    args.append(limit)
    with get_conn() as c:
        out = [dict(r) for r in c.execute(sql, args)]
    for r in out:
        r["who"] = "、".join(m["name"] for m in rooms.members(r["id"]))
    return out


def export_body(kind: str, name: str, text: str, is_rp) -> str:
    """后台导出时这条留下什么，空串 = 不放。只放戏文，不带闲聊（作者 2026-12-24 定；闲聊在后台页面上看）。
    微信本来就不用写角色名，没写名字的也留着，只去掉括号里的。"""
    if is_rp:
        return body_of(name, text)
    return strip_ooc(text) if kind == "微信" else ""


def export_text(room_id: int) -> str:
    room = rooms.get(room_id)
    if not room:
        return ""
    from .overview import slot_text
    head = [f"R{room['id']} {room_kind(room)}　{slot_text(room)}", "参与者：" + "、".join(m["name"] for m in rooms.members(room_id)), ""]
    body = []
    for ln in lines(room_id):
        said = export_body(room["kind"], ln["name"], ln["text"], ln["is_rp"])
        if said:
            body.append(f"[{time.strftime('%H:%M', time.localtime(ln['ts']))}] {ln['name']}：{said}")
    return "\n".join(head + (body or ["这一场没有记到戏文。"]))


def review_header(room) -> list[str]:
    """自动、查询和长图共用。保持名字和地点各自只占一行。"""
    place = " ".join((room["place"] or "").split())
    title = f"{room_kind(room)}复盘" + (f" · {place}" if place else "")
    info = []
    if room["kind"] not in rooms.NO_TIMELINE:
        story = storycal.label_for_slot(room["day"], room["start_hm"])
        info.append(f"第 {room['day']} 天" + (f"（{story}）" if story else ""))
        info.append(hm_text(room["start_hm"], room["end_hm"]).replace("-", "–", 1))
    info.append(f"房间 R{room['id']}")
    rows = [title, "　".join(info)]
    for x in stats(room["id"]):
        if x["rp"]:
            name = " ".join(x["name"].split())
            rows.append(f"{name}　{x['chars'] or 0:,} 字")
    return rows


def review_text(room_id: int) -> str:
    """结束后自动发给参与者的复盘：只放戏文（闲聊不放），带每个人的戏文字数。没有戏文返回空串。"""
    room = rooms.get(room_id)
    rp = [x for x in lines(room_id) if x["is_rp"]]
    if not room or not rp:
        return ""
    from .textutil import ReviewText
    rows = review_header(room)
    speakers = []
    last = None
    for x in rp:
        name = x["name"]
        body = body_of(name, x["text"]).replace("\r\n", "\n").replace("\r", "\n")
        if not body.strip():
            continue
        rows.append("")
        if name and name != last:
            speakers.append(len(rows))
            rows.append(name)
        rows.extend(body.split("\n"))
        last = name
    return ReviewText("\n".join(rows), speakers, room_id)


def archive_all() -> list[dict]:
    """管理员手机用：所有房间（有发言的或进行中的），新的在前。"""
    with get_conn() as c:
        ids = [r["role_id"] for r in c.execute("SELECT DISTINCT role_id FROM room_members").fetchall()]
    seen, out = set(), []
    for rid in ids:
        for x in archive_for(rid):
            if x["id"] not in seen:
                seen.add(x["id"]); out.append(x)
    out.sort(key=lambda x: (x["ended_ts"] or x["created_ts"], x["id"]), reverse=True)
    return out


def archive_for(role_id: int) -> list[dict]:
    """手机「戏录」：我参与过的、有发言记录的房间（进行中的也算），新的在前。每项带戏文条数/字数和分组标题。"""
    with get_conn() as c:
        rs = c.execute("SELECT r.*, (SELECT COUNT(*) FROM room_lines l WHERE l.room_id=r.id AND l.is_rp=1) AS rp_n, "
                       "(SELECT COALESCE(SUM(l.chars),0) FROM room_lines l WHERE l.room_id=r.id AND l.is_rp=1) AS rp_chars, "
                       "(SELECT COUNT(*) FROM room_lines l WHERE l.room_id=r.id) AS all_n "
                       "FROM rooms r JOIN room_members m ON m.room_id=r.id WHERE m.role_id=? AND r.status!='cancelled' "
                       "ORDER BY COALESCE(r.ended_ts, r.created_ts) DESC, r.id DESC", (role_id,)).fetchall()
    out = []
    for r in rs:
        if not r["all_n"] and r["status"] != "open":
            continue
        d = dict(r)
        ts = r["ended_ts"] or r["created_ts"]
        d["group"] = "进行中" if r["status"] == "open" else (f"D{r['day']}" if r["day"] is not None else time.strftime("%m-%d", time.localtime(ts)))
        out.append(d)
    return out


def _phone_hint() -> str:
    from . import extensions
    return "，或在小手机「发现 → 戏录」里翻看" if extensions.is_enabled("phone") else ""


def receipt_text(room_id: int) -> str:
    """结束后发到个人群的统计回执（自动复盘关着时用）：每人戏文字数 + 怎么查看复盘。没有戏文返回空串。"""
    room = rooms.get(room_id)
    st = [x for x in stats(room_id) if x["rp"]]
    if not room or not st:
        return ""
    from .overview import slot_text
    return (f"📊 R{room['id']} {room_kind(room)}已经结束\n{slot_text(room)}\n"
            + "　".join(f"{x['name']} {x['rp']}条/{x['chars'] or 0}字" for x in st)
            + f"\n\n查看复盘 ➜ 发「复盘 R{room['id']}」，要长图发「复盘 R{room['id']} 图片」" + _phone_hint())


# ---------- 复盘：按天整理房间、短信、礼物 ----------

def _day_of(key: str) -> tuple[int, str]:
    """day_key（「S3D5.0」或一个日期）→ (排序用数字, 显示名)。季度里的天显示 D5，没有季度的按日期。"""
    m = re.match(r"S\d+D(-?\d+)\.", key or "")
    if m:
        return int(m[1]), f"D{m[1]}"
    return 10 ** 6, key or "未知"


def events(role: str = "", kind: str = "", q: str = "") -> list[dict]:
    """所有房间（连前置电话）、短信、礼物，按发生的先后排好，每条带第几天。role：只要这个人参与的；kind：room / sms / gift / msg（短信和礼物，不含房间）；q：内容里有这个词。
    房间另外带 nth（这一天开的第几个群，没用 QQ 群的是 0）、gid（群号，没填是空串）、gone（群已经从群池里删了）。"""
    out: list[dict] = []
    with get_conn() as c:
        if kind in ("", "room"):
            gids = {g["id"]: (g["real_gid"] or "").strip() for g in c.execute("SELECT id, real_gid FROM pool_groups")}
            nth: dict[str, int] = {}                                       # 每天开到第几个群了。先数再筛：只看某个人时，编号还是全部人里的第几个
            for r in c.execute("SELECT * FROM rooms WHERE status!='cancelled' ORDER BY created_ts, id"):
                num, label = _day_of(r["dkey"])
                if r["day"] is not None:                                   # 约好的是第几天，就算在第几天
                    num, label = r["day"], f"D{r['day']}"
                if r["pool_id"]:
                    nth[label] = nth.get(label, 0) + 1
                who = [m["name"] for m in rooms.members(r["id"])]
                if role and role not in who:
                    continue
                ls = lines(r["id"])
                if q and not any(q in x["text"] for x in ls) and q not in "".join(who) + (r["place"] or ""):
                    continue
                out.append({"type": "room", "nth": nth[label] if r["pool_id"] else 0, "gid": gids.get(r["pool_id"], ""),
                            "gone": bool(r["pool_id"]) and r["pool_id"] not in gids,       # 群已经从池里删掉，查不到群号了
                            "ts": r["created_ts"], "day": num, "day_label": label, "id": r["id"], "kind": r["sub"] or r["kind"],
                            "story": ("" if r["kind"] in rooms.NO_TIMELINE else storycal.label_for_slot(num, r["start_hm"])),
                            "who": who, "slot": ("" if r["kind"] in rooms.NO_TIMELINE else f"{hm_text(r['start_hm'], r['end_hm'])}" + (f" @{r['place']}" if r["place"] else "")),
                            "status": r["status"], "lines": ls, "n": sum(1 for x in ls if x["is_rp"]), "chat": sum(1 for x in ls if not x["is_rp"]), "chars": sum(x["chars"] for x in ls)})
        if kind in ("", "room"):
            from . import precall
            for r in precall.review_rooms():
                if role and role not in r["members"]:
                    continue
                if q and not any(q in x["text"] for x in r["lines"]) and q not in "".join(r["members"]):
                    continue
                out.append({"type": "room", "pre": r["id"] - precall.REVIEW_BASE, "nth": 0, "gid": "", "gone": False, "ts": r["created_ts"], "day": r["day_num"], "day_label": r["day_label"],
                            "id": r["id"], "kind": r["kind"], "story": "", "who": r["members"], "slot": "", "status": "ended" if r["hung_up"] else "open",
                            "lines": [{**x, "is_rp": 1} for x in r["lines"]], "n": len(r["lines"]), "chat": 0, "chars": sum(x["chars"] for x in r["lines"])})
        if kind in ("", "sms", "gift", "msg"):
            sql = ("SELECT m.*, f.name AS fn, t.name AS tn FROM messages m JOIN roles f ON f.id=m.from_role_id JOIN roles t ON t.id=m.to_role_id "
                   "WHERE m.error!='已撤回'")
            args: list = []
            if kind in ("sms", "gift"):
                sql += " AND m.kind=?"; args.append(kind)
            for m in c.execute(sql + " ORDER BY m.id", args):
                if role and role not in (m["fn"], m["tn"]):
                    continue
                if q and q not in (m["content"] or "") + (m["title"] or ""):
                    continue
                num, label = _day_of(m["day"])
                out.append({"type": m["kind"], "ts": m["created_ts"], "day": num, "day_label": label, "id": m["id"],
                            "story": storycal.label_for_ts(num, m["created_ts"]),
                            "frm": m["sign"] or m["fn"], "to": m["tn"], "title": m["title"], "content": m["content"], "status": m["status"], "sub": m["sub"]})
    out.sort(key=lambda e: (e["day"], e["ts"]))
    return out


def day_summary(evts: list[dict]) -> list[dict]:
    """按天汇总：[{label, num, room, sms, gift, total}]，第几天从小到大。"""
    days: dict[tuple[int, str], dict] = {}
    for e in evts:
        d = days.setdefault((e["day"], e["day_label"]), {"num": e["day"], "label": e["day_label"], "room": 0, "sms": 0, "gift": 0})
        d[e["type"]] += 1
    out = sorted(days.values(), key=lambda d: d["num"])
    for d in out:
        d["total"] = d["room"] + d["sms"] + d["gift"]
    return out


# ---------- 补录（只由官方机器人做）：漏记的发言，事后回复合并转发补回来 ----------

def _norm(text: str) -> str:
    return re.sub(r"\s+", "", text or "")


def _free_key(text: str) -> str:
    return re.sub(r"[\s：:]+", "", text or "")


# ---------- 官方机器人群里的补录：回复合并转发时，QQ 把被引用的聊天记录作为文字带过来（没有时间、没有 QQ 号） ----------

_QUOTE_ITEM = re.compile(r"---\s*第\s*\d+\s*条\s*---(.*?)(?=---\s*第\s*\d+\s*条\s*---|===\s*消息|\Z)", re.S)
_QUOTE_FIELD = re.compile(r"\[(消息内容|发送者)\]\s?(.*?)(?=\n\s*\[(?:消息内容|发送者|消息类型|关联消息)\]|\Z)", re.S)


def parse_quoted_forward(text: str) -> list[dict]:
    """「--- 第1条 --- [消息内容] … [发送者] …」这种文字 → [{nickname, text}]（按原来的顺序）。"""
    out = []
    for block in _QUOTE_ITEM.findall(text or ""):
        fields = {k: re.sub(r"\n\s+", "\n", v).strip() for k, v in _QUOTE_FIELD.findall(block)}
        if fields.get("消息内容"):
            out.append({"nickname": fields.get("发送者", ""), "text": fields["消息内容"]})
    return out


def _guess_speakers(room_id: int, items: list[dict], names: dict, everything: bool = False) -> dict[str, str]:
    """转发里的 QQ 昵称 → 角色名：同一个昵称的别的话在这一场里已经存成某个角色的戏文，就认出是 TA。
    两个角色都说过的话（「嗯」）不拿来认；一个昵称对上了两个角色就不认。
    everything：没写冒号的也拿来认（微信）。"""
    said: dict[str, set] = {}
    for ln in lines(room_id):
        if ln["is_rp"] and not ln["free"] and ln["name"]:
            said.setdefault(_free_key(body_of(ln["name"], ln["text"])), set()).add(ln["name"])
    now = set(names.values())
    out: dict[str, set] = {}
    for it in items:
        nick, t = it.get("nickname", ""), it.get("text") or ""
        who = said.get(_free_key(strip_ooc(plain(t))), ()) if nick and (_COLON.match(t) or everything) else ()
        if len(who) == 1:
            out.setdefault(nick, set()).update(who)
    return {k: n for k, v in out.items() if len(v) == 1 and (n := next(iter(v))) in now}


def backfill_quoted(room_id: int, items: list[dict], now: int | None = None) -> dict:
    """没有时间戳的补录：内容和复盘里已有的一样就跳过（拿到的是 QQ 昵称，和存的角色名对不上，所以只比内容）；
    缺的按转发里的顺序插：夹在前后两条「已有的」之间平均分时间；前面没有已有的就排在第一条已有的前面，
    一条都对不上就均匀摆在房间开始到结束的时间段里。戏文开头写了参与者名字的，记在那个角色名下。返回 {added, skipped, empty, chat}；
    chat = 这次转发的里面，有几条在这一场存的是闲聊（没写名字、认不出是谁说的），复盘里看不到。整句都在括号里的本来就是闲聊，不算。"""
    room = rooms.get(room_id)
    if not room:
        return {"added": 0, "skipped": 0, "empty": 0, "chat": 0}
    mem = rooms.members(room_id)
    names = names_of(mem)
    role_of = {m["name"]: m["role_id"] for m in mem}
    have, have_free = {}, {}
    whole = room["kind"] in ALL_KINDS
    rp_keys = set()                            # 存成戏文的那些（have 里不在这里面的就是闲聊）
    for ln in lines(room_id):
        if ln["is_rp"]:
            body = body_of(ln["name"], ln["text"])
            rp_keys |= {_norm(ln["text"]), _norm("：" + body)}
            if whole:                          # 微信：转发里可能连冒号都没有
                rp_keys.add(_norm(body))
                have.setdefault(_norm(body), ln["ts"])
        if ln["free"]:                         # 万能 NPC 的话存的时候去掉了括号、名字后面换成了换行：两种写法都对得上
            have_free.setdefault(_free_key(ln["text"]), ln["ts"])
        have.setdefault(_norm(ln["text"]), ln["ts"])
        if (whole or room["kind"] in COLON_KINDS) and ln["is_rp"]:      # 电话里只写冒号的，存的时候补了名字；转发里没有名字，按正文对
            have.setdefault(_norm("：" + body_of(ln["name"], ln["text"])), ln["ts"])
    speakers = _guess_speakers(room_id, items, names, whole) if whole or room["kind"] in COLON_KINDS else {}
    for it in items:                           # 跟平时记的一样：戏文去掉场外话、首行换成本名，这样才对得上已经存的
        raw, nick = (it.get("text") or "").strip(), it.get("nickname", "")
        m = _COLON.match(raw)
        stored = _norm("：" + strip_ooc(m[1]) if m else strip_ooc(raw)) in rp_keys
        raw = raw if stored else with_name(room, raw, names.get(nick) or speakers.get(nick), names)      # 已经存成戏文的按正文对得上，不用猜是谁
        it["text"] = clean(raw, names)[0]
        if _norm(it["text"]) not in have and (ts := have_free.get(_free_key(strip_ooc(_IMG_TAG.sub("", raw))))) is not None:
            have[_norm(it["text"])] = ts
            rp_keys.add(_norm(it["text"]))
    now = int(now or time.time())
    seq = []                                   # [(item, 已有的时间 或 None)]
    empty = chat = 0
    for it in items:
        t = (it.get("text") or "").strip()
        if not t:
            empty += 1
            continue
        m = _COLON.match(t)
        k = _norm("：" + strip_ooc(m[1]) if m else t)
        seq.append((it, have.get(k)))
        if k in have and k not in rp_keys and strip_ooc(t):
            chat += 1
    known = [i for i, (_, ts) in enumerate(seq) if ts is not None]
    added = 0
    with get_conn() as c:
        for i, (it, ts) in enumerate(seq):
            if ts is not None:
                continue
            prev = max((k for k in known if k < i), default=None)
            nxt = min((k for k in known if k > i), default=None)
            if prev is not None and nxt is not None:
                a, b = seq[prev][1], seq[nxt][1]
                when = a + (b - a) * (i - prev) // max(nxt - prev, 1)
            elif nxt is not None:
                when = seq[nxt][1] - (nxt - i)
            elif prev is not None:
                when = seq[prev][1] + (i - prev)
            else:                              # 一条都对不上：均匀摆在房间开始到结束（还没结束就到现在）之间
                start = int(room["created_ts"])
                stop = int(room["ended_ts"] or now) if "ended_ts" in room.keys() else now
                when = start + (max(stop - start, len(seq)) * (i + 1)) // (len(seq) + 1)
            text = it["text"].strip()
            rp = parse_rp(text, names)
            who = role_of.get(rp[0]) if rp else role_of.get(it.get("nickname", ""))
            c.execute("INSERT INTO room_lines(room_id, ts, qq, role_id, name, text, is_rp, chars, msg_id) VALUES(?,?,?,?,?,?,?,?,?)",
                      (room_id, int(when), "", who, (rp[0] if rp else None) or it.get("nickname") or "?", text,
                       int(bool(rp)), len(rp[1]) if rp else 0, ""))
            have[_norm(text)] = int(when)
            added += 1
            chat += int(not rp and bool(strip_ooc(text)))
    return {"added": added, "skipped": len(seq) - added, "empty": empty, "chat": chat}
