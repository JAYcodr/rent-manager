"""本地租房管理软件 V1.0 —— SQLite 数据库访问层（兼容门面）。

阶段 B1 起：连接 / 锁 / schema / 备份实现位于 ``rentmgr.db``；
阶段 B2 起：金额 / 周期 / 规范化纯函数位于 ``rentmgr.domain``；
阶段 B3 起：房源 / 抄表 / 账单 CRUD 与提醒查询位于 ``rentmgr.repos``；
阶段 B4 起：出账编排 / 收款 / 启动预警编排位于 ``rentmgr.services``；
本模块保持原有公开 API 与 ``DB_PATH`` 赋值语义，供 main / 测试 / PyInstaller 使用。

技术约束
--------
只使用 Python 3.10+ 标准库（sqlite3 / datetime / os / math / contextlib），
不需要安装任何第三方依赖。

设计约定
--------
* 数据库文件默认位于用户文档目录下的 ``租房管家数据/rent.db``。
  若旧位置（源码目录或 exe 目录）仍有库，启动时做一次校验迁移，旧文件改名保留。
  通知配置、印章仍在程序目录。不会写入临时解压目录。
* 所有日期以 ``YYYY-MM-DD`` 文本存储，账单月份以 ``YYYY-MM`` 文本存储，
  因此可以直接用字符串做大小比较。
* 金额使用 REAL 存储（不改 schema），计算层统一用 ``Decimal``，
  写入前按「四舍五入到分」量化；旧库 REAL 读入后经 ``Decimal(str(...))``
  无损转为十进制再参与运算。
* 金额舍入规则：``ROUND_HALF_UP``（正数 5 进位，不是银行家舍入）。
  例：0.005 → 0.01，1.234 → 1.23，1.235 → 1.24。
  显示、存储、汇总、通知邮件必须走同一套量化，保证金额一致。
* 每次数据库操作使用独立短连接；正常结束自动提交，出现异常自动回滚。
* 测试或迁移时可临时修改模块级变量 ``DB_PATH`` 来切换数据库文件。
"""

from __future__ import annotations

import datetime as dt
import os
import sqlite3
import sys
from decimal import Decimal
from typing import Any, Callable, Mapping

# ---------------------------------------------------------------------------
# 常量与路径
# ---------------------------------------------------------------------------

# 崩溃演练钩子：仅测试注入。生产默认 None，不得改变金额计算。
_CRASH_HOOK: Callable[[str], None] | None = None


from rentmgr.db.backup import (
    assert_database_integrity,
    find_recent_backups,
    _backup_db_before_upgrade,
    _format_backup_hint,
    _quick_check_ok,
    _unique_backup_path,
)
from rentmgr.db.connection import get_connection, init_db
from rentmgr.db.connection_paths import (
    APP_DIR,
    DB_FILENAME,
    LOCK_FILENAME,
    _BUSY_TIMEOUT_MS,
    _DEFAULT_DB_PATH,
    _application_dir,
    _lock_path_for_db,
    _resolve_db_path,
    preferred_data_dir,
    preferred_db_path,
)
from rentmgr.db.datadir import prepare_data_home
from rentmgr.db.errors import (
    DataHomeConflictError,
    DatabaseIntegrityError,
    InstanceLockError,
    SchemaTooNewError,
    UpgradeBackupError,
)
from rentmgr.services.safety import (
    export_database_backup,
    restore_database_from_backup,
    rotate_shutdown_backups,
)
from rentmgr.db.lock import InstanceLock, acquire_instance_lock
from rentmgr.db.schema import (
    _BILL_COLUMNS,
    _BILL_FEE_COLUMNS,
    _BILL_READING_COLUMNS,
    _BILL_V2_COLUMNS,
    _BILL_V3_COLUMNS,
    _METER_COLUMNS,
    _METER_V3_COLUMNS,
    _ROOM_COLUMNS,
    _ROOM_DATE_COLUMNS,
    _ROOM_MONEY_COLUMNS,
    _ROOM_V3_COLUMNS,
    _SCHEMA_SQL,
    _SCHEMA_VERSION,
    _assert_schema_version_supported,
    _create_schema,
    _ensure_columns,
    _meter_readings_needs_nullable_rebuild,
    _rebuild_meter_readings_nullable,
    _recover_interrupted_meter_rebuild,
)
from rentmgr.domain.constants import (
    BILL_STATUS_PAID,
    BILL_STATUS_PARTIAL,
    BILL_STATUS_UNPAID,
    BILL_STATUSES,
    PAYMENT_METHODS,
    ROOM_STATUS_RENTED,
    ROOM_STATUS_VACANT,
    ROOM_STATUSES,
)
from rentmgr.domain.money import (
    MONEY_CENT,
    MONEY_ROUNDING,
    _bill_total,
    _norm_money,
    _norm_optional_money,
    calc_utility_fee,
    format_money,
    money_float,
    quantize_money,
    sum_money,
    to_decimal,
)
from rentmgr.domain.norms import (
    _ISO_DATE_PATTERN,
    _ISO_MONTH_PATTERN,
    _clean_text,
    _coerce_today,
    _norm_bill_status,
    _norm_date,
    _norm_days,
    _norm_id,
    _norm_limit,
    _norm_month,
    _norm_room_status,
    _today_iso,
)
from rentmgr.domain.rent import (
    _period_full_month_end,
    align_pay_day_to_month,
    calculate_period_rent,
    default_rent_period_for_pay_day,
)


def _crash_point(name: str) -> None:
    """测试用崩溃注入点；生产环境 _CRASH_HOOK 为 None 时无开销。"""
    hook = _CRASH_HOOK
    if hook is not None:
        hook(name)


# 门面可变路径：测试 ``db.DB_PATH = ...`` 必须继续生效。
DB_PATH = _DEFAULT_DB_PATH

# ``python database.py`` 自检时模块名是 __main__；注册别名避免 rentmgr
# 内 ``import database`` / 读 DB_PATH 时加载出第二份模块。
if __name__ == "__main__":
    sys.modules.setdefault("database", sys.modules[__name__])


from rentmgr.repos.common import _fetch_all, _fetch_one, _require_room
from rentmgr.repos.rooms import (
    PAY_CYCLE_LABELS,
    PAY_CYCLE_MONTHS,
    _norm_room_values,
    add_room,
    deactivate_room,
    delete_room,
    get_room,
    pay_cycle_months,
    room_history_counts,
    get_room_by_no,
    list_rooms,
    update_room,
)
from rentmgr.services.renewal import renew_room
from rentmgr.repos.meters import (
    _METER_READING_LABELS,
    _insert_meter_reading,
    _raise_if_meter_regression,
    add_meter_reading,
    delete_meter_reading,
    get_latest_meter_reading,
    get_latest_utility_readings,
    get_meter_reading,
    get_previous_meter_reading,
    list_meter_readings,
    update_meter_reading,
)
from rentmgr.repos.bills import (
    _norm_bill_values,
    _raise_if_rent_overlap,
    add_bill,
    delete_bill,
    find_overlapping_rent_bills,
    get_bill,
    get_bill_by_month,
    list_bills,
    update_bill,
)
from rentmgr.repos.reminders import (
    get_due_soon_bills,
    get_expiring_contracts,
    get_overdue_bills,
    get_upcoming_pay_rooms,
)
from rentmgr.services.billing import create_bill_with_optional_reading
from rentmgr.repos.ledger import (
    add_charge_template,
    add_expense,
    delete_charge_template,
    delete_expense,
    get_charge_template,
    list_charge_templates,
    list_expenses,
)
from rentmgr.services.receipts import (
    install_receipt_image,
    load_receipt_prefs,
    qr_image_path,
    save_payee_name,
    save_qr_copy,
    stamp_image_path,
)
from rentmgr.services.stats import year_summary
from rentmgr.services.checkout import (
    batch_create_bills,
    checkout_room,
    move_in_tenant,
    preview_checkout,
)
from rentmgr.services.payments import (
    bill_outstanding,
    clear_pay_advance,
    mark_bill_paid,
    mark_bill_unpaid,
    record_bill_payment,
    remember_pay_advance,
    waive_bill_amount,
)
from rentmgr.services.warnings import get_startup_warnings, split_home_warnings


# 租金结算周期算法已迁至 rentmgr.domain.rent；门面 re-export 见文件顶部。


# ---------------------------------------------------------------------------
# 简单自检：python database.py
# ---------------------------------------------------------------------------


def _run_self_test() -> int:
    import tempfile
    import traceback

    global DB_PATH
    original_db_path = DB_PATH
    passed = 0

    def check(label: str, condition: Any, detail: str = "") -> None:
        nonlocal passed
        if not condition:
            raise AssertionError(label + (f"（{detail}）" if detail else ""))
        passed += 1
        print(f"[通过] {label}")

    # ------------------------------------------------------------------
    # V2 → V3 迁移测试：构造一个真实 V2 旧库，检查数据无损和新增列。
    # ------------------------------------------------------------------
    migration_original_path = DB_PATH
    v2_schema = """
    CREATE TABLE rooms (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        room_no TEXT NOT NULL UNIQUE,
        tenant_name TEXT NOT NULL DEFAULT '',
        phone TEXT NOT NULL DEFAULT '',
        monthly_rent REAL NOT NULL DEFAULT 0,
        deposit REAL NOT NULL DEFAULT 0,
        water_price REAL NOT NULL DEFAULT 0,
        electric_price REAL NOT NULL DEFAULT 0,
        fixed_fee REAL NOT NULL DEFAULT 0,
        start_date TEXT NOT NULL DEFAULT '',
        end_date TEXT NOT NULL DEFAULT '',
        next_pay_date TEXT NOT NULL DEFAULT '',
        status TEXT NOT NULL DEFAULT '在租'
               CHECK (status IN ('在租', '空置')),
        notes TEXT NOT NULL DEFAULT ''
    );
    CREATE TABLE meter_readings (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        room_id INTEGER NOT NULL,
        record_date TEXT NOT NULL,
        water_reading REAL NOT NULL DEFAULT 0,
        electric_reading REAL NOT NULL DEFAULT 0,
        notes TEXT NOT NULL DEFAULT '',
        FOREIGN KEY (room_id) REFERENCES rooms (id) ON DELETE CASCADE
    );
    CREATE TABLE bills (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        room_id INTEGER NOT NULL,
        bill_month TEXT NOT NULL,
        rent_amount REAL NOT NULL DEFAULT 0,
        water_usage REAL NOT NULL DEFAULT 0,
        water_fee REAL NOT NULL DEFAULT 0,
        electric_usage REAL NOT NULL DEFAULT 0,
        electric_fee REAL NOT NULL DEFAULT 0,
        other_fee REAL NOT NULL DEFAULT 0,
        total_amount REAL NOT NULL DEFAULT 0,
        due_date TEXT NOT NULL DEFAULT '',
        status TEXT NOT NULL DEFAULT '未收'
               CHECK (status IN ('未收', '已收')),
        paid_date TEXT NOT NULL DEFAULT '',
        reading_date TEXT NOT NULL DEFAULT '',
        prev_water_reading REAL,
        prev_electric_reading REAL,
        current_water_reading REAL,
        current_electric_reading REAL,
        FOREIGN KEY (room_id) REFERENCES rooms (id) ON DELETE CASCADE,
        UNIQUE (room_id, bill_month)
    );
    PRAGMA user_version = 2;
    """
    try:
        with tempfile.TemporaryDirectory(
            prefix="rent_db_v2_migration_"
        ) as v2_dir:
            DB_PATH = os.path.join(v2_dir, DB_FILENAME)
            conn = sqlite3.connect(DB_PATH)
            try:
                conn.executescript(v2_schema)
                conn.execute(
                    """
                    INSERT INTO rooms (
                        room_no, tenant_name, phone, monthly_rent,
                        deposit, water_price, electric_price, fixed_fee,
                        start_date, end_date, next_pay_date, status, notes
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        "V2-101",
                        "旧租客",
                        "13700000000",
                        1500,
                        3000,
                        5,
                        0.8,
                        50,
                        "2025-12-01",
                        "2026-12-01",
                        "2026-01-05",
                        "在租",
                        "旧库数据",
                    ),
                )
                conn.execute(
                    """
                    INSERT INTO meter_readings (
                        room_id, record_date, water_reading,
                        electric_reading, notes
                    ) VALUES (1, '2026-01-01', 100, 1000, '旧读数')
                    """
                )
                conn.execute(
                    """
                    INSERT INTO bills (
                        room_id, bill_month, rent_amount, water_usage,
                        water_fee, electric_usage, electric_fee,
                        other_fee, total_amount, due_date, status,
                        paid_date, reading_date, prev_water_reading,
                        prev_electric_reading, current_water_reading,
                        current_electric_reading
                    ) VALUES (
                        1, '2026-01', 1500, 5, 25, 50, 40, 0, 1565,
                        '2026-01-05', '未收', '', '2026-01-01',
                        90, 900, 100, 1000
                    )
                    """
                )
                conn.commit()
            finally:
                conn.close()

            init_db()
            with get_connection() as check_conn:
                version_now = check_conn.execute(
                    "PRAGMA user_version"
                ).fetchone()[0]
                room_cols = {
                    row["name"]
                    for row in check_conn.execute("PRAGMA table_info(rooms)")
                }
                meter_info = {
                    row["name"]: row
                    for row in check_conn.execute(
                        "PRAGMA table_info(meter_readings)"
                    )
                }
                meter_cols = set(meter_info)
                meter_indexes = {
                    row["name"]
                    for row in check_conn.execute(
                        "PRAGMA index_list(meter_readings)"
                    )
                }
                bill_cols = {
                    row["name"]
                    for row in check_conn.execute("PRAGMA table_info(bills)")
                }
                bill_indexes = {
                    row["name"]
                    for row in check_conn.execute(
                        "PRAGMA index_list(bills)"
                    )
                }
            check(
                "V2 旧库升级到 V5",
                version_now == _SCHEMA_VERSION
                and version_now == 11
                and {"hot_water_price"} <= room_cols
                and {"hot_water_reading"} <= meter_cols
                and all(
                    int(meter_info[column]["notnull"]) == 0
                    and meter_info[column]["dflt_value"] is None
                    for column in (
                        "water_reading",
                        "electric_reading",
                        "hot_water_reading",
                    )
                )
                and "idx_meter_room_date" in meter_indexes
                and "idx_bills_month" in bill_indexes
                and {
                    "hot_water_usage",
                    "hot_water_fee",
                    "prev_hot_water_reading",
                    "current_hot_water_reading",
                    "rent_start_date",
                    "rent_end_date",
                    "rent_calc_note",
                }
                <= bill_cols,
            )

            old_room = get_room(1) or {}
            old_reading = get_meter_reading(1) or {}
            old_bill = get_bill(1) or {}
            check(
                "V2 旧数据迁移无损",
                old_room.get("tenant_name") == "旧租客"
                and old_room.get("monthly_rent") == 1500.0
                and old_reading.get("water_reading") == 100.0
                and old_reading.get("electric_reading") == 1000.0
                and old_bill.get("water_fee") == 25.0
                and old_bill.get("total_amount") == 1565.0,
            )
            check(
                "V2 升级后热水底数为 NULL",
                old_room.get("hot_water_price") == 0.0
                and old_reading.get("hot_water_reading") is None
                and old_bill.get("hot_water_usage") == 0.0
                and old_bill.get("hot_water_fee") == 0.0
                and old_bill.get("prev_hot_water_reading") is None
                and old_bill.get("current_hot_water_reading") is None
                and old_bill.get("rent_start_date") == ""
                and old_bill.get("rent_end_date") == ""
                and old_bill.get("rent_calc_note") == "",
            )

            check(
                "V3 热水读写与合计重算",
                update_room(1, hot_water_price=9.5)
                and update_meter_reading(1, hot_water_reading=12.5)
                and update_bill(
                    1,
                    hot_water_usage=5,
                    hot_water_fee=47.5,
                    rent_start_date="2026-01-01",
                    rent_end_date="2026-01-31",
                    rent_calc_note="满1个月",
                )
                and abs(
                    (get_bill(1) or {}).get("total_amount", 0) - 1612.5
                ) < 1e-9
                and (get_room(1) or {}).get("hot_water_price") == 9.5
                and (get_meter_reading(1) or {}).get(
                    "hot_water_reading"
                ) == 12.5
                and (get_bill(1) or {}).get("rent_calc_note")
                == "满1个月",
            )
            migrated_extra_reading = add_meter_reading(
                1,
                "2026-02-01",
                water_reading=None,
                electric_reading=1321,
                hot_water_reading=None,
                notes="V4 迁移后独立电表",
            )
            migrated_utilities = get_latest_utility_readings(1)
            check(
                "V4 迁移后可写入并独立查询 NULL 读数",
                migrated_extra_reading > 1
                and migrated_utilities["water"]["reading"] == 100.0
                and migrated_utilities["hot_water"]["reading"] == 12.5
                and migrated_utilities["electric"]["reading"] == 1321.0,
            )
    finally:
        DB_PATH = migration_original_path

    # ------------------------------------------------------------------
    # 租金结算周期算法边界测试
    # ------------------------------------------------------------------
    rent_one_month = calculate_period_rent(
        1800, "2026-01-01", "2026-01-31"
    )
    check(
        "租金算法：含首尾整1个月",
        rent_one_month["full_months"] == 1
        and rent_one_month["extra_days"] == 0
        and rent_one_month["total_days"] == 31
        and abs(rent_one_month["rent_amount"] - 1800.0) < 1e-9
        and rent_one_month["calc_note"]
        == "2026-01-01 至 2026-01-31（满1个月）",
    )

    rent_anniversary = calculate_period_rent(
        1800, "2026-01-15", "2026-02-14"
    )
    check(
        "租金算法：对日满1个月",
        rent_anniversary["full_months"] == 1
        and rent_anniversary["extra_days"] == 0
        and rent_anniversary["total_days"] == 31
        and abs(rent_anniversary["rent_amount"] - 1800.0) < 1e-9,
    )

    rent_month_end = calculate_period_rent(
        1200, "2026-01-31", "2026-02-28"
    )
    check(
        "租金算法：月末对齐满1个月",
        rent_month_end["full_months"] == 1
        and rent_month_end["extra_days"] == 0
        and rent_month_end["total_days"] == 29
        and abs(rent_month_end["rent_amount"] - 1200.0) < 1e-9
        and rent_month_end["calc_note"]
        == "2026-01-31 至 2026-02-28（满1个月）",
    )

    rent_apr_30 = calculate_period_rent(
        1200, "2026-04-30", "2026-05-29"
    )
    check(
        "租金算法：4月30日起满1个月不重叠",
        rent_apr_30["full_months"] == 1
        and rent_apr_30["extra_days"] == 0
        and rent_apr_30["total_days"] == 30
        and abs(rent_apr_30["rent_amount"] - 1200.0) < 1e-9
        and rent_apr_30["calc_note"]
        == "2026-04-30 至 2026-05-29（满1个月）",
    )

    rent_apr_30_extra = calculate_period_rent(
        1200, "2026-04-30", "2026-05-30"
    )
    check(
        "租金算法：4月30日起满1个月加1天",
        rent_apr_30_extra["full_months"] == 1
        and rent_apr_30_extra["extra_days"] == 1
        and rent_apr_30_extra["total_days"] == 31
        and abs(rent_apr_30_extra["rent_amount"] - 1240.0) < 1e-9
        and rent_apr_30_extra["calc_note"]
        == "2026-04-30 至 2026-05-30（满1个月+1天）",
    )

    rent_feb_28 = calculate_period_rent(
        1200, "2026-02-28", "2026-03-27"
    )
    check(
        "租金算法：2月28日起满1个月不重叠",
        rent_feb_28["full_months"] == 1
        and rent_feb_28["extra_days"] == 0
        and rent_feb_28["total_days"] == 28
        and abs(rent_feb_28["rent_amount"] - 1200.0) < 1e-9
        and rent_feb_28["calc_note"]
        == "2026-02-28 至 2026-03-27（满1个月）",
    )

    rent_cross_year = calculate_period_rent(
        1200, "2025-11-15", "2026-02-14"
    )
    check(
        "租金算法：跨年整3个月",
        rent_cross_year["full_months"] == 3
        and rent_cross_year["extra_days"] == 0
        and rent_cross_year["total_days"] == 92
        and abs(rent_cross_year["rent_amount"] - 3600.0) < 1e-9
        and rent_cross_year["calc_note"]
        == "2025-11-15 至 2026-02-14（满3个月）",
    )

    rent_days_only = calculate_period_rent(
        1200, "2026-12-01", "2026-12-15"
    )
    check(
        "租金算法：不满月纯按天折算",
        rent_days_only["full_months"] == 0
        and rent_days_only["extra_days"] == 15
        and rent_days_only["total_days"] == 15
        and abs(rent_days_only["rent_amount"] - 600.0) < 1e-9
        and rent_days_only["calc_note"]
        == "2026-12-01 至 2026-12-15（15天，按30天/月折算）",
    )

    rent_month_plus_days = calculate_period_rent(
        1200, "2026-12-01", "2027-01-10"
    )
    check(
        "租金算法：1个月加零头天",
        rent_month_plus_days["full_months"] == 1
        and rent_month_plus_days["extra_days"] == 10
        and rent_month_plus_days["total_days"] == 41
        and abs(rent_month_plus_days["rent_amount"] - 1600.0) < 1e-9
        and rent_month_plus_days["calc_note"]
        == "2026-12-01 至 2027-01-10（满1个月+10天）",
    )

    rent_leap_feb = calculate_period_rent(
        1200, "2024-01-31", "2024-02-29"
    )
    check(
        "租金算法：闰年2月月末对齐",
        rent_leap_feb["full_months"] == 1
        and rent_leap_feb["extra_days"] == 0
        and rent_leap_feb["total_days"] == 30
        and abs(rent_leap_feb["rent_amount"] - 1200.0) < 1e-9,
    )

    rent_rounding = calculate_period_rent(
        1000, "2026-12-01", "2026-12-02"
    )
    check(
        "租金算法：零头金额四舍五入两位",
        rent_rounding["full_months"] == 0
        and rent_rounding["total_days"] == 2
        and abs(rent_rounding["rent_amount"] - 66.67) < 1e-9,
    )

    try:
        calculate_period_rent(1000, "2026-02-01", "2026-01-01")
        reversed_blocked = False
    except ValueError:
        reversed_blocked = True
    check("租金算法：结束日早于开始日报错", reversed_blocked)

    try:
        calculate_period_rent(1000, "2026年13月40日", "2026-01-31")
        invalid_date_blocked = False
    except ValueError:
        invalid_date_blocked = True
    check("租金算法：非法日期格式报错", invalid_date_blocked)
    slash_rent = calculate_period_rent(1000, "2026/1/1", "2026/1/31")
    check(
        "租金算法：斜杠日期按标准日期计算",
        abs(slash_rent["rent_amount"] - 1000) < 1e-9,
    )

    # ------------------------------------------------------------------
    # 金额 Decimal / ROUND_HALF_UP 边界（不改 schema，只验计算层）
    # ------------------------------------------------------------------
    check(
        "金额：0.005 临界四舍五入到分",
        quantize_money("0.005") == Decimal("0.01")
        and money_float("0.005") == 0.01
        and quantize_money("1.234") == Decimal("1.23")
        and quantize_money("1.235") == Decimal("1.24"),
    )
    check(
        "金额：单价×用量与 0 元",
        calc_utility_fee(0, 5) == 0.0
        and calc_utility_fee(3, "0.333") == 1.0
        and calc_utility_fee("0.001", "0.001") == 0.0
        and calc_utility_fee(100000, "0.01") == 1000.0,
    )
    check(
        "金额：汇总 1000 次无漂移",
        abs(
            sum_money([0.1] * 1000)
            - 100.0
        )
        < 1e-9
        and abs(sum_money([0.01] * 1000) - 10.0) < 1e-9,
    )
    check(
        "金额：REAL 读入经 str 转 Decimal 无损到分",
        money_float(25.0) == 25.0
        and money_float(1615.0) == 1615.0
        and format_money(1615) == "¥1,615.00",
    )
    check(
        "金额：账单合计走 Decimal",
        abs(
            _bill_total(1500, 25, 40, 50, hot_water_fee=0)
            - 1615.0
        )
        < 1e-9
        and abs(_bill_total(0, 0, 0, 0, 0) - 0.0) < 1e-9,
    )

    today = dt.date.today()
    current_month = today.strftime("%Y-%m")
    month_start = (today - dt.timedelta(days=180)).isoformat()
    pay_date_a = (today + dt.timedelta(days=3)).isoformat()
    pay_date_b = (today + dt.timedelta(days=10)).isoformat()
    end_date_a = (today + dt.timedelta(days=20)).isoformat()
    end_date_b = (today + dt.timedelta(days=100)).isoformat()
    overdue_due = (today - dt.timedelta(days=5)).isoformat()

    try:
        with tempfile.TemporaryDirectory(
            prefix="rent_db_selftest_",
            ignore_cleanup_errors=True,
        ) as tmp_dir:
            DB_PATH = os.path.join(tmp_dir, DB_FILENAME)
            init_db()
            check("自动创建数据库文件", os.path.exists(DB_PATH))
            with get_connection() as conn:
                tables = {
                    row["name"]
                    for row in conn.execute(
                        "SELECT name FROM sqlite_master WHERE type = 'table'"
                    )
                }
            check(
                "3 张核心表已建立",
                {"rooms", "meter_readings", "bills"} <= tables,
                f"实际：{sorted(tables)}",
            )
            with get_connection() as conn:
                bill_columns = {
                    row["name"]
                    for row in conn.execute("PRAGMA table_info(bills)")
                }
            check(
                "账单读数快照字段已建立",
                {
                    "reading_date",
                    "prev_water_reading",
                    "prev_electric_reading",
                    "current_water_reading",
                    "current_electric_reading",
                }
                <= bill_columns,
            )
            with get_connection() as conn:
                room_columns = {
                    row["name"]
                    for row in conn.execute("PRAGMA table_info(rooms)")
                }
                meter_info = {
                    row["name"]: row
                    for row in conn.execute(
                        "PRAGMA table_info(meter_readings)"
                    )
                }
                meter_columns = set(meter_info)
            check(
                "V3 热水与租金结算字段已建立",
                {"hot_water_price"} <= room_columns
                and {"hot_water_reading"} <= meter_columns
                and {
                    "hot_water_usage",
                    "hot_water_fee",
                    "prev_hot_water_reading",
                    "current_hot_water_reading",
                    "rent_start_date",
                    "rent_end_date",
                    "rent_calc_note",
                }
                <= bill_columns,
            )
            check(
                "V4 三项抄表读数允许 NULL",
                all(
                    int(meter_info[column]["notnull"]) == 0
                    and meter_info[column]["dflt_value"] is None
                    for column in (
                        "water_reading",
                        "electric_reading",
                        "hot_water_reading",
                    )
                ),
            )

            room_a = add_room(
                room_no="101",
                tenant_name="张三",
                phone="13800000000",
                monthly_rent=1800,
                deposit=3600,
                water_price=5,
                electric_price=0.8,
                fixed_fee=50,
                start_date=month_start,
                end_date=end_date_a,
                next_pay_date=pay_date_a,
                notes="朝南主卧",
                hot_water_price=8.5,
            )
            room_b = add_room(
                room_no="102",
                tenant_name="李四",
                phone="13900000000",
                monthly_rent=2000,
                deposit=4000,
                water_price=5,
                electric_price=0.8,
                fixed_fee=50,
                start_date=month_start,
                end_date=end_date_b,
                next_pay_date=pay_date_b,
            )
            check("新增房源", room_a > 0 and room_b > 0)
            check(
                "房源热水单价默认与写入",
                (get_room(room_a) or {}).get("hot_water_price") == 8.5
                and (get_room(room_b) or {}).get("hot_water_price") == 0.0,
            )
            check(
                "按 id 查询房源",
                (get_room(room_a) or {}).get("tenant_name") == "张三",
            )
            check(
                "按房号查询房源",
                (get_room_by_no("102") or {}).get("id") == room_b,
            )

            updated = update_room(
                room_b,
                tenant_name="李四",
                phone="13911112222",
                monthly_rent=2100.5,
            )
            room_b_now = get_room(room_b) or {}
            check(
                "更新房源字段",
                updated
                and room_b_now.get("phone") == "13911112222"
                and abs(room_b_now.get("monthly_rent", 0) - 2100.5) < 1e-9,
            )
            check(
                "按状态筛选房源",
                len(list_rooms(ROOM_STATUS_RENTED)) == 2
                and list_rooms(ROOM_STATUS_VACANT) == [],
            )

            try:
                add_room("101")
                duplicate_blocked = False
            except ValueError:
                duplicate_blocked = True
            check("拒绝重复房号", duplicate_blocked)

            try:
                update_room(room_a, end_date="2026年13月40日")
                invalid_date_blocked = False
            except ValueError:
                invalid_date_blocked = True
            check("拒绝非法日期格式", invalid_date_blocked)
            check(
                "斜杠日期会收成标准日期",
                _norm_date("2026/1/2", "end_date") == "2026-01-02",
            )

            reading_old = add_meter_reading(
                room_a,
                (today - dt.timedelta(days=30)).isoformat(),
                100,
                1000,
                "上期抄表",
                hot_water_reading=30,
            )
            reading_new = add_meter_reading(
                room_a,
                today.isoformat(),
                112,
                1120,
                "本期抄表",
                hot_water_reading=45,
            )
            add_meter_reading(room_b, today.isoformat(), 50, 500)
            check("新增抄表记录", reading_old > 0 and reading_new > 0)

            latest = get_latest_meter_reading(room_a) or {}
            check(
                "获取最近一次水电读数",
                latest.get("id") == reading_new
                and latest.get("water_reading") == 112.0
                and latest.get("hot_water_reading") == 45.0,
            )
            previous = get_previous_meter_reading(room_a, today.isoformat()) or {}
            check(
                "获取指定日期前一次读数",
                previous.get("id") == reading_old
                and previous.get("electric_reading") == 1000.0
                and previous.get("hot_water_reading") == 30.0,
            )

            bill_a = add_bill(
                room_a,
                current_month,
                rent_amount=1800,
                water_usage=12,
                water_fee=60,
                electric_usage=120,
                electric_fee=96,
                hot_water_usage=15,
                hot_water_fee=127.5,
                other_fee=50,
                due_date=overdue_due,
                reading_date=today.isoformat(),
                prev_water_reading=100,
                prev_electric_reading=1000,
                current_water_reading=112,
                current_electric_reading=1120,
                prev_hot_water_reading=30,
                current_hot_water_reading=45,
                rent_start_date="2026-01-01",
                rent_end_date="2026-01-31",
                rent_calc_note="满1个月",
            )
            bill_b = add_bill(
                room_b,
                current_month,
                rent_amount=2100.5,
                other_fee=50,
                due_date=(today + dt.timedelta(days=5)).isoformat(),
            )
            bill_a_now = get_bill(bill_a) or {}
            check(
                "新增账单并自动合计",
                bill_a_now.get("status") == BILL_STATUS_UNPAID
                and abs(bill_a_now.get("total_amount", 0) - 2133.5) < 1e-9,
            )
            check(
                "按房间 + 月份查询账单",
                (get_bill_by_month(room_a, current_month) or {}).get("id") == bill_a,
            )
            check(
                "账单保存水电与热水读数快照",
                bill_a_now.get("prev_water_reading") == 100.0
                and bill_a_now.get("current_water_reading") == 112.0
                and bill_a_now.get("prev_electric_reading") == 1000.0
                and bill_a_now.get("current_electric_reading") == 1120.0
                and bill_a_now.get("prev_hot_water_reading") == 30.0
                and bill_a_now.get("current_hot_water_reading") == 45.0
                and bill_a_now.get("reading_date") == today.isoformat(),
            )
            check(
                "账单保存租金结算周期",
                bill_a_now.get("rent_start_date") == "2026-01-01"
                and bill_a_now.get("rent_end_date") == "2026-01-31"
                and bill_a_now.get("rent_calc_note") == "满1个月",
            )
            bills = list_bills()
            check(
                "账单列表附带房号",
                len(bills) == 2
                and {row["room_no"] for row in bills} == {"101", "102"},
            )

            try:
                add_bill(room_a, current_month)
                duplicate_bill_blocked = False
            except ValueError:
                duplicate_bill_blocked = True
            check("拒绝同房间同月重复账单", duplicate_bill_blocked)

            warnings = get_startup_warnings(today=today)
            check(
                "启动预警：已逾期未收账单",
                len(warnings["overdue_bills"]) == 1
                and warnings["overdue_bills"][0]["room_no"] == "101"
                and warnings["overdue_bills"][0]["days_overdue"] == 5,
            )
            check(
                "启动预警：7 天内到期未收账单",
                len(warnings["due_soon_bills"]) == 1
                and warnings["due_soon_bills"][0]["room_no"] == "102"
                and warnings["due_soon_bills"][0]["days_left"] == 5,
            )
            check(
                "启动预警：未来 7 天内待交租",
                [row["room_no"] for row in warnings["upcoming_pay_rooms"]]
                == ["101"],
            )
            check(
                "启动预警：未来 30 天内合同到期",
                [row["room_no"] for row in warnings["expiring_contracts"]]
                == ["101"],
            )

            # 场景：1 月账单已收并顺延下次交租日后，12 月未收账单仍须出现在即将到期提醒。
            room_gap = add_room(
                room_no="201",
                tenant_name="提醒漏报用例",
                monthly_rent=600,
                next_pay_date="2027-01-15",
                status=ROOM_STATUS_RENTED,
            )
            add_bill(
                room_gap,
                "2026-12",
                rent_amount=600,
                due_date=(today + dt.timedelta(days=3)).isoformat(),
                rent_start_date="2026-12-15",
                rent_end_date="2027-01-14",
                rent_calc_note="满1个月",
            )
            add_bill(
                room_gap,
                "2027-01",
                rent_amount=600,
                due_date="2027-01-15",
                status=BILL_STATUS_PAID,
                paid_date=today.isoformat(),
                rent_start_date="2027-01-15",
                rent_end_date="2027-02-14",
                rent_calc_note="满1个月",
            )
            gap_warnings = get_startup_warnings(today=today, pay_days=7)
            check(
                "交租日已顺延时仍提醒即将到期的未收账单",
                any(
                    row["room_no"] == "201" and row["days_left"] == 3
                    for row in gap_warnings["due_soon_bills"]
                )
                and not any(
                    row["room_no"] == "201"
                    for row in gap_warnings["overdue_bills"]
                )
                and not any(
                    row["room_no"] == "201"
                    for row in gap_warnings["upcoming_pay_rooms"]
                ),
            )
            try:
                delete_room(room_gap)
                gap_delete_blocked = False
            except ValueError:
                gap_delete_blocked = True
            check("有账单的房源拒绝直接删除", gap_delete_blocked)

            aligned = align_pay_day_to_month("2027-01", 15)
            period = default_rent_period_for_pay_day("2027-01", 15)
            check(
                "账单月份对齐应交日与结算周期",
                aligned == "2027-01-15"
                and period == ("2027-01-15", "2027-02-14"),
            )
            check(
                "月末交租日对齐到 2 月最后一天",
                align_pay_day_to_month("2026-02", 31) == "2026-02-28"
                and align_pay_day_to_month("2024-02", 31) == "2024-02-29",
            )

            overlap_room = add_room(
                room_no="301",
                tenant_name="周期重叠用例",
                monthly_rent=1000,
                next_pay_date="2026-12-15",
            )
            add_bill(
                overlap_room,
                "2026-12",
                rent_amount=1000,
                due_date="2026-12-15",
                rent_start_date="2026-12-15",
                rent_end_date="2027-01-14",
            )
            try:
                add_bill(
                    overlap_room,
                    "2027-01",
                    rent_amount=1000,
                    due_date="2027-01-01",
                    rent_start_date="2027-01-01",
                    rent_end_date="2027-01-31",
                )
                overlap_blocked = False
            except ValueError as exc:
                overlap_blocked = "重叠" in str(exc)
            check("拒绝同一房源租金周期重叠账单", overlap_blocked)
            adjacent_ok = add_bill(
                overlap_room,
                "2027-01",
                rent_amount=1000,
                due_date="2027-01-15",
                rent_start_date="2027-01-15",
                rent_end_date="2027-02-14",
            )
            check(
                "相邻但不重叠的结算周期允许出账",
                adjacent_ok > 0
                and find_overlapping_rent_bills(
                    overlap_room, "2027-02-15", "2027-03-14"
                )
                == [],
            )
            try:
                delete_room(overlap_room)
                overlap_delete_blocked = False
            except ValueError:
                overlap_delete_blocked = True
            check("周期用例房源有账单时拒绝删除", overlap_delete_blocked)

            # 已过交租日、已过期合同仍须保留在预警中，days_left 允许负数。
            room_c = add_room(
                room_no="103",
                tenant_name="王五",
                phone="13600000000",
                monthly_rent=1500,
                deposit=3000,
                water_price=4.5,
                electric_price=0.75,
                fixed_fee=30,
                start_date=(today - dt.timedelta(days=100)).isoformat(),
                end_date=(today - dt.timedelta(days=10)).isoformat(),
                next_pay_date=(today - dt.timedelta(days=5)).isoformat(),
                status=ROOM_STATUS_RENTED,
            )
            past_pay = get_upcoming_pay_rooms(7, today=today)
            past_contract = get_expiring_contracts(30, today=today)
            check(
                "已过交租日仍保留在待交租预警",
                any(
                    row["room_no"] == "103" and row["days_left"] == -5
                    for row in past_pay
                )
                and any(row["room_no"] == "101" for row in past_pay),
            )
            check(
                "已过期合同仍保留在到期预警",
                any(
                    row["room_no"] == "103" and row["days_left"] == -10
                    for row in past_contract
                )
                and any(row["room_no"] == "101" for row in past_contract),
            )
            check("无历史房源可删除", delete_room(room_c) is True)

            # V4：无初始读数直接出账、仅电表底数、三项独立查询。
            room_d = add_room(
                room_no="104",
                tenant_name="赵六",
                monthly_rent=1000,
                fixed_fee=0,
                start_date=(today - dt.timedelta(days=100)).isoformat(),
                end_date=end_date_b,
                next_pay_date=pay_date_b,
                status=ROOM_STATUS_RENTED,
            )
            empty_utilities = get_latest_utility_readings(room_d)
            check(
                "无任何初始读数时三项底数均为 None",
                empty_utilities["water"] is None
                and empty_utilities["hot_water"] is None
                and empty_utilities["electric"] is None,
            )

            bill_d = add_bill(
                room_d,
                current_month,
                rent_amount=1000,
                due_date=(today + dt.timedelta(days=5)).isoformat(),
                other_fee=0,
            )
            bill_d_now = get_bill(bill_d) or {}
            check(
                "无任何初始读数可直接生成账单",
                abs(bill_d_now.get("total_amount", 0) - 1000.0) < 1e-9
                and bill_d_now.get("prev_water_reading") is None
                and bill_d_now.get("current_water_reading") is None
                and bill_d_now.get("prev_electric_reading") is None
                and bill_d_now.get("current_electric_reading") is None
                and bill_d_now.get("prev_hot_water_reading") is None
                and bill_d_now.get("current_hot_water_reading") is None,
            )

            only_electric = add_meter_reading(
                room_d,
                (today - dt.timedelta(days=5)).isoformat(),
                water_reading=None,
                electric_reading=500,
                hot_water_reading=None,
                notes="只抄电表",
            )
            electric_only_latest = get_latest_utility_readings(room_d)
            check(
                "只录电表底数时冷水/热水保持 None",
                only_electric > 0
                and electric_only_latest["water"] is None
                and electric_only_latest["hot_water"] is None
                and electric_only_latest["electric"]["reading"] == 500.0,
            )

            add_meter_reading(
                room_d,
                (today - dt.timedelta(days=4)).isoformat(),
                water_reading=100,
                electric_reading=None,
                hot_water_reading=None,
                notes="只抄冷水表",
            )
            add_meter_reading(
                room_d,
                (today - dt.timedelta(days=3)).isoformat(),
                water_reading=None,
                electric_reading=None,
                hot_water_reading=40,
                notes="只抄热水表",
            )
            partial_latest = get_latest_utility_readings(room_d)
            check(
                "部分 NULL 时三项独立查询最新底数",
                partial_latest["water"]["reading"] == 100.0
                and partial_latest["hot_water"]["reading"] == 40.0
                and partial_latest["electric"]["reading"] == 500.0,
            )

            try:
                add_meter_reading(
                    room_d,
                    today.isoformat(),
                    water_reading=None,
                    electric_reading=None,
                    hot_water_reading=None,
                )
                all_none_blocked = False
            except ValueError:
                all_none_blocked = True
            check("拒绝三项读数全为 None 的空抄表", all_none_blocked)
            try:
                delete_room(room_d)
                meter_delete_blocked = False
            except ValueError:
                meter_delete_blocked = True
            check("有抄表记录的房源拒绝直接删除", meter_delete_blocked)

            updated_bill = update_bill(bill_a, other_fee=80)
            bill_a_now = get_bill(bill_a) or {}
            check(
                "修改费用后自动重算合计",
                updated_bill
                and abs(bill_a_now.get("total_amount", 0) - 2163.5) < 1e-9,
            )
            updated_hot_bill = update_bill(bill_a, hot_water_fee=150)
            bill_a_now = get_bill(bill_a) or {}
            check(
                "修改热水费后自动重算合计",
                updated_hot_bill
                and abs(bill_a_now.get("total_amount", 0) - 2186.0) < 1e-9,
            )
            check(
                "标记账单已收",
                mark_bill_paid(bill_a, today.isoformat())
                and (get_bill(bill_a) or {}).get("status") == BILL_STATUS_PAID,
            )
            check("已收账单不再逾期", get_overdue_bills(today=today) == [])
            check(
                "撤销收款并恢复逾期",
                mark_bill_unpaid(bill_a)
                and (get_bill(bill_a) or {}).get("paid_date") == ""
                and len(get_overdue_bills(today=today)) == 1,
            )

            # 数据安全：启动完整性、版本过新拒绝、单实例锁（崩溃后可再获锁）
            with get_connection() as conn:
                assert_database_integrity(conn, DB_PATH)
            check("启动 quick_check 通过", True)

            future_path = os.path.join(tmp_dir, "future.db")
            future_conn = sqlite3.connect(future_path)
            try:
                future_conn.executescript(_SCHEMA_SQL)
                future_conn.execute(
                    f"PRAGMA user_version = {_SCHEMA_VERSION + 1}"
                )
                future_conn.commit()
            finally:
                future_conn.close()
            too_new_blocked = False
            try:
                init_db(future_path)
            except SchemaTooNewError:
                too_new_blocked = True
            check("拒绝打开过新 user_version 数据库", too_new_blocked)
            # Windows：必须显式关闭连接，否则 TemporaryDirectory 清理会 WinError 32。
            verify_future = sqlite3.connect(future_path)
            try:
                future_version = int(
                    verify_future.execute("PRAGMA user_version").fetchone()[0]
                )
            finally:
                verify_future.close()
            check(
                "过新库未被改写版本号",
                future_version == _SCHEMA_VERSION + 1,
            )

            lock = acquire_instance_lock(DB_PATH)
            second_blocked = False
            try:
                acquire_instance_lock(DB_PATH)
            except InstanceLockError:
                second_blocked = True
            check("单实例锁拒绝第二进程", second_blocked)
            lock.release()
            lock_again = acquire_instance_lock(DB_PATH)
            check("释放后可再次获取单实例锁", lock_again.acquired)
            lock_again.release()

            with get_connection() as conn:
                reading_count = conn.execute(
                    "SELECT COUNT(*) FROM meter_readings"
                ).fetchone()[0]
                bill_count = conn.execute("SELECT COUNT(*) FROM bills").fetchone()[0]
            try:
                delete_room(room_b)
                history_delete_blocked = False
            except ValueError:
                history_delete_blocked = True
            check("有历史的房源拒绝删除", history_delete_blocked)
            with get_connection() as conn:
                reading_count_after = conn.execute(
                    "SELECT COUNT(*) FROM meter_readings"
                ).fetchone()[0]
                bill_count_after = conn.execute(
                    "SELECT COUNT(*) FROM bills"
                ).fetchone()[0]
            check(
                "拒绝删除后抄表与账单仍在",
                reading_count_after == reading_count
                and bill_count_after == bill_count
                and get_room(room_b) is not None,
            )
            check("停用房源后变为空置", deactivate_room(room_b) is True)
            check(
                "停用后历史账单仍在",
                get_bill(bill_a) is not None
                and (get_room(room_b) or {}).get("status") == ROOM_STATUS_VACANT,
            )
            empty_room = add_room(room_no="空房可删", monthly_rent=0)
            check("无历史空房可删除", delete_room(empty_room) is True)
            check("查询已删空房返回 None", get_room(empty_room) is None)
            check("删除不存在房源返回 False", delete_room(999999) is False)
    except Exception:
        print("\n[失败] 自检未通过：")
        traceback.print_exc()
        return 1
    finally:
        DB_PATH = original_db_path

    print(f"\n全部自检通过：{passed} 项")
    init_db()
    print(f"正式数据库已初始化：{DB_PATH}")
    print(f"文件大小：{os.path.getsize(DB_PATH)} 字节")
    return 0


__all__ = [
    "APP_DIR",
    "DB_FILENAME",
    "DB_PATH",
    "LOCK_FILENAME",
    "ROOM_STATUS_RENTED",
    "ROOM_STATUS_VACANT",
    "ROOM_STATUSES",
    "BILL_STATUS_UNPAID",
    "BILL_STATUS_PARTIAL",
    "BILL_STATUS_PAID",
    "BILL_STATUSES",
    "PAYMENT_METHODS",
    "SchemaTooNewError",
    "DatabaseIntegrityError",
    "InstanceLockError",
    "DataHomeConflictError",
    "UpgradeBackupError",
    "prepare_data_home",
    "preferred_data_dir",
    "preferred_db_path",
    "export_database_backup",
    "restore_database_from_backup",
    "rotate_shutdown_backups",
    "room_history_counts",
    "deactivate_room",
    "InstanceLock",
    "acquire_instance_lock",
    "find_recent_backups",
    "assert_database_integrity",
    "get_connection",
    "init_db",
    "add_room",
    "get_room",
    "get_room_by_no",
    "list_rooms",
    "update_room",
    "delete_room",
    "add_meter_reading",
    "get_meter_reading",
    "list_meter_readings",
    "get_latest_meter_reading",
    "get_latest_utility_readings",
    "get_previous_meter_reading",
    "update_meter_reading",
    "delete_meter_reading",
    "add_bill",
    "get_bill",
    "get_bill_by_month",
    "list_bills",
    "update_bill",
    "create_bill_with_optional_reading",
    "delete_bill",
    "mark_bill_paid",
    "mark_bill_unpaid",
    "record_bill_payment",
    "waive_bill_amount",
    "bill_outstanding",
    "remember_pay_advance",
    "clear_pay_advance",
    "preview_checkout",
    "checkout_room",
    "move_in_tenant",
    "batch_create_bills",
    "add_expense",
    "list_expenses",
    "delete_expense",
    "add_charge_template",
    "list_charge_templates",
    "get_charge_template",
    "delete_charge_template",
    "year_summary",
    "load_receipt_prefs",
    "save_payee_name",
    "install_receipt_image",
    "stamp_image_path",
    "qr_image_path",
    "save_qr_copy",
    "get_overdue_bills",
    "get_due_soon_bills",
    "find_overlapping_rent_bills",
    "get_upcoming_pay_rooms",
    "get_expiring_contracts",
    "get_startup_warnings",
    "split_home_warnings",
    "align_pay_day_to_month",
    "default_rent_period_for_pay_day",
    "calculate_period_rent",
    "pay_cycle_months",
    "PAY_CYCLE_MONTHS",
    "PAY_CYCLE_LABELS",
    "renew_room",
]


if __name__ == "__main__":
    raise SystemExit(_run_self_test())
