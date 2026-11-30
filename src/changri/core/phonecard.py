"""小手机链接的图文卡片，默认关（作者 2026-11-29），「基础」设置里打开（msg_type 8，跟点歌同一种）：封面在自己的小手机上（/p/card.png），点开就是玩家自己的登录链接。
卡片的链接和封面都得是 https（同 song.card_body），没开 HTTPS 的发不了，照旧只发文字。卡片里不写激活码。"""
import io
import threading

from .db import get_config

_lock = threading.Lock()
_png: bytes = b""


def body(role_name: str, player_url: str, code: str, season_name: str = "") -> dict | None:
    """card 字段；发不了返回 None。player_url 是 https://…/p。"""
    if get_config("phone_card", "0") != "1" or not player_url.startswith("https://"):
        return None
    return {"type": "tuwen", "content": {"title": f"{role_name} 的小手机"[:50],
                                         "description": (f"{season_name} · " if season_name else "") + "点开直接登录，只属于你，别转发",
                                         "url": f"{player_url}#code={code}"[:1024], "pic_url": f"{player_url}/card.png"}}


def cover() -> bytes:
    """封面：一部手机、一个短信气泡。没有任何玩家信息，谁都能看。只画一次。"""
    global _png
    with _lock:
        if not _png:
            from PIL import Image, ImageDraw
            s = 4                                          # 放大画再缩小，边缘才平滑
            im = Image.new("RGB", (400 * s, 400 * s), (247, 241, 230))
            d = ImageDraw.Draw(im)

            def rr(box, r, fill):
                d.rounded_rectangle([x * s for x in box], r * s, fill=fill)
            rr((118, 44, 282, 356), 30, (92, 75, 125))
            rr((128, 66, 272, 330), 16, (255, 252, 246))
            rr((178, 53, 222, 59), 3, (247, 241, 230))
            rr((142, 92, 228, 132), 18, (226, 216, 236))
            rr((172, 146, 258, 186), 18, (146, 122, 176))
            rr((142, 200, 244, 240), 18, (226, 216, 236))
            rr((142, 286, 258, 314), 14, (240, 232, 218))
            buf = io.BytesIO()
            im.resize((400, 400), Image.LANCZOS).save(buf, "PNG", optimize=True)
            _png = buf.getvalue()
        return _png
