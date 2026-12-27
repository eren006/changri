"""后台的「模式」：恋综 / 跑团 / 长期群，左边菜单只显示当前模式用得到的。

- 角上一个小圆钮（base.html），点一下换下一个模式（作者 2026-12-11 定）。
- 当前模式记在浏览器的会话 cookie 里（关掉浏览器就回到默认模式）；默认模式每个机器人各自设，在齿轮「设置」页改，出厂是恋综。
- 切模式只换后台看到的页面，不会关掉群里的任何玩法。
- 打开的页面本身属于哪个模式（比如跑团的角色库），就按那个模式显示，不看 cookie；总览、使用手册、设置这些共用页面才看 cookie。
"""
from __future__ import annotations

from changri.core.db import get_config, set_config

COOKIE = "admin_mode"
DEFAULT_KEY = "admin_default_mode"

# (代号, 名字, 进这个模式先去哪一页)
MODES = [
    ("love", "恋综", "dashboard"),
    ("trpg", "跑团", "trpg_page"),
    ("longterm", "长期群", "longterm_page"),
]
NAMES = {k: n for k, n, _ in MODES}
HOME = {k: h for k, _, h in MODES}

# 左边菜单的分组归哪个模式；不在这里的分组（总览 / 使用手册、附属功能）每个模式都显示
GROUP_MODE = {"约会房间的群": "love", "恋综": "love", "额外": "love", "跑团": "trpg", "长期群": "longterm"}

# 页面（endpoint）归哪个模式：按前缀认
_PREFIX = (
    ("longterm", "longterm"),
    ("trpg", "trpg"), ("decks", "trpg"),
    ("god", "love"), ("season", "love"), ("lovemail", "love"), ("relations", "love"), ("collect", "love"), ("official", "love"),
    ("review", "love"), ("rpg", "love"), ("terms", "love"), ("sms_kinds", "love"), ("backup_pool", "love"), ("pool", "love"), ("qqlink", "love"),
    ("forum", "love"), ("phone", "love"), ("rewards", "love"), ("alarm", "love"), ("giftshop", "love"), ("gacha", "love"),
    ("sighting", "love"), ("bottles", "love"), ("precall", "love"), ("pairpick", "love"), ("wishes", "love"),
)


def available(disabled_nav: set[str]) -> list[str]:
    """这个机器人能切的模式：恋综、跑团一直有；长期群开着才有。"""
    out = ["love", "trpg"]
    if "longterm_page" not in disabled_nav:
        out.append("longterm")
    return out


def default_mode(avail: list[str] | None = None) -> str:
    v = get_config(DEFAULT_KEY, "love")
    if v not in NAMES or (avail is not None and v not in avail):
        return "love"
    return v


def set_default(mode: str) -> bool:
    if mode not in NAMES:
        return False
    set_config(DEFAULT_KEY, mode)
    return True


def page_mode(endpoint: str) -> str:
    """这个页面属于哪个模式；共用页面返回空串。"""
    for pre, m in _PREFIX:
        if endpoint.startswith(pre):
            return m
    return ""


def current(endpoint: str, cookie: str, avail: list[str]) -> str:
    m = page_mode(endpoint or "")
    if m in avail:
        return m
    if cookie in avail:
        return cookie
    return default_mode(avail)


def next_of(mode: str, avail: list[str]) -> str:
    if mode not in avail:
        return avail[0]
    return avail[(avail.index(mode) + 1) % len(avail)]
