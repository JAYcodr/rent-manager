"""本地租房管理软件 V1.0 —— SQLite 数据库访问层。

技术约束
--------
只使用 Python 3.10+ 标准库（sqlite3 / datetime / os / math / contextlib），
不需要安装任何第三方依赖。

设计约定
--------
* 数据库文件默认位于程序目录下的 ``rent.db``：源码运行时是本项目目录，
  使用 PyInstaller 打包后是 ``.exe`` 所在目录，不会写入临时解压目录。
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

import calendar
import datetime as dt
import math
import os
import re
import sqlite3
import sys
from contextlib import contextmanager
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Any, Callable, Iterator, Mapping, Sequence

# ---------------------------------------------------------------------------
# 常量与路径
# ---------------------------------------------------------------------------

DB_FILENAME = "rent.db"
LOCK_FILENAME = "rent.db.lock"
_ISO_DATE_PATTERN = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_ISO_MONTH_PATTERN = re.compile(r"^\d{4}-\d{2}$")

# 金额量化到「分」；全程序统一 ROUND_HALF_UP（四舍五入，不是银行家舍入）。
MONEY_CENT = Decimal("0.01")
MONEY_ROUNDING = ROUND_HALF_UP

# 写冲突等待（毫秒）。桌面单用户场景下配合单实例锁与 BEGIN IMMEDIATE。
_BUSY_TIMEOUT_MS = 10_000

# 崩溃演练钩子：仅测试注入。生产默认 None，不得改变金额计算。
_CRASH_HOOK: Callable[[str], None] | None = None


class SchemaTooNewError(RuntimeError):
    """数据库 user_version 高于当前程序支持版本；拒绝打开，绝不降级改写。"""


class DatabaseIntegrityError(RuntimeError):
    """PRAGMA quick_check 失败；提示备份，不自动覆盖原库。"""


class InstanceLockError(RuntimeError):
    """无法获取单实例锁（另一进程正在使用同一目录下的库）。"""


def _application_dir() -> str:
    """返回数据文件所在目录：源码运行时是项目目录，打包后是 exe 目录。"""
    if getattr(sys, "frozen", False):
        executable = getattr(sys, "executable", "")
        if executable:
            return os.path.dirname(os.path.abspath(executable))
    return os.path.dirname(os.path.abspath(__file__))


APP_DIR = _application_dir()
DB_PATH = os.path.join(APP_DIR, DB_FILENAME)


def _crash_point(name: str) -> None:
    """测试用崩溃注入点；生产环境 _CRASH_HOOK 为 None 时无开销。"""
    hook = _CRASH_HOOK
    if hook is not None:
        hook(name)

ROOM_STATUS_RENTED = "在租"
ROOM_STATUS_VACANT = "空置"
ROOM_STATUSES = (ROOM_STATUS_RENTED, ROOM_STATUS_VACANT)

BILL_STATUS_UNPAID = "未收"
BILL_STATUS_PAID = "已收"
BILL_STATUSES = (BILL_STATUS_UNPAID, BILL_STATUS_PAID)

_SCHEMA_VERSION = 4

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
    notes         TEXT    NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS meter_readings (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    room_id          INTEGER NOT NULL,
    record_date      TEXT    NOT NULL,
    water_reading    REAL,
    electric_reading REAL,
    hot_water_reading REAL,
    notes            TEXT    NOT NULL DEFAULT '',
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
    FOREIGN KEY (room_id) REFERENCES rooms (id) ON DELETE CASCADE,
    UNIQUE (room_id, bill_month)
);

CREATE INDEX IF NOT EXISTS idx_rooms_status_pay
    ON rooms (status, next_pay_date);
CREATE INDEX IF NOT EXISTS idx_rooms_status_end
    ON rooms (status, end_date);
CREATE INDEX IF NOT EXISTS idx_meter_room_date
    ON meter_readings (room_id, record_date DESC, id DESC);
CREATE INDEX IF NOT EXISTS idx_bills_status_due
    ON bills (status, due_date);
"""


# ---------------------------------------------------------------------------
# 连接与建表
# ---------------------------------------------------------------------------


def _resolve_db_path(db_path: str | os.PathLike[str] | None = None) -> str:
    """返回数据库文件的绝对路径，并确保其所在目录存在。"""
    path = os.path.abspath(os.path.expanduser(os.fspath(db_path or DB_PATH)))
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    return path


def _lock_path_for_db(db_path: str | os.PathLike[str] | None = None) -> str:
    """单实例锁文件与 rent.db 同目录，文件名为 rent.db.lock。"""
    path = _resolve_db_path(db_path)
    return os.path.join(os.path.dirname(path), LOCK_FILENAME)


def find_recent_backups(
    db_path: str | os.PathLike[str] | None = None,
    *,
    limit: int = 5,
) -> list[str]:
    """列出与库同目录、名称含 .bak 的最近备份（按修改时间新→旧）。"""
    path = _resolve_db_path(db_path)
    directory = os.path.dirname(path) or "."
    base = os.path.basename(path)
    if not os.path.isdir(directory):
        return []
    candidates: list[str] = []
    try:
        names = os.listdir(directory)
    except OSError:
        return []
    for name in names:
        if ".bak" not in name:
            continue
        if not (name == f"{base}.bak" or name.startswith(f"{base}.")):
            continue
        full = os.path.join(directory, name)
        if os.path.isfile(full):
            candidates.append(full)
    candidates.sort(key=lambda item: os.path.getmtime(item), reverse=True)
    if limit <= 0:
        return candidates
    return candidates[:limit]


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
    """启动完整性检查；失败时提示最近 .bak，绝不自动覆盖原库。"""
    ok, detail = _quick_check_ok(conn)
    if ok:
        return
    path = _resolve_db_path(db_path)
    raise DatabaseIntegrityError(
        "数据库完整性检查失败，当前 rent.db 可能已损坏。\n"
        f"检查结果：{detail}\n"
        "请勿继续写入。程序不会自动覆盖原库。\n"
        f"{_format_backup_hint(path)}"
    )


class InstanceLock:
    """进程级单实例锁（OS 文件锁）。

    崩溃后操作系统会释放锁，因此锁文件残留不会永久挡启动；
    新进程仍可抢到锁。仅当另一存活实例持有锁时才拒绝启动。
    """

    def __init__(self, lock_path: str) -> None:
        self.lock_path = lock_path
        self._handle: Any = None

    @property
    def acquired(self) -> bool:
        return self._handle is not None

    def acquire(self) -> None:
        if self._handle is not None:
            return
        parent = os.path.dirname(self.lock_path)
        if parent:
            os.makedirs(parent, exist_ok=True)
        handle = open(self.lock_path, "a+b")
        try:
            if os.name == "nt":
                import msvcrt

                handle.seek(0, os.SEEK_END)
                if handle.tell() < 1:
                    handle.write(b"\0")
                    handle.flush()
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            try:
                handle.close()
            except OSError:
                pass
            raise InstanceLockError(
                "检测到已有「租房管家」正在使用同一目录下的数据。\n"
                "请先关闭另一个窗口，再重新打开，避免同时改同一份 rent.db。\n"
                "若确认没有其他窗口在运行（例如上次异常退出），"
                "直接再试一次即可；锁由系统在进程结束后自动释放，"
                f"一般无需手动删除 {LOCK_FILENAME}。"
            ) from exc

        try:
            handle.seek(0)
            handle.truncate()
            handle.write(f"{os.getpid()}\n".encode("ascii", errors="replace"))
            handle.flush()
        except OSError:
            # PID 仅作提示；锁本身已拿到。
            pass
        self._handle = handle

    def release(self) -> None:
        handle = self._handle
        if handle is None:
            return
        self._handle = None
        try:
            if os.name == "nt":
                import msvcrt

                try:
                    handle.seek(0)
                    msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
                except OSError:
                    pass
            else:
                import fcntl

                try:
                    fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
                except OSError:
                    pass
        finally:
            try:
                handle.close()
            except OSError:
                pass
            try:
                os.remove(self.lock_path)
            except OSError:
                # Windows 上偶发占用或残留；不影响下次启动（靠 OS 锁判定）。
                pass

    def __enter__(self) -> "InstanceLock":
        self.acquire()
        return self

    def __exit__(self, *_exc: object) -> None:
        self.release()


def acquire_instance_lock(
    db_path: str | os.PathLike[str] | None = None,
) -> InstanceLock:
    """获取与数据库同目录的单实例锁；失败抛 InstanceLockError。"""
    lock = InstanceLock(_lock_path_for_db(db_path))
    lock.acquire()
    return lock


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

    conn.execute(f"PRAGMA user_version = {_SCHEMA_VERSION}")
    conn.commit()


@contextmanager
def get_connection(
    db_path: str | os.PathLike[str] | None = None,
) -> Iterator[sqlite3.Connection]:
    """获取一个自动提交 / 回滚的数据库连接上下文。

    写事务使用 ``isolation_level="IMMEDIATE"``（即 BEGIN IMMEDIATE），
    配合 ``busy_timeout``，降低多连接同时写入时的损坏/交错风险。

    一般业务代码不需要直接使用它；需要把多步写操作放进同一事务时可以用::

        with get_connection() as conn:
            conn.execute(...)
            conn.execute(...)
    """
    path = _resolve_db_path(db_path)
    # IMMEDIATE：一有写操作即抢 RESERVED 锁，避免多写者交错半截事务。
    conn = sqlite3.connect(path, isolation_level="IMMEDIATE")
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute(f"PRAGMA busy_timeout = {_BUSY_TIMEOUT_MS}")
    try:
        version = int(conn.execute("PRAGMA user_version").fetchone()[0])
        _assert_schema_version_supported(version)
        if 0 < version < _SCHEMA_VERSION:
            # 红线：结构升级前先完整备份。backup API 另开源连接读取，
            # 不依赖 shutil，也不在每次普通访问时额外 peek 建连。
            _backup_db_before_upgrade(path, version)
        _create_schema(conn)
        yield conn
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db(db_path: str | os.PathLike[str] | None = None) -> str:
    """初始化数据库（不存在则创建；含版本校验与 quick_check），返回绝对路径。"""
    path = _resolve_db_path(db_path)
    try:
        with get_connection(path) as conn:
            assert_database_integrity(conn, path)
    except (SchemaTooNewError, DatabaseIntegrityError):
        raise
    except sqlite3.Error as exc:
        # 文件头损坏等会导致无法执行 PRAGMA；同样给出 .bak 指引，不自动覆盖。
        raise DatabaseIntegrityError(
            "无法打开或校验数据库，当前 rent.db 可能已损坏。\n"
            f"错误：{exc}\n"
            "请勿继续写入。程序不会自动覆盖原库。\n"
            f"{_format_backup_hint(path)}"
        ) from exc
    return path


# ---------------------------------------------------------------------------
# 通用校验 / 转换工具
# ---------------------------------------------------------------------------


def _clean_text(value: Any) -> str:
    return "" if value is None else str(value).strip()


def to_decimal(value: Any, field: str = "amount") -> Decimal:
    """把任意输入转为 ``Decimal``（不做舍入）。

    浮点走 ``Decimal(str(value))``，避免 ``Decimal(0.1)`` 引入二进制误差；
    数据库 REAL 读出的已有金额也按此路径无损进入十进制计算层。
    """
    if isinstance(value, bool):
        raise ValueError(f"{field} 必须是数字，收到：{value!r}")
    try:
        if isinstance(value, Decimal):
            number = value
        elif isinstance(value, int):
            number = Decimal(value)
        elif isinstance(value, float):
            if not math.isfinite(value):
                raise ValueError(f"{field} 必须是有限数字")
            number = Decimal(str(value))
        else:
            text = str(value).strip()
            if not text:
                raise ValueError(f"{field} 必须是数字，收到：{value!r}")
            number = Decimal(text)
    except (InvalidOperation, ValueError, TypeError, OverflowError) as exc:
        if isinstance(exc, ValueError) and field in str(exc):
            raise
        raise ValueError(f"{field} 必须是数字，收到：{value!r}") from None
    if not number.is_finite():
        raise ValueError(f"{field} 必须是有限数字")
    return number


def quantize_money(value: Any, field: str = "amount") -> Decimal:
    """四舍五入到分（``ROUND_HALF_UP``），返回 ``Decimal``。"""
    number = to_decimal(value, field)
    try:
        return number.quantize(MONEY_CENT, rounding=MONEY_ROUNDING)
    except (InvalidOperation, OverflowError):
        raise ValueError(f"{field} 超出可计算范围") from None


def money_float(value: Any, field: str = "amount") -> float:
    """量化到分后返回 float，供写入 REAL / 对外 API 使用。"""
    return float(quantize_money(value, field))


def sum_money(
    values: Sequence[Any] | None = None,
    *extra: Any,
    field: str = "amount",
) -> float:
    """多笔金额按分累加，避免 float 漂移；结果再四舍五入到分。"""
    total = Decimal("0")
    items: list[Any] = []
    if values is not None:
        items.extend(values)
    items.extend(extra)
    for item in items:
        if item is None or (isinstance(item, str) and not item.strip()):
            continue
        total += quantize_money(item, field)
    return float(total.quantize(MONEY_CENT, rounding=MONEY_ROUNDING))


def calc_utility_fee(
    usage: Any,
    price: Any,
    *,
    usage_field: str = "usage",
    price_field: str = "price",
) -> float:
    """水电费：单价 × 用量，乘积再 ``ROUND_HALF_UP`` 到分。

    用量先量化到分位精度（与抄表读数一致）；单价保持输入精度参与乘法，
    避免把 0.005 这类极小单价提前进成 0.01 造成多收。入库的单价本身
    仍由 ``_norm_money`` 四舍五入到分。
    """
    usage_dec = quantize_money(usage, usage_field)
    price_dec = to_decimal(price, price_field)
    try:
        fee = (usage_dec * price_dec).quantize(
            MONEY_CENT, rounding=MONEY_ROUNDING
        )
    except (InvalidOperation, OverflowError):
        raise ValueError("水电费用超出可计算范围") from None
    return float(fee)


def format_money(value: Any, *, empty: str = "—") -> str:
    """统一金额显示：¥1,234.56；非法值返回 empty。"""
    if value is None or (isinstance(value, str) and not value.strip()):
        return empty
    try:
        amount = quantize_money(value)
    except (ValueError, InvalidOperation, OverflowError):
        return empty
    return f"¥{amount:,.2f}"


def _norm_money(value: Any, field: str) -> float:
    """校验非负金额/读数，并四舍五入到分后返回 float。"""
    number = quantize_money(value, field)
    if number < 0:
        raise ValueError(f"{field} 不能为负数")
    return float(number)


def _norm_optional_money(value: Any, field: str) -> float | None:
    """允许 None 的读数/金额；空字符串也按未填写处理。"""
    if value is None:
        return None
    if isinstance(value, str) and not value.strip():
        return None
    return _norm_money(value, field)


def _norm_date(value: Any, field: str, required: bool = False) -> str:
    """校验并规范化为 YYYY-MM-DD；空值仅在非必填时允许。"""
    text = _clean_text(value)
    if not text:
        if required:
            raise ValueError(f"{field} 不能为空，格式为 YYYY-MM-DD")
        return ""
    if not _ISO_DATE_PATTERN.fullmatch(text):
        raise ValueError(f"{field} 格式必须是 YYYY-MM-DD，收到：{text!r}")
    try:
        return dt.date.fromisoformat(text).isoformat()
    except (ValueError, OverflowError):
        raise ValueError(f"{field} 格式必须是 YYYY-MM-DD，收到：{text!r}") from None


def _norm_month(value: Any, field: str = "bill_month") -> str:
    text = _clean_text(value)
    if not text:
        raise ValueError(f"{field} 不能为空，格式为 YYYY-MM")
    if not _ISO_MONTH_PATTERN.fullmatch(text):
        raise ValueError(f"{field} 格式必须是 YYYY-MM，收到：{text!r}")
    try:
        parsed = dt.datetime.strptime(text, "%Y-%m")
    except (ValueError, OverflowError):
        raise ValueError(f"{field} 格式必须是 YYYY-MM，收到：{text!r}") from None
    return parsed.strftime("%Y-%m")


def _norm_room_status(value: Any) -> str:
    text = _clean_text(value)
    if text not in ROOM_STATUSES:
        raise ValueError(f"房源状态必须是 {'/'.join(ROOM_STATUSES)}，收到：{text!r}")
    return text


def _norm_bill_status(value: Any) -> str:
    text = _clean_text(value)
    if text not in BILL_STATUSES:
        raise ValueError(f"账单状态必须是 {'/'.join(BILL_STATUSES)}，收到：{text!r}")
    return text


def _norm_id(value: Any, field: str = "id") -> int:
    if isinstance(value, bool):
        raise ValueError(f"{field} 必须是整数")
    try:
        number = int(value)
    except (TypeError, ValueError):
        raise ValueError(f"{field} 必须是整数，收到：{value!r}") from None
    return number


def _norm_days(value: Any, field: str) -> int:
    if isinstance(value, bool):
        raise ValueError(f"{field} 必须是非负整数")
    try:
        number = int(value)
    except (TypeError, ValueError):
        raise ValueError(f"{field} 必须是非负整数，收到：{value!r}") from None
    if number < 0:
        raise ValueError(f"{field} 不能为负数")
    return number


def _norm_limit(value: Any) -> int | None:
    if value is None:
        return None
    limit = _norm_id(value, "limit")
    if limit <= 0:
        raise ValueError("limit 必须是正整数")
    return limit


def _today_iso() -> str:
    return dt.date.today().isoformat()


def _coerce_today(value: Any = None) -> dt.date:
    """把 None / date / datetime / ISO 字符串统一成 date。"""
    if value is None:
        return dt.date.today()
    if isinstance(value, dt.datetime):
        return value.date()
    if isinstance(value, dt.date):
        return value
    try:
        return dt.date.fromisoformat(_clean_text(value))
    except ValueError:
        raise ValueError(f"today 格式必须是 YYYY-MM-DD，收到：{value!r}") from None


def _fetch_one(conn: sqlite3.Connection, sql: str, params: tuple = ()) -> dict | None:
    row = conn.execute(sql, params).fetchone()
    return dict(row) if row is not None else None


def _fetch_all(
    conn: sqlite3.Connection, sql: str, params: tuple = ()
) -> list[dict]:
    return [dict(row) for row in conn.execute(sql, params).fetchall()]


def _require_room(conn: sqlite3.Connection, room_id: int) -> None:
    exists = conn.execute(
        "SELECT 1 FROM rooms WHERE id = ?", (room_id,)
    ).fetchone()
    if exists is None:
        raise ValueError(f"房间不存在：id={room_id}")


# ---------------------------------------------------------------------------
# 房源 rooms —— 增删改查
# ---------------------------------------------------------------------------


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
        else:  # tenant_name / phone / notes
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
) -> int:
    """新增房源，返回新记录 id。房号重复会抛出 ValueError。"""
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
        }
    )
    columns = ", ".join(_ROOM_COLUMNS)
    placeholders = ", ".join("?" for _ in _ROOM_COLUMNS)
    params = tuple(values[column] for column in _ROOM_COLUMNS)
    with get_connection() as conn:
        duplicated = conn.execute(
            "SELECT 1 FROM rooms WHERE room_no = ?", (values["room_no"],)
        ).fetchone()
        if duplicated is not None:
            raise ValueError(f"房号已存在：{values['room_no']}")
        cursor = conn.execute(
            f"INSERT INTO rooms ({columns}) VALUES ({placeholders})", params
        )
        return int(cursor.lastrowid)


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


def update_room(room_id: int, **fields: Any) -> bool:
    """更新房源字段，返回是否命中记录。

    支持字段：room_no、tenant_name、phone、monthly_rent、deposit、
    water_price、electric_price、hot_water_price、fixed_fee、start_date、
    end_date、next_pay_date、status、notes。
    """
    room_id = _norm_id(room_id, "room_id")
    changes = _norm_room_values(fields)
    if not changes:
        raise ValueError("没有需要更新的房源字段")
    with get_connection() as conn:
        if conn.execute("SELECT 1 FROM rooms WHERE id = ?", (room_id,)).fetchone() is None:
            return False
        if "room_no" in changes:
            duplicated = conn.execute(
                "SELECT 1 FROM rooms WHERE room_no = ? AND id <> ?",
                (changes["room_no"], room_id),
            ).fetchone()
            if duplicated is not None:
                raise ValueError(f"房号已存在：{changes['room_no']}")
        assignments = ", ".join(f"{column} = ?" for column in changes)
        cursor = conn.execute(
            f"UPDATE rooms SET {assignments} WHERE id = ?",
            (*changes.values(), room_id),
        )
        return cursor.rowcount > 0


def delete_room(room_id: int) -> bool:
    """删除房源及其全部抄表记录、账单（外键级联），返回是否命中记录。"""
    room_id = _norm_id(room_id, "room_id")
    with get_connection() as conn:
        cursor = conn.execute("DELETE FROM rooms WHERE id = ?", (room_id,))
        return cursor.rowcount > 0


# ---------------------------------------------------------------------------
# 抄表 meter_readings —— 增删改查
# ---------------------------------------------------------------------------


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
        if previous is not None and float(previous["reading"]) - float(value) > 1e-9:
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
) -> int:
    _require_room(conn, room_id)
    _raise_if_meter_regression(
        conn,
        room_id=room_id,
        record_date=record_date,
        water_reading=water_reading,
        electric_reading=electric_reading,
        hot_water_reading=hot_water_reading,
        exclude_id=None,
    )
    cursor = conn.execute(
        """
        INSERT INTO meter_readings
            (room_id, record_date, water_reading, electric_reading,
             hot_water_reading, notes)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (
            room_id,
            record_date,
            water_reading,
            electric_reading,
            hot_water_reading,
            notes,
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
    if conn is not None:
        return _insert_meter_reading(
            conn,
            room_id,
            record_date,
            water_reading,
            electric_reading,
            hot_water_reading,
            notes,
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
        )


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


def get_latest_meter_reading(room_id: int) -> dict | None:
    """获取某房间最近一条抄表记录（可能只包含部分表读数）。"""
    room_id = _norm_id(room_id, "room_id")
    with get_connection() as conn:
        return _fetch_one(
            conn,
            """
            SELECT * FROM meter_readings
            WHERE room_id = ?
            ORDER BY record_date DESC, id DESC
            LIMIT 1
            """,
            (room_id,),
        )


def get_latest_utility_readings(room_id: int) -> dict[str, Any]:
    """分别获取冷水、热水、电表各自最近一次非 NULL 底数与抄表日期。

    返回结构（没有记录的项为 None）：
    {
        "water":     {"reading": 112.0, "record_date": "2026-12-01"} | None,
        "hot_water": {"reading": 45.0,  "record_date": "2026-12-01"} | None,
        "electric":  {"reading": 1120.0,"record_date": "2026-12-01"} | None,
    }

    这样只抄某一项表时，不会覆盖其他两项的上期底数。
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
    with get_connection() as conn:
        for key, column in columns:
            row = _fetch_one(
                conn,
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


# ---------------------------------------------------------------------------
# 账单 bills —— 增删改查
# ---------------------------------------------------------------------------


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
        elif field == "rent_calc_note":
            values[field] = _clean_text(value)
        else:  # 各金额与用量字段
            values[field] = _norm_money(value, field)
    return values


def _bill_total(
    rent_amount: float,
    water_fee: float,
    electric_fee: float,
    other_fee: float,
    hot_water_fee: float = 0.0,
) -> float:
    """房租 + 水/电/热水 + 其他，按分累加后再 ROUND_HALF_UP。"""
    return sum_money(
        (
            rent_amount,
            water_fee,
            electric_fee,
            hot_water_fee,
            other_fee,
        ),
        field="total_amount",
    )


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
    params = (
        room_id,
        *(values[column] for column in _BILL_COLUMNS),
    )

    def _do_insert(active_conn: sqlite3.Connection) -> int:
        _require_room(active_conn, room_id)
        duplicated = active_conn.execute(
            "SELECT 1 FROM bills WHERE room_id = ? AND bill_month = ?",
            (room_id, bill_month),
        ).fetchone()
        if duplicated is not None:
            raise ValueError(f"房间已存在 {bill_month} 的账单")
        if values["rent_start_date"] and values["rent_end_date"]:
            _raise_if_rent_overlap(
                active_conn,
                room_id=room_id,
                rent_start=values["rent_start_date"],
                rent_end=values["rent_end_date"],
            )
        cursor = active_conn.execute(
            f"INSERT INTO bills ({columns}) VALUES ({placeholders})",
            params,
        )
        return int(cursor.lastrowid)

    if conn is not None:
        return _do_insert(conn)
    with get_connection() as owned:
        return _do_insert(owned)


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
            "SELECT * FROM bills WHERE room_id = ? AND bill_month = ?",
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
        SELECT b.*, r.room_no, r.tenant_name
        FROM bills AS b
        JOIN rooms AS r ON r.id = b.room_id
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
        return _fetch_all(conn, sql, tuple(params))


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
            ):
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


def create_bill_with_optional_reading(
    *,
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
    save_meter_reading: bool = False,
    meter_notes: str = "抄表出账",
) -> tuple[int | None, int]:
    """同一事务写入可选抄表记录与账单，返回 (reading_id, bill_id)。

    红线：中途失败时抄表与账单一并回滚，避免只留下半截出账数据。
    """
    with get_connection() as conn:
        reading_id: int | None = None
        resolved_reading_date = ""
        if save_meter_reading:
            # 红线：抄表日必须是实际出账日，禁止回退到未来结算结束日，
            # 否则 get_latest_utility_readings 会把未来假底数当成最新。
            today = _today_iso()
            record_date = str(reading_date or "").strip() or today
            record_date = _norm_date(record_date, "reading_date", required=True)
            if record_date > today:
                raise ValueError(
                    f"抄表日期不能是未来日期：{record_date}（今天 {today}）"
                )
            reading_id = add_meter_reading(
                room_id,
                record_date,
                current_water_reading,
                current_electric_reading,
                meter_notes,
                hot_water_reading=current_hot_water_reading,
                conn=conn,
            )
            resolved_reading_date = record_date
            # 崩溃演练：抄表已写入事务、账单尚未写入；强杀后应整单回滚。
            _crash_point("after_meter_before_bill")
        bill_id = add_bill(
            room_id,
            bill_month,
            rent_amount=rent_amount,
            water_usage=water_usage,
            water_fee=water_fee,
            electric_usage=electric_usage,
            electric_fee=electric_fee,
            other_fee=other_fee,
            total_amount=total_amount,
            due_date=due_date,
            status=BILL_STATUS_UNPAID,
            reading_date=resolved_reading_date,
            prev_water_reading=prev_water_reading,
            prev_electric_reading=prev_electric_reading,
            current_water_reading=current_water_reading,
            current_electric_reading=current_electric_reading,
            hot_water_usage=hot_water_usage,
            hot_water_fee=hot_water_fee,
            prev_hot_water_reading=prev_hot_water_reading,
            current_hot_water_reading=current_hot_water_reading,
            rent_start_date=rent_start_date,
            rent_end_date=rent_end_date,
            rent_calc_note=rent_calc_note,
            conn=conn,
        )
        # 崩溃演练：账单与抄表均在未提交事务中；强杀后不得留下半截数据。
        _crash_point("after_bill_before_commit")
        return reading_id, bill_id


def delete_bill(bill_id: int) -> bool:
    """删除账单，返回是否命中记录。"""
    bill_id = _norm_id(bill_id, "bill_id")
    with get_connection() as conn:
        cursor = conn.execute("DELETE FROM bills WHERE id = ?", (bill_id,))
        return cursor.rowcount > 0


def mark_bill_paid(bill_id: int, paid_date: str | None = None) -> bool:
    """把账单标记为已收；paid_date 为空时默认今天。"""
    paid = _norm_date(paid_date, "paid_date", required=True) if paid_date else _today_iso()
    bill_id = _norm_id(bill_id, "bill_id")
    with get_connection() as conn:
        _crash_point("before_mark_paid_write")
        cursor = conn.execute(
            "UPDATE bills SET status = ?, paid_date = ? WHERE id = ?",
            (BILL_STATUS_PAID, paid, bill_id),
        )
        _crash_point("after_mark_paid_before_commit")
        return cursor.rowcount > 0


def mark_bill_unpaid(bill_id: int) -> bool:
    """把账单改回未收，并清空实收日期。"""
    return update_bill(bill_id, status=BILL_STATUS_UNPAID, paid_date="")


# ---------------------------------------------------------------------------
# 启动预警查询
# ---------------------------------------------------------------------------


def get_overdue_bills(today: str | dt.date | None = None) -> list[dict]:
    """筛出已逾期且未收的账单，附带 room_no/tenant_name/phone 与逾期天数。"""
    today_date = _coerce_today(today)
    sql = """
        SELECT b.*, r.room_no, r.tenant_name, r.phone
        FROM bills AS b
        JOIN rooms AS r ON r.id = b.room_id
        WHERE b.status = ?
          AND b.due_date <> ''
          AND b.due_date < ?
        ORDER BY b.due_date ASC, r.room_no COLLATE NOCASE ASC
    """
    with get_connection() as conn:
        rows = _fetch_all(
            conn, sql, (BILL_STATUS_UNPAID, today_date.isoformat())
        )
    for row in rows:
        row["days_overdue"] = (
            today_date - dt.date.fromisoformat(row["due_date"])
        ).days
    return rows


def get_due_soon_bills(
    days: int = 7, today: str | dt.date | None = None
) -> list[dict]:
    """筛出应交日在今天至 today+days（含）且未收的账单。

    与 get_overdue_bills 互补：后者只看已过应交日；本函数覆盖“即将到期但仍未过期”
    的未收账单，避免房源下次交租日已顺延后漏掉旧账单提醒。
    """
    days = _norm_days(days, "days")
    today_date = _coerce_today(today)
    end_date = today_date + dt.timedelta(days=days)
    sql = """
        SELECT b.*, r.room_no, r.tenant_name, r.phone
        FROM bills AS b
        JOIN rooms AS r ON r.id = b.room_id
        WHERE b.status = ?
          AND b.due_date <> ''
          AND b.due_date >= ?
          AND b.due_date <= ?
        ORDER BY b.due_date ASC, r.room_no COLLATE NOCASE ASC
    """
    with get_connection() as conn:
        rows = _fetch_all(
            conn,
            sql,
            (
                BILL_STATUS_UNPAID,
                today_date.isoformat(),
                end_date.isoformat(),
            ),
        )
    for row in rows:
        row["days_left"] = (
            dt.date.fromisoformat(row["due_date"]) - today_date
        ).days
    return rows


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


def get_upcoming_pay_rooms(
    days: int = 7, today: str | dt.date | None = None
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
    with get_connection() as conn:
        rows = _fetch_all(
            conn,
            sql,
            (
                ROOM_STATUS_RENTED,
                end_date.isoformat(),
            ),
        )
    for row in rows:
        row["days_left"] = (
            dt.date.fromisoformat(row["next_pay_date"]) - today_date
        ).days
    return rows


def get_expiring_contracts(
    days: int = 30, today: str | dt.date | None = None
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
    with get_connection() as conn:
        rows = _fetch_all(
            conn,
            sql,
            (
                ROOM_STATUS_RENTED,
                end_date.isoformat(),
            ),
        )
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
    return {
        "today": today_date.isoformat(),
        "overdue_bills": get_overdue_bills(today_date),
        "due_soon_bills": get_due_soon_bills(pay_days, today_date),
        "upcoming_pay_rooms": get_upcoming_pay_rooms(pay_days, today_date),
        "expiring_contracts": get_expiring_contracts(contract_days, today_date),
    }


# ---------------------------------------------------------------------------
# 租金结算周期算法
# ---------------------------------------------------------------------------


def align_pay_day_to_month(bill_month: str, pay_day: int) -> str:
    """把交租日号对齐到指定账单月份，返回 YYYY-MM-DD。

    例如 pay_day=31、bill_month=2026-02 -> 2026-02-28。
    """
    month_text = _norm_month(bill_month)
    if isinstance(pay_day, bool):
        raise ValueError("pay_day 必须是 1-31 的整数")
    try:
        day = int(pay_day)
    except (TypeError, ValueError):
        raise ValueError(f"pay_day 必须是 1-31 的整数，收到：{pay_day!r}") from None
    if day < 1 or day > 31:
        raise ValueError(f"pay_day 必须是 1-31 的整数，收到：{pay_day!r}")
    year, month = map(int, month_text.split("-"))
    last_day = calendar.monthrange(year, month)[1]
    return dt.date(year, month, min(day, last_day)).isoformat()


def default_rent_period_for_pay_day(
    bill_month: str, pay_day: int
) -> tuple[str, str]:
    """按账单月份与交租日号生成默认结算周期（满 1 个对日月）。"""
    start_text = align_pay_day_to_month(bill_month, pay_day)
    start = dt.date.fromisoformat(start_text)
    end = _period_full_month_end(start, 1)
    return start_text, end.isoformat()


def _period_full_month_end(
    start: dt.date, months: int
) -> dt.date:
    """返回从 start 起满 months 个对日结算月的最后一天。

    统一按对日满月：目标月存在 start.day 时取该日前一天；
    只有目标月没有这个日号（如 31 日遇到 2 月）时才取目标月最后一天。
    例如：
    * 2026-04-30 满 1 个月到 2026-05-29；
    * 2026-02-28 满 1 个月到 2026-03-27；
    * 2026-01-31 满 1 个月到 2026-02-28（2 月没有 31 日）。
    """
    month_index = start.year * 12 + (start.month - 1) + months
    year, month_zero_based = divmod(month_index, 12)
    month = month_zero_based + 1
    if year < 1 or year > 9999:
        raise OverflowError("租金结算日期超出可处理范围")
    last_day = calendar.monthrange(year, month)[1]
    if start.day > last_day:
        return dt.date(year, month, last_day)
    return dt.date(year, month, start.day) - dt.timedelta(days=1)


def calculate_period_rent(
    monthly_rent: float,
    start_date: str,
    end_date: str,
    days_per_month: int = 30,
) -> dict[str, Any]:
    """按“含首尾对日满月法”计算一段租金结算周期的房租。

    规则：
    * 从 start_date 起，推进 1 个自然月的前一天算满 1 个月；
      目标月份不存在 start_date 的日号时，取目标月最后一天
      （如 01-31 至 02-28 / 闰年 02-29 算满 1 个月）。
    * 先按满月数 × 月租金计算，再用剩余零头天数按
      月租金 / days_per_month × 天数 折算；总天数含首尾。
    * 最终金额按 ROUND_HALF_UP 四舍五入到分（与全程序金额规则一致）。

    返回 rent_amount / full_months / extra_days / total_days / calc_note。
    """
    start_text = _norm_date(start_date, "start_date", required=True)
    end_text = _norm_date(end_date, "end_date", required=True)
    start = dt.date.fromisoformat(start_text)
    end = dt.date.fromisoformat(end_text)
    if end < start:
        raise ValueError(
            f"end_date 不能早于 start_date：{end_text} < {start_text}"
        )

    monthly_rent = _norm_money(monthly_rent, "monthly_rent")
    days_per_month = _norm_days(days_per_month, "days_per_month")
    if days_per_month <= 0:
        raise ValueError("days_per_month 必须是正整数")

    total_days = (end - start).days + 1

    full_months = 0
    last_full_end = start - dt.timedelta(days=1)
    months = 1
    # 日期上限约为公元 9999 年，120000 个月已足够覆盖全部合法区间。
    while months <= 120000:
        try:
            candidate = _period_full_month_end(start, months)
        except (OverflowError, ValueError):
            break
        if candidate > end:
            break
        full_months = months
        last_full_end = candidate
        months += 1

    extra_days = (end - last_full_end).days
    if extra_days < 0:  # 防御性兜底，正常路径不会发生
        extra_days = 0

    monthly_decimal = quantize_money(monthly_rent, "monthly_rent")
    daily_decimal = monthly_decimal / Decimal(days_per_month)
    raw_amount = (
        monthly_decimal * Decimal(full_months)
        + daily_decimal * Decimal(extra_days)
    )
    try:
        rounded = raw_amount.quantize(
            MONEY_CENT, rounding=MONEY_ROUNDING
        )
    except (InvalidOperation, OverflowError):
        raise ValueError("月租金超出可计算范围") from None
    rent_amount = float(rounded)

    range_text = f"{start_text} 至 {end_text}"
    if full_months == 0:
        calc_note = (
            f"{range_text}（{total_days}天，"
            f"按{days_per_month}天/月折算）"
        )
    elif extra_days == 0:
        calc_note = f"{range_text}（满{full_months}个月）"
    else:
        calc_note = (
            f"{range_text}（满{full_months}个月+{extra_days}天）"
        )

    return {
        "rent_amount": rent_amount,
        "full_months": full_months,
        "extra_days": extra_days,
        "total_days": total_days,
        "calc_note": calc_note,
    }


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
            check(
                "V2 旧库升级到 V4",
                version_now == 4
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
        calculate_period_rent(1000, "2026/01/01", "2026-01-31")
        invalid_date_blocked = False
    except ValueError:
        invalid_date_blocked = True
    check("租金算法：非法日期格式报错", invalid_date_blocked)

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
                update_room(room_a, end_date="2026/01/01")
                invalid_date_blocked = False
            except ValueError:
                invalid_date_blocked = True
            check("拒绝非法日期格式", invalid_date_blocked)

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
            delete_room(room_gap)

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
            delete_room(overlap_room)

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
            delete_room(room_c)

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
            delete_room(room_d)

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
            check("删除房源", delete_room(room_b) is True)
            with get_connection() as conn:
                reading_count_after = conn.execute(
                    "SELECT COUNT(*) FROM meter_readings"
                ).fetchone()[0]
                bill_count_after = conn.execute(
                    "SELECT COUNT(*) FROM bills"
                ).fetchone()[0]
            check(
                "级联删除该房源的抄表与账单",
                reading_count_after == reading_count - 1
                and bill_count_after == bill_count - 1,
            )
            check("查询不存在的房源返回 None", get_room(room_b) is None)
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
    "BILL_STATUS_PAID",
    "BILL_STATUSES",
    "SchemaTooNewError",
    "DatabaseIntegrityError",
    "InstanceLockError",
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
    "get_overdue_bills",
    "get_due_soon_bills",
    "find_overlapping_rent_bills",
    "get_upcoming_pay_rooms",
    "get_expiring_contracts",
    "get_startup_warnings",
    "align_pay_day_to_month",
    "default_rent_period_for_pay_day",
    "calculate_period_rent",
]


if __name__ == "__main__":
    raise SystemExit(_run_self_test())
