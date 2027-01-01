"""整套安装共用的海报内存设置。没有用过海报就不加载绘图库。"""
import sys
import time

from .db import get_global_conn
from ..platform import meminfo

KEY = "maintenance_auto_images"


def enabled():
    with get_global_conn() as conn:
        row = conn.execute("SELECT value FROM config WHERE key=?", (KEY,)).fetchone()
    return row is None or row[0] != "0"


def set_enabled(on):
    with get_global_conn() as conn:
        conn.execute("INSERT INTO config(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE "
                     "SET value=excluded.value, updated_at=datetime('now','localtime')", (KEY, "1" if on else "0"))


def auto_release(poster):
    if poster._img_cache and enabled():
        poster.release_idle_images()


def release():
    poster = sys.modules.get("changri.core.render.season_poster")
    if not poster:
        return "empty"
    if not hasattr(poster, "release_idle_images"):
        return "busy"
    return poster.release_idle_images(manual=True)


def status():
    from . import timing, usage
    poster = sys.modules.get("changri.core.render.season_poster")
    last = getattr(poster, "last_auto_release", None)
    minutes = max(0, int((time.time() - usage._started) / 60))
    days, hours = divmod(minutes // 60, 24)
    uptime = (f"{days} 天 " if days else "") + (f"{hours} 小时" if minutes >= 60 else f"{minutes} 分钟")
    return dict(route=timing.route_stats(), auto=enabled(), uptime=uptime, windows=meminfo.WIN, used=meminfo.process(),
                available=(meminfo.machine() or {}).get("avail"),
                last_auto=time.strftime("%m 月 %d 日 %H:%M", time.localtime(last)) if last else "本次启动后尚未自动释放")
