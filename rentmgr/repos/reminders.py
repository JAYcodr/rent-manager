"""启动预警与账单/房源提醒查询。"""

from __future__ import annotations

import datetime as dt
import sqlite3
from typing import Any

from rentmgr.db.connection import get_connection
from rentmgr.domain.constants import BILL_STATUSES_OPEN, ROOM_STATUS_RENTED
from rentmgr.services.payments import bill_outstanding
from rentmgr.domain.norms import _coerce_today, _norm_days

from rentmgr.repos.common import _fetch_all


def get_overdue_bills(
    today: str | dt.date | None = None,
    *,
    conn: sqlite3.Connection | None = None,
) -> list[dict]:
    """筛出已逾期且未收的账单，附带 room_no/tenant_name/phone 与逾期天数。"""
    today_date = _coerce_today(today)
    sql = """
        SELECT b.*, r.room_no, r.tenant_name AS room_tenant_name, r.phone
        FROM bills AS b
        JOIN rooms AS r ON r.id = b.room_id
        WHERE b.status IN (?, ?)
          AND b.due_date <> ''
          AND b.due_date < ?
        ORDER BY b.due_date ASC, r.room_no COLLATE NOCASE ASC
    """
    params = (*BILL_STATUSES_OPEN, today_date.isoformat())
    if conn is not None:
        rows = _fetch_all(conn, sql, params)
    else:
        with get_connection() as owned:
            rows = _fetch_all(owned, sql, params)
    for row in rows:
        if not str(row.get("tenant_name") or "").strip():
            row["tenant_name"] = row.get("room_tenant_name") or ""
        row["days_overdue"] = (
            today_date - dt.date.fromisoformat(row["due_date"])
        ).days
        row["outstanding_amount"] = bill_outstanding(row)
    return rows


def get_due_soon_bills(
    days: int = 7,
    today: str | dt.date | None = None,
    *,
    conn: sqlite3.Connection | None = None,
) -> list[dict]:
    """筛出应交日在今天至 today+days（含）且未收的账单。

    与 get_overdue_bills 互补：后者只看已过应交日；本函数覆盖“即将到期但仍未过期”
    的未收账单，避免房源下次交租日已顺延后漏掉旧账单提醒。
    """
    days = _norm_days(days, "days")
    today_date = _coerce_today(today)
    end_date = today_date + dt.timedelta(days=days)
    sql = """
        SELECT b.*, r.room_no, r.tenant_name AS room_tenant_name, r.phone
        FROM bills AS b
        JOIN rooms AS r ON r.id = b.room_id
        WHERE b.status IN (?, ?)
          AND b.due_date <> ''
          AND b.due_date >= ?
          AND b.due_date <= ?
        ORDER BY b.due_date ASC, r.room_no COLLATE NOCASE ASC
    """
    params = (
        *BILL_STATUSES_OPEN,
        today_date.isoformat(),
        end_date.isoformat(),
    )
    if conn is not None:
        rows = _fetch_all(conn, sql, params)
    else:
        with get_connection() as owned:
            rows = _fetch_all(owned, sql, params)
    for row in rows:
        if not str(row.get("tenant_name") or "").strip():
            row["tenant_name"] = row.get("room_tenant_name") or ""
        row["days_left"] = (
            dt.date.fromisoformat(row["due_date"]) - today_date
        ).days
        row["outstanding_amount"] = bill_outstanding(row)
    return rows


def get_upcoming_pay_rooms(
    days: int = 7,
    today: str | dt.date | None = None,
    *,
    conn: sqlite3.Connection | None = None,
) -> list[dict]:
    """筛出下次交租日不晚于 today+days 的在租房源（含已过交租日）。"""
    days = _norm_days(days, "days")
    today_date = _coerce_today(today)
    end_date = today_date + dt.timedelta(days=days)
    sql = """
        SELECT * FROM rooms
        WHERE status = ?
          AND next_pay_date <> ''
          AND next_pay_date <= ?
        ORDER BY next_pay_date ASC, room_no COLLATE NOCASE ASC
    """
    params = (
        ROOM_STATUS_RENTED,
        end_date.isoformat(),
    )
    if conn is not None:
        rows = _fetch_all(conn, sql, params)
    else:
        with get_connection() as owned:
            rows = _fetch_all(owned, sql, params)
    for row in rows:
        row["days_left"] = (
            dt.date.fromisoformat(row["next_pay_date"]) - today_date
        ).days
    return rows


def get_expiring_contracts(
    days: int = 30,
    today: str | dt.date | None = None,
    *,
    conn: sqlite3.Connection | None = None,
) -> list[dict]:
    """筛出合同到期日不晚于 today+days 的在租房源（含已过期合同）。"""
    days = _norm_days(days, "days")
    today_date = _coerce_today(today)
    end_date = today_date + dt.timedelta(days=days)
    sql = """
        SELECT * FROM rooms
        WHERE status = ?
          AND end_date <> ''
          AND end_date <= ?
        ORDER BY end_date ASC, room_no COLLATE NOCASE ASC
    """
    params = (
        ROOM_STATUS_RENTED,
        end_date.isoformat(),
    )
    if conn is not None:
        rows = _fetch_all(conn, sql, params)
    else:
        with get_connection() as owned:
            rows = _fetch_all(owned, sql, params)
    for row in rows:
        row["days_left"] = (
            dt.date.fromisoformat(row["end_date"]) - today_date
        ).days
    return rows


def get_startup_warnings(
    today: str | dt.date | None = None,
    pay_days: int = 7,
    contract_days: int = 30,
) -> dict[str, Any]:
    """启动预警汇总：逾期账单、即将到期未收账单、待交租、合同到期。"""
    today_date = _coerce_today(today)
    with get_connection() as conn:
        return {
            "today": today_date.isoformat(),
            "overdue_bills": get_overdue_bills(today_date, conn=conn),
            "due_soon_bills": get_due_soon_bills(
                pay_days, today_date, conn=conn
            ),
            "upcoming_pay_rooms": get_upcoming_pay_rooms(
                pay_days, today_date, conn=conn
            ),
            "expiring_contracts": get_expiring_contracts(
                contract_days, today_date, conn=conn
            ),
        }