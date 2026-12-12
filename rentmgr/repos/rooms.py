"""房源 rooms 表 CRUD。"""

from __future__ import annotations

import sqlite3
from typing import Any, Mapping

from rentmgr.db.connection import get_connection
from rentmgr.db.schema import _ROOM_COLUMNS, _ROOM_DATE_COLUMNS, _ROOM_MONEY_COLUMNS
from rentmgr.domain.constants import ROOM_STATUS_RENTED
from rentmgr.domain.money import _norm_money
from rentmgr.domain.norms import (
    _clean_text,
    _norm_date,
    _norm_id,
    _norm_room_status,
)

from rentmgr.repos.common import _fetch_all, _fetch_one


PAY_CYCLE_MONTHS = (1, 3, 6, 12)
PAY_CYCLE_LABELS = {1: "月付", 3: "季付", 6: "半年付", 12: "年付"}


def _norm_pay_cycle(value: Any) -> int:
    if value is None or value == "":
        return 1
    if isinstance(value, str):
        text = value.strip()
        for months, label in PAY_CYCLE_LABELS.items():
            if text == label:
                return months
        value = text
    try:
        months = int(value)
    except (TypeError, ValueError):
        raise ValueError("付款周期只能是月付、季付、半年付或年付") from None
    if months not in PAY_CYCLE_MONTHS:
        raise ValueError("付款周期只能是月付、季付、半年付或年付")
    return months


def pay_cycle_months(room: Mapping[str, Any] | None) -> int:
    if not room:
        return 1
    try:
        return _norm_pay_cycle(room.get("pay_cycle", 1))
    except ValueError:
        return 1


def _norm_room_values(fields: Mapping[str, Any]) -> dict[str, Any]:
    values: dict[str, Any] = {}
    for field, value in fields.items():
        if field not in _ROOM_COLUMNS:
            raise ValueError(f"rooms 表没有字段：{field}")
        if field == "room_no":
            text = _clean_text(value)
            if not text:
                raise ValueError("房号不能为空")
            values[field] = text
        elif field == "status":
            values[field] = _norm_room_status(value)
        elif field in _ROOM_MONEY_COLUMNS:
            values[field] = _norm_money(value, field)
        elif field in _ROOM_DATE_COLUMNS:
            values[field] = _norm_date(value, field)
        elif field == "pay_cycle":
            values[field] = _norm_pay_cycle(value)
        else:  # tenant_name / phone / notes / fixed_fee_note
            values[field] = _clean_text(value)
    return values


def add_room(
    room_no: str,
    tenant_name: str = "",
    phone: str = "",
    monthly_rent: float = 0.0,
    deposit: float = 0.0,
    water_price: float = 0.0,
    electric_price: float = 0.0,
    fixed_fee: float = 0.0,
    start_date: str = "",
    end_date: str = "",
    next_pay_date: str = "",
    status: str = ROOM_STATUS_RENTED,
    notes: str = "",
    hot_water_price: float = 0.0,
    fixed_fee_note: str = "",
    pay_cycle: int = 1,
    *,
    conn: sqlite3.Connection | None = None,
) -> int:
    """新增房源，返回新记录 id。房号重复会抛出 ValueError。

    传入 ``conn`` 时复用外部事务（批量灌库/迁移脚本可用）。
    """
    values = _norm_room_values(
        {
            "room_no": room_no,
            "tenant_name": tenant_name,
            "phone": phone,
            "monthly_rent": monthly_rent,
            "deposit": deposit,
            "water_price": water_price,
            "electric_price": electric_price,
            "hot_water_price": hot_water_price,
            "fixed_fee": fixed_fee,
            "start_date": start_date,
            "end_date": end_date,
            "next_pay_date": next_pay_date,
            "status": status,
            "notes": notes,
            "fixed_fee_note": fixed_fee_note,
            "pay_cycle": pay_cycle,
        }
    )
    columns = ", ".join(_ROOM_COLUMNS)
    placeholders = ", ".join("?" for _ in _ROOM_COLUMNS)
    params = tuple(values[column] for column in _ROOM_COLUMNS)

    def _do_insert(active_conn: sqlite3.Connection) -> int:
        duplicated = active_conn.execute(
            "SELECT 1 FROM rooms WHERE room_no = ?", (values["room_no"],)
        ).fetchone()
        if duplicated is not None:
            raise ValueError(f"房号已存在：{values['room_no']}")
        cursor = active_conn.execute(
            f"INSERT INTO rooms ({columns}) VALUES ({placeholders})", params
        )
        return int(cursor.lastrowid)

    if conn is not None:
        return _do_insert(conn)
    with get_connection() as owned:
        return _do_insert(owned)


def get_room(room_id: int) -> dict | None:
    """按 id 查询房源，不存在返回 None。"""
    room_id = _norm_id(room_id, "room_id")
    with get_connection() as conn:
        return _fetch_one(conn, "SELECT * FROM rooms WHERE id = ?", (room_id,))


def get_room_by_no(room_no: str) -> dict | None:
    """按房号查询房源，不存在返回 None。"""
    text = _clean_text(room_no)
    if not text:
        return None
    with get_connection() as conn:
        return _fetch_one(
            conn, "SELECT * FROM rooms WHERE room_no = ?", (text,)
        )


def list_rooms(status: str | None = None) -> list[dict]:
    """列出房源；status 为“在租”或“空置”时按状态筛选。"""
    sql = "SELECT * FROM rooms"
    params: list[Any] = []
    if status is not None:
        sql += " WHERE status = ?"
        params.append(_norm_room_status(status))
    sql += " ORDER BY room_no COLLATE NOCASE ASC, id ASC"
    with get_connection() as conn:
        return _fetch_all(conn, sql, tuple(params))


def update_room(
    room_id: int, *, conn: sqlite3.Connection | None = None, **fields: Any
) -> bool:
    """更新房源字段，返回是否命中记录。

    支持字段：room_no、tenant_name、phone、monthly_rent、deposit、
    water_price、electric_price、hot_water_price、fixed_fee、start_date、
    end_date、next_pay_date、status、notes。
    """
    room_id = _norm_id(room_id, "room_id")
    changes = _norm_room_values(fields)
    if not changes:
        raise ValueError("没有需要更新的房源字段")
    def _apply(active: sqlite3.Connection) -> bool:
        if active.execute("SELECT 1 FROM rooms WHERE id = ?", (room_id,)).fetchone() is None:
            return False
        if "room_no" in changes:
            duplicated = active.execute(
                "SELECT 1 FROM rooms WHERE room_no = ? AND id <> ?",
                (changes["room_no"], room_id),
            ).fetchone()
            if duplicated is not None:
                raise ValueError(f"房号已存在：{changes['room_no']}")
        assignments = ", ".join(f"{column} = ?" for column in changes)
        cursor = active.execute(
            f"UPDATE rooms SET {assignments} WHERE id = ?",
            (*changes.values(), room_id),
        )
        return cursor.rowcount > 0

    if conn is not None:
        return _apply(conn)
    with get_connection() as owned:
        return _apply(owned)


def room_history_counts(room_id: int) -> dict[str, int]:
    """返回该房源的账单、抄表、结算单与支出数，供删除护栏使用。"""
    room_id = _norm_id(room_id, "room_id")
    with get_connection() as conn:
        bills = int(
            conn.execute(
                "SELECT COUNT(*) FROM bills WHERE room_id = ?", (room_id,)
            ).fetchone()[0]
        )
        meters = int(
            conn.execute(
                "SELECT COUNT(*) FROM meter_readings WHERE room_id = ?",
                (room_id,),
            ).fetchone()[0]
        )
        settlements = int(
            conn.execute(
                "SELECT COUNT(*) FROM settlements WHERE room_id = ?",
                (room_id,),
            ).fetchone()[0]
        )
        expenses = int(
            conn.execute(
                "SELECT COUNT(*) FROM expenses WHERE room_id = ?",
                (room_id,),
            ).fetchone()[0]
        )
    return {
        "bills": bills,
        "meters": meters,
        "settlements": settlements,
        "expenses": expenses,
    }


def deactivate_room(room_id: int) -> bool:
    """停用房源：改为空置，保留历史账单与抄表。"""
    return update_room(room_id, status="空置")


def delete_room(room_id: int) -> bool:
    """删除尚无账单、尚无抄表的空房源。

    有历史时拒绝删除，避免外键级联清空账单。请改用 ``deactivate_room``。
    """
    room_id = _norm_id(room_id, "room_id")
    with get_connection() as conn:
        exists = conn.execute(
            "SELECT 1 FROM rooms WHERE id = ?", (room_id,)
        ).fetchone()
        if exists is None:
            return False
        bills = int(
            conn.execute(
                "SELECT COUNT(*) FROM bills WHERE room_id = ?", (room_id,)
            ).fetchone()[0]
        )
        meters = int(
            conn.execute(
                "SELECT COUNT(*) FROM meter_readings WHERE room_id = ?",
                (room_id,),
            ).fetchone()[0]
        )
        settlements = int(
            conn.execute(
                "SELECT COUNT(*) FROM settlements WHERE room_id = ?",
                (room_id,),
            ).fetchone()[0]
        )
        expenses = int(
            conn.execute(
                "SELECT COUNT(*) FROM expenses WHERE room_id = ?",
                (room_id,),
            ).fetchone()[0]
        )
        if bills or meters or settlements or expenses:
            raise ValueError(
                "这套房已有账单、抄表、退租结算或支出记录，不能直接删除，以免历史账目被清空。"
                "请改用「停用」，房间会变为空置，旧账仍保留。"
            )
        cursor = conn.execute("DELETE FROM rooms WHERE id = ?", (room_id,))
        return cursor.rowcount > 0