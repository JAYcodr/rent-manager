"""界面偏好持久化（不依赖 tkinter，可供桌面端与 Tkinter 共享）。"""

from __future__ import annotations

import json
import os
from typing import Any

from rentmgr.db.connection_paths import APP_DIR

UI_PREFS_PATH = os.path.join(APP_DIR, "ui_prefs.json")


def load_ui_prefs(path: str | None = None) -> dict[str, Any]:
    target = path or UI_PREFS_PATH
    try:
        with open(target, "r", encoding="utf-8") as handle:
            data = json.load(handle)
        if isinstance(data, dict):
            return data
    except Exception:
        pass
    return {"large_font": False, "font_size": "lg"}


def save_ui_prefs(prefs: dict[str, Any], path: str | None = None) -> None:
    target = path or UI_PREFS_PATH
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
