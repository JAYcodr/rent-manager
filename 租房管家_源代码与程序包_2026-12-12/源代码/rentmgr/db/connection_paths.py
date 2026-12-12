"""数据库路径常量与解析。

``_application_dir`` 在源码模式下指向「源代码」根目录（main.py / database.py 同级），
即本文件 ``rentmgr/db/`` 的上两级，与迁出前 ``database.py`` 的 ``__file__`` 目录一致。
打包后仍用 exe 目录。

测试通过 ``database.DB_PATH = ...`` 切换库路径时，``_resolve_db_path`` 会读取门面模块
上的 ``DB_PATH``，保证行为与迁出前一致。
"""

from __future__ import annotations

import os
import sys
from pathlib import Path


DB_FILENAME = "rent.db"
LOCK_FILENAME = "rent.db.lock"
_BUSY_TIMEOUT_MS = 10_000


def _application_dir() -> str:
    """返回程序目录：源码运行时是项目目录，打包后是 exe 目录。

    通知配置、印章、界面偏好仍放这里。业务库默认改到文档目录。
    """
    if getattr(sys, "frozen", False):
        executable = getattr(sys, "executable", "")
        if executable:
            return os.path.dirname(os.path.abspath(executable))
    # rentmgr/db/connection_paths.py → parents[2] == 源代码根
    return str(Path(__file__).resolve().parents[2])


def _documents_dir() -> str:
    """用户文档目录。Windows 走系统「文档」文件夹，避免中文系统路径不一致。"""
    if sys.platform == "win32":
        try:
            import ctypes

            buf = ctypes.create_unicode_buffer(260)
            # CSIDL_PERSONAL = 5
            result = ctypes.windll.shell32.SHGetFolderPathW(  # type: ignore[attr-defined]
                None, 5, None, 0, buf
            )
            if int(result) == 0 and buf.value:
                return buf.value
        except Exception:
            pass
    return os.path.join(os.path.expanduser("~"), "Documents")


def preferred_data_dir() -> str:
    return os.path.join(_documents_dir(), "租房管家数据")


def preferred_db_path() -> str:
    return os.path.join(preferred_data_dir(), DB_FILENAME)


APP_DIR = _application_dir()
_DEFAULT_DB_PATH = preferred_db_path()


def _current_db_path() -> str:
    """优先读 database 门面的 DB_PATH（测试会原地赋值）。

    ``python database.py`` 时门面模块名是 ``__main__``，必须一并识别，
    否则自检里对 DB_PATH 的赋值对 get_connection 不可见。
    """
    for name in ("database", "__main__"):
        facade = sys.modules.get(name)
        if facade is None:
            continue
        if name == "__main__":
            file = str(getattr(facade, "__file__", "") or "").replace("\\", "/")
            if not file.endswith("/database.py"):
                continue
        path = getattr(facade, "DB_PATH", None)
        if path:
            return str(path)
    return _DEFAULT_DB_PATH


def _resolve_db_path(db_path: str | os.PathLike[str] | None = None) -> str:
    """返回数据库文件的绝对路径，并确保其所在目录存在。"""
    path = os.path.abspath(
        os.path.expanduser(os.fspath(db_path or _current_db_path()))
    )
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    return path


def _lock_path_for_db(db_path: str | os.PathLike[str] | None = None) -> str:
    """单实例锁文件与 rent.db 同目录，文件名为 rent.db.lock。"""
    path = _resolve_db_path(db_path)
    return os.path.join(os.path.dirname(path), LOCK_FILENAME)
