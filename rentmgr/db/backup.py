"""升级前备份与完整性提示。"""

from __future__ import annotations

import datetime as dt
import os
import sqlite3
from typing import Any

from rentmgr.db.connection_paths import _resolve_db_path
from rentmgr.db.errors import DatabaseIntegrityError
from rentmgr.db.schema import _SCHEMA_VERSION


def find_recent_backups(
    db_path: str | os.PathLike[str] | None = None,
    *,
    limit: int = 5,
) -> list[str]:
    """列出与库同目录、名称含 .bak 的最近备份（按修改时间新→旧）。"""
    path = _resolve_db_path(db_path)
    directory = os.path.dirname(path) or "."
    base = os.path.basename(path)
    if not os.path.isdir(directory):
        return []
    candidates: list[str] = []
    try:
        names = os.listdir(directory)
    except OSError:
        return []
    for name in names:
        if ".bak" not in name:
            continue
        if not (name == f"{base}.bak" or name.startswith(f"{base}.")):
            continue
        full = os.path.join(directory, name)
        if os.path.isfile(full):
            candidates.append(full)
    candidates.sort(key=lambda item: os.path.getmtime(item), reverse=True)
    if limit <= 0:
        return candidates
    return candidates[:limit]


def _format_backup_hint(db_path: str) -> str:
    backups = find_recent_backups(db_path, limit=3)
    if not backups:
        return (
            "未在程序目录找到 .bak 备份。"
            "若你曾手动复制过 rent.db，请用那份副本替换（先关程序，勿自动覆盖）。"
        )
    lines = ["最近备份（请关闭程序后手动复制替换 rent.db，程序不会自动覆盖）："]
    for item in backups:
        lines.append(f"  - {os.path.basename(item)}")
    return "\n".join(lines)


def _quick_check_ok(conn: sqlite3.Connection) -> tuple[bool, str]:
    """运行 PRAGMA quick_check；返回 (是否通过, 原始结果文本)。"""
    try:
        rows = conn.execute("PRAGMA quick_check").fetchall()
    except sqlite3.Error as exc:
        return False, str(exc)
    if not rows:
        return False, "quick_check 无结果"
    texts = [str(row[0]) for row in rows]
    if len(texts) == 1 and texts[0].lower() == "ok":
        return True, texts[0]
    return False, "; ".join(texts)


def assert_database_integrity(
    conn: sqlite3.Connection,
    db_path: str | os.PathLike[str] | None = None,
) -> None:
    """启动完整性检查；失败时提示最近 .bak，绝不自动覆盖原库。"""
    ok, detail = _quick_check_ok(conn)
    if ok:
        return
    path = _resolve_db_path(db_path)
    raise DatabaseIntegrityError(
        "数据库完整性检查失败，当前 rent.db 可能已损坏。\n"
        f"检查结果：{detail}\n"
        "请勿继续写入。程序不会自动覆盖原库。\n"
        f"{_format_backup_hint(path)}"
    )


def _unique_backup_path(db_path: str, from_version: int) -> str:
    """生成不冲突的备份路径（含微秒；若仍冲突则追加序号）。"""
    stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    base = (
        f"{db_path}.pre-v{_SCHEMA_VERSION}-from-v{from_version}-{stamp}.bak"
    )
    if not os.path.exists(base):
        return base
    index = 1
    while True:
        candidate = f"{base}.{index}"
        if not os.path.exists(candidate):
            return candidate
        index += 1


def _backup_db_before_upgrade(db_path: str, from_version: int) -> str | None:
    """升级前用 sqlite3 在线 backup API 完整备份（含 WAL 可见内容）。

    失败时返回 None（不阻断升级）。不再使用 shutil.copy2，避免漏 -wal/-shm
    以及同秒覆写。
    """
    if from_version <= 0 or not os.path.isfile(db_path):
        return None
    backup_path = _unique_backup_path(db_path, from_version)
    source: sqlite3.Connection | None = None
    destination: sqlite3.Connection | None = None
    try:
        source = sqlite3.connect(db_path)
        destination = sqlite3.connect(backup_path)
        source.backup(destination)
    except (OSError, sqlite3.Error):
        if destination is not None:
            try:
                destination.close()
            except sqlite3.Error:
                pass
            destination = None
        if os.path.isfile(backup_path):
            try:
                os.remove(backup_path)
            except OSError:
                pass
        return None
    finally:
        if destination is not None:
            try:
                destination.close()
            except sqlite3.Error:
                pass
        if source is not None:
            try:
                source.close()
            except sqlite3.Error:
                pass
    return backup_path

