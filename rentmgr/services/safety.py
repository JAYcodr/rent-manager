"""备份、恢复、关闭轮转：只处理 rent.db，不含通知配置。"""

from __future__ import annotations

import datetime as dt
import os
import sqlite3
from typing import Any

from rentmgr.db.backup import _quick_check_ok, assert_database_integrity, backup_has_business_data
from rentmgr.db.connection import get_connection, init_db
from rentmgr.db.connection_paths import _resolve_db_path
from rentmgr.db.datadir import database_fingerprint
from rentmgr.db.errors import DatabaseIntegrityError, SchemaTooNewError
from rentmgr.db.schema import _SCHEMA_VERSION

_AUTO_BACKUP_KEEP = 7
_AUTO_BACKUP_MARK = ".auto-"


def _sqlite_backup_to(source_path: str, dest_path: str) -> None:
    parent = os.path.dirname(os.path.abspath(dest_path))
    if parent:
        os.makedirs(parent, exist_ok=True)
    tmp_path = f"{dest_path}.tmp-{os.getpid()}-{dt.datetime.now().strftime('%H%M%S%f')}"
    source: sqlite3.Connection | None = None
    dest: sqlite3.Connection | None = None
    try:
        source = sqlite3.connect(source_path)
        dest = sqlite3.connect(tmp_path)
        source.backup(dest)
        dest.commit()
    except Exception:
        if dest is not None:
            try:
                dest.close()
            except sqlite3.Error:
                pass
            dest = None
        if os.path.isfile(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass
        raise
    finally:
        if dest is not None:
            dest.close()
        if source is not None:
            source.close()
    os.replace(tmp_path, dest_path)


def validate_backup_database(backup_path: str) -> dict[str, Any]:
    """严格校验待恢复的备份文件，拒绝 0 字节、空库、无业务表、版本过高或外键损坏的文件。"""
    if not os.path.isfile(backup_path):
        raise ValueError(f"找不到备份文件：{backup_path}")
    if os.path.getsize(backup_path) <= 0:
        raise DatabaseIntegrityError("这份备份文件为空（0 字节），已拒绝恢复以保护现有数据。")
    probe: sqlite3.Connection | None = None
    try:
        probe = sqlite3.connect(backup_path)
        ok, detail = _quick_check_ok(probe)
        if not ok:
            raise DatabaseIntegrityError(
                f"这份备份未通过完整性检查，已取消恢复。\n检查结果：{detail}"
            )
        version = int(probe.execute("PRAGMA user_version").fetchone()[0])
        if version <= 0:
            raise DatabaseIntegrityError(
                "这份备份不是有效的租房管家数据库（缺少结构版本号），已取消恢复。"
            )
        if version > _SCHEMA_VERSION:
            raise SchemaTooNewError(
                f"这份备份的数据库版本（v{version}）高于当前程序支持的版本（v{_SCHEMA_VERSION}），已取消恢复。"
            )
        tables = {
            str(row[0])
            for row in probe.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            )
        }
        required = {"rooms", "bills", "meter_readings"}
        missing = required - tables
        if missing:
            raise DatabaseIntegrityError(
                f"这份备份缺少必要的业务表（{', '.join(sorted(missing))}），已取消恢复。"
            )
        fk_rows = probe.execute("PRAGMA foreign_key_check").fetchall()
        if fk_rows:
            raise DatabaseIntegrityError(
                f"这份备份存在 {len(fk_rows)} 条孤儿外键记录，数据不完整，已取消恢复。"
            )
    except (DatabaseIntegrityError, SchemaTooNewError):
        raise
    except sqlite3.Error as exc:
        raise DatabaseIntegrityError(
            f"无法读取该备份文件，它可能不是有效的 SQLite 数据库：{exc}"
        ) from exc
    finally:
        if probe is not None:
            probe.close()
    return database_fingerprint(backup_path)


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
    validate_backup_database(backup)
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
    """关闭时自动备份；只保留最近 keep 份 ``rent.db.auto-*.bak``。

    保护规则（P0-6(b)）：若当前主库完全为空（无房源/账单/抄表）且目录中已存在
    含业务数据的自动备份，则拒绝写入空备份与轮转删除，避免好备份被空备份挤掉。
    """
    current = _resolve_db_path(db_path)
    if not os.path.isfile(current):
        return None
    directory = os.path.dirname(current) or "."
    prefix = os.path.basename(current) + _AUTO_BACKUP_MARK
    existing_autos: list[str] = []
    try:
        for name in os.listdir(directory):
            if name.startswith(prefix) and name.endswith(".bak"):
                existing_autos.append(os.path.join(directory, name))
    except OSError:
        existing_autos = []
    if not backup_has_business_data(current):
        if any(backup_has_business_data(item) for item in existing_autos):
            return None
    stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    dest = f"{current}{_AUTO_BACKUP_MARK}{stamp}.bak"
    _sqlite_backup_to(current, dest)
    autos = existing_autos + [dest]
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
