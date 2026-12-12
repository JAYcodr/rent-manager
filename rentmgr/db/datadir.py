"""数据目录：文档目录为默认库位置；旧目录库做最小安全迁移。

测试通过 ``database.DB_PATH`` 覆盖路径时跳过迁移，避免污染本机文档目录。
"""

from __future__ import annotations

import os
import sqlite3
import sys
from typing import Any

from rentmgr.db.connection_paths import (
    APP_DIR,
    DB_FILENAME,
    _application_dir,
    preferred_data_dir,
    preferred_db_path,
)
from rentmgr.db.errors import DataHomeConflictError, DatabaseIntegrityError


def _legacy_db_path() -> str:
    return os.path.join(_application_dir(), DB_FILENAME)


def _facade_db_path() -> str | None:
    for name in ("database", "__main__"):
        facade = sys.modules.get(name)
        if facade is None:
            continue
        if name == "__main__":
            file = str(getattr(facade, "__file__", "") or "").replace("\\", "/")
            if not file.endswith("/database.py"):
                continue
        path = getattr(facade, "DB_PATH", None)
        if path:
            return str(path)
    return None


def _set_facade_db_path(path: str) -> None:
    for name in ("database", "__main__"):
        facade = sys.modules.get(name)
        if facade is None:
            continue
        if name == "__main__":
            file = str(getattr(facade, "__file__", "") or "").replace("\\", "/")
            if not file.endswith("/database.py"):
                continue
        if hasattr(facade, "DB_PATH"):
            facade.DB_PATH = path


def _using_overridden_path() -> bool:
    current = _facade_db_path()
    if not current:
        return False
    preferred = os.path.abspath(preferred_db_path())
    legacy = os.path.abspath(_legacy_db_path())
    resolved = os.path.abspath(current)
    return resolved not in {preferred, legacy}


def _sqlite_backup_copy(source_path: str, dest_path: str) -> None:
    parent = os.path.dirname(dest_path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    if os.path.exists(dest_path):
        raise DatabaseIntegrityError(
            f"目标位置已有文件，拒绝覆盖：{dest_path}"
        )
    source: sqlite3.Connection | None = None
    dest: sqlite3.Connection | None = None
    try:
        source = sqlite3.connect(source_path)
        dest = sqlite3.connect(dest_path)
        source.backup(dest)
        dest.commit()
    except Exception:
        if dest is not None:
            try:
                dest.close()
            except sqlite3.Error:
                pass
            dest = None
        if os.path.isfile(dest_path):
            try:
                os.remove(dest_path)
            except OSError:
                pass
        raise
    finally:
        if dest is not None:
            dest.close()
        if source is not None:
            source.close()


def database_fingerprint(db_path: str) -> dict[str, Any]:
    """房源数、账单数、金额合计、结构版本。用于迁移前后对照。"""
    conn = sqlite3.connect(db_path)
    try:
        ok_rows = conn.execute("PRAGMA quick_check").fetchall()
        ok = (
            len(ok_rows) == 1
            and str(ok_rows[0][0]).lower() == "ok"
        )
        version = int(conn.execute("PRAGMA user_version").fetchone()[0])
        tables = {
            str(row[0])
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            )
        }
        rooms = 0
        bills = 0
        meters = 0
        bill_total = 0.0
        room_nos: tuple[str, ...] = ()
        bill_keys: tuple[tuple[str, str, float], ...] = ()
        if "rooms" in tables:
            rooms = int(conn.execute("SELECT COUNT(*) FROM rooms").fetchone()[0])
            room_nos = tuple(
                str(row[0])
                for row in conn.execute(
                    "SELECT room_no FROM rooms ORDER BY room_no COLLATE NOCASE, id"
                )
            )
        if "bills" in tables:
            bills = int(conn.execute("SELECT COUNT(*) FROM bills").fetchone()[0])
            raw_sum = conn.execute(
                "SELECT COALESCE(SUM(total_amount), 0) FROM bills"
            ).fetchone()[0]
            bill_total = float(raw_sum or 0)
            bill_keys = tuple(
                (
                    str(row[0]),
                    str(row[1]),
                    round(float(row[2] or 0), 2),
                )
                for row in conn.execute(
                    """
                    SELECT r.room_no, b.bill_month, b.total_amount
                    FROM bills AS b
                    JOIN rooms AS r ON r.id = b.room_id
                    ORDER BY r.room_no, b.bill_month, b.id
                    """
                )
            )
        if "meter_readings" in tables:
            meters = int(
                conn.execute("SELECT COUNT(*) FROM meter_readings").fetchone()[0]
            )
        return {
            "ok": ok,
            "user_version": version,
            "rooms": rooms,
            "bills": bills,
            "meters": meters,
            "bill_total": round(bill_total, 2),
            "room_nos": room_nos,
            "bill_keys": bill_keys,
            "content": _content_fingerprint(conn, tables),
        }
    finally:
        conn.close()


def _table_rows(conn: sqlite3.Connection, table: str, tables: set[str]) -> tuple[tuple[Any, ...], ...]:
    if table not in tables:
        return ()
    columns = [
        str(row[1])
        for row in conn.execute(f"PRAGMA table_info({table})")
    ]
    if not columns:
        return ()
    order = "id" if "id" in columns else columns[0]
    selected = ", ".join(columns)
    rows = conn.execute(
        f"SELECT {selected} FROM {table} ORDER BY {order}"
    ).fetchall()
    return tuple(tuple(row) for row in rows)


def _content_fingerprint(conn: sqlite3.Connection, tables: set[str]) -> tuple[Any, ...]:
    """对照房源、账单、抄表、结算和支出的全部字段，避免只比合计。"""
    return tuple(
        _table_rows(conn, table, tables)
        for table in ("rooms", "bills", "meter_readings", "settlements", "expenses", "charge_templates", "bill_payments")
    )


def _fingerprints_match(left: dict[str, Any], right: dict[str, Any]) -> bool:
    keys = (
        "user_version",
        "rooms",
        "bills",
        "meters",
        "bill_total",
        "room_nos",
        "bill_keys",
        "content",
    )
    return all(left.get(key) == right.get(key) for key in keys) and bool(
        left.get("ok") and right.get("ok")
    )


def _retire_legacy_db(legacy_path: str) -> str:
    stamp = __import__("datetime").datetime.now().strftime("%Y%m%d-%H%M%S")
    retired = f"{legacy_path}.migrated-{stamp}"
    index = 1
    while os.path.exists(retired):
        retired = f"{legacy_path}.migrated-{stamp}.{index}"
        index += 1
    os.replace(legacy_path, retired)
    for suffix in ("-wal", "-shm"):
        side = legacy_path + suffix
        if os.path.isfile(side):
            try:
                os.replace(side, retired + suffix)
            except OSError:
                pass
    return retired


def prepare_data_home() -> str:
    """确定本次启动使用的 rent.db 路径，必要时从旧目录迁到文档目录。

    返回最终数据库绝对路径，并写回 database.DB_PATH。
    """
    if _using_overridden_path():
        path = os.path.abspath(_facade_db_path() or preferred_db_path())
        parent = os.path.dirname(path)
        if parent:
            os.makedirs(parent, exist_ok=True)
        return path

    target = os.path.abspath(preferred_db_path())
    legacy = os.path.abspath(_legacy_db_path())
    os.makedirs(os.path.dirname(target), exist_ok=True)

    target_exists = os.path.isfile(target)
    legacy_exists = os.path.isfile(legacy) and legacy != target

    if target_exists and legacy_exists:
        target_fp = database_fingerprint(target)
        legacy_fp = database_fingerprint(legacy)
        if not _fingerprints_match(target_fp, legacy_fp):
            raise DataHomeConflictError(
                "发现两份内容不同的租房数据，程序不会自动合并或覆盖。\n"
                f"文档目录：{target}\n"
                f"旧位置：{legacy}\n"
                "请先备份两份文件，再只保留要继续使用的那一份后重新打开。"
            )
        _retire_legacy_db(legacy)
        _set_facade_db_path(target)
        return target

    if (not target_exists) and legacy_exists:
        source_fp = database_fingerprint(legacy)
        if not source_fp.get("ok"):
            raise DatabaseIntegrityError(
                "旧位置的 rent.db 未通过完整性检查，已停止迁移，原文件未改动。\n"
                f"旧位置：{legacy}"
            )
        _sqlite_backup_copy(legacy, target)
        copied_fp = database_fingerprint(target)
        if not _fingerprints_match(source_fp, copied_fp):
            try:
                os.remove(target)
            except OSError:
                pass
            raise DatabaseIntegrityError(
                "迁移后的数据与旧库不一致，已删除不完整副本，旧库保持原样。\n"
                f"旧位置：{legacy}"
            )
        _retire_legacy_db(legacy)
        _set_facade_db_path(target)
        return target

    _set_facade_db_path(target)
    return target


def data_home_hint() -> str:
    return preferred_data_dir()
