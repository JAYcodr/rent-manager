"""界面偏好持久化（不依赖 tkinter，可供桌面端与 Tkinter 共享）。

偏好文件放在**数据目录**（与 rent.db 同目录），不要写程序目录：
安装到 ``C:\\Program Files`` 后程序目录对普通用户不可写。
旧版本写在程序目录的 ``ui_prefs.json`` 会在首次读取时自动迁移。
"""

from __future__ import annotations

import json
import os
import shutil
from typing import Any

from rentmgr.db.connection_paths import APP_DIR, _resolve_db_path


def _data_dir() -> str:
    return os.path.dirname(os.path.abspath(_resolve_db_path()))


def _default_path() -> str:
    return os.path.join(_data_dir(), "ui_prefs.json")


# 兼容旧引用；实际读写以 _default_path() 为准，确保测试改 DB_PATH 后跟着走。
UI_PREFS_PATH = _default_path()


def _migrate_legacy(target: str) -> None:
    """把旧版写在程序目录的偏好复制到数据目录（仅首次）。"""
    if os.path.exists(target):
        return
    legacy = os.path.join(APP_DIR, "ui_prefs.json")
    if not os.path.isfile(legacy):
        return
    try:
        parent = os.path.dirname(target)
        if parent:
            os.makedirs(parent, exist_ok=True)
        shutil.copyfile(legacy, target)
    except OSError:
        pass


def load_ui_prefs(path: str | None = None) -> dict[str, Any]:
    target = path or _default_path()
    _migrate_legacy(target)
    try:
        with open(target, "r", encoding="utf-8") as handle:
            data = json.load(handle)
        if isinstance(data, dict):
            return data
    except Exception:
        pass
    return {"large_font": False, "font_size": "lg"}


def save_ui_prefs(prefs: dict[str, Any], path: str | None = None) -> None:
    target = path or _default_path()
    try:
        parent = os.path.dirname(target)
        if parent:
            os.makedirs(parent, exist_ok=True)
        tmp = target + ".tmp"
        with open(tmp, "w", encoding="utf-8") as handle:
            json.dump(prefs, handle, ensure_ascii=False, indent=2)
        os.replace(tmp, target)
    except Exception:
        pass
