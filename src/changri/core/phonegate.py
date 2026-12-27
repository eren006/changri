"""小手机里「玩家能写字」的入口都要过的三道闸：违禁词、暂停通讯、档期。后续每个能发内容的功能都从这里调。"""
import contextvars
import json
import os
import re
import time
from pathlib import Path

from . import season
from .db import DB_PATH, get_config, set_config

from ..paths import PKG_DIR as _ROOT
_NOISE = re.compile(r"[\s　`~!@#$%^&*()_+\-=\[\]{};:'\",.<>/?\\|，。！？、；：“”‘’（）【】《》…—·~]+")
_cache: dict = {"path": None, "mtime": None, "words": [], "ascii": []}
PAUSE_MSG = "通讯暂时关闭了，稍后开放"


def blocklist_path() -> Path:
    """data/blocklist.txt 优先（管理员自己改的），没有就用随包带的起步词表。"""
    mine = DB_PATH.parent / "blocklist.txt"
    return mine if mine.exists() else _ROOT / "assets" / "blocklist.txt"


def _load() -> tuple[list[str], list[str]]:
    """含中文的词去掉空格符号后按子串匹配；纯英文/数字短词（sb、av、np）整词匹配，否则 have、happy 会被误伤。按修改时间热加载。"""
    path = blocklist_path()
    try:
        mtime = path.stat().st_mtime
    except OSError:
        return [], []
    if _cache["path"] != str(path) or _cache["mtime"] != mtime:
        words, ascii_words = [], []
        for ln in path.read_text(encoding="utf-8").splitlines():
            w = ln.strip().lower()
            if not w or w.startswith("#"):
                continue
            if re.fullmatch(r"[a-z0-9]+", w):
                ascii_words.append(w)
            else:
                w = _NOISE.sub("", w)
                if w:
                    words.append(w)
        _cache.update(path=str(path), mtime=mtime, words=words, ascii=ascii_words)
    return _cache["words"], _cache["ascii"]


# ---------- 每个机器人自己加的词、停用的词（管理员手机里改；存在各自的库里，升级不会被盖掉） ----------
LOCKED = {"幼女", "萝莉", "炼铜"}            # 涉及未成年的，不能停用
WORD_MAX, EXTRA_MAX = 20, 500


def _norm(w: str) -> str:
    w = (w or "").strip().lower()
    return w if re.fullmatch(r"[a-z0-9]+", w) else _NOISE.sub("", w)


def _mine(key: str) -> list[str]:
    try:
        v = json.loads(get_config(key, "") or "[]")
    except ValueError:
        v = []
    return [x for x in v if isinstance(x, str)] if isinstance(v, list) else []


def word_lists() -> dict[str, list[str]]:
    """给管理员看的三份：自己加的、自带生效中的、自带已停用的。"""
    base, off = sum(_load(), []), set(_mine("blocklist_off")) - LOCKED
    return {"extra": _mine("blocklist_extra"), "on": [w for w in base if w not in off], "off": [w for w in base if w in off]}


def _active() -> tuple[list[str], list[str]]:
    v = word_lists()
    ws = v["on"] + [w for w in v["extra"] if w not in v["on"]]
    return [w for w in ws if not re.fullmatch(r"[a-z0-9]+", w)], [w for w in ws if re.fullmatch(r"[a-z0-9]+", w)]


def add_words(text: str) -> tuple[list[str], list[str]]:
    """加词：空格、逗号、顿号、换行都能隔开。返回（加上的, 没加的和原因）。自带里停用过的词再加一次 = 恢复。"""
    v, added, bad = word_lists(), [], []
    extra, off = list(v["extra"]), set(_mine("blocklist_off"))
    for raw in re.split(r"[\s,，、;；]+", text or ""):
        w = _norm(raw)
        if not raw:
            continue
        if not w or len(w) > WORD_MAX:
            bad.append(f"{raw[:10]}（太长或没有字）")
        elif len(w) == 1:
            bad.append(f"{w}（一个字太容易误拦）")
        elif w in off:
            off.discard(w)
            added.append(w)
        elif w in v["on"] or w in extra:
            bad.append(f"{w}（已经有了）")
        elif len(extra) >= EXTRA_MAX:
            bad.append(f"{w}（最多加 {EXTRA_MAX} 个）")
        else:
            extra.append(w)
            added.append(w)
    set_config("blocklist_extra", json.dumps(extra, ensure_ascii=False))
    set_config("blocklist_off", json.dumps(sorted(off), ensure_ascii=False))
    return added, bad


def toggle_word(w: str, on: bool) -> str:
    """停用 / 恢复。自己加的词停用就是删掉。返回空串或不能改的原因。"""
    w = _norm(w)
    v = word_lists()
    if not on and w in LOCKED:
        return "涉及未成年的词不能停用。"
    if w in v["extra"] and not on:
        set_config("blocklist_extra", json.dumps([x for x in v["extra"] if x != w], ensure_ascii=False))
    if w in v["on"] + v["off"]:
        off = set(_mine("blocklist_off"))
        off.discard(w) if on else off.add(w)
        set_config("blocklist_off", json.dumps(sorted(off), ensure_ascii=False))
    elif w not in v["extra"]:
        return "没有这个词。"
    return ""


# ---------- 误拦：两个不相干的词恰好连在一起 ----------
# 词: (前面是这些字, 后面是这些字)，原文里紧挨着出现时不算。只写正常句子才会有的接法，拿不准的不写（宁可拦）
_SAFE = {
    "做爱": ("", "心便当 心早餐 心午餐 心晚餐 心蛋糕 心饼干 心曲奇 心巧克力 心贺卡 心卡片 心形 心手势 心煎蛋 心三明治 心料理 心公益 吃的 喝的 玩的 看的书"),
    "台独": ("舞 阳 吧 柜 讲 露 灶", "立桌 立卫浴"),
    "港独": ("", "自 家 特 处"), "藏独": ("", "家 特"), "疆独": ("", "特 有"),
    "法轮": ("", "流 换 转动 番 到 值"), "鸡巴": ("", "士"), "口交": ("", "给 叉 汇 通 界 谈 代 警"),
    "性交": ("", "往 谈 流 友 际 情 替 叉 通"), "性爱": ("", "吃 喝 哭 笑 撒娇 打扮 美食"),
    "性服务": ("", "员 生"), "自慰": ("", "藉 问"), "草你": ("稻 水 青 药 香 野 杂 小", ""),
    "我操": ("", "心 场 作 办 劳 控 持 练"), "强暴": ("", "风 雨 躁"), "车震": ("", "动"), "露点": ("", "心"),
    "白粉": ("", "色 笔 底 红 蓝"), "反动": ("", "物 作 力"), "文爱": ("语 英 中 古 作 外", ""), "刷单": ("", "词 车"),
    "文革": ("", "新 命"), "巨乳": ("", "酪"), "勃起": ("蓬", ""), "射精": ("", "准 确 灵"), "援交": ("", "通"),
    "毒品": ("消 病", ""), "毛片": ("羽 羊 鹅 睫", ""), "乱伦": ("", "敦"), "包夜": ("", "宵 市 里 晚"), "阳具": ("太 夕 朝", "体"),
}
# 涉及未成年的词：标点、空格、换行照旧全部忽略，只放行下面列明的正常句子（原文里要紧挨着）
_SAFE_LOCKED = {
    "幼女": re.compile("(?<=老)幼女(?=眷)|(?<=妇)幼女(?=工)"),
    "炼铜": re.compile("(?<=[冶提精])炼铜|炼铜(?=厂|炉|工人|匠|技术)"),
}
_BREAK = re.compile(r"[\n\r，。！？；!?;]+")       # 断句：隔着这些的两个字不连起来算（空格、点、星号这些拆字的照旧忽略）


def _clear_safe(text: str, w: str) -> str:
    """把原文里属于正常句子的 w 换成占位符。"""
    if w in _SAFE_LOCKED:
        return _SAFE_LOCKED[w].sub("\0", text)
    if w not in _SAFE:
        return text
    pre, post = (tuple(x.split()) for x in _SAFE[w])
    out, i = [], 0
    while (j := text.find(w, i)) >= 0:
        k = j + len(w)
        safe = (pre and text[:j].endswith(pre)) or (post and text.startswith(post, k))
        out += [text[i:j], "\0" if safe else w]
        i = k
    return "".join(out) + text[i:]


def _has(texts: list[str], w: str) -> bool:
    for t in texts:
        parts = [_clear_safe(t, w)] if w in LOCKED else [_clear_safe(p, w) for p in _BREAK.split(t)]
        if any(w in _NOISE.sub("", p) for p in parts):
            return True
    return False


def blocked_hit(role: str, field: str, *texts: str) -> str | None:
    """命中违禁词返回那个词并记一笔日志；干净返回 None。"""
    raw = "\n".join(t for t in texts if t)
    low = raw.lower()
    lows, flat = [t.lower() for t in texts if t], _NOISE.sub("", low)
    words, ascii_words = _active()
    hit = next((w for w in words if w in flat and _has(lows, w)), None) or next(
        (w for w in ascii_words if re.search(r"(?<![a-z0-9])" + re.escape(w) + r"(?![a-z0-9])", low)), None)
    if hit:
        try:
            log = DB_PATH.parent / "moderation.log"
            log.parent.mkdir(parents=True, exist_ok=True)
            with log.open("a", encoding="utf-8") as f:
                f.write(f"{time.strftime('%Y-%m-%dT%H:%M:%S')}\trole={role}\t{field}\t命中「{hit}」\t{raw}\n")
        except OSError:
            pass
    return hit


def msg_paused() -> bool:
    """「暂停短信、礼物和论坛」：群里和小手机一起停；约会、电话、心动信、心愿这些照常（作者 2026-12-25 定）。"""
    return get_config("msg_paused", "0") == "1"


def comm_paused() -> bool:
    """「只暂停小手机」：小手机里能看，什么都不能发；群里照常。"""
    return get_config("phone_paused", "0") == "1"


_from_phone: contextvars.ContextVar[bool] = contextvars.ContextVar("send_from_phone", default=True)


def check_send(role: str, field: str, *texts: str, phone: bool | None = None) -> str:
    """能发返回空串，不能发返回要告诉玩家的原因。顺序：暂停通讯 → 档期 → 违禁词。phone 不给就看 gate_send 记下的，都没有算小手机。"""
    if phone is None:
        phone = _from_phone.get()
    if msg_paused() or (phone and comm_paused()):
        return PAUSE_MSG
    if season.phase() in ("none", "ended"):
        return "现在没有进行中的季度，暂时不能发送"
    if blocked_hit(role, field, *texts):
        return "内容里有不能发送的词，请改一改再发"
    return ""


def gate_send(role: str, field: str, *texts: str, phone: bool) -> str:
    """程序里发短信、礼物前都从这里过，不直接调 check_send：用户装的扩展会把 check_send 换成自己的，照老写法只认 (role, field, *texts)，
    直接多传一个参数它就出错，群里的短信礼物全发不出去（2026-12-27）。是不是小手机发的另外记着，扩展转回原来的 check_send 时照样看得到。
    以后要给 check_send 加东西，也照这样带过去，别加参数。"""
    token = _from_phone.set(phone)
    try:
        return check_send(role, field, *texts)
    finally:
        _from_phone.reset(token)
