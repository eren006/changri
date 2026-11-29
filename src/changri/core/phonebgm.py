"""小手机背景音乐（照老系统 _phone_bgm）：主页面标题右边一个 ♪ 按钮，玩家自己点了才放，记住开关和进度。
曲库：小手机自己的曲子（phone/static/phone-bgm/）加上匿名舞会那几首；都在 remote_media 里，第一次用到时从主页下载。
后台「小手机」页选哪首，选「不放」就不显示按钮。"""
from .db import get_config, set_config
from ..platform import remote_media

STATE_TEXT = {"ready": "已备好", "loading": "正在下载，一会儿就好", "failed": "没下成，会自动再试", "none": "还没下载，选好保存后自动下载"}

DEFAULT = "flirty"
# 小手机自己的曲子：key → 标签、曲名、static 下的路径
OWN = {"flirty": {"label": "现代恋综", "title": "Flirty and Hopeful", "path": "phone-bgm/flirty_and_hopeful.m4a"}}


def _all() -> dict:
    from .masquerade import MUSIC
    out = dict(OWN)
    for k, v in MUSIC.items():
        out[k] = {"label": v["label"], "title": v["title"], "path": "masquerade/" + v["file"]}
    return out


def tracks() -> list[tuple[str, str]]:
    return [("off", "不放（不显示按钮）")] + [(k, f"{v['label']} · {v['title']}") for k, v in _all().items()]


def current() -> dict | None:
    """选的那首：{key, title, path}；不放返回 None。"""
    allt = _all()
    key = get_config("phone_bgm", DEFAULT)
    if key == "off":
        return None
    key = key if key in allt else DEFAULT
    return dict(allt[key], key=key)


def set_track(key: str) -> bool:
    if key not in dict(tracks()):
        return False
    set_config("phone_bgm", key)
    prefetch()
    return True


def rel(path: str) -> str:
    return "phone/static/" + path


def masq_path() -> str:
    from .masquerade import music
    return "masquerade/" + music()["file"]


def prefetch() -> None:
    """把这个机器人现在选的曲子先下到服务器上（小手机的；开着匿名舞会的话，舞会的也下）。"""
    from . import extensions
    t = current()
    if t:
        remote_media.prefetch(rel(t["path"]))
    if extensions.is_enabled("masquerade"):
        remote_media.prefetch(rel(masq_path()))


def status(path: str | None = None) -> dict:
    """给后台页面看：{state, text}。不写就是小手机现在选的那首；不放返回空。"""
    if path is None:
        t = current()
        if not t:
            return {"state": "", "text": ""}
        path = t["path"]
    s = remote_media.state(rel(path))
    return {"state": s, "text": STATE_TEXT[s]}
