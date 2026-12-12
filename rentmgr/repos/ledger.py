"""支出台账与收费模板。金额只做入库量化，不重算历史账单。"""

from __future__ import annotations

from typing import Any

from rentmgr.db.connection import get_connection
from rentmgr.domain.money import _norm_money
from rentmgr.domain.norms import _clean_text, _norm_date, _norm_id
from rentmgr.repos.common import _fetch_all, _fetch_one


def add_expense(
    *,
    expense_date: str,
    amount: Any,
    category: str = "维修",
    room_id: int | None = None,
    note: str = "",
) -> int:
    date_text = _norm_date(expense_date, "expense_date")
    money = _norm_money(amount, "amount")
    if money < 0:
        raise ValueError("支出金额不能为负数")
    category_text = _clean_text(category) or "维修"
    note_text = _clean_text(note)
    room_value = None if room_id is None else _norm_id(room_id, "room_id")
    with get_connection() as conn:
        if room_value is not None:
            found = conn.execute(
                "SELECT id FROM rooms WHERE id = ?", (room_value,)
            ).fetchone()
            if found is None:
                raise ValueError("关联的房源不存在")
        cursor = conn.execute(
            """
            INSERT INTO expenses (expense_date, category, amount, room_id, note)
            VALUES (?, ?, ?, ?, ?)
            """,
            (date_text, category_text, money, room_value, note_text),
        )
        return int(cursor.lastrowid)


def list_expenses(year: int | None = None) -> list[dict]:
    sql = """
        SELECT e.*, r.room_no
        FROM expenses AS e
        LEFT JOIN rooms AS r ON r.id = e.room_id
    """
    params: tuple[Any, ...] = ()
    if year is not None:
        sql += " WHERE e.expense_date >= ? AND e.expense_date <= ?"
        params = (f"{int(year):04d}-01-01", f"{int(year):04d}-12-31")
    sql += " ORDER BY e.expense_date DESC, e.id DESC"
    with get_connection() as conn:
        return _fetch_all(conn, sql, params)


def delete_expense(expense_id: int) -> bool:
    expense_id = _norm_id(expense_id, "expense_id")
    with get_connection() as conn:
        cursor = conn.execute("DELETE FROM expenses WHERE id = ?", (expense_id,))
        return cursor.rowcount > 0


def add_charge_template(
    *,
    name: str,
    monthly_rent: Any = 0,
    water_price: Any = 0,
    electric_price: Any = 0,
    hot_water_price: Any = 0,
    fixed_fee: Any = 0,
) -> int:
    name_text = _clean_text(name)
    if not name_text:
        raise ValueError("模板名称不能为空")
    values = (
        name_text,
        _norm_money(monthly_rent, "monthly_rent"),
        _norm_money(water_price, "water_price"),
        _norm_money(electric_price, "electric_price"),
        _norm_money(hot_water_price, "hot_water_price"),
        _norm_money(fixed_fee, "fixed_fee"),
    )
    with get_connection() as conn:
        exists = conn.execute(
            "SELECT id FROM charge_templates WHERE name = ?", (name_text,)
        ).fetchone()
        if exists is not None:
            raise ValueError("已有同名收费模板")
        cursor = conn.execute(
            """
            INSERT INTO charge_templates (
                name, monthly_rent, water_price, electric_price,
                hot_water_price, fixed_fee
            ) VALUES (?, ?, ?, ?, ?, ?)
            """,
            values,
        )
        return int(cursor.lastrowid)


def list_charge_templates() -> list[dict]:
    with get_connection() as conn:
        return _fetch_all(
            conn,
            "SELECT * FROM charge_templates ORDER BY name COLLATE NOCASE ASC, id ASC",
        )


def get_charge_template(template_id: int) -> dict | None:
    template_id = _norm_id(template_id, "template_id")
    with get_connection() as conn:
        return _fetch_one(
            conn, "SELECT * FROM charge_templates WHERE id = ?", (template_id,)
        )


def delete_charge_template(template_id: int) -> bool:
    template_id = _norm_id(template_id, "template_id")
    with get_connection() as conn:
        cursor = conn.execute(
            "DELETE FROM charge_templates WHERE id = ?", (template_id,)
        )
        return cursor.rowcount > 0
