"""「格式」菜单：每个指令一份可以复制的写法模板。只列出现在开着的功能，关掉的功能不出现、也不给模板。

发「格式」= 菜单（有按钮权限时是一排按钮，点一下就拿到那份模板）；发「格式短信」「格式心动信」……直接拿模板。
加一个：往 ENTRIES 里加一行 (名字, 开没开, 模板)。开没开是个函数，每次发「格式」时现查，后台改了开关不用重启这里。
"""
from __future__ import annotations

from typing import Callable

from . import forms
from changri.core.terms import base_of, custom, tr


def _ext(fid: str) -> Callable[[], bool]:
    def on() -> bool:
        from . import extensions
        return extensions.is_enabled(fid)
    return on


def _always() -> bool:
    return True


def _stakeout() -> bool:
    from . import rooms
    return rooms.stakeout_enabled()


def _joinreq() -> bool:
    from . import rooms
    return rooms.joinreq_enabled()


def _lovemail() -> bool:
    from . import lovemail
    return _ext("lovemail")() and lovemail.enabled()


def _wechat() -> bool:
    """「微信」指令只在「微信（QQ 群）」打开时才开群；关着时它只是小手机里的多人群聊，格式菜单里不列。"""
    from . import rooms
    return rooms.wechat_qq()


def _relations() -> bool:
    from . import relations
    return _ext("relations")() and relations.enabled()


def _sheet(kind: str) -> Callable[[], bool]:
    def on() -> bool:
        from . import sheets
        return _ext("relations")() and sheets.enabled(kind)
    return on


# (名字, 开没开, 模板)。顺序 = 菜单里按钮的顺序：常用的在前
ENTRIES: list[tuple[str, Callable[[], bool], str]] = [
    ("短信", _always, forms.TEMPLATES["短信"]),
    ("送礼", _always, forms.TEMPLATES["送礼"]),
    ("心动信", _lovemail,
     "发送心动信\n发送对象：角色名\n内容：想说的话\n署名：自定义昵称（选填，不写就是匿名）\n\n"
     "也可以一行写完：心动信 角色名 内容（署名是匿名）\n管理员统一送出前，发「撤回心动信」可以取消。"),
    ("约会", _always, "约会 对方 地点 时间（多人用 / 隔开，时间写在最后）\n例：约会 张三 咖啡厅 1400-1500\n例：约会 张三/李四 咖啡厅 1400-1500\n\n聊完在约会群里发「结束约会」。"),
    ("电话", _always, "电话 对方 时间（多人用 / 隔开，时间写在最后）\n例：电话 张三 1400-1500\n\n电话里说话，写「角色名：正文」，或者不写名字、直接冒号开头（比如「：喂？是我」），都进复盘。\n聊完在群里发「结束电话」。"),
    ("微信", _wechat, "微信 对方（多人用 / 隔开；不占时间线，不用写时间地点）\n例：微信 张三\n例：微信 张三/李四\n\n"
     "微信随便聊，不算字数、不记弧长。同一组人只能有一个没结束的微信。\n聊完在群里发「结束微信」。"),
    ("关系线", _relations, "拉线 对方名 内容\n例：拉线 张三 那天在花园里，你递给我一把伞……\n\n查看：查看关系线（列表）／查看关系线 名字（细节）\n撤回：撤回关系 对方名 内容里的一句"),
    ("公知", _sheet("gongzhi"), "提交公知 你的内容（可以同时发图片）\n重复提交会覆盖上一次。\n\n查看：查看公知／查看公知 名字／查看公知 全部（后面加「图片」发长图）"),
    ("二表", _sheet("erbiao"), "提交二表 你的内容（可以同时发图片）\n重复提交会覆盖上一次。二表只有本人和管理员能看。\n\n查看：查看二表"),
    ("心愿", _ext("wishes"), "挂心愿 地点 内容 时间 | 昵称（昵称可以不写，不写就不用打竖线）\n例：挂心愿 花园 一起散步 1400-1500 | 神秘人A\n"
     "（昵称最多 10 个字；对外只显示性别和昵称，不显示真名；24 小时没人摘自动消失）\n\n看心愿／摘心愿 编号／撤心愿 编号（编号可以不写）"),
    ("发帖", _ext("forum"), "发帖 内容（用角色名署名）\n想换个署名：发帖 署名：路人甲 内容\n例：发帖 署名：路人甲 今天天气真好！\n（管理员打开「主帖可以带图」后，发帖时能一起带图，最多 3 张；回帖不能带图）\n\n"
     "回帖 贴号 内容（「回复帖子」也行）\n想引用某一楼、换个署名，写在内容前面\n例：回帖 001 你说得对！\n　　回帖 001 引用2 署名：路人乙 同意\n"
     "（署名不能用别的角色的名字）\n\n看帖／看帖 贴号（「论坛」「查看帖子」也行）\n点赞 贴号／点赞 贴号 楼层（点踩同理）"),
    ("点歌", _ext("song"), "点歌 歌名 歌手 给 某人 寄语（除了歌名都可以不写）\n例：点歌 晴天 周杰伦 给 张三 生日快乐\n\n"
     "也可以先把网易云 / QQ 音乐的歌分享到群里，回复那张卡片发：点歌 给 某人 寄语（只发「点歌」也行）"),
    ("踩点", _stakeout, "踩点 地点 时间（一个人的群，不带别人）\n例：踩点 大图书馆 1400-1500"),
    ("申请加入", _joinreq, "申请加入 对方名 开始时间（开始时间可以不写）\n例：申请加入 张三 14:00\n\n别人申请加入你的约会：发「加入请求」看，点按钮同意或拒绝。"),
    ("撤回", _always, forms.TEMPLATES["撤回"]),
]

ALIASES = {"私约": "约会", "送礼物": "送礼", "礼物": "送礼", "发送心动信": "心动信", "拉线": "关系线", "论坛": "发帖", "帖子": "发帖", "挂心愿": "心愿"}


# 点「格式」菜单里的按钮、或模板下面的「✏️ 填入输入框」，填进输入框的空白格式（不发出，玩家填好再发）。
# 能竖着写的（短信、送礼、心动信）填空白表单，冒号后面直接接着写；其余填指令开头。没有的（撤回）点了就看说明。
FILL = {"短信": "短信\n对象：\n内容：", "送礼": "送礼\n对象：\n礼物：\n留言：",
        "心动信": "发送心动信\n发送对象：\n内容：\n署名：",
        "约会": "约会 ", "电话": "电话 ", "微信": "微信 ",
        "关系线": "拉线 ", "公知": "提交公知 ", "二表": "提交二表 ", "心愿": "挂心愿 ", "发帖": "发帖 ", "点歌": "点歌 ",
        "踩点": "踩点 ", "申请加入": "申请加入 "}


def _sub_words(name: str) -> dict | None:
    """name 是小类的名字（「秘密约会」「深夜电话」）：格式里的「约会」「电话」都写成它。不是返回 None（= 照现在的叫法）。"""
    from . import datekinds
    kind = base_of(name)
    if kind in datekinds.KEYS and not datekinds.kind_of(name) and datekinds.closed(0, kind):     # 默认的停用了：给能用的那种的写法，不教人发一条发不出去的
        name = next(iter(datekinds.open_names(kind)), name)
    sub = datekinds.kind_of(name, old=False)
    return {**custom(), sub: name} if sub else None


def _other_kinds(kind: str, name: str) -> str:
    """「约会」「电话」的格式后面列一句别的小类，玩家才知道有。没有小类、都没开放就不写。"""
    from . import datekinds
    left = [n for n in datekinds.open_names(kind) if n != name]
    return f"\n\n还可以用：{'、'.join(left)}（写法一样，把开头换成这个名字）。" if datekinds.items(kind) and left else ""


def _sms_kind(name: str) -> bool:
    """管理员加的短信种类（「小纸条」，core/smskinds.py）。"""
    from . import smskinds
    return name in smskinds.names(old=False)


def fill(name: str) -> str:
    """填进输入框的格式（时间、地点玩家自己写，不替他们填）。"""
    if _sms_kind(name):
        return FILL["短信"].replace("短信", name, 1)
    words = _sub_words(name)
    name = base_of(name)
    return tr(FILL.get(ALIASES.get(name, name), ""), words)


FORM_TARGET = {"短信": "对象：", "送礼": "对象：", "心动信": "发送对象："}


def form_to(kind: str, name: str) -> str:
    """竖着写的空白表单，对象已经填好（选人卡片、玩家名单的按钮用）。"""
    key = FORM_TARGET["短信" if _sms_kind(kind) else kind]
    return fill(kind).replace(key, key + name, 1)


def sms_to(name: str) -> str:
    return form_to("短信", name)


def available() -> list[str]:
    """现在开着的功能的模板名，按菜单顺序。"""
    from . import smskinds
    sms = [x["name"] for x in smskinds.open_kinds()]                     # 短信后面接着列今天能用的种类（小纸条）；短信停用了就不列
    return [w for name, on, _t in ENTRIES if on() for w in (sms if name == "短信" else [tr(name)])]


def template(name: str) -> tuple[str, str]:
    """(状态, 文字)：状态 ok = 给出模板；off = 这个功能没开；unknown = 没有这个模板。"""
    if _sms_kind(name):
        return "ok", forms.kind_template(name)
    words = _sub_words(name)
    name = base_of(name)
    name = ALIASES.get(name, name)
    for n, on, t in ENTRIES:
        if n == name:
            return ("ok", tr(t, words) + (_other_kinds(n, tr(n, words)) if n in ("约会", "电话") else "")) if on() else ("off", f"「{tr(n)}」现在没有开放。")
    return "unknown", ""


def menu_text(names: list[str]) -> str:
    return ("📋 格式指令\n点下面的按钮，格式会填进输入框，填好再发送\n"
            "想看带例子的完整写法：发「格式短信」「格式心动信」这样\n现在可用：" + "、".join(names))


# 「我的」里能查的东西。常用的几个直接挂在「我的」下面（core/minecard.py），其余的在「更多」里。(按钮上的字, 点了发的指令, 开没开)。只列开着的功能。
MINE: list[tuple[str, str, Callable[[], bool]]] = [
    ("改资料", "改资料", _always),
    ("角色卡", "名片", _always),             # 用「名片」：「角色卡」在跑团模块里也是指令；常规功能，商城关着也能看
    ("时间线", "时间线", _always),
    ("待回", "我的待回", _always),
    ("数量", "我的数量", _always),
    ("统计", "本场统计", _always),
    ("复盘", "复盘", _always),
    ("关系线", "查看关系线", _relations),
    ("心动信", "我的心动信", _lovemail),
    ("匿名", "我的匿名", _always),
    ("背包", "背包", _ext("rpg")),
    ("图鉴", "我的图鉴", _always),
    ("小手机", "手机码", _ext("phone")),
    ("我的群", "我的群", _always),
]


# 「我的」速查里每条的一句话说明（照老系统「我的」：说明 + 用法）
MINE_DESC = {
    "改资料": "改名字、性别、年龄、皮相、签名、简称",
    "名片": "角色卡：档案、属性",
    "时间线": "今天的约会安排；看某天「时间线 D2」，看全部「完整时间线」",
    "我的待回": "开场了还没进的群、进行中的房间、要你同意的改时间和加入申请、轮到你回的关系线、今天的心动信",
    "我的数量": "今天发起的约会/电话/短信/礼物/心愿次数，以及全服今天的总数",
    "本场统计": "这一场 RP 你的互动数据",
    "复盘": "回看已经结束的场次，点哪一场看哪一场",
    "查看关系线": "你和别人之间的关系线",
    "我的心动信": "收到和寄出的心动信",
    "我的匿名": "匿名找过你的人、你在用的匿名（只能在个人群看）",
    "背包": "你有的物品和货币",
    "我的图鉴": "逛礼品店收集到的礼物（可以无限送）",
    "手机码": "打开小手机的登录码",
    "我的群": "你绑了哪些群；想换个人群发「换绑码」",
}


def anon_card(ov: dict) -> tuple[str, list]:
    """「我的匿名」的文字和按钮（core/aliases.overview 的结果）。按钮最多 10 个：先是能回的，再是我在用的。"""
    import re

    from .buttons import Btn
    lines = ["🎭 我的匿名", "", "匿名找过你的：" if ov["received"] else "还没有人匿名找过你。"]
    lines += [f"· {x['alias']}" + ("（已结束）" if x["blocked"] else "") for x in ov["received"]]
    lines += ["", "你在用的：" if ov["mine"] else "你还没有用过匿名。"]
    lines += [f"· {x['alias']} → {x['other']}" + ("（已结束）" if x["blocked"] else "") for x in ov["mine"]]
    lines += ["", "回匿名：短信 匿名 内容"]
    btns = []
    for x in ov["received"] + ov["mine"]:
        if x["blocked"] or re.search(r"[\s【】]|短信|送礼", x["alias"]):
            continue
        btns.append(Btn(f"{x['alias']} → {x['other']}", f"{x['alias']}短信 {x['other']} ", enter=False, style="secondary") if x["other"]
                    else Btn(f"回 {x['alias']}", f"短信 {x['alias']} ", enter=False))
    return "\n".join(lines), btns[:10]


def mine_text(items: list[tuple[str, str]] | None = None) -> str:
    return "\n".join(f"· {cmd}：{tr(MINE_DESC.get(cmd, label))}" for label, cmd in (mine() if items is None else items))


def mine_more() -> list[tuple[str, str]]:
    """「我的」里点「更多」：「我的」下面没有直接放按钮的那些（core/minecard.nav）。"""
    from . import minecard
    shown = {b.cmd for b in minecard.nav()}
    return [x for x in mine() if x[1] not in shown]


def mine() -> list[tuple[str, str]]:
    return [(label, cmd) for label, cmd, on in MINE if on()]


def _signin() -> bool:
    """「每日签到」是现成插件（extdocs/现成插件/daily_signin），装了、打开了才有。"""
    from . import extensions
    return extensions.user_is_enabled("daily_signin")


# 「去玩」：玩的东西集中在一处，以前只能自己打字，很多人不知道有（作者 2026-12-26 要）。
# (按钮上的字, 指令, 点了是不是直接发出, 一句话说明, 开没开)。要接着写内容的、会用掉次数的只填进输入框。
PLAY: list[tuple[str, str, bool, str, Callable[[], bool]]] = [
    ("签到", "签到", True, "每天一次", _signin),
    ("礼品店", "礼品店", True, "逛一逛，随机收进一件礼物", _ext("giftshop")),
    ("商城", "商城", True, "用货币买东西", _ext("rpg")),
    ("抽取", "抽取 ", False, "抽奖品，会用掉一次抽取次数；后面可以写池子的名字", _ext("gacha")),
    ("抽卡", "抽卡", True, "看看有哪些牌堆可以抽", _ext("decks")),
    ("漂流瓶", "漂流瓶 ", False, "扔一个瓶子，后面写想说的话", _ext("bottle")),
    ("点歌", "点歌 ", False, "后面写歌名，会发到戏群", _ext("song")),
    ("地点", "地点", True, "看可以去的地方", _ext("places")),
]


def play() -> list[tuple[str, str, bool, str]]:
    return [(tr(label), cmd, enter, tr(desc)) for label, cmd, enter, desc, on in PLAY if on()]


def play_text() -> str:
    items = play()
    if not items:
        return "现在没有开着的玩法，等管理员打开再来看看。"
    return "🎲 去玩（点按钮，或者直接发指令）\n" + "\n".join(f"· {label}：{desc}" for label, _c, _e, desc in items)


# 「帮助」：最上层的入口，记住这一个词就行，别的都从这里点进去（作者定，2026-11-22）。
# (按钮上的字, 点了发的指令, 一句话说明, 开没开)。只列开着的功能；顺序 = 按钮顺序。
def _backstage() -> bool:
    from .announce import get_backstage
    return get_backstage() is not None


HUB: list[tuple[str, str, str, Callable[[], bool]]] = [
    ("格式", "格式", "短信、约会、拉线、交公知……各种指令怎么写", _always),
    ("我的", "我的", "等你办的事、下一场、今天的数量", _always),
    ("看数量", "我的数量", "今天约会、电话、短信、礼物各用了几次，还能用几次", _always),
    ("时间线", "时间线", "今天的约会安排（时间线 D2 看某天，完整时间线看全部）", _always),
    ("看公知", "查看公知", "公知（开放展示以后能看所有人的）", _ext("relations")),
    ("看关系线", "查看关系线", "你和别人之间的关系线", _relations),
    ("好友列表", "好友列表", "所有嘉宾；点名字发短信、送礼、约会……", _always),
    ("看心愿", "看心愿", "现在挂着的心愿", _ext("wishes")),
    ("看帖子", "查看帖子", "最近的帖子", _ext("forum")),
    ("去玩", "去玩", "礼品店、商城、抽取、漂流瓶、点歌这些，开着的都在里面", lambda: bool(play())),
    ("找管理员", "找管理员", "把你想说的话转给管理员", _backstage),
]


def _hub_items(role_id: int | None) -> list[tuple[str, str, str]]:
    """按这个玩家的情况换按钮：
    · 公知：还没交、也没锁上 → 「公知格式」；交了但还没对所有人展示（截止前） → 「我的公知」，直接看自己那份；
      已经展示（到了截止时间，或管理员打开了「展示公知」） → 「看公知」，出所有人的名单。
    · 关系线：一条都没有、也没锁上 → 「开始关系线」（给拉线格式）。
    没有角色（或不知道是谁）就用默认的。"""
    out = []
    for label, cmd, desc, on in HUB:
        if not on():
            continue
        if role_id and cmd == "查看公知":
            from . import sheets
            mine = sheets.get(role_id, "gongzhi")
            if mine is None and not sheets.closed("gongzhi") and sheets.enabled("gongzhi"):
                label, cmd, desc = "公知格式", "格式公知", "你还没交公知，点这里看怎么写"
            elif mine is not None and not sheets.public():
                label, cmd, desc = "我的公知", f"查看公知 {mine['name']}", "你交的公知（截止前只能看自己的）"
        elif role_id and cmd == "查看关系线":
            from . import relations
            if not relations.list_for(role_id) and not relations.closed_note():
                label, cmd, desc = "开始关系线", "格式关系线", "你还没有关系线，点这里看怎么拉线"
        out.append((tr(label), tr(cmd) if cmd in ("看心愿",) else cmd, tr(desc)))
    return out


def hub(role_id: int | None = None) -> list[tuple[str, str]]:
    return [(label, cmd) for label, cmd, _d in _hub_items(role_id)]


def hub_text(role_id: int | None = None) -> str:
    lines = [f"· {label}：{desc}" for label, _cmd, desc in _hub_items(role_id)]      # 写按钮上的字，不写指令（「查看公知 甲」看着怪）
    return "📖 帮助（点按钮，或者直接发指令）\n" + "\n".join(lines)


CARD_NEXT = "接下来做什么？"


def card_actions(role) -> list[tuple[str, str]]:
    """「角色卡」图片后面跟的一排按钮：先是自己的（背包、时间线、待回），再是和别人的（关系线、心动信、发短信），最后帮助。
    有要处理的事就把数写在按钮上（「待回 3」「关系线 2待回」），一眼知道先点哪个。功能关着的不出。"""
    out: list[tuple[str, str]] = []
    if _ext("rpg")():
        out.append(("背包", "背包"))
    out.append(("时间线", "时间线"))
    try:
        from .overview import todo_items
        n = len(todo_items(role))
    except Exception:  # noqa: BLE001 数不出来就不写数，按钮照样给
        n = 0
    out.append((f"待回 {n}" if n else "待回", "我的待回"))
    if _relations():
        from . import relations
        n = sum(1 for it in relations.list_for(role["id"]) if it["pending"])
        out.append((f"关系线 {n}待回" if n else "关系线", "查看关系线"))
    if _lovemail():
        out.append(("心动信", "我的心动信"))
    out.append(("好友列表", "好友列表"))
    out.append(("帮助", "帮助"))
    return out


def qq_needed() -> bool:
    """用了 QQ 小号（房间群靠绑的 QQ 认人）才要求新角色绑 QQ。"""
    from .db import get_config
    return get_config("qqlink_on", "0") == "1"


def setup_step(role) -> tuple[str, str, list, str]:
    """建角色 / 认群之后发什么：一次只说一件事（作者 2026-12-26 定，以前最后是一张很长的回执）。
    还没绑 QQ：只请 TA 填 QQ 号；绑过了：发最后那张短卡片（welcome）。返回 (正文, 排好版的正文, 按钮, 发不了按钮时的文字)。"""
    from . import roles
    from .buttons import Btn, card
    if roles.qqs_of_role(role["id"]):
        return welcome(role)
    head = f"✅ {role['name']} 来了，这个群以后就是你的个人群。"
    body = "还差一步：填你正在用的 QQ 号。" + ("不填的话，在房间群里说话认不出是你。" if qq_needed() else "")
    return f"{head}\n{body}", card(head, [], [body]), [Btn("填 QQ 号", "绑定QQ ", enter=False)], f"{head}\n{body}\n发「绑定QQ 你的QQ号」。"


def welcome(role) -> tuple[str, str, list, str]:
    """都建好了：默认资料一行，下面最多三个按钮（看看有谁 / 交公知 / 开小手机），只出开着的。
    改资料、换个人群在「我的」里，怎么写短信和约会在「格式」里。返回同 setup_step。"""
    from . import charprofile, extensions, season, sheets
    from .buttons import Btn, card
    p = charprofile.get(role["id"])
    head = f"✅ 都好了，{role['name']}。"
    info = f"{p['gender']}　{p['age']} 岁　皮相 {p['look']}"
    s = season.running()
    when = ""
    if s and season.phase() == "prep":
        _y, m, d = s["start_date"].split("-")
        when = f"{int(m)} 月 {int(d)} 日正式开始，开始前"
    body = ["资料先按默认填好了，想改发「改资料」。", f"{when}可以先做这几件："]
    btns, hand = [Btn("看看有谁", "好友列表")], ["发「好友列表」看看有谁"]
    if extensions.is_enabled("relations") and sheets.enabled("gongzhi") and not sheets.closed("gongzhi") and not sheets.get(role["id"], "gongzhi"):
        btns.append(Btn("交公知", "提交公知 ", enter=False, style="secondary"))
        hand.append("发「提交公知 内容」交公知")
    if extensions.phone_open():
        btns.append(Btn("开小手机", "手机码", style="secondary"))
        hand.append("发「手机码」开小手机")
    return "\n".join([head, info, *body]), card(head, [info], body), btns, "\n".join([head, info, *body, *(f"· {x}" for x in hand)])


def no_role() -> tuple[str, str, list, str]:
    """还没有角色的人发「帮助」「我的」：只教建角色。返回同 setup_step。"""
    from . import season
    from .buttons import Btn, card
    head = "你还没有角色。"
    if not season.running():
        text = f"{head}\n现在还没开季，等管理员开了季度，再来建角色。"
        return text, "", [], text
    body = "给 TA 起个名字就能开始。在只有你和机器人的那个群里发，那个群就是你的个人群。"
    return f"{head}\n{body}", card(head, [], [body]), [Btn("创建角色", "创建新角色 ", enter=False)], f"{head}\n{body}\n发「创建新角色 名字」。"
