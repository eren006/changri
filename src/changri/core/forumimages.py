"""论坛主帖带的图（作者 2026-12-22 定）：只有主帖能带，回帖不能；后台开关 forum_image_enabled 平时关着；群里先发文字，再单独发图。
图存进库之前跟朋友圈一样处理（moments.process_image）：去掉拍摄地点这些信息（论坛是匿名的）、大图长边 1600、另存一张缩略图，都转成 JPEG。
关掉开关只是新帖不能再带图，已经发出来的照样能看。后台「图片管理」能看、能删、能按天数清理。"""
import time

from . import moments
from .db import get_config, get_conn, get_int

MAX = 3
MAX_FILE = moments.MAX_FILE
ONLY_PIC = "〔图片〕"            # 只发图没写字：正文存这个，列表、引用、提醒里都不会空着
OFF_MSG = "⚠️ 现在论坛不能带图，这个帖子没有发出去。把图去掉再发一次就行。"
REPLY_MSG = "⚠️ 回帖不能带图，这条回复没有发出去。把图去掉再发一次就行。"
MANY_MSG = f"⚠️ 一个帖子最多带 {MAX} 张图，这个帖子没有发出去。少放几张再发一次。"


def enabled() -> bool:
    return get_config("forum_image_enabled", "0") == "1"


def total_limit() -> int:
    return max(1, get_int("forum_image_total_mb", 300)) * 1024 * 1024


def prepare(files: list[bytes]) -> tuple[list[tuple[bytes, bytes]], str]:
    """检查并压好要存的图。返回 ([(大图, 缩略图)…], 不能发的原因)；有一张不行就整帖不发，免得悄悄少图。"""
    if not files:
        return [], ""
    if not enabled():
        return [], OFF_MSG
    if len(files) > MAX:
        return [], MANY_MSG
    out = []
    for raw in files:
        if len(raw) > MAX_FILE:
            return [], f"⚠️ 有张图片太大了（最大 {MAX_FILE // 1024 // 1024} MB），帖子没有发出去。换一张小一点的，或者截个图再发。"
        try:
            full, thumb, _, _ = moments.process_image(raw)
        except Exception:  # noqa: BLE001  打不开、坏图、像素太多
            return [], "⚠️ 有张图片打不开，帖子没有发出去。换一张，或者截个图再发。"
        out.append((full, thumb))
    if stats()["bytes"] + sum(len(a) + len(b) for a, b in out) > total_limit():
        return [], "⚠️ 论坛存图的地方满了，帖子没有发出去。可以先把图去掉只发文字，再请管理员清理一下旧图。"
    return out, ""


def insert(c, post_id: int, role_id: int, pics) -> None:
    """跟帖子存在同一次写入里（forum.new_post 调）。"""
    now = int(time.time())
    for full, thumb in pics:
        c.execute("INSERT INTO forum_images(post_id, role_id, data, thumb, size, created_ts) VALUES(?,?,?,?,?,?)",
                  (post_id, role_id, full, thumb, len(full) + len(thumb), now))


def ids_by_post(post_ids: list[int]) -> dict[int, list[int]]:
    out: dict[int, list[int]] = {}
    if not post_ids:
        return out
    with get_conn() as c:
        for r in c.execute(f"SELECT id, post_id FROM forum_images WHERE post_id IN ({','.join('?' * len(post_ids))}) ORDER BY id", post_ids):
            out.setdefault(r["post_id"], []).append(r["id"])
    return out


def blobs(post_id: int) -> list[bytes]:
    with get_conn() as c:
        return [r["data"] for r in c.execute("SELECT data FROM forum_images WHERE post_id=? ORDER BY id", (post_id,))]


def image(img_id: int, thumb: bool = False) -> bytes | None:
    with get_conn() as c:
        r = c.execute(f"SELECT {'thumb' if thumb else 'data'} AS d FROM forum_images WHERE id=?", (img_id,)).fetchone()
    return r["d"] if r else None


def stats() -> dict:
    with get_conn() as c:
        n, total = c.execute("SELECT COUNT(*), COALESCE(SUM(size),0) FROM forum_images").fetchone()
    return {"n": n, "bytes": total, "mb": round(total / 1048576, 1)}


def listing(limit: int, offset: int = 0) -> list:
    with get_conn() as c:
        return c.execute("SELECT i.id, i.post_id, i.size, i.created_ts, r.name, p.sign, p.content FROM forum_images i "
                         "JOIN posts p ON p.id=i.post_id JOIN roles r ON r.id=i.role_id ORDER BY i.id DESC LIMIT ? OFFSET ?", (limit, offset)).fetchall()


def delete(img_id: int) -> None:
    with get_conn() as c:
        c.execute("DELETE FROM forum_images WHERE id=?", (img_id,))


def delete_older_than(days: int) -> int:
    with get_conn() as c:
        return c.execute("DELETE FROM forum_images WHERE created_ts<?", (int(time.time()) - days * 86400,)).rowcount


def delete_all() -> int:
    with get_conn() as c:
        return c.execute("DELETE FROM forum_images").rowcount
