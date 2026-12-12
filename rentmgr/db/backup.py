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
    """列出与库同目录及 backups 子目录中的最近备份（按修改时间新→旧）。"""
    path = _resolve_db_path(db_path)
    abs_path = os.path.abspath(path)
    directory = os.path.dirname(abs_path) or "."
    base = os.path.basename(abs_path)
    if not os.path.isdir(directory):
        return []
    candidates: list[str] = []
    seen: set[str] = set()
    sidecars = {base, f"{base}-wal", f"{base}-shm", f"{base}-journal"}

    def _collect(scan_dir: str, *, allow_any_db: bool) -> None:
        if not os.path.isdir(scan_dir):
            return
        try:
            names = os.listdir(scan_dir)
        except OSError:
            return
        for name in names:
            if name in sidecars or name.endswith(".tmp"):
                continue
            low = name.lower()
            is_bak = ".bak" in low
            is_db = allow_any_db and (low.endswith(".db") or low.endswith(".sqlite"))
            if not (is_bak or is_db):
                continue
            full = os.path.abspath(os.path.join(scan_dir, name))
            if full == abs_path or full in seen or not os.path.isfile(full):
                continue
            seen.add(full)
            candidates.append(full)

    _collect(directory, allow_any_db=True)
    _collect(os.path.join(directory, "backups"), allow_any_db=True)

    candidates.sort(key=lambda item: os.path.getmtime(item), reverse=True)
    if limit <= 0:
        return candidates
    return candidates[:limit]


def backup_has_business_data(backup_path: str) -> bool:
    """检查备份文件是否为非空且含业务数据（房源/账单/抄表）的有效 SQLite 库。"""
    if not os.path.isfile(backup_path):
        return False
    try:
        if os.path.getsize(backup_path) <= 0:
            return False
    except OSError:
        return False
    conn: sqlite3.Connection | None = None
    try:
        conn = sqlite3.connect(backup_path)
        ok, _ = _quick_check_ok(conn)
        if not ok:
            return False
        tables = {
            str(row[0])
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            )
        }
        if not {"rooms", "bills"}.issubset(tables):
            return False
        for tbl in ("rooms", "bills", "meter_readings"):
            if tbl in tables:
                cnt = int(conn.execute(f"SELECT COUNT(*) FROM {tbl}").fetchone()[0])
                if cnt > 0:
                    return True
        return False
    except sqlite3.Error:
        return False
    finally:
        if conn is not None:
            try:
                conn.close()
            except sqlite3.Error:
                pass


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
    """启动完整性检查（含外键孤儿校验）；失败时提示最近备份，绝不自动覆盖原库。"""
    ok, detail = _quick_check_ok(conn)
    if not ok:
        path = _resolve_db_path(db_path)
        raise DatabaseIntegrityError(
            "数据库完整性检查失败，当前 rent.db 可能已损坏。\n"
            f"检查结果：{detail}\n"
            "请勿继续写入。程序不会自动覆盖原库。\n"
            f"{_format_backup_hint(path)}"
        )
    try:
        fk_rows = conn.execute("PRAGMA foreign_key_check").fetchall()
    except sqlite3.Error:
        fk_rows = []
    if fk_rows:
        path = _resolve_db_path(db_path)
        sample = ", ".join(f"{r[0]}(rowid={r[1]}->{r[2]})" for r in fk_rows[:3])
        raise DatabaseIntegrityError(
            f"数据库存在 {len(fk_rows)} 条孤儿外键记录（如 {sample}），当前 rent.db 数据不完整。\n"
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

