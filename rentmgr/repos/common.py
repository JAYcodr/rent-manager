"""仓储层共享查询辅助。"""

from __future__ import annotations

import sqlite3
import sys

from rentmgr.domain import norms


def _fetch_one(conn: sqlite3.Connection, sql: str, params: tuple = ()) -> dict | None:
    row = conn.execute(sql, params).fetchone()
    return dict(row) if row is not None else None


def _fetch_all(
    conn: sqlite3.Connection, sql: str, params: tuple = ()
) -> list[dict]:
    return [dict(row) for row in conn.execute(sql, params).fetchall()]


def _today_iso() -> str:
    """读取 ``database`` 门面上的 ``_today_iso``（测试可 patch），与迁出前行为一致。"""
    for name in ("database", "__main__"):
        facade = sys.modules.get(name)
        if facade is None:
            continue
        if name == "__main__":
            file = str(getattr(facade, "__file__", "") or "").replace("\\", "/")
            if not file.endswith("/database.py"):
                continue
        candidate = getattr(facade, "_today_iso", None)
        if callable(candidate):
            return str(candidate())
    return norms._today_iso()


def _require_room(conn: sqlite3.Connection, room_id: int) -> None:
    exists = conn.execute(
        "SELECT 1 FROM rooms WHERE id = ?", (room_id,)
    ).fetchone()
    if exists is None:
        raise ValueError(f"房间不存在：id={room_id}")