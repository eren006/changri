"""小手机里「玩家能写字」的入口都要过的三道闸：违禁词、暂停通讯、档期。后续每个能发内容的功能都从这里调。"""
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
LOCKED = {"幼女", "萝莉", "正太", "炼铜"}            # 涉及未成年的，不能停用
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


def blocked_hit(role: str, field: str, *texts: str) -> str | None:
    """命中违禁词返回那个词并记一笔日志；干净返回 None。"""
    raw = "\n".join(t for t in texts if t)
    low = raw.lower()
    flat = _NOISE.sub("", low)
    words, ascii_words = _active()
    hit = next((w for w in words if w in flat), None) or next(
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


def comm_paused() -> bool:
    return get_config("phone_paused", "0") == "1"


def check_send(role: str, field: str, *texts: str) -> str:
    """能发返回空串，不能发返回要告诉玩家的原因。顺序：暂停通讯 → 档期 → 违禁词。"""
    if comm_paused():
        return PAUSE_MSG
    if season.phase() in ("none", "ended"):
        return "现在没有进行中的季度，暂时不能发送"
    if blocked_hit(role, field, *texts):
        return "内容里有不能发送的词，请改一改再发"
    return ""
