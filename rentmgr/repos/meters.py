"""抄表 meter_readings 表 CRUD。"""

from __future__ import annotations

import sqlite3
from typing import Any

from rentmgr.db.connection import get_connection
from rentmgr.db.schema import _METER_COLUMNS
from rentmgr.domain.money import _norm_optional_money
from rentmgr.domain.norms import (
    _clean_text,
    _norm_date,
    _norm_id,
    _norm_limit,
)

from rentmgr.repos.common import (
    _fetch_all,
    _fetch_one,
    _require_room,
    _today_iso,
)

_METER_READING_LABELS = (
    ("water_reading", "冷水表"),
    ("electric_reading", "电表"),
    ("hot_water_reading", "热水表"),
)


def _raise_if_meter_regression(
    conn: sqlite3.Connection,
    *,
    room_id: int,
    record_date: str,
    water_reading: float | None,
    electric_reading: float | None,
    hot_water_reading: float | None,
    exclude_id: int | None = None,
    replaced_columns: set[str] | None = None,
) -> None:
    """拒绝会破坏「读数单调不减」的写入，避免污染最新底数导致下期多收水电。

    对每一项非空读数：不得小于时间轴上更早的上一条，也不得大于更晚的下一条。
    ``exclude_id`` 用于更新时排除自身。新增时按「同日排在已有记录之后」比较。
    """
    values = {
        "water_reading": water_reading,
        "electric_reading": electric_reading,
        "hot_water_reading": hot_water_reading,
    }
    # 新增尚无 id：同日已有记录全部视为更早（新 id 更大）。
    self_id = exclude_id if exclude_id is not None else 2**63 - 1
    for column, label in _METER_READING_LABELS:
        value = values[column]
        if value is None:
            continue
        previous = _fetch_one(
            conn,
            f"""
            SELECT {column} AS reading, record_date, id
            FROM meter_readings
            WHERE room_id = ?
              AND {column} IS NOT NULL
              AND id <> ?
              AND (
                    record_date < ?
                 OR (record_date = ? AND id < ?)
              )
            ORDER BY record_date DESC, id DESC
            LIMIT 1
            """,
            (room_id, self_id if exclude_id is not None else -1, record_date, record_date, self_id),
        )
        skip_previous = replaced_columns is not None and column in replaced_columns
        if (
            not skip_previous
            and previous is not None
            and float(previous["reading"]) - float(value) > 1e-9
        ):
            raise ValueError(
                f"{label}读数 {value:g} 不能小于上期底数 "
                f"{float(previous['reading']):g}"
                f"（{previous['record_date']}）。"
                "若确需换表，请先保留正确底数并在备注说明，"
                "不要把最新读数改低。"
            )
        following = _fetch_one(
            conn,
            f"""
            SELECT {column} AS reading, record_date, id
            FROM meter_readings
            WHERE room_id = ?
              AND {column} IS NOT NULL
              AND id <> ?
              AND (
                    record_date > ?
                 OR (record_date = ? AND id > ?)
              )
            ORDER BY record_date ASC, id ASC
            LIMIT 1
            """,
            (room_id, self_id if exclude_id is not None else -1, record_date, record_date, self_id),
        )
        if following is not None and float(value) - float(following["reading"]) > 1e-9:
            raise ValueError(
                f"{label}读数 {value:g} 不能大于后续底数 "
                f"{float(following['reading']):g}"
                f"（{following['record_date']}），"
                "否则会破坏抄表时间轴。"
            )


def _insert_meter_reading(
    conn: sqlite3.Connection,
    room_id: int,
    record_date: str,
    water_reading: float | None,
    electric_reading: float | None,
    hot_water_reading: float | None,
    notes: str,
    replacement: dict[str, Any] | None = None,
) -> int:
    _require_room(conn, room_id)
    replacement = replacement or {}
    previous_map = {
        "water": water_reading,
        "electric": electric_reading,
        "hot_water": hot_water_reading,
    }
    for prefix, column in (
        ("water", "water_reading"),
        ("electric", "electric_reading"),
        ("hot_water", "hot_water_reading"),
    ):
        if not replacement.get(f"{prefix}_replaced"):
            continue
        previous = _fetch_one(
            conn,
            f"""
            SELECT {column} AS reading
            FROM meter_readings
            WHERE room_id = ? AND {column} IS NOT NULL
              AND (record_date < ? OR (record_date = ? AND id < ?))
            ORDER BY record_date DESC, id DESC
            LIMIT 1
            """,
            (room_id, record_date, record_date, 2**63 - 1),
        )
        old_final = replacement.get(f"{prefix}_old_final")
        if (
            previous is not None
            and old_final is not None
            and float(previous["reading"]) - float(old_final) > 1e-9
        ):
            raise ValueError(
                f"旧表最后读数 {float(old_final):g} 不能小于上期底数 "
                f"{float(previous['reading']):g}"
            )
    replaced_columns = {
        column
        for column, flag in (
            ("water_reading", replacement.get("water_replaced")),
            ("electric_reading", replacement.get("electric_replaced")),
            ("hot_water_reading", replacement.get("hot_water_replaced")),
        )
        if flag
    }
    _raise_if_meter_regression(
        conn,
        room_id=room_id,
        record_date=record_date,
        water_reading=water_reading,
        electric_reading=electric_reading,
        hot_water_reading=hot_water_reading,
        exclude_id=None,
        replaced_columns=replaced_columns,
    )
    cursor = conn.execute(
        """
        INSERT INTO meter_readings
            (room_id, record_date, water_reading, electric_reading,
             hot_water_reading, notes,
             water_replaced, water_old_final, water_new_start,
             electric_replaced, electric_old_final, electric_new_start,
             hot_water_replaced, hot_water_old_final, hot_water_new_start)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            room_id,
            record_date,
            water_reading,
            electric_reading,
            hot_water_reading,
            notes,
            1 if replacement.get("water_replaced") else 0,
            replacement.get("water_old_final"),
            replacement.get("water_new_start"),
            1 if replacement.get("electric_replaced") else 0,
            replacement.get("electric_old_final"),
            replacement.get("electric_new_start"),
            1 if replacement.get("hot_water_replaced") else 0,
            replacement.get("hot_water_old_final"),
            replacement.get("hot_water_new_start"),
        ),
    )
    return int(cursor.lastrowid)


def add_meter_reading(
    room_id: int,
    record_date: str,
    water_reading: float | None = None,
    electric_reading: float | None = None,
    notes: str = "",
    hot_water_reading: float | None = None,
    *,
    conn: sqlite3.Connection | None = None,
    water_replaced: bool = False,
    water_old_final: float | None = None,
    water_new_start: float | None = None,
    electric_replaced: bool = False,
    electric_old_final: float | None = None,
    electric_new_start: float | None = None,
    hot_water_replaced: bool = False,
    hot_water_old_final: float | None = None,
    hot_water_new_start: float | None = None,
) -> int:
    """新增一条抄表记录，返回新记录 id。

    冷水、电、热水三项读数可独立填写；未填项保存为 NULL。
    三项全部为 None 时视为空记录，拒绝写入。
    读数不得小于该表时间轴上更早的底数（防止回退污染导致下期多收）。
    传入 ``conn`` 时复用外部事务（用于与账单同事务写入）。
    """
    room_id = _norm_id(room_id, "room_id")
    record_date = _norm_date(record_date, "record_date", required=True)
    today = _today_iso()
    if record_date > today:
        raise ValueError(
            f"抄表日期不能是未来日期：{record_date}（今天 {today}）"
        )
    water_reading = _norm_optional_money(water_reading, "water_reading")
    electric_reading = _norm_optional_money(
        electric_reading, "electric_reading"
    )
    hot_water_reading = _norm_optional_money(
        hot_water_reading, "hot_water_reading"
    )
    if (
        water_reading is None
        and electric_reading is None
        and hot_water_reading is None
    ):
        raise ValueError("冷水、电、热水表读数至少需要填写一项")
    notes = _clean_text(notes)
    replacement = _normalize_replacement(
        water_reading=water_reading,
        electric_reading=electric_reading,
        hot_water_reading=hot_water_reading,
        water_replaced=water_replaced,
        water_old_final=water_old_final,
        water_new_start=water_new_start,
        electric_replaced=electric_replaced,
        electric_old_final=electric_old_final,
        electric_new_start=electric_new_start,
        hot_water_replaced=hot_water_replaced,
        hot_water_old_final=hot_water_old_final,
        hot_water_new_start=hot_water_new_start,
    )
    if conn is not None:
        return _insert_meter_reading(
            conn,
            room_id,
            record_date,
            water_reading,
            electric_reading,
            hot_water_reading,
            notes,
            replacement,
        )
    with get_connection() as owned:
        return _insert_meter_reading(
            owned,
            room_id,
            record_date,
            water_reading,
            electric_reading,
            hot_water_reading,
            notes,
            replacement,
        )


def _normalize_replacement(**fields: Any) -> dict[str, Any]:
    """换表时旧表终值、新表初值必须齐全，且本次读数不能小于新表初值。"""
    result: dict[str, Any] = {}
    specs = (
        ("water", "冷水表", fields["water_reading"]),
        ("electric", "电表", fields["electric_reading"]),
        ("hot_water", "热水表", fields["hot_water_reading"]),
    )
    for prefix, label, current in specs:
        replaced = bool(fields[f"{prefix}_replaced"])
        result[f"{prefix}_replaced"] = replaced
        if not replaced:
            result[f"{prefix}_old_final"] = None
            result[f"{prefix}_new_start"] = None
            continue
        if current is None:
            raise ValueError(f"{label}换表后必须填写本次读数")
        old_final = _norm_optional_money(
            fields[f"{prefix}_old_final"], f"{prefix}_old_final"
        )
        new_start = _norm_optional_money(
            fields[f"{prefix}_new_start"], f"{prefix}_new_start"
        )
        if old_final is None or new_start is None:
            raise ValueError(f"{label}换表要填写旧表最后读数和新表起始读数")
        if float(current) + 1e-9 < float(new_start):
            raise ValueError(
                f"{label}本次读数不能小于新表起始读数 {float(new_start):g}"
            )
        result[f"{prefix}_old_final"] = old_final
        result[f"{prefix}_new_start"] = new_start
    return result


def get_meter_reading(reading_id: int) -> dict | None:
    """按 id 查询单条抄表记录。"""
    reading_id = _norm_id(reading_id, "reading_id")
    with get_connection() as conn:
        return _fetch_one(
            conn, "SELECT * FROM meter_readings WHERE id = ?", (reading_id,)
        )


def list_meter_readings(room_id: int, limit: int | None = None) -> list[dict]:
    """列出某房间的抄表记录，按抄表日期从新到旧排序。"""
    room_id = _norm_id(room_id, "room_id")
    limit = _norm_limit(limit)
    sql = """
        SELECT * FROM meter_readings
        WHERE room_id = ?
        ORDER BY record_date DESC, id DESC
    """
    params: list[Any] = [room_id]
    if limit is not None:
        sql += " LIMIT ?"
        params.append(limit)
    with get_connection() as conn:
        return _fetch_all(conn, sql, tuple(params))


def get_latest_meter_reading(
    room_id: int,
    *,
    conn: sqlite3.Connection | None = None,
) -> dict | None:
    """获取某房间最近一条抄表记录（可能只包含部分表读数）。

    传入 ``conn`` 时复用外部连接（例如出账页一次加载多条读数）。
    """
    room_id = _norm_id(room_id, "room_id")
    sql = """
        SELECT * FROM meter_readings
        WHERE room_id = ?
        ORDER BY record_date DESC, id DESC
        LIMIT 1
    """
    params = (room_id,)
    if conn is not None:
        return _fetch_one(conn, sql, params)
    with get_connection() as owned:
        return _fetch_one(owned, sql, params)


def get_latest_utility_readings(
    room_id: int,
    *,
    conn: sqlite3.Connection | None = None,
) -> dict[str, Any]:
    """分别获取冷水、热水、电表各自最近一次非 NULL 底数与抄表日期。

    返回结构（没有记录的项为 None）：
    {
        "water":     {"reading": 112.0, "record_date": "2026-12-01"} | None,
        "hot_water": {"reading": 45.0,  "record_date": "2026-12-01"} | None,
        "electric":  {"reading": 1120.0,"record_date": "2026-12-01"} | None,
    }

    这样只抄某一项表时，不会覆盖其他两项的上期底数。
    传入 ``conn`` 时复用外部连接。
    """
    room_id = _norm_id(room_id, "room_id")
    result: dict[str, Any] = {
        "water": None,
        "hot_water": None,
        "electric": None,
    }
    columns = (
        ("water", "water_reading"),
        ("hot_water", "hot_water_reading"),
        ("electric", "electric_reading"),
    )

    def _fill(active: sqlite3.Connection) -> None:
        for key, column in columns:
            row = _fetch_one(
                active,
                f"""
                SELECT record_date, {column} AS reading
                FROM meter_readings
                WHERE room_id = ? AND {column} IS NOT NULL
                ORDER BY record_date DESC, id DESC
                LIMIT 1
                """,
                (room_id,),
            )
            if row is not None:
                result[key] = {
                    "reading": row["reading"],
                    "record_date": row["record_date"],
                }

    if conn is not None:
        _fill(conn)
    else:
        with get_connection() as owned:
            _fill(owned)
    return result


def get_previous_meter_reading(room_id: int, before_date: str) -> dict | None:
    """获取 before_date（不含当天）之前最近一次读数，用于计算本期用量。"""
    room_id = _norm_id(room_id, "room_id")
    before_date = _norm_date(before_date, "before_date", required=True)
    with get_connection() as conn:
        return _fetch_one(
            conn,
            """
            SELECT * FROM meter_readings
            WHERE room_id = ? AND record_date < ?
            ORDER BY record_date DESC, id DESC
            LIMIT 1
            """,
            (room_id, before_date),
        )


def update_meter_reading(reading_id: int, **fields: Any) -> bool:
    """更新抄表记录，支持 record_date、water_reading、electric_reading、
    hot_water_reading、notes。

    读数变更须保持时间轴单调；把最新底数改低会触发 ValueError，
    避免下期出账按污染底数多收水电。
    """
    reading_id = _norm_id(reading_id, "reading_id")
    changes: dict[str, Any] = {}
    for field, value in fields.items():
        if field not in _METER_COLUMNS:
            raise ValueError(f"meter_readings 表没有字段：{field}")
        if field == "record_date":
            changes[field] = _norm_date(value, field, required=True)
        elif field in (
            "water_reading",
            "electric_reading",
            "hot_water_reading",
        ):
            changes[field] = _norm_optional_money(value, field)
        else:
            changes[field] = _clean_text(value)
    if not changes:
        raise ValueError("没有需要更新的抄表字段")
    with get_connection() as conn:
        current = _fetch_one(
            conn,
            "SELECT * FROM meter_readings WHERE id = ?",
            (reading_id,),
        )
        if current is None:
            return False
        merged = {**current, **changes}
        if (
            merged.get("water_reading") is None
            and merged.get("electric_reading") is None
            and merged.get("hot_water_reading") is None
        ):
            raise ValueError("冷水、电、热水表读数至少需要填写一项")
        today = _today_iso()
        merged_date = str(merged["record_date"])
        if merged_date > today:
            raise ValueError(
                f"抄表日期不能是未来日期：{merged_date}（今天 {today}）"
            )
        # 禁止把本条已写入的读数改低（120→110 仍 ≥ 更早的 100，邻接校验拦不住，
        # 但会污染最新底数，导致下期按差额多收水电）。
        for column, label in _METER_READING_LABELS:
            if column not in changes:
                continue
            new_value = changes[column]
            old_value = current.get(column)
            if (
                new_value is not None
                and old_value is not None
                and float(old_value) - float(new_value) > 1e-9
            ):
                raise ValueError(
                    f"{label}读数不能从 {float(old_value):g} 改低为 "
                    f"{float(new_value):g}，否则会污染最新底数、下期多收费用。"
                )
        _raise_if_meter_regression(
            conn,
            room_id=int(current["room_id"]),
            record_date=str(merged["record_date"]),
            water_reading=merged.get("water_reading"),
            electric_reading=merged.get("electric_reading"),
            hot_water_reading=merged.get("hot_water_reading"),
            exclude_id=reading_id,
            replaced_columns={
                column
                for column, flag in (
                    ("water_reading", current.get("water_replaced")),
                    ("electric_reading", current.get("electric_replaced")),
                    ("hot_water_reading", current.get("hot_water_replaced")),
                )
                if flag
            },
        )
        assignments = ", ".join(f"{column} = ?" for column in changes)
        cursor = conn.execute(
            f"UPDATE meter_readings SET {assignments} WHERE id = ?",
            (*changes.values(), reading_id),
        )
        return cursor.rowcount > 0


def delete_meter_reading(reading_id: int) -> bool:
    """删除一条抄表记录，返回是否命中记录。"""
    reading_id = _norm_id(reading_id, "reading_id")
    with get_connection() as conn:
        cursor = conn.execute(
            "DELETE FROM meter_readings WHERE id = ?", (reading_id,)
        )
        return cursor.rowcount > 0


def get_all_latest_utility_readings() -> dict[int, dict[str, dict | None]]:
    """一次查询返回全部房源各自最新的冷水、电、热水表读数，避免 N+1 连接。"""
    result: dict[int, dict[str, dict | None]] = {}
    with get_connection() as conn:
        for key, col in (
            ("water", "water_reading"),
            ("electric", "electric_reading"),
            ("hot_water", "hot_water_reading"),
        ):
            rows = conn.execute(
                f"""
                SELECT m.room_id, m.id, m.record_date, m.{col} AS reading, m.notes
                FROM meter_readings AS m
                WHERE m.{col} IS NOT NULL
                ORDER BY m.room_id ASC, m.record_date DESC, m.id DESC
                """
            ).fetchall()
            seen_rooms: set[int] = set()
            for row in rows:
                rid = int(row["room_id"])
                if rid in seen_rooms:
                    continue
                seen_rooms.add(rid)
                entry = result.setdefault(
                    rid, {"water": None, "electric": None, "hot_water": None}
                )
                entry[key] = {
                    "id": int(row["id"]),
                    "record_date": str(row["record_date"] or ""),
                    "reading": float(row["reading"]),
                    "notes": str(row["notes"] or ""),
                }
    return result