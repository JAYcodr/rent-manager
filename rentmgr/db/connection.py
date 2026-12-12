"""SQLite 连接与 init_db。"""

from __future__ import annotations

import os
import sqlite3
from contextlib import contextmanager
from typing import Iterator

from rentmgr.db.backup import _backup_db_before_upgrade, _format_backup_hint, assert_database_integrity
from rentmgr.db.connection_paths import _BUSY_TIMEOUT_MS, _resolve_db_path
from rentmgr.db.errors import (
    DatabaseIntegrityError,
    SchemaTooNewError,
    UpgradeBackupError,
)
from rentmgr.db.schema import _SCHEMA_VERSION, _assert_schema_version_supported, _create_schema


@contextmanager
def get_connection(
    db_path: str | os.PathLike[str] | None = None,
) -> Iterator[sqlite3.Connection]:
    """获取一个自动提交 / 回滚的数据库连接上下文。

    写事务使用 ``isolation_level="IMMEDIATE"``（即 BEGIN IMMEDIATE），
    配合 ``busy_timeout``，降低多连接同时写入时的损坏/交错风险。

    一般业务代码不需要直接使用它；需要把多步写操作放进同一事务时可以用::

        with get_connection() as conn:
            conn.execute(...)
            conn.execute(...)
    """
    path = _resolve_db_path(db_path)
    # IMMEDIATE：一有写操作即抢 RESERVED 锁，避免多写者交错半截事务。
    conn = sqlite3.connect(path, isolation_level="IMMEDIATE")
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute(f"PRAGMA busy_timeout = {_BUSY_TIMEOUT_MS}")
    try:
        version = int(conn.execute("PRAGMA user_version").fetchone()[0])
        _assert_schema_version_supported(version)
        if 0 < version < _SCHEMA_VERSION:
            # 红线：结构升级前先完整备份。backup API 另开源连接读取，
            # 不依赖 shutil，也不在每次普通访问时额外 peek 建连。
            backup_path = _backup_db_before_upgrade(path, version)
            if not backup_path:
                raise UpgradeBackupError(
                    "升级前备份失败，已停止改写数据库，以免升级后无法恢复。\n"
                    f"数据库：{path}\n"
                    "请确认磁盘空间和目录可写后重试。程序不会在无备份时升级。"
                )
        _create_schema(conn)
        yield conn
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db(db_path: str | os.PathLike[str] | None = None) -> str:
    """初始化数据库（不存在则创建；含版本校验与 quick_check），返回绝对路径。"""
    path = _resolve_db_path(db_path)
    try:
        with get_connection(path) as conn:
            assert_database_integrity(conn, path)
    except (SchemaTooNewError, DatabaseIntegrityError, UpgradeBackupError):
        raise
    except sqlite3.Error as exc:
        # 文件头损坏等会导致无法执行 PRAGMA；同样给出 .bak 指引，不自动覆盖。
        raise DatabaseIntegrityError(
            "无法打开或校验数据库，当前 rent.db 可能已损坏。\n"
            f"错误：{exc}\n"
            "请勿继续写入。程序不会自动覆盖原库。\n"
            f"{_format_backup_hint(path)}"
        ) from exc
    return path

