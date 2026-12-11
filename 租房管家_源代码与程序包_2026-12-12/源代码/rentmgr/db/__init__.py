"""rentmgr.db — 连接、锁、schema、备份。"""

from rentmgr.db.backup import (
    assert_database_integrity,
    find_recent_backups,
    _backup_db_before_upgrade,
)
from rentmgr.db.connection import get_connection, init_db
from rentmgr.db.connection_paths import (
    APP_DIR,
    DB_FILENAME,
    LOCK_FILENAME,
    _DEFAULT_DB_PATH,
    _application_dir,
    _lock_path_for_db,
    _resolve_db_path,
)
from rentmgr.db.errors import (
    DatabaseIntegrityError,
    InstanceLockError,
    SchemaTooNewError,
)
from rentmgr.db.lock import InstanceLock, acquire_instance_lock
from rentmgr.db.schema import (
    _SCHEMA_VERSION,
    _SCHEMA_SQL,
    _create_schema,
    _ensure_columns,
)

__all__ = [
    "APP_DIR",
    "DB_FILENAME",
    "LOCK_FILENAME",
    "SchemaTooNewError",
    "DatabaseIntegrityError",
    "InstanceLockError",
    "InstanceLock",
    "acquire_instance_lock",
    "find_recent_backups",
    "assert_database_integrity",
    "get_connection",
    "init_db",
]
