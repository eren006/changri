"""玩家打错指令时猜一下 TA 想发什么（作者 2026-12-26 定）：「/约回 乙」→「你是不是想发「约会」？」。

以前打错的指令一声不吭，玩家分不清是打错了还是机器人坏了。只在玩家自己的个人群里、只对「/」「.」「。」开头的说（plugins/cmdhint.py），别的群照旧不出声。
怎么猜：先看有没有很像的指令（difflib），再看话里有没有「约」「短信」这样的关键字；猜不出来就只教 TA 发「帮助」和「找管理员」。
"""
from __future__ import annotations

import difflib

from .terms import tr

# 玩家会用的指令。第二项：只写这几个字、直接发出去也没关系（看东西的）
COMMANDS: dict[str, bool] = {
    "帮助": True, "格式": True, "我的": True, "时间线": True, "全部时间线": True, "我的待回": True, "我的数量": True, "好友列表": True, "查看皮相墙": True,
    "查看公知": True, "查看关系线": True, "看心愿": True, "查看帖子": True, "背包": True, "商城": True, "小手机": True, "我的礼物": True, "换绑码": False,
    "约会": False, "电话": False, "微信": False, "踩点": False, "短信": False, "送礼": False, "撤回": False, "拉线": False, "确认关系线": False, "提交公知": False, "提交二表": False,
    "修改时间线": False, "同意时间线": False, "拒绝约会": False, "结束约会": False, "申请加入": False, "加入请求": True, "复盘": True, "去玩": True,
    "挂心愿": False, "摘心愿": False, "撤心愿": False, "发送心动信": False, "我的心动信": True, "发帖": False, "点歌": False, "漂流瓶": False, "提醒": False, "抽卡": False,
    "改资料": True, "修改名字": False, "修改性别": False, "修改年龄": False, "修改皮相": False, "修改签名": False, "修改简称": False, "绑定QQ": False, "创建新角色": False, "找管理员": False, "双选": True,
}
KEYWORDS = [("菜单", "帮助"), ("指令", "帮助"), ("功能", "帮助"), ("help", "帮助"), ("怎么用", "帮助"), ("管理", "找管理员"), ("手机", "小手机"), ("待回", "我的待回"),
            ("改时间", "修改时间线"), ("改名", "修改名字"), ("资料", "改资料"), ("短信", "短信"), ("消息", "短信"), ("心动", "发送心动信"), ("心愿", "看心愿"), ("礼", "送礼"), ("电话", "电话"),
            ("关系", "查看关系线"), ("公知", "查看公知"), ("帖", "查看帖子"), ("商", "商城"), ("包", "背包"), ("时间", "时间线"), ("安排", "时间线"),
            ("好友", "好友列表"), ("有谁", "好友列表"), ("约", "约会"), ("角色", "我的"), ("格式", "格式"), ("玩", "去玩")]
CLOSE, LOOSE = 0.6, 0.5


def split(text: str) -> tuple[str, str] | None:
    """「/约回 乙 1400」→（「约回」,「乙 1400」）。不是带前缀的指令返回 None；「。。。」「/ /」这类只有符号的也不算。单独一个「/」算（指令词是空的）。"""
    t = (text or "").strip()
    if t == "/":
        return "", ""
    if t[:1] not in ("/", ".", "。"):
        return None
    body = t[1:].strip()
    if not body or not body[0].isalnum():
        return None
    p = body.split(None, 1)
    return p[0], p[1] if len(p) > 1 else ""


def guess(word: str, usable) -> str:
    """最可能想发的指令，猜不出来是空串。usable(指令)：这条现在能不能用（功能关着的不要猜出来）。"""
    w = (word or "").strip().lower()
    if not w:
        return ""
    names = [c for c in COMMANDS if usable(c)]
    score = {c: max(difflib.SequenceMatcher(None, w, x.lower()).ratio() for x in {c, tr(c)}) for c in names}
    best = max(names, key=lambda c: score[c], default="")
    if best and score[best] >= CLOSE:
        return best
    hit = next((c for k, c in KEYWORDS if k in w and c in names), "")
    return hit or (best if best and score[best] >= LOOSE else "")


def reply(word: str, rest: str, usable) -> tuple[str, list[tuple[str, str, bool]], str]:
    """→ (正文, [(按钮上的字, 指令, 点了是不是直接发出)], 发不了按钮时的正文)。"""
    shown = word if len(word) <= 12 else word[:12] + "…"
    cmd = guess(word, usable)
    btns: list[tuple[str, str, bool]] = []
    head = f"没看懂「{shown}」。" if word else "只收到一个「/」，后面要接上想做的事。"
    line = plain = ""
    if cmd:
        full = f"{tr(cmd)} {rest}".strip()
        now = COMMANDS[cmd] and not rest
        line = f"你是不是想发「{tr(cmd)}」？" + ("" if now else "点下面的按钮会帮你填好，看一眼再发。")
        plain = f"你是不是想发「{full}」？"
        btns.append((tr(cmd), full if now else full + " ", now))
    more = "都不是的话，" if cmd else ""
    if cmd != "帮助":
        btns.append(("帮助", "帮助", True))
    if cmd != "找管理员":
        btns.append(("找管理员", "找管理员 ", False))
    tail = f"{more}发「帮助」看能做什么，或者发「找管理员 想说的话」。"
    return "\n".join(x for x in (head + line, "" if cmd else tail) if x), btns, "\n".join(x for x in (head + plain, tail) if x)
