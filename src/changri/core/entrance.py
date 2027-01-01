"""出场：抽一个出场顺序，在戏群里按顺序依次出场。轮到的人交一段出场文字，交了就发到戏群并轮到下一位；
没交的人会卡住，管理员可以「跳过」（挪到队尾）、替他交、或者让他这次不出场。已经提前交好的文字，轮到时自动发出。
管理员随时能「结束出场」：进度和交好的文字都留着，再「开始出场」就从停下的那位接着来。

entrance.done：0 还没出场，1 已出场，2 这次不出场（管理员移出的，能加回来）。

戏群：管理员在目标群里发「设为戏群」，记成「机器人ID|群openid」（和公告群一样，openid 每个机器人各一套）。
轮到谁，就在谁的个人群提醒（并 @ 本人）；本人在个人群里「提交出场 角色名 内容」，或直接在戏群发「角色名 内容」，都会发到戏群。
出场可以带图：提交时把图片和文字一起发，图片存在数据库里，轮到时先发「名字 空行 正文」，再发图片。
"""
import asyncio
import logging
import random
import time

from . import season
from .botconf import configured_bot_ids
from .buttons import Btn
from .db import get_config, get_conn, set_config
from . import extra_accounts
from .roles import list_groups, shared_label

log = logging.getLogger(__name__)

TEXT_MAX = 1500
IMG_MAX = 3
OUT = 2            # entrance.done 的取值：这次不出场

_locks: dict = {}  # 机器人 → 锁：群里和后台可能同时往后推，不锁会把同一个人发两遍


def get_stage() -> tuple[str, str] | None:
    raw = get_config("stage_group", "")
    if not raw:
        return None
    if "|" in raw:
        a, b = raw.split("|", 1)
        return a, b
    ids = configured_bot_ids()
    return (ids[0], raw) if ids else None


def set_stage(bot_id: str, group_openid: str) -> None:
    from . import announce
    announce._set(announce.STAGE, bot_id, group_openid)


def active() -> bool:
    return get_config("entrance_active", "0") == "1"


def queue() -> list:
    with get_conn() as conn:
        return conn.execute("SELECT e.*, r.name AS name, r.member_openid AS member, (SELECT COUNT(*) FROM entrance_images i WHERE i.role_id=e.role_id) AS n_img "
                            "FROM entrance e JOIN roles r ON r.id=e.role_id ORDER BY e.pos").fetchall()


def current():
    return next((r for r in queue() if not r["done"]), None)


def state() -> str:
    """none 还没抽顺序；ready 抽好了没开始；on 进行中；paused 中途结束了（还有人没出）；done 都出完了。"""
    q = queue()
    if not q:
        return "none"
    if not any(not r["done"] for r in q):
        return "done"
    if active():
        return "on"
    return "paused" if any(r["done"] == 1 for r in q) else "ready"


def find(name: str):
    return next((r for r in queue() if r["name"] == name.strip()), None)


def has_content(row) -> bool:
    return bool(row["text"] or row["n_img"])


def roster() -> list:
    npcs = set(season.npc_names())
    with get_conn() as conn:
        return [r for r in conn.execute("SELECT id, name FROM roles ORDER BY id") if r["name"] not in npcs]


def draw() -> list:
    rows = roster()
    random.shuffle(rows)
    with get_conn() as conn:
        conn.execute("DELETE FROM entrance_images")
        conn.execute("DELETE FROM entrance")
        for i, r in enumerate(rows):
            conn.execute("INSERT INTO entrance(role_id, pos) VALUES(?,?)", (r["id"], i))
    set_config("entrance_active", "0")
    return rows


def start() -> tuple[bool, str]:
    if not get_stage():
        from . import seasonstaff
        return False, f"还没有戏群：管理员在戏群里发「设为戏群{seasonstaff.suffix()}」。"
    if not queue():
        return False, "还没有出场顺序，先发「抽取出场顺序」。"
    c = current()
    if not c:
        return False, "这份顺序里的人都已经出完了。想再来一场，先发「抽取出场顺序」。"
    if active():
        if has_content(c):                    # 上次没发出去（机器人掉线之类）卡在这位：再开始一次就是重试
            return True, f"✅ 再发一次「{c['name']}」的出场。"
        return False, f"出场已经在进行中（轮到「{c['name']}」）。可以等他，或者「跳过出场」「结束出场」。"
    resumed = state() == "paused"
    set_config("entrance_active", "1")
    return True, f"✅ 接着上次的出场，从「{c['name']}」继续。" if resumed else "✅ 出场开始！"


def end() -> tuple[bool, str]:
    """中途结束：不再往后推、不再提醒。进度和交好的文字都不动，「开始出场」能接着来。"""
    if not active():
        return False, "现在没有正在进行的出场。"
    left = [r["name"] for r in queue() if not r["done"]]
    set_config("entrance_active", "0")
    if not left:
        return True, "✅ 出场已结束。"
    return True, f"✅ 出场已结束，不会再提醒任何人。还有 {len(left)} 位没出场：{'、'.join(left)}。\n想接着来，再发「开始出场」，会从「{left[0]}」继续。"


def submit(role_id: int, text: str, images: list[bytes] | None = None) -> tuple[bool, str]:
    text = text.strip()
    images = (images or [])[:IMG_MAX]
    if not text and not images:
        return False, "出场内容不能是空的。"
    if len(text) > TEXT_MAX:
        return False, f"出场内容太长了（{len(text)} 字，最多 {TEXT_MAX} 字）。"
    with get_conn() as conn:
        row = conn.execute("SELECT done FROM entrance WHERE role_id=?", (role_id,)).fetchone()
        if not row:
            return False, "出场顺序里没有你的角色（可能是 NPC，或顺序抽取后才创建的）。"
        if row["done"] == OUT:
            return False, "管理员把你移出了这次的出场。想出场的话，请管理员发「加回出场顺序 你的角色名」。"
        if row["done"]:
            return False, "你已经出过场了。"
        conn.execute("UPDATE entrance SET text=?, ts=? WHERE role_id=?", (text, int(time.time()), role_id))
        conn.execute("DELETE FROM entrance_images WHERE role_id=?", (role_id,))      # 重新提交就整份覆盖
        for img in images:
            conn.execute("INSERT INTO entrance_images(role_id, data) VALUES(?,?)", (role_id, img))
    if state() == "paused":
        return True, "✅ 出场内容已存好。出场现在停着，管理员再开始以后，轮到你时会自动发到戏群。"
    pre = not active() or (current() and current()["role_id"] != role_id)
    return True, ("✅ 出场内容已预存，轮到你时会自动发到戏群。开始前可以重复提交，后面的覆盖前面的。" if pre else "✅ 已提交，马上发到戏群。")


def submit_for(raw: str, images: list[bytes] | None = None) -> tuple[bool, str]:
    """管理员替人交：「角色名 内容」。名字按最长的先对，免得「阿林」抢了「阿林娜」的。"""
    for r in sorted(queue(), key=lambda x: -len(x["name"])):
        text = split_name_text(raw, r["name"])
        if text is not None:
            return submit_as(r, text, images)
    return False, "没找到这个角色，或者他不在出场顺序里。\n正确格式：提交出场 角色名 内容（可以带图片）"


def submit_as(row, text: str, images: list[bytes] | None = None) -> tuple[bool, str]:
    name = row["name"]
    if row["done"] == OUT:
        return False, f"「{name}」已经移出这次的出场了。先发「加回出场顺序 {name}」，再替他交。"
    if row["done"]:
        return False, f"「{name}」已经出过场了。"
    ok, msg = submit(row["role_id"], text, images)
    if not ok:
        return False, msg
    c = current()
    now = active() and c and c["role_id"] == row["role_id"]
    return True, (f"✅ 已替「{name}」交好出场内容，" + ("马上发到戏群。" if now else "轮到他时会自动发到戏群。")
                  + ("他之前交的那份换掉了。" if has_content(row) else ""))


def remove(name: str = "", role_id: int | None = None) -> tuple[bool, str, bool]:
    """这次不出场。不写名字就是当前轮到的人。返回 (成没成, 说明, 要不要往后推)。交好的内容留着，加回来还在。"""
    c = current() if active() else None
    if role_id is not None:
        r = next((x for x in queue() if x["role_id"] == role_id), None)
    else:
        r = find(name) if name.strip() else c
    if not r:
        return False, (f"出场顺序里没有「{name.strip()}」。" if name.strip() else "要写清楚是谁：移出出场顺序 角色名"), False
    if r["done"]:
        return False, f"「{r['name']}」" + ("本来就不在这次的出场里了。" if r["done"] == OUT else "已经出过场了。"), False
    with get_conn() as conn:
        conn.execute("UPDATE entrance SET done=? WHERE role_id=?", (OUT, r["role_id"]))
    return True, f"✅「{r['name']}」这次不出场了，不会再轮到他。想让他回来，发「加回出场顺序 {r['name']}」。", bool(c and c["role_id"] == r["role_id"])


def add(name: str = "", role_id: int | None = None) -> tuple[bool, str]:
    """加回来，排在最后；抽完顺序才建的角色也能这样加进来。"""
    name = name.strip()
    q = queue()
    if not q:
        return False, "还没有出场顺序，先发「抽取出场顺序」。"
    r = next((x for x in roster() if (x["id"] == role_id if role_id is not None else x["name"] == name)), None)
    if not r:
        return False, f"没有找到「{name}」这个玩家角色（NPC 不参加出场）。" if name else "要写清楚是谁：加回出场顺序 角色名"
    old = next((x for x in q if x["role_id"] == r["id"]), None)
    if old and old["done"] != OUT:
        return False, f"「{r['name']}」" + ("已经出过场了。" if old["done"] else "已经在出场顺序里了。")
    pos = max(x["pos"] for x in q) + 1
    with get_conn() as conn:
        conn.execute("INSERT INTO entrance(role_id, pos) VALUES(?,?) ON CONFLICT(role_id) DO UPDATE SET pos=excluded.pos, done=0", (r["id"], pos))
    return True, f"✅「{r['name']}」已加进出场顺序，排在最后。" + ("" if active() else "发「开始出场」就会继续。")


def mark_posted(role_id: int) -> bool:
    """玩家自己已经在戏群里发了出场：记为已出场，不用机器人再发一遍；之前预存的内容作废。"""
    with get_conn() as conn:
        n = conn.execute("UPDATE entrance SET done=1, text='' WHERE role_id=? AND done=0", (role_id,)).rowcount
        conn.execute("DELETE FROM entrance_images WHERE role_id=?", (role_id,))
    return n > 0


def skip(role_id: int | None = None) -> tuple[bool, str]:
    """role_id：后台页面上点的是谁；点的时候已经轮到别人了就不动。"""
    if not active():
        return False, "出场流程没在进行中。"
    c = current()
    if not c:
        return False, "已经全部出完了。"
    if role_id is not None and c["role_id"] != role_id:
        return False, f"现在已经轮到「{c['name']}」了，没有动。"
    if sum(1 for r in queue() if not r["done"]) == 1:
        return False, f"只剩「{c['name']}」一位了，挪到最后也还是他。可以「提交出场 {c['name']} 内容」替他交，「移出出场顺序 {c['name']}」让他这次不出场，或者「结束出场」。"
    with get_conn() as conn:
        last = conn.execute("SELECT MAX(pos) FROM entrance").fetchone()[0]
        conn.execute("UPDATE entrance SET pos=? WHERE role_id=?", (last + 1, c["role_id"]))
    return True, f"⏭️ 已跳过「{c['name']}」，排到队尾（之后补交仍会被念出）。"


async def advance_safe(send, announce_current: bool = False, send_image=None) -> str:
    """advance，出错不往外抛：返回空串是顺利，否则是给管理员看的话。"""
    try:
        await advance(send, announce_current, send_image)
        return ""
    except Exception as e:  # noqa: BLE001
        log.warning("[出场] 发到戏群失败：%s", e)
        return "⚠️ 没能发到戏群：机器人可能掉线了，或者戏群没允许机器人主动说话。内容都还在，没有丢。检查好以后再发一次「开始出场」（或在后台「季度与出场」点「再发一次」）就会接着发。"


async def advance(send, announce_current: bool = False, send_image=None) -> None:
    from .seasonwork import key as workspace_key
    async with _locks.setdefault(workspace_key(), asyncio.Lock()):
        await _advance(send, announce_current, send_image)


async def _advance(send, announce_current: bool, send_image) -> None:
    """从当前位往后推：已经交了的连续发出，遇到没交的就停下提醒。send(bot_id, gid, text)，send_image(bot_id, gid, bytes)。"""
    stage = get_stage()
    if not (stage and active()):
        return
    while active():               # 发到一半管理员点了结束，发完手上这位就停
        c = current()
        if not c:
            set_config("entrance_active", "0")
            await send(*stage, "出场已全部完成！")
            return
        if not (c["text"] or c["n_img"]):
            if announce_current:
                text = f"轮到你出场啦！直接在这个群里发「提交出场 {c['name']} 你的出场内容」，会马上发到戏群；你自己去戏群发「{c['name']} 你的出场内容」也行（那样机器人不会再重发）。可以带图片。"
                ok, info = await notify_at(c["role_id"], c["name"], text, send, [Btn("提交出场", f"提交出场 {c['name']} ", enter=False)])          # 提醒发到本人的个人群，并 @ 本人
                if not ok:
                    log.info("[出场] 没通知到 %s 的个人群：%s", c["name"], info)      # 原话只进日志
                    # 个人群发不出去，退回戏群提醒，免得卡住没人知道
                    await send(*stage, f"轮到【{c['name']}】出场啦，但没能通知到 TA 的个人群。管理员可以「跳过出场」，或者「提交出场 {c['name']} 内容」替 TA 交。")
            return
        await send(*stage, f"{c['name']}\n\n{c['text']}" if c["text"] else c["name"])
        if c["n_img"] and send_image:
            with get_conn() as conn:
                imgs = [r["data"] for r in conn.execute("SELECT data FROM entrance_images WHERE role_id=? ORDER BY id", (c["role_id"],))]
            for data in imgs:
                try:
                    await send_image(*stage, data)
                except Exception as e:  # noqa: BLE001
                    log.info("[出场] %s 的图片没发出去：%s", c["name"], e)   # 原话只进日志，戏群里所有人都看得到
                    await send(*stage, f"（{c['name']} 的一张图片没发出去，可能是图太大或者 QQ 暂时不收。可以把图直接发到戏群。）")
        with get_conn() as conn:
            conn.execute("UPDATE entrance SET done=1 WHERE role_id=?", (c["role_id"],))
            conn.execute("DELETE FROM entrance_images WHERE role_id=?", (c["role_id"],))
        announce_current = True        # 发完一位，下一位没交就要提醒


async def notify_at(role_id: int, name: str, text: str, send, buttons=None) -> tuple[bool, str]:
    """通知角色本人：发到个人群；开头 @ 本人（有 member_openid 才 @）。返回 (是否送达, 说明)。
    buttons：下面挂的按钮，只有支持按钮的 send 才带（同 messaging.push_to_role_ex）。"""
    errs = []
    for g in sorted(list_groups(role_id), key=lambda r: r["kind"] != "main"):
        if not g["group_openid"]:
            continue
        who = extra_accounts.at_openid(role_id, g["bot_id"], g["member_openid"])        # 默认 @ 主号，后台可改成 @ 额外账号
        label = shared_label(g)                    # 几个 NPC 共用这个群：开头写清是给哪一个的
        body = f"{label}\n{text}" if label else text
        body = ("{{AT:%s:%s}}" % (who, name.replace("}", "")) + body) if who else body
        try:
            if buttons and getattr(send, "buttons_ok", False):
                await send(g["bot_id"], g["group_openid"], body, buttons)
            else:
                await send(g["bot_id"], g["group_openid"], body)
            return True, "个人群"
        except Exception as e:  # noqa: BLE001
            errs.append(str(e)[:60])
    return False, "；".join(errs) or "没有可用的群"


def status_text() -> str:
    q = queue()
    if not q:
        return "还没有出场顺序。"
    cur, st = current(), state()
    left = sum(1 for r in q if not r["done"])
    if st == "on":
        i = [r["role_id"] for r in q].index(cur["role_id"]) + 1
        head = f"出场状态：进行中（第 {i}/{len(q)} 位）\n⏳ 当前轮到：{cur['name']}" + ("" if has_content(cur) else "（还没提交）")
    else:
        head = "出场状态：" + {"done": "已全部完成", "paused": f"中途结束了，还有 {left} 位没出场（发「开始出场」接着来）",
                           "ready": f"尚未开始（共 {len(q)} 人，发「开始出场」启动）"}[st]
    lines = []
    for r in q:
        if r["done"] == OUT:
            lines.append(f"➖ {r['name']}（这次不出场）")
        elif r["done"]:
            lines.append(f"✅ {r['name']}（已出场）")
        elif cur and r["role_id"] == cur["role_id"] and active():
            lines.append(f"⏳ {r['name']}（当前轮到，{'已提交，即将发出' if (r['text'] or r['n_img']) else '还没提交'}）")
        else:
            lines.append(f"📝 {r['name']}（已提前提交）" if (r["text"] or r["n_img"]) else f"⬜ {r['name']}（还没提交）")
    return head + "\n\n" + "\n".join(lines)


def split_name_text(raw: str, role_name: str) -> str | None:
    """「角色名 内容」「角色名\\n内容」「角色名：内容」→ 内容；只有角色名（可能带图）返回 ""；开头不是该角色名返回 None。"""
    raw = raw.strip()
    if not raw.startswith(role_name):
        return None
    rest = raw[len(role_name):]
    if rest and rest[0] not in " \n\t:：":
        return None
    return rest.lstrip(" \t:：").strip()
