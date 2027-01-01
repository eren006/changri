"""季度存储。旧季度沿用官骰原库，新增季度才使用独立目录。

目录编号与季度名字、库内自增编号无关。此阶段不接入开季入口；
群归属、发送保护、备份和定时任务支持多季以前，不能向用户开放。
"""
from contextlib import contextmanager
from pathlib import Path
import re
import shutil
import uuid

from . import db


def original_season_id() -> int | None:
    """只读判断原库正在使用的季度。已收尾、仅预订或未开季不认领历史记录。"""
    if db._season_store.get() is not None:
        raise RuntimeError("请先回到原季度。")
    with db.get_conn() as conn:
        conn.execute("BEGIN")
        rows = conn.execute("SELECT id FROM seasons WHERE status='running' LIMIT 2").fetchall()
        if len(rows) > 1:
            raise ValueError("有多个进行中的季度，无法确定原数据归属，请先检查季度记录。")
        if rows:
            return rows[0]["id"]
        wiped = conn.execute("SELECT value FROM config WHERE key='season_wiped'").fetchone()
        if not wiped or wiped[0] != "0":
            return None
        last = conn.execute("SELECT id FROM seasons WHERE status='ended' "
                            "ORDER BY COALESCE(ended_ts, 0) DESC, id DESC LIMIT 1").fetchone()
        if not last:
            raise ValueError("找不到待收尾的季度，请先检查季度记录。")
        return last["id"]


def _checked_owner() -> str:
    owner = db.current_bot()
    if db.LEGACY_SINGLE or not owner or owner not in db.list_bot_ids(False):
        raise ValueError("找不到对应的官骰，请先检查官骰设置。")
    return owner


def _path(key: str) -> Path:
    return _season_path(_checked_owner(), key)


def _season_path(owner: str, key: str) -> Path:
    if not re.fullmatch(r"[0-9a-f]{32}", key):
        raise ValueError("找不到这个季度，请重新选择。")
    return db.workspace_path(owner).parent / "seasons" / key / "changri.db"


def routing_paths(keys: list[str]) -> list[tuple[str, Path]]:
    """一条消息只核对一次官骰名单。原库和全部新增季度都必须存在。"""
    owner = _checked_owner()
    paths = [("", db.workspace_path(owner))]
    paths.extend((key, _season_path(owner, key)) for key in keys)
    if any(not path.is_file() for _, path in paths):
        raise FileNotFoundError("找不到季度数据，请先检查备份。")
    return paths


def create_store() -> str:
    """只初始化空库。完成后才返回编号，不从原库复制账号、群或玩家。"""
    key = uuid.uuid4().hex
    path = _path(key)
    path.parent.mkdir(parents=True, exist_ok=False)
    try:
        db.migrate(path)
    except Exception:
        shutil.rmtree(path.parent, ignore_errors=True)
        raise
    return key


@contextmanager
def use_store(key: str):
    """仅用于明确选中的新增季度，作用域结束（包括异常）时恢复之前的选择。"""
    path = _path(key)
    if not path.is_file():
        raise FileNotFoundError("找不到这个季度的数据，请先检查备份。")
    token = db._season_store.set((db.current_bot(), path))
    try:
        yield
    finally:
        db._season_store.reset(token)


def list_keys() -> list[str]:
    """当前官骰已有的新增季度，原季度单独处理。"""
    owner = db.current_bot()
    if not owner or db.LEGACY_SINGLE:
        return []
    root = db.workspace_path(owner).parent / "seasons"
    keys = []
    for folder in root.iterdir() if root.exists() else ():
        if re.fullmatch(r"[0-9a-f]{32}", folder.name):
            if not (folder / "changri.db").is_file():
                raise FileNotFoundError("找不到季度数据，请先检查备份。")
            keys.append(folder.name)
    return sorted(keys)


@contextmanager
def original():
    """整机备份等操作临时回到原库，完成后恢复发起操作的季度。"""
    token = db._season_store.set(None)
    try:
        yield
    finally:
        db._season_store.reset(token)
