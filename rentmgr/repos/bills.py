"""账单 bills 表 CRUD。"""

from __future__ import annotations

import sqlite3
from typing import Any, Mapping

from rentmgr.db.connection import get_connection
from rentmgr.db.schema import _BILL_COLUMNS, _BILL_FEE_COLUMNS, _BILL_READING_COLUMNS
from rentmgr.domain.constants import (
    BILL_STATUS_PAID,
    BILL_STATUS_PARTIAL,
    BILL_STATUS_UNPAID,
)
from rentmgr.domain.money import _bill_total, _norm_money
from rentmgr.domain.norms import (
    _clean_text,
    _norm_bill_status,
    _norm_date,
    _norm_id,
    _norm_limit,
    _norm_month,
)

from rentmgr.repos.common import (
    _fetch_all,
    _fetch_one,
    _require_room,
    _today_iso,
)


def _norm_bill_values(fields: Mapping[str, Any]) -> dict[str, Any]:
    values: dict[str, Any] = {}
    for field, value in fields.items():
        if field not in _BILL_COLUMNS:
            raise ValueError(f"bills 表没有字段：{field}")
        if field == "bill_month":
            values[field] = _norm_month(value)
        elif field == "status":
            values[field] = _norm_bill_status(value)
        elif field in (
            "due_date",
            "paid_date",
            "reading_date",
            "rent_start_date",
            "rent_end_date",
        ):
            values[field] = _norm_date(value, field)
        elif field in _BILL_READING_COLUMNS:
            if value is None or _clean_text(value) == "":
                values[field] = None
            else:
                values[field] = _norm_money(value, field)
        elif field == "total_amount":
            values[field] = _norm_money(value, field)
        elif field in (
            "rent_calc_note",
            "tenant_name",
            "payment_method",
            "extra_fee_note",
        ):
            values[field] = _clean_text(value)
        elif field in ("pay_advance_from", "pay_advance_to"):
            values[field] = _norm_date(value, field)
        elif field == "pay_advanced":
            values[field] = 1 if str(value).strip() not in ("", "0", "False", "false") else 0
        elif field in ("paid_amount", "waive_amount"):
            values[field] = _norm_money(value, field)
        else:  # 各金额与用量字段
            values[field] = _norm_money(value, field)
    return values


def add_bill(
    room_id: int,
    bill_month: str,
    rent_amount: float = 0.0,
    water_usage: float = 0.0,
    water_fee: float = 0.0,
    electric_usage: float = 0.0,
    electric_fee: float = 0.0,
    other_fee: float = 0.0,
    total_amount: float | None = None,
    due_date: str = "",
    status: str = BILL_STATUS_UNPAID,
    paid_date: str = "",
    reading_date: str = "",
    prev_water_reading: float | None = None,
    prev_electric_reading: float | None = None,
    current_water_reading: float | None = None,
    current_electric_reading: float | None = None,
    hot_water_usage: float = 0.0,
    hot_water_fee: float = 0.0,
    prev_hot_water_reading: float | None = None,
    current_hot_water_reading: float | None = None,
    rent_start_date: str = "",
    rent_end_date: str = "",
    rent_calc_note: str = "",
    tenant_name: str | None = None,
    extra_fee_note: str = "",
    *,
    conn: sqlite3.Connection | None = None,
) -> int:
    """新增账单，返回新记录 id。

    * total_amount 为 None 时自动按“房租 + 水费 + 电费 + 热水费 + 其他”合计。
    * 同一房间同一账单月份只允许一张账单。
    * 状态为“已收”且未填实收日期时，默认实收日期为今天；
      状态为“未收”却填了实收日期会报错。
    * reading_date 与水/电/热水读数参数用于保存出账时的抄表快照。
    * rent_start_date / rent_end_date / rent_calc_note 保存租金结算周期与说明。
    * 传入 ``conn`` 时复用外部事务（用于与抄表同事务写入）。
    """
    room_id = _norm_id(room_id, "room_id")
    bill_month = _norm_month(bill_month)
    values = _norm_bill_values(
        {
            "bill_month": bill_month,
            "rent_amount": rent_amount,
            "water_usage": water_usage,
            "water_fee": water_fee,
            "electric_usage": electric_usage,
            "electric_fee": electric_fee,
            "hot_water_usage": hot_water_usage,
            "hot_water_fee": hot_water_fee,
            "other_fee": other_fee,
            "due_date": due_date,
            "status": status,
            "paid_date": paid_date,
            "reading_date": reading_date,
            "prev_water_reading": prev_water_reading,
            "prev_electric_reading": prev_electric_reading,
            "current_water_reading": current_water_reading,
            "current_electric_reading": current_electric_reading,
            "prev_hot_water_reading": prev_hot_water_reading,
            "current_hot_water_reading": current_hot_water_reading,
            "rent_start_date": rent_start_date,
            "rent_end_date": rent_end_date,
            "rent_calc_note": rent_calc_note,
            "tenant_name": "" if tenant_name is None else tenant_name,
            "paid_amount": 0,
            "waive_amount": 0,
            "payment_method": "",
            "pay_advanced": 0,
            "pay_advance_from": "",
            "pay_advance_to": "",
            "extra_fee_note": extra_fee_note,
        }
    )
    if total_amount is None:
        values["total_amount"] = _bill_total(
            values["rent_amount"],
            values["water_fee"],
            values["electric_fee"],
            values["other_fee"],
            values["hot_water_fee"],
        )
    else:
        values["total_amount"] = _norm_money(total_amount, "total_amount")

    if values["status"] == BILL_STATUS_PAID:
        if not values["paid_date"]:
            values["paid_date"] = _today_iso()
        values["paid_amount"] = values["total_amount"]
    elif values["status"] == BILL_STATUS_PARTIAL:
        if not values["paid_date"]:
            values["paid_date"] = _today_iso()
    elif values["paid_date"]:
        raise ValueError("未收账单不应填写实收日期")

    if values["rent_start_date"] and values["rent_end_date"]:
        if values["rent_end_date"] < values["rent_start_date"]:
            raise ValueError(
                "租金结算结束日不能早于开始日："
                f"{values['rent_end_date']} < {values['rent_start_date']}"
            )

    insert_columns = ("room_id",) + _BILL_COLUMNS
    columns = ", ".join(insert_columns)
    placeholders = ", ".join("?" for _ in insert_columns)
    def _insert_params() -> tuple[Any, ...]:
        return (
            room_id,
            *(values[column] for column in _BILL_COLUMNS),
        )

    def _do_insert(active_conn: sqlite3.Connection) -> int:
        if not active_conn.in_transaction:
            active_conn.execute("BEGIN IMMEDIATE")
        _require_room(active_conn, room_id)
        if not values["tenant_name"]:
            room_row = active_conn.execute(
                "SELECT tenant_name FROM rooms WHERE id = ?", (room_id,)
            ).fetchone()
            values["tenant_name"] = str(
                (room_row["tenant_name"] if room_row is not None else "") or ""
            )
        _raise_if_same_month_conflict(
            active_conn,
            room_id=room_id,
            bill_month=bill_month,
            rent_start=values["rent_start_date"],
            rent_end=values["rent_end_date"],
            rent_amount=float(values["rent_amount"] or 0),
            rent_calc_note=str(values["rent_calc_note"] or ""),
        )
        if values["rent_start_date"] and values["rent_end_date"]:
            _raise_if_rent_overlap(
                active_conn,
                room_id=room_id,
                rent_start=values["rent_start_date"],
                rent_end=values["rent_end_date"],
            )
        cursor = active_conn.execute(
            f"INSERT INTO bills ({columns}) VALUES ({placeholders})",
            _insert_params(),
        )
        new_bill_id = int(cursor.lastrowid)
        if values["status"] == BILL_STATUS_PAID and float(values["paid_amount"] or 0) > 0:
            active_conn.execute(
                """
                INSERT INTO bill_payments (
                    bill_id, amount, paid_date, payment_method, note, created_at
                ) VALUES (?, ?, ?, ?, '', '')
                """,
                (
                    new_bill_id,
                    float(values["paid_amount"]),
                    str(values["paid_date"] or ""),
                    str(values["payment_method"] or ""),
                ),
            )
        return new_bill_id

    if conn is not None:
        return _do_insert(conn)
    with get_connection() as owned:
        return _do_insert(owned)


def _raise_if_same_month_conflict(
    conn: sqlite3.Connection,
    *,
    room_id: int,
    bill_month: str,
    rent_start: str,
    rent_end: str,
    rent_amount: float = 0.0,
    rent_calc_note: str = "",
    exclude_bill_id: int | None = None,
) -> None:
    """同月可以有第二张账单，但必须两张都有租金周期且周期不重叠。

    退租纯水电结算单（rent_amount == 0 且标注「退租水电结算」）可与同月常规账单共存。
    没有周期的旧账单无法判断是否重复收费，同月再出账仍拒绝。
    """
    if rent_amount == 0 and not rent_start and not rent_end and rent_calc_note == "退租水电结算":
        return
    rows = conn.execute(
        """
        SELECT id, rent_start_date, rent_end_date, rent_amount, rent_calc_note
        FROM bills
        WHERE room_id = ? AND bill_month = ?
        """,
        (room_id, bill_month),
    ).fetchall()
    for row in rows:
        if exclude_bill_id is not None and int(row["id"]) == exclude_bill_id:
            continue
        old_start = str(row["rent_start_date"] or "")
        old_end = str(row["rent_end_date"] or "")
        old_rent = float(row["rent_amount"] or 0)
        old_note = str(row["rent_calc_note"] or "")
        if old_rent == 0 and not old_start and not old_end and old_note == "退租水电结算":
            continue
        if not rent_start or not rent_end or not old_start or not old_end:
            raise ValueError(
                f"房间已存在 {bill_month} 的账单，且无法确认租金周期不重叠"
            )
        if rent_start <= old_end and rent_end >= old_start:
            raise ValueError(
                f"房间 {bill_month} 已有账单的租金周期与本次重叠"
            )


def _raise_if_rent_overlap(
    conn: sqlite3.Connection,
    *,
    room_id: int,
    rent_start: str,
    rent_end: str,
    exclude_bill_id: int | None = None,
) -> None:
    sql = """
        SELECT b.id, b.bill_month, b.rent_start_date, b.rent_end_date,
               r.room_no
        FROM bills AS b
        JOIN rooms AS r ON r.id = b.room_id
        WHERE b.room_id = ?
          AND b.rent_start_date <> ''
          AND b.rent_end_date <> ''
          AND b.rent_start_date <= ?
          AND b.rent_end_date >= ?
    """
    params: list[Any] = [room_id, rent_end, rent_start]
    if exclude_bill_id is not None:
        sql += " AND b.id <> ?"
        params.append(exclude_bill_id)
    sql += " ORDER BY b.rent_start_date ASC, b.id ASC LIMIT 1"
    overlap = _fetch_one(conn, sql, tuple(params))
    if overlap is None:
        return
    raise ValueError(
        f"房号 {overlap['room_no']} 的租金结算周期 "
        f"{rent_start} 至 {rent_end} "
        f"与已有 {overlap['bill_month']} 账单"
        f"（{overlap['rent_start_date']} 至 "
        f"{overlap['rent_end_date']}）重叠"
    )


def get_bill(bill_id: int) -> dict | None:
    """按 id 查询账单。"""
    bill_id = _norm_id(bill_id, "bill_id")
    with get_connection() as conn:
        return _fetch_one(conn, "SELECT * FROM bills WHERE id = ?", (bill_id,))


def get_bill_by_month(room_id: int, bill_month: str) -> dict | None:
    """按房间 + 账单月份查询账单。"""
    room_id = _norm_id(room_id, "room_id")
    bill_month = _norm_month(bill_month)
    with get_connection() as conn:
        return _fetch_one(
            conn,
            """
            SELECT * FROM bills
            WHERE room_id = ? AND bill_month = ?
            ORDER BY id DESC
            LIMIT 1
            """,
            (room_id, bill_month),
        )


def list_bills(
    room_id: int | None = None,
    status: str | None = None,
    bill_month: str | None = None,
    limit: int | None = None,
) -> list[dict]:
    """列出账单（附带 room_no、tenant_name），按月份从新到旧排序。"""
    sql = """
        SELECT b.*, r.room_no, r.tenant_name AS room_tenant_name
        FROM bills AS b
        LEFT JOIN rooms AS r ON r.id = b.room_id
    """
    conditions: list[str] = []
    params: list[Any] = []
    if room_id is not None:
        conditions.append("b.room_id = ?")
        params.append(_norm_id(room_id, "room_id"))
    if status is not None:
        conditions.append("b.status = ?")
        params.append(_norm_bill_status(status))
    if bill_month is not None:
        conditions.append("b.bill_month = ?")
        params.append(_norm_month(bill_month))
    if conditions:
        sql += " WHERE " + " AND ".join(conditions)
    sql += " ORDER BY b.bill_month DESC, r.room_no COLLATE NOCASE ASC, b.id DESC"
    limit = _norm_limit(limit)
    if limit is not None:
        sql += " LIMIT ?"
        params.append(limit)
    with get_connection() as conn:
        rows = _fetch_all(conn, sql, tuple(params))
    for row in rows:
        if not str(row.get("room_no") or "").strip():
            row["room_no"] = f"(已删房源#{row.get('room_id', '')})"
        if not str(row.get("tenant_name") or "").strip():
            row["tenant_name"] = row.get("room_tenant_name") or ""
    return rows


def update_bill(bill_id: int, **fields: Any) -> bool:
    """更新账单字段，返回是否命中记录。

    * 未显式给 total_amount、但修改了房租/水费/电费/热水费/其他费用时，自动重算合计。
    * 改为“已收”且原来没有实收日期时，自动填入今天。
    * 改为“未收”时，自动清空实收日期（除非同时显式给了 paid_date）。
    """
    bill_id = _norm_id(bill_id, "bill_id")
    changes = _norm_bill_values(fields)
    if not changes:
        raise ValueError("没有需要更新的账单字段")

    with get_connection() as conn:
        current = _fetch_one(conn, "SELECT * FROM bills WHERE id = ?", (bill_id,))
        if current is None:
            return False

        fee_changed = any(field in changes for field in _BILL_FEE_COLUMNS) or (
            "total_amount" in changes
        )
        if fee_changed and str(current.get("status") or "") in (
            BILL_STATUS_PAID,
            BILL_STATUS_PARTIAL,
        ):
            raise ValueError("已收款的账单不能改房租或水电金额。请先撤销收款。")

        if "total_amount" not in changes and any(
            field in changes for field in _BILL_FEE_COLUMNS
        ):
            merged = {**current, **changes}
            changes["total_amount"] = _bill_total(
                merged["rent_amount"],
                merged["water_fee"],
                merged["electric_fee"],
                merged["other_fee"],
                merged["hot_water_fee"],
            )

        if "status" in changes:
            if (
                changes["status"] == BILL_STATUS_PAID
                and "paid_date" not in changes
                and not current["paid_date"]
            ):
                changes["paid_date"] = _today_iso()
            elif changes["status"] == BILL_STATUS_UNPAID and "paid_date" not in changes:
                changes["paid_date"] = ""
            if changes["status"] == BILL_STATUS_UNPAID:
                if "paid_amount" not in changes:
                    changes["paid_amount"] = 0
                if "waive_amount" not in changes:
                    changes["waive_amount"] = 0
                if "payment_method" not in changes:
                    changes["payment_method"] = ""
                if "pay_advanced" not in changes:
                    changes["pay_advanced"] = 0
                if "pay_advance_from" not in changes:
                    changes["pay_advance_from"] = ""
                if "pay_advance_to" not in changes:
                    changes["pay_advance_to"] = ""
            elif (
                changes["status"] == BILL_STATUS_PAID
                and "paid_amount" not in changes
            ):
                total = changes.get("total_amount", current["total_amount"])
                waive = changes.get("waive_amount", current.get("waive_amount") or 0)
                changes["paid_amount"] = _norm_money(
                    float(total) - float(waive), "paid_amount"
                )

        merged = {**current, **changes}
        rent_start = str(merged.get("rent_start_date") or "")
        rent_end = str(merged.get("rent_end_date") or "")
        if rent_start and rent_end:
            if rent_end < rent_start:
                raise ValueError(
                    "租金结算结束日不能早于开始日："
                    f"{rent_end} < {rent_start}"
                )
            if (
                "rent_start_date" in changes
                or "rent_end_date" in changes
                or "bill_month" in changes
            ):
                _raise_if_same_month_conflict(
                    conn,
                    room_id=int(current["room_id"]),
                    bill_month=str(merged.get("bill_month") or ""),
                    rent_start=rent_start,
                    rent_end=rent_end,
                    exclude_bill_id=bill_id,
                )
                _raise_if_rent_overlap(
                    conn,
                    room_id=int(current["room_id"]),
                    rent_start=rent_start,
                    rent_end=rent_end,
                    exclude_bill_id=bill_id,
                )

        assignments = ", ".join(f"{column} = ?" for column in changes)
        cursor = conn.execute(
            f"UPDATE bills SET {assignments} WHERE id = ?",
            (*changes.values(), bill_id),
        )
        return cursor.rowcount > 0


def delete_bill(bill_id: int) -> bool:
    """删除未收账单，返回是否命中记录。已收账单拒绝删除。"""
    bill_id = _norm_id(bill_id, "bill_id")
    with get_connection() as conn:
        row = conn.execute(
            "SELECT status, paid_amount, waive_amount FROM bills WHERE id = ?",
            (bill_id,),
        ).fetchone()
        if row is None:
            return False
        collected = float(row["paid_amount"] or 0) + float(row["waive_amount"] or 0)
        if str(row["status"]) in (BILL_STATUS_PAID, BILL_STATUS_PARTIAL) or collected > 0:
            raise ValueError(
                "已收款或已抹零的账单不能删除，以免对账记录丢失。"
                "若标错了，请先撤销收款。"
            )
        cursor = conn.execute("DELETE FROM bills WHERE id = ?", (bill_id,))
        return cursor.rowcount > 0


def find_overlapping_rent_bills(
    room_id: int,
    rent_start_date: str,
    rent_end_date: str,
    exclude_bill_id: int | None = None,
) -> list[dict]:
    """查找同一房源租金结算周期与给定区间重叠的已有账单。

    区间均为闭区间（含首尾）。未填写结算周期的旧账单不参与重叠判断。
    """
    room_id = _norm_id(room_id, "room_id")
    start = _norm_date(rent_start_date, "rent_start_date", required=True)
    end = _norm_date(rent_end_date, "rent_end_date", required=True)
    if end < start:
        raise ValueError(
            f"rent_end_date 不能早于 rent_start_date：{end} < {start}"
        )
    sql = """
        SELECT b.*, r.room_no, r.tenant_name
        FROM bills AS b
        JOIN rooms AS r ON r.id = b.room_id
        WHERE b.room_id = ?
          AND b.rent_start_date <> ''
          AND b.rent_end_date <> ''
          AND b.rent_start_date <= ?
          AND b.rent_end_date >= ?
    """
    params: list[Any] = [room_id, end, start]
    if exclude_bill_id is not None:
        sql += " AND b.id <> ?"
        params.append(_norm_id(exclude_bill_id, "exclude_bill_id"))
    sql += " ORDER BY b.rent_start_date ASC, b.id ASC"
    with get_connection() as conn:
        _require_room(conn, room_id)
        return _fetch_all(conn, sql, tuple(params))