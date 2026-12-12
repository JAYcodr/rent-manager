"""备份、恢复、关闭轮转：只处理 rent.db，不含通知配置。"""

from __future__ import annotations

import datetime as dt
import os
import sqlite3
from typing import Any

from rentmgr.db.backup import _quick_check_ok, assert_database_integrity
from rentmgr.db.connection import get_connection, init_db
from rentmgr.db.connection_paths import _resolve_db_path
from rentmgr.db.datadir import database_fingerprint
from rentmgr.db.errors import DatabaseIntegrityError

_AUTO_BACKUP_KEEP = 7
_AUTO_BACKUP_MARK = ".auto-"


def _sqlite_backup_to(source_path: str, dest_path: str) -> None:
    parent = os.path.dirname(os.path.abspath(dest_path))
    if parent:
        os.makedirs(parent, exist_ok=True)
    source = sqlite3.connect(source_path)
    dest = sqlite3.connect(dest_path)
    try:
        source.backup(dest)
        dest.commit()
    finally:
        dest.close()
        source.close()


def export_database_backup(
    dest_path: str,
    db_path: str | os.PathLike[str] | None = None,
) -> str:
    """把当前库完整备份到 dest_path（sqlite backup，含 WAL 可见内容）。"""
    source = _resolve_db_path(db_path)
    dest = os.path.abspath(dest_path)
    if os.path.abspath(source) == dest:
        raise ValueError("不能备份到正在使用的数据库文件本身")
    if dest.endswith("notify_config.json"):
        raise ValueError("备份只保存房租数据，不能写成通知配置文件")
    _sqlite_backup_to(source, dest)
    fingerprint = database_fingerprint(dest)
    if not fingerprint.get("ok"):
        raise DatabaseIntegrityError("备份文件未通过完整性检查，请换一个保存位置重试。")
    return dest


def restore_database_from_backup(
    backup_path: str,
    db_path: str | os.PathLike[str] | None = None,
) -> str:
    """用备份替换当前库。先把当前库另存一份；恢复后的检查失败时写回原库。"""
    current = _resolve_db_path(db_path)
    backup = os.path.abspath(backup_path)
    if not os.path.isfile(backup):
        raise ValueError(f"找不到备份文件：{backup}")
    probe = sqlite3.connect(backup)
    try:
        ok, detail = _quick_check_ok(probe)
    finally:
        probe.close()
    if not ok:
        raise DatabaseIntegrityError(
            f"这份备份未通过完整性检查，已取消恢复。\n检查结果：{detail}"
        )
    stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    safety = f"{current}.pre-restore-{stamp}.bak"
    had_current = os.path.isfile(current)
    if had_current:
        _sqlite_backup_to(current, safety)
    try:
        _sqlite_backup_to(backup, current)
        init_db(current)
        with get_connection(current) as conn:
            assert_database_integrity(conn, current)
    except Exception:
        if had_current and os.path.isfile(safety):
            _sqlite_backup_to(safety, current)
        elif not had_current and os.path.isfile(current):
            os.remove(current)
        raise
    return current


def rotate_shutdown_backups(
    db_path: str | os.PathLike[str] | None = None,
    *,
    keep: int = _AUTO_BACKUP_KEEP,
) -> str | None:
    """关闭时自动备份；只保留最近 keep 份 ``rent.db.auto-*.bak``。"""
    current = _resolve_db_path(db_path)
    if not os.path.isfile(current):
        return None
    stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    dest = f"{current}{_AUTO_BACKUP_MARK}{stamp}.bak"
    _sqlite_backup_to(current, dest)
    directory = os.path.dirname(current) or "."
    prefix = os.path.basename(current) + _AUTO_BACKUP_MARK
    autos: list[str] = []
    try:
        names = os.listdir(directory)
    except OSError:
        return dest
    for name in names:
        if name.startswith(prefix) and name.endswith(".bak"):
            autos.append(os.path.join(directory, name))
    autos.sort(key=lambda item: os.path.getmtime(item), reverse=True)
    for stale in autos[keep:]:
        try:
            os.remove(stale)
        except OSError:
            pass
    return dest


def backup_excludes_notify_config(backup_path: str) -> bool:
    """备份是 SQLite 库文件，不是把整个程序目录打包。"""
    if not os.path.isfile(backup_path):
        return False
    try:
        conn = sqlite3.connect(backup_path)
        try:
            conn.execute("SELECT 1 FROM sqlite_master LIMIT 1")
        finally:
            conn.close()
    except sqlite3.Error:
        return False
    return True
