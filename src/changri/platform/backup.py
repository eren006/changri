"""数据库备份与恢复：全局库 + 每个机器人的原库和新增季度库。用 SQLite 的在线备份，程序开着也能拷出一致的副本。"""
from __future__ import annotations

from contextlib import closing
import hashlib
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


def _sheets(root: Path, files: list[Path]):
    """只接受每份数据库自身引用的图片，不按备份清单里的任意路径读写。"""
    for db in files:
        with closing(sqlite3.connect(db.resolve().as_uri() + "?mode=ro", uri=True)) as c:
            if not c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='sheet_images'").fetchone():
                continue
            for name, in c.execute("SELECT DISTINCT filename FROM sheet_images"):
                if not re.fullmatch(r"\d{1,9}_(gongzhi|erbiao)_\d{1,2}_\d{9,12}\.(jpg|png)", name or ""):
                    raise ValueError("公知或二表的图片名称异常，请先检查原图。")
                yield db.relative_to(root).parent / "sheets" / name


def _picture(root, rel):
    path = root / rel
    if path.resolve() != root.resolve() / rel:
        raise ValueError("公知或二表的图片位置异常，请检查季度目录。")
    return path


def _digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def _save_sheets(data, dest):
    hashes = {}
    for rel in _sheets(dest, databases(dest)):
        src, target = _picture(data, rel), _picture(dest, rel)
        if not src.is_file() or not src.stat().st_size:
            raise ValueError("公知或二表缺少图片，备份未完成。请先找回原图。")
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, target)
        hashes[rel.as_posix()] = _digest(target)
        if hashes[rel.as_posix()] != _digest(src):
            raise ValueError("备份期间图片发生了变化，请暂停提交后重新备份。")
    if hashes:
        (dest / "sheets.json").write_text(json.dumps(hashes), encoding="utf-8")


def _restore_sheets(src, data, files, stage):
    manifest = src / "sheets.json"
    hashes = json.loads(manifest.read_text(encoding="utf-8")) if manifest.exists() else None
    refs = set(_sheets(src, files))
    if hashes is not None and set(hashes) != {r.as_posix() for r in refs}:
        raise ValueError("图片清单与季度资料不一致，请改用完整备份。")
    pending = []
    for rel in refs:
        old, target = _picture(src, rel), _picture(data, rel)
        if hashes is None and not old.exists() and target.is_file():
            continue  # 旧版只备份数据库，原地回退保留现有文件。
        if not old.is_file() or not old.stat().st_size:
            raise ValueError("备份缺少公知或二表图片，请先找回原图。")
        expected = hashes[rel.as_posix()] if hashes is not None else _digest(old)
        if _digest(old) != expected:
            raise ValueError("备份图片已损坏，请改用完整备份。")
        if target.exists():
            if _digest(target) != expected:
                raise ValueError("现有图片和备份同名但内容不同，已停止恢复。请先保留两份图片。")
            continue
        copy = stage / rel
        copy.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(old, copy)
        if _digest(copy) != expected:
            raise ValueError("图片没有复制完整，请检查剩余空间后重试。")
        pending.append((copy, target))
    for copy, target in pending:
        target.parent.mkdir(parents=True, exist_ok=True)
        copy.rename(target)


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
    _save_sheets(data_dir, dest)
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
    # 所有季度和引用的图片都通过检查后，才开始替换数据库。
    data_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=data_dir) as tmp:
        stage = Path(tmp)
        for db in files:
            copy = stage / db.relative_to(src)
            copy.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(db, copy)
            _check(copy)
        _restore_sheets(src, data_dir, files, stage)
        for db in files:
            rel = db.relative_to(src)
            _install(stage / rel, data_dir / rel)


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
