"""Schema 定义与版本迁移（V1→V5）。

行为与迁出前 database.py 保持一致；崩溃钩子经 database._crash_point 惰性调用，
以便测试注入 ``database._CRASH_HOOK`` 仍然有效。

V5：仅新增 ``idx_bills_month``（按账单月倒序），不改金额列、不重建业务表。
"""

from __future__ import annotations

import sqlite3
from typing import Any

from rentmgr.db.errors import SchemaTooNewError


def _crash_point(name: str) -> None:
    """转发到 database 门面上的崩溃钩子（避免循环导入）。"""
    import database as db_facade

    db_facade._crash_point(name)


_SCHEMA_VERSION = 12

_ROOM_COLUMNS = (
    "room_no",
    "tenant_name",
    "phone",
    "monthly_rent",
    "deposit",
    "water_price",
    "electric_price",
    "hot_water_price",
    "fixed_fee",
    "start_date",
    "end_date",
    "next_pay_date",
    "status",
    "notes",
    "fixed_fee_note",
    "pay_cycle",
)

_ROOM_MONEY_COLUMNS = (
    "monthly_rent",
    "deposit",
    "water_price",
    "electric_price",
    "hot_water_price",
    "fixed_fee",
)

_ROOM_DATE_COLUMNS = ("start_date", "end_date", "next_pay_date")

_METER_COLUMNS = (
    "record_date",
    "water_reading",
    "electric_reading",
    "hot_water_reading",
    "notes",
)

_BILL_COLUMNS = (
    "bill_month",
    "rent_amount",
    "water_usage",
    "water_fee",
    "electric_usage",
    "electric_fee",
    "hot_water_usage",
    "hot_water_fee",
    "other_fee",
    "total_amount",
    "due_date",
    "status",
    "paid_date",
    "reading_date",
    "prev_water_reading",
    "prev_electric_reading",
    "current_water_reading",
    "current_electric_reading",
    "prev_hot_water_reading",
    "current_hot_water_reading",
    "rent_start_date",
    "rent_end_date",
    "rent_calc_note",
    "tenant_name",
    "paid_amount",
    "waive_amount",
    "payment_method",
    "pay_advanced",
    "pay_advance_from",
    "pay_advance_to",
    "extra_fee_note",
)

_BILL_READING_COLUMNS = (
    "prev_water_reading",
    "prev_electric_reading",
    "current_water_reading",
    "current_electric_reading",
    "prev_hot_water_reading",
    "current_hot_water_reading",
)

# V2 为账单增加出账时的水电读数快照，便于随时还原微信对账文本。
_BILL_V2_COLUMNS = (
    ("reading_date", "TEXT NOT NULL DEFAULT ''"),
    ("prev_water_reading", "REAL"),
    ("prev_electric_reading", "REAL"),
    ("current_water_reading", "REAL"),
    ("current_electric_reading", "REAL"),
)

# V3 增加热水计费与租金结算周期字段。
_ROOM_V3_COLUMNS = (
    ("hot_water_price", "REAL NOT NULL DEFAULT 0"),
)

_METER_V3_COLUMNS = (
    ("hot_water_reading", "REAL"),
)

# V6 换表：旧表终值、新表初值。普通抄表这些列为空，读数仍按单调规则。
_METER_V6_COLUMNS = (
    ("water_replaced", "INTEGER NOT NULL DEFAULT 0"),
    ("water_old_final", "REAL"),
    ("water_new_start", "REAL"),
    ("electric_replaced", "INTEGER NOT NULL DEFAULT 0"),
    ("electric_old_final", "REAL"),
    ("electric_new_start", "REAL"),
    ("hot_water_replaced", "INTEGER NOT NULL DEFAULT 0"),
    ("hot_water_old_final", "REAL"),
    ("hot_water_new_start", "REAL"),
)

_BILL_V3_COLUMNS = (
    ("hot_water_usage", "REAL NOT NULL DEFAULT 0"),
    ("hot_water_fee", "REAL NOT NULL DEFAULT 0"),
    ("prev_hot_water_reading", "REAL"),
    ("current_hot_water_reading", "REAL"),
    ("rent_start_date", "TEXT NOT NULL DEFAULT ''"),
    ("rent_end_date", "TEXT NOT NULL DEFAULT ''"),
    ("rent_calc_note", "TEXT NOT NULL DEFAULT ''"),
)

_BILL_FEE_COLUMNS = (
    "rent_amount",
    "water_fee",
    "electric_fee",
    "hot_water_fee",
    "other_fee",
)

_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS rooms (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    room_no       TEXT    NOT NULL UNIQUE,
    tenant_name   TEXT    NOT NULL DEFAULT '',
    phone         TEXT    NOT NULL DEFAULT '',
    monthly_rent  REAL    NOT NULL DEFAULT 0,
    deposit       REAL    NOT NULL DEFAULT 0,
    water_price   REAL    NOT NULL DEFAULT 0,
    electric_price REAL   NOT NULL DEFAULT 0,
    hot_water_price REAL  NOT NULL DEFAULT 0,
    fixed_fee     REAL    NOT NULL DEFAULT 0,
    start_date    TEXT    NOT NULL DEFAULT '',
    end_date      TEXT    NOT NULL DEFAULT '',
    next_pay_date TEXT    NOT NULL DEFAULT '',
    status        TEXT    NOT NULL DEFAULT '在租'
                          CHECK (status IN ('在租', '空置')),
    notes         TEXT    NOT NULL DEFAULT '',
    fixed_fee_note TEXT   NOT NULL DEFAULT '',
    pay_cycle     INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS meter_readings (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    room_id          INTEGER NOT NULL,
    record_date      TEXT    NOT NULL,
    water_reading    REAL,
    electric_reading REAL,
    hot_water_reading REAL,
    notes            TEXT    NOT NULL DEFAULT '',
    water_replaced   INTEGER NOT NULL DEFAULT 0,
    water_old_final  REAL,
    water_new_start  REAL,
    electric_replaced INTEGER NOT NULL DEFAULT 0,
    electric_old_final REAL,
    electric_new_start REAL,
    hot_water_replaced INTEGER NOT NULL DEFAULT 0,
    hot_water_old_final REAL,
    hot_water_new_start REAL,
    FOREIGN KEY (room_id) REFERENCES rooms (id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS bills (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    room_id        INTEGER NOT NULL,
    bill_month     TEXT    NOT NULL,
    rent_amount    REAL    NOT NULL DEFAULT 0,
    water_usage    REAL    NOT NULL DEFAULT 0,
    water_fee      REAL    NOT NULL DEFAULT 0,
    electric_usage REAL    NOT NULL DEFAULT 0,
    electric_fee   REAL    NOT NULL DEFAULT 0,
    hot_water_usage REAL   NOT NULL DEFAULT 0,
    hot_water_fee  REAL    NOT NULL DEFAULT 0,
    other_fee      REAL    NOT NULL DEFAULT 0,
    total_amount   REAL    NOT NULL DEFAULT 0,
    due_date       TEXT    NOT NULL DEFAULT '',
    status         TEXT    NOT NULL DEFAULT '未收'
                           CHECK (status IN ('未收', '部分收', '已收')),
    paid_date      TEXT    NOT NULL DEFAULT '',
    reading_date   TEXT    NOT NULL DEFAULT '',
    prev_water_reading     REAL,
    prev_electric_reading  REAL,
    current_water_reading  REAL,
    current_electric_reading REAL,
    prev_hot_water_reading REAL,
    current_hot_water_reading REAL,
    rent_start_date TEXT   NOT NULL DEFAULT '',
    rent_end_date   TEXT   NOT NULL DEFAULT '',
    rent_calc_note  TEXT   NOT NULL DEFAULT '',
    tenant_name     TEXT   NOT NULL DEFAULT '',
    paid_amount     REAL   NOT NULL DEFAULT 0,
    waive_amount    REAL   NOT NULL DEFAULT 0,
    payment_method  TEXT   NOT NULL DEFAULT '',
    pay_advanced    INTEGER NOT NULL DEFAULT 0,
    pay_advance_from TEXT  NOT NULL DEFAULT '',
    pay_advance_to  TEXT   NOT NULL DEFAULT '',
    extra_fee_note  TEXT   NOT NULL DEFAULT '',
    FOREIGN KEY (room_id) REFERENCES rooms (id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS settlements (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    room_id INTEGER NOT NULL,
    tenant_name TEXT NOT NULL DEFAULT '',
    checkout_date TEXT NOT NULL DEFAULT '',
    deposit REAL NOT NULL DEFAULT 0,
    unpaid_amount REAL NOT NULL DEFAULT 0,
    deduction_amount REAL NOT NULL DEFAULT 0,
    deduction_note TEXT NOT NULL DEFAULT '',
    refund_amount REAL NOT NULL DEFAULT 0,
    final_bill_id INTEGER,
    created_at TEXT NOT NULL DEFAULT '',
    FOREIGN KEY (room_id) REFERENCES rooms (id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS bill_payments (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    bill_id        INTEGER NOT NULL,
    amount         REAL    NOT NULL DEFAULT 0,
    paid_date      TEXT    NOT NULL DEFAULT '',
    payment_method TEXT    NOT NULL DEFAULT '',
    note           TEXT    NOT NULL DEFAULT '',
    created_at     TEXT    NOT NULL DEFAULT '',
    FOREIGN KEY (bill_id) REFERENCES bills (id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_bill_payments_date
    ON bill_payments (paid_date DESC, id DESC);
CREATE INDEX IF NOT EXISTS idx_bill_payments_bill
    ON bill_payments (bill_id, id DESC);

CREATE INDEX IF NOT EXISTS idx_rooms_status_pay
    ON rooms (status, next_pay_date);
CREATE INDEX IF NOT EXISTS idx_rooms_status_end
    ON rooms (status, end_date);
CREATE INDEX IF NOT EXISTS idx_meter_room_date
    ON meter_readings (room_id, record_date DESC, id DESC);
CREATE INDEX IF NOT EXISTS idx_bills_status_due
    ON bills (status, due_date);
CREATE INDEX IF NOT EXISTS idx_bills_month
    ON bills (bill_month DESC);
CREATE INDEX IF NOT EXISTS idx_bills_room_month
    ON bills (room_id, bill_month);

CREATE TABLE IF NOT EXISTS expenses (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    expense_date TEXT NOT NULL,
    category TEXT NOT NULL DEFAULT '维修',
    amount REAL NOT NULL DEFAULT 0,
    room_id INTEGER,
    note TEXT NOT NULL DEFAULT '',
    FOREIGN KEY (room_id) REFERENCES rooms (id) ON DELETE SET NULL
);

CREATE TABLE IF NOT EXISTS charge_templates (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE,
    monthly_rent REAL NOT NULL DEFAULT 0,
    water_price REAL NOT NULL DEFAULT 0,
    electric_price REAL NOT NULL DEFAULT 0,
    hot_water_price REAL NOT NULL DEFAULT 0,
    fixed_fee REAL NOT NULL DEFAULT 0
);

CREATE INDEX IF NOT EXISTS idx_expenses_date
    ON expenses (expense_date DESC, id DESC);
"""


def _assert_schema_version_supported(version: int) -> None:
    """user_version 高于本程序时必须拒绝打开，禁止静默降级或改写。"""
    if version > _SCHEMA_VERSION:
        raise SchemaTooNewError(
            "数据库结构版本过新，当前程序无法安全打开。\n"
            f"数据库版本：{version}；本程序支持到：{_SCHEMA_VERSION}。\n"
            "请改用较新版本的「租房管家」打开该库。\n"
            "若需用本旧版程序：请关闭后手动用升级前的 .bak 替换 rent.db"
            "（不会自动覆盖原库）。"
        )


def _recover_interrupted_meter_rebuild(conn: sqlite3.Connection) -> None:
    """迁移中途崩溃后的安全回退/续跑：整理半截的 meter_readings 重建。"""
    tables = {
        str(row[0])
        for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table'"
        )
    }
    has_main = "meter_readings" in tables
    has_temp = "_meter_readings_v4" in tables
    if has_main and has_temp:
        # 上一轮在 DROP 前崩溃：丢掉半截临时表，下次重建即可。
        conn.execute("DROP TABLE IF EXISTS _meter_readings_v4")
    elif (not has_main) and has_temp:
        # 上一轮在 DROP 后、RENAME 前崩溃：把临时表扶正，避免库不可用。
        conn.execute(
            "ALTER TABLE _meter_readings_v4 RENAME TO meter_readings"
        )


def _ensure_columns(
    conn: sqlite3.Connection,
    table: str,
    columns: tuple[tuple[str, str], ...],
) -> None:
    """用 PRAGMA table_info 检查后补齐旧库缺失列，避免重复 ALTER。"""
    existing = {
        row["name"] for row in conn.execute(f"PRAGMA table_info({table})")
    }
    for column, column_type in columns:
        if column not in existing:
            conn.execute(
                f"ALTER TABLE {table} ADD COLUMN {column} {column_type}"
            )
            existing.add(column)


def _meter_readings_needs_nullable_rebuild(
    conn: sqlite3.Connection,
) -> bool:
    """V4：旧表三项读数如果仍为 NOT NULL 或带默认值，则需要重建。"""
    info = {
        row["name"]: row
        for row in conn.execute("PRAGMA table_info(meter_readings)")
    }
    for column in (
        "water_reading",
        "electric_reading",
        "hot_water_reading",
    ):
        row = info.get(column)
        if row is None:
            return True
        if int(row["notnull"]) != 0 or row["dflt_value"] is not None:
            return True
    return False


def _rebuild_meter_readings_nullable(conn: sqlite3.Connection) -> None:
    """V4：重建 meter_readings，使三项读数允许 NULL，并保留数据/索引。"""
    index_sqls = [
        row["sql"]
        for row in conn.execute(
            """
            SELECT sql FROM sqlite_master
            WHERE type = 'index'
              AND tbl_name = 'meter_readings'
              AND sql IS NOT NULL
            """
        )
    ]

    conn.execute("DROP TABLE IF EXISTS _meter_readings_v4")
    conn.execute(
        """
        CREATE TABLE _meter_readings_v4 (
            id                INTEGER PRIMARY KEY AUTOINCREMENT,
            room_id           INTEGER NOT NULL,
            record_date       TEXT    NOT NULL,
            water_reading     REAL,
            electric_reading  REAL,
            hot_water_reading REAL,
            notes             TEXT    NOT NULL DEFAULT '',
            FOREIGN KEY (room_id) REFERENCES rooms (id) ON DELETE CASCADE
        )
        """
    )
    conn.execute(
        """
        INSERT INTO _meter_readings_v4 (
            id, room_id, record_date, water_reading,
            electric_reading, hot_water_reading, notes
        )
        SELECT id, room_id, record_date, water_reading,
               electric_reading, hot_water_reading, notes
        FROM meter_readings
        """
    )
    # 崩溃演练点：复制完成、尚未替换主表。强杀后重启应能安全续跑或靠 .bak 恢复。
    _crash_point("before_meter_rebuild_swap")
    conn.execute("DROP TABLE meter_readings")
    _crash_point("after_meter_rebuild_drop")
    conn.execute(
        "ALTER TABLE _meter_readings_v4 RENAME TO meter_readings"
    )
    for sql in index_sqls:
        if sql:
            conn.execute(sql)


def _recover_interrupted_bill_rebuild(conn: sqlite3.Connection) -> None:
    tables = {
        str(row[0])
        for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table'"
        )
    }
    has_main = "bills" in tables
    for temp in ("_bills_v6", "_bills_v7"):
        has_temp = temp in tables
        if has_main and has_temp:
            conn.execute(f"DROP TABLE IF EXISTS {temp}")
        elif (not has_main) and has_temp:
            conn.execute(f"ALTER TABLE {temp} RENAME TO bills")
            has_main = True


def _bills_needs_v6_rebuild(conn: sqlite3.Connection) -> bool:
    row = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'bills'"
    ).fetchone()
    if row is None:
        return False
    sql = str(row[0] or "")
    columns = {
        item["name"] for item in conn.execute("PRAGMA table_info(bills)")
    }
    if "tenant_name" not in columns:
        return True
    return "UNIQUE" in sql.upper()


def _rebuild_bills_v6(conn: sqlite3.Connection) -> None:
    """V6：账单写入当时租客名，并去掉同房同月只能一张的限制。金额原样拷贝。"""
    conn.execute("DROP TABLE IF EXISTS _bills_v6")
    conn.execute(
        """
        CREATE TABLE _bills_v6 (
            id             INTEGER PRIMARY KEY AUTOINCREMENT,
            room_id        INTEGER NOT NULL,
            bill_month     TEXT    NOT NULL,
            rent_amount    REAL    NOT NULL DEFAULT 0,
            water_usage    REAL    NOT NULL DEFAULT 0,
            water_fee      REAL    NOT NULL DEFAULT 0,
            electric_usage REAL    NOT NULL DEFAULT 0,
            electric_fee   REAL    NOT NULL DEFAULT 0,
            hot_water_usage REAL   NOT NULL DEFAULT 0,
            hot_water_fee  REAL    NOT NULL DEFAULT 0,
            other_fee      REAL    NOT NULL DEFAULT 0,
            total_amount   REAL    NOT NULL DEFAULT 0,
            due_date       TEXT    NOT NULL DEFAULT '',
            status         TEXT    NOT NULL DEFAULT '未收'
                                   CHECK (status IN ('未收', '已收')),
            paid_date      TEXT    NOT NULL DEFAULT '',
            reading_date   TEXT    NOT NULL DEFAULT '',
            prev_water_reading     REAL,
            prev_electric_reading  REAL,
            current_water_reading  REAL,
            current_electric_reading REAL,
            prev_hot_water_reading REAL,
            current_hot_water_reading REAL,
            rent_start_date TEXT   NOT NULL DEFAULT '',
            rent_end_date   TEXT   NOT NULL DEFAULT '',
            rent_calc_note  TEXT   NOT NULL DEFAULT '',
            tenant_name     TEXT   NOT NULL DEFAULT '',
            FOREIGN KEY (room_id) REFERENCES rooms (id) ON DELETE CASCADE
        )
        """
    )
    conn.execute(
        """
        INSERT INTO _bills_v6 (
            id, room_id, bill_month, rent_amount, water_usage, water_fee,
            electric_usage, electric_fee, hot_water_usage, hot_water_fee,
            other_fee, total_amount, due_date, status, paid_date, reading_date,
            prev_water_reading, prev_electric_reading, current_water_reading,
            current_electric_reading, prev_hot_water_reading,
            current_hot_water_reading, rent_start_date, rent_end_date,
            rent_calc_note, tenant_name
        )
        SELECT b.id, b.room_id, b.bill_month, b.rent_amount, b.water_usage,
               b.water_fee, b.electric_usage, b.electric_fee, b.hot_water_usage,
               b.hot_water_fee, b.other_fee, b.total_amount, b.due_date,
               b.status, b.paid_date, b.reading_date, b.prev_water_reading,
               b.prev_electric_reading, b.current_water_reading,
               b.current_electric_reading, b.prev_hot_water_reading,
               b.current_hot_water_reading, b.rent_start_date, b.rent_end_date,
               b.rent_calc_note, COALESCE(r.tenant_name, '')
        FROM bills AS b
        LEFT JOIN rooms AS r ON r.id = b.room_id
        """
    )
    _crash_point("before_bill_rebuild_swap")
    conn.execute("DROP TABLE bills")
    _crash_point("after_bill_rebuild_drop")
    conn.execute("ALTER TABLE _bills_v6 RENAME TO bills")
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_bills_status_due ON bills (status, due_date)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_bills_month ON bills (bill_month DESC)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_bills_room_month ON bills (room_id, bill_month)"
    )


def _bills_needs_v7_rebuild(conn: sqlite3.Connection) -> bool:
    row = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'bills'"
    ).fetchone()
    if row is None:
        return False
    sql = str(row[0] or "")
    columns = {
        item["name"] for item in conn.execute("PRAGMA table_info(bills)")
    }
    if "paid_amount" not in columns or "waive_amount" not in columns:
        return True
    if "payment_method" not in columns or "pay_advance_from" not in columns:
        return True
    return "部分收" not in sql


def _rebuild_bills_v7(conn: sqlite3.Connection) -> None:
    """V7：允许部分收，并记下累计已收、抹零、收款方式。应收金额原样拷贝。"""
    columns = {
        item["name"] for item in conn.execute("PRAGMA table_info(bills)")
    }
    has_paid = "paid_amount" in columns
    has_waive = "waive_amount" in columns
    has_method = "payment_method" in columns
    has_flag = "pay_advanced" in columns
    has_from = "pay_advance_from" in columns
    paid_expr = (
        "b.paid_amount"
        if has_paid
        else "CASE WHEN b.status = '已收' THEN b.total_amount ELSE 0 END"
    )
    waive_expr = "b.waive_amount" if has_waive else "0"
    method_expr = "b.payment_method" if has_method else "''"
    flag_expr = "b.pay_advanced" if has_flag else "0"
    from_expr = "b.pay_advance_from" if has_from else "''"
    tenant_expr = (
        "b.tenant_name" if "tenant_name" in columns else "COALESCE(r.tenant_name, '')"
    )

    conn.execute("DROP TABLE IF EXISTS _bills_v7")
    conn.execute(
        """
        CREATE TABLE _bills_v7 (
            id             INTEGER PRIMARY KEY AUTOINCREMENT,
            room_id        INTEGER NOT NULL,
            bill_month     TEXT    NOT NULL,
            rent_amount    REAL    NOT NULL DEFAULT 0,
            water_usage    REAL    NOT NULL DEFAULT 0,
            water_fee      REAL    NOT NULL DEFAULT 0,
            electric_usage REAL    NOT NULL DEFAULT 0,
            electric_fee   REAL    NOT NULL DEFAULT 0,
            hot_water_usage REAL   NOT NULL DEFAULT 0,
            hot_water_fee  REAL    NOT NULL DEFAULT 0,
            other_fee      REAL    NOT NULL DEFAULT 0,
            total_amount   REAL    NOT NULL DEFAULT 0,
            due_date       TEXT    NOT NULL DEFAULT '',
            status         TEXT    NOT NULL DEFAULT '未收'
                                   CHECK (status IN ('未收', '部分收', '已收')),
            paid_date      TEXT    NOT NULL DEFAULT '',
            reading_date   TEXT    NOT NULL DEFAULT '',
            prev_water_reading     REAL,
            prev_electric_reading  REAL,
            current_water_reading  REAL,
            current_electric_reading REAL,
            prev_hot_water_reading REAL,
            current_hot_water_reading REAL,
            rent_start_date TEXT   NOT NULL DEFAULT '',
            rent_end_date   TEXT   NOT NULL DEFAULT '',
            rent_calc_note  TEXT   NOT NULL DEFAULT '',
            tenant_name     TEXT   NOT NULL DEFAULT '',
            paid_amount     REAL   NOT NULL DEFAULT 0,
            waive_amount    REAL   NOT NULL DEFAULT 0,
            payment_method  TEXT   NOT NULL DEFAULT '',
            pay_advanced    INTEGER NOT NULL DEFAULT 0,
            pay_advance_from TEXT  NOT NULL DEFAULT '',
            FOREIGN KEY (room_id) REFERENCES rooms (id) ON DELETE CASCADE
        )
        """
    )
    conn.execute(
        f"""
        INSERT INTO _bills_v7 (
            id, room_id, bill_month, rent_amount, water_usage, water_fee,
            electric_usage, electric_fee, hot_water_usage, hot_water_fee,
            other_fee, total_amount, due_date, status, paid_date, reading_date,
            prev_water_reading, prev_electric_reading, current_water_reading,
            current_electric_reading, prev_hot_water_reading,
            current_hot_water_reading, rent_start_date, rent_end_date,
            rent_calc_note, tenant_name, paid_amount, waive_amount,
            payment_method, pay_advanced, pay_advance_from
        )
        SELECT b.id, b.room_id, b.bill_month, b.rent_amount, b.water_usage,
               b.water_fee, b.electric_usage, b.electric_fee, b.hot_water_usage,
               b.hot_water_fee, b.other_fee, b.total_amount, b.due_date,
               b.status, b.paid_date, b.reading_date, b.prev_water_reading,
               b.prev_electric_reading, b.current_water_reading,
               b.current_electric_reading, b.prev_hot_water_reading,
               b.current_hot_water_reading, b.rent_start_date, b.rent_end_date,
               b.rent_calc_note, {tenant_expr}, {paid_expr}, {waive_expr},
               {method_expr}, {flag_expr}, {from_expr}
        FROM bills AS b
        LEFT JOIN rooms AS r ON r.id = b.room_id
        """
    )
    _crash_point("before_bill_v7_swap")
    conn.execute("DROP TABLE bills")
    _crash_point("after_bill_v7_drop")
    conn.execute("ALTER TABLE _bills_v7 RENAME TO bills")
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_bills_status_due ON bills (status, due_date)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_bills_month ON bills (bill_month DESC)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_bills_room_month ON bills (room_id, bill_month)"
    )


def _create_schema(conn: sqlite3.Connection) -> None:
    """按需创建/升级数据库结构；用 PRAGMA user_version 记录结构版本。"""
    version = int(conn.execute("PRAGMA user_version").fetchone()[0])
    _assert_schema_version_supported(version)
    if version == _SCHEMA_VERSION:
        return
    if version > _SCHEMA_VERSION:
        # 防御：_assert 已抛错；此处不再改写。
        return

    _recover_interrupted_meter_rebuild(conn)
    _recover_interrupted_bill_rebuild(conn)
    _crash_point("before_schema_upgrade")

    conn.executescript(_SCHEMA_SQL)

    # 兼容 V1：补充 V2 的账单出账读数快照字段。
    _ensure_columns(conn, "bills", _BILL_V2_COLUMNS)
    # 兼容 V2：补充 V3 的热水计费与租金结算字段。
    _ensure_columns(conn, "rooms", _ROOM_V3_COLUMNS)
    _ensure_columns(conn, "meter_readings", _METER_V3_COLUMNS)
    _ensure_columns(conn, "bills", _BILL_V3_COLUMNS)

    # 兼容 V3：三项抄表读数改为可 NULL，重建表并保留历史与索引。
    if _meter_readings_needs_nullable_rebuild(conn):
        _rebuild_meter_readings_nullable(conn)

    # V6：补换表列；旧账单拷贝当时房源上的租客名，金额不动。
    _ensure_columns(conn, "meter_readings", _METER_V6_COLUMNS)
    if _bills_needs_v6_rebuild(conn):
        _rebuild_bills_v6(conn)

    # V7：部分收状态与实收/抹零列。应收 total_amount 原样拷贝。
    if _bills_needs_v7_rebuild(conn):
        _rebuild_bills_v7(conn)

    # V8：杂费说明、退租结算单。只加列和表，不改历史金额。
    _ensure_columns(
        conn,
        "rooms",
        (("fixed_fee_note", "TEXT NOT NULL DEFAULT ''"),),
    )
    _ensure_columns(
        conn,
        "bills",
        (("extra_fee_note", "TEXT NOT NULL DEFAULT ''"),),
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS settlements (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            room_id INTEGER NOT NULL,
            tenant_name TEXT NOT NULL DEFAULT '',
            checkout_date TEXT NOT NULL DEFAULT '',
            deposit REAL NOT NULL DEFAULT 0,
            unpaid_amount REAL NOT NULL DEFAULT 0,
            deduction_amount REAL NOT NULL DEFAULT 0,
            deduction_note TEXT NOT NULL DEFAULT '',
            refund_amount REAL NOT NULL DEFAULT 0,
            final_bill_id INTEGER,
            created_at TEXT NOT NULL DEFAULT '',
            FOREIGN KEY (room_id) REFERENCES rooms (id) ON DELETE CASCADE
        )
        """
    )

    # V9：支出台账与收费模板。只建表，不改已有账单金额。
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS expenses (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            expense_date TEXT NOT NULL,
            category TEXT NOT NULL DEFAULT '维修',
            amount REAL NOT NULL DEFAULT 0,
            room_id INTEGER,
            note TEXT NOT NULL DEFAULT '',
            FOREIGN KEY (room_id) REFERENCES rooms (id) ON DELETE SET NULL
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS charge_templates (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL UNIQUE,
            monthly_rent REAL NOT NULL DEFAULT 0,
            water_price REAL NOT NULL DEFAULT 0,
            electric_price REAL NOT NULL DEFAULT 0,
            hot_water_price REAL NOT NULL DEFAULT 0,
            fixed_fee REAL NOT NULL DEFAULT 0
        )
        """
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_expenses_date "
        "ON expenses (expense_date DESC, id DESC)"
    )

    # V10：付款周期月数。旧房源默认 1（月付），不改金额。
    _ensure_columns(
        conn,
        "rooms",
        (("pay_cycle", "INTEGER NOT NULL DEFAULT 1"),),
    )
    # V11：记下顺延后的交租日。已升到 V10 但还没有这一列的库也要补上。
    _ensure_columns(
        conn,
        "bills",
        (("pay_advance_to", "TEXT NOT NULL DEFAULT ''"),),
    )

    # V12：不可变收款流水表（按实际收款日归集月度/年度统计，避免跨年分次收款回溯改写往年报表）。
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS bill_payments (
            id             INTEGER PRIMARY KEY AUTOINCREMENT,
            bill_id        INTEGER NOT NULL,
            amount         REAL    NOT NULL DEFAULT 0,
            paid_date      TEXT    NOT NULL DEFAULT '',
            payment_method TEXT    NOT NULL DEFAULT '',
            note           TEXT    NOT NULL DEFAULT '',
            created_at     TEXT    NOT NULL DEFAULT '',
            FOREIGN KEY (bill_id) REFERENCES bills (id) ON DELETE CASCADE
        )
        """
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_bill_payments_date "
        "ON bill_payments (paid_date DESC, id DESC)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_bill_payments_bill "
        "ON bill_payments (bill_id, id DESC)"
    )
    # 回填老库里已收款但尚未进入流水表的历史记录（幂等）。
    conn.execute(
        """
        INSERT INTO bill_payments (bill_id, amount, paid_date, payment_method, note, created_at)
        SELECT b.id,
               b.paid_amount,
               CASE WHEN TRIM(b.paid_date) <> '' THEN b.paid_date
                    WHEN LENGTH(b.bill_month) = 7 THEN b.bill_month || '-01'
                    ELSE '' END,
               b.payment_method,
               '历史收款迁移',
               ''
        FROM bills AS b
        WHERE b.paid_amount > 0
          AND NOT EXISTS (
              SELECT 1 FROM bill_payments AS p WHERE p.bill_id = b.id
          )
        """
    )

    conn.execute(f"PRAGMA user_version = {_SCHEMA_VERSION}")
    conn.commit()

