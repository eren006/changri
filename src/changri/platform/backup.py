"""数据库备份与恢复：全局库 + 每个机器人的原库和新增季度库。用 SQLite 的在线备份，程序开着也能拷出一致的副本。"""
from __future__ import annotations

import json
import re
import shutil
import sqlite3
import tempfile
import time
from pathlib import Path

from ..paths import DATA_DIR

KEEP = 5


def databases(data_dir: Path = DATA_DIR) -> list[Path]:
    out = [data_dir / "changri.db"] if (data_dir / "changri.db").exists() else []
    out += sorted((data_dir / "bots").glob("*/changri.db"))
    for folder in sorted((data_dir / "bots").glob("*/seasons/*")):
        if folder.name.startswith(".creating-"):
            continue
        if re.fullmatch("[0-9a-f]{32}", folder.name) and not (folder / "changri.db").is_file():
            raise ValueError("有一个季度缺少数据，请检查后再备份或恢复。")
        if (folder / "changri.db").is_file():
            out.append(folder / "changri.db")
    return out


def _inventory(root: Path, files: list[Path]) -> list[str]:
    return [p.relative_to(root).as_posix() for p in files]


def _check(path: Path) -> None:
    conn = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)
    try:
        if not path.stat().st_size or conn.execute("PRAGMA quick_check").fetchone() != ("ok",):
            raise ValueError("季度备份损坏，请改用另一份完整备份。")
    finally:
        conn.close()


def snapshot(dest: Path, data_dir: Path = DATA_DIR) -> Path:
    """把所有数据库拷到 dest/（保持相对路径），再带上 config.toml 和密钥。返回 dest。"""
    dest.mkdir(parents=True, exist_ok=True)
    files = databases(data_dir)
    multi = any(p.parent.parent.name == "seasons" for p in files)
    if multi and databases(dest):
        raise FileExistsError("这里已经有一份备份，请换一个空目录再试。")
    for db in files:
        target = dest / db.relative_to(data_dir)
        target.parent.mkdir(parents=True, exist_ok=True)
        src, out = sqlite3.connect(db.resolve().as_uri() + "?mode=ro", uri=True, timeout=30), sqlite3.connect(target)
        try:
            src.backup(out)
        finally:
            out.close()
            src.close()
    for name in ("config.toml", ".secret_key"):
        if (data_dir / name).exists():
            shutil.copy2(data_dir / name, dest / name)
    if multi:
        if files != databases(data_dir):
            raise RuntimeError("备份期间季度有变化，请重新备份。")
        (dest / "databases.json").write_text(json.dumps(_inventory(data_dir, files)), encoding="utf-8")
    return dest


def restore(src: Path, data_dir: Path = DATA_DIR) -> None:
    """用 snapshot 拷出来的目录覆盖数据库（程序必须是停着的）。WAL/SHM 一起删掉，免得旧日志被重放。"""
    files = databases(src)
    manifest = src / "databases.json"
    if manifest.exists() or any(p.parent.parent.name == "seasons" for p in files):
        if not manifest.exists() or json.loads(manifest.read_text(encoding="utf-8")) != _inventory(src, files):
            raise ValueError("这份备份缺少季度数据，请改用另一份完整备份。")
        # 先在独立目录复制并检查全部文件，避免后面的季度损坏时已覆盖原季度。
        data_dir.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=data_dir) as tmp:
            stage = Path(tmp)
            for db in files:
                copy = stage / db.relative_to(src)
                copy.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(db, copy)
                _check(copy)
            for db in files:
                rel = db.relative_to(src)
                _install(stage / rel, data_dir / rel)
        return
    for db in files:
        target = data_dir / db.relative_to(src)
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_name(target.name + ".restore")
        shutil.copyfile(db, tmp)
        _install(tmp, target)


def _install(tmp: Path, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    for ext in ("-wal", "-shm"):
        target.with_name(target.name + ext).unlink(missing_ok=True)
    tmp.replace(target)


def _stamp(d: Path) -> str:
    """目录名末尾的时间。不能直接按目录名排：名字里有版本号，按字排 0.23.10 在 0.23.9 前面，
    会把刚做的备份当成最旧的删掉（作者 2026-12-22）。"""
    m = re.search(r"(\d{8}_\d{6})$", d.name)
    return m[1] if m else ""


def make(kind: str, label: str = "", data_dir: Path = DATA_DIR, keep: int = KEEP) -> Path:
    """data/backups/<kind>_<label>_<时间>/，同一种只留最近 keep 份；刚做的这份一定留着（服务器时间往回调过也不会删）。"""
    stamp = time.strftime("%Y%m%d_%H%M%S")
    name = "_".join(x for x in (kind, label, stamp) if x)
    dest = snapshot(data_dir / "backups" / name, data_dir)
    old = sorted((d for d in (data_dir / "backups").glob(f"{kind}_*") if d != dest), key=_stamp, reverse=True)
    for d in old[max(keep - 1, 0):]:
        shutil.rmtree(d, ignore_errors=True)
    return dest
