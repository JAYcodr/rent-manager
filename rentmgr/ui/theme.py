"""界面常量、偏好与跨平台 DPI / 滚轮辅助。"""

from __future__ import annotations

import ctypes
import json
import os
import re
import sys
import tkinter as tk
from typing import Any

import database as db

ISO_DATE_PATTERN = re.compile(r"^\d{4}-\d{2}-\d{2}$")
ISO_MONTH_PATTERN = re.compile(r"^\d{4}-\d{2}$")

# ---------------------------------------------------------------------------
# 界面常量（温润雅致 · 适老高对比度视觉体系）
# ---------------------------------------------------------------------------

APP_TITLE = "租房管家"
DEFAULT_WIDTH = 1140
DEFAULT_HEIGHT = 760
MIN_WIDTH = 960
MIN_HEIGHT = 640

BG = "#F5F3EE"             # 温润米白画布，柔和不刺眼
CARD = "#FFFFFF"           # 纯净卡片底色
NAV_BG = "#FFFFFF"         # 顶部导航栏底色
SURFACE = "#F8F6F1"        # 柔和浅底区块
ZEBRA_BG = "#FAF9F6"       # 表格隔行微暖底色
BORDER = "#E3DED4"         # 雅致细边框
BORDER_STRONG = "#CFC9BC"  # 强调边框
INFO_BG = "#F8F6F1"        # 信息条底色
TEXT = "#1B222C"           # 深墨炭黑（高对比度）
MUTED = "#5C6470"          # 沉稳石板灰（保证老人清晰可读）
PRIMARY = "#1E4E79"        # 典雅青瓷蓝主色
PRIMARY_ACTIVE = "#163B5C" # 主色悬停/按下
PRIMARY_LIGHT = "#EBF2F8"  # 主色浅底（选中态/导航高亮）
GREEN = "#157347"          # 稳重松柏绿
GREEN_BG = "#E7F6EE"
GREEN_TEXT = "#0F5132"
RED = "#C23B2B"            # 温润朱砂红
RED_BG = "#FDF0EE"
RED_TEXT = "#8F2418"
ORANGE = "#B45309"         # 暖琥珀橙
ORANGE_BG = "#FEF4E6"
ORANGE_TEXT = "#8A3D06"
YELLOW = "#9A6B11"         # 雅致暖金
YELLOW_BG = "#FDF9E7"
YELLOW_TEXT = "#734F0A"

WEEKDAYS = ("周一", "周二", "周三", "周四", "周五", "周六", "周日")
UI_PREFS_PATH = os.path.join(db.APP_DIR, "ui_prefs.json")


def _enable_windows_dpi_awareness() -> None:
    """在 Windows 高分屏（125%/150%/200%）下启用系统 DPI 感知，避免字体发虚。"""
    if sys.platform != "win32":
        return
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)  # type: ignore[attr-defined]
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()  # type: ignore[attr-defined]
        except Exception:
            pass


def _platform_pt_offset() -> int:
    """macOS Tk 按 72dpi 映射字号，适当补足 2pt 以与 Windows 视觉大小一致。"""
    return 2 if sys.platform == "darwin" else 0


def _normalize_mousewheel_delta(event: tk.Event) -> int:
    """兼容 Windows (±120) 与 macOS (±1..±5) 的滚轮步进。"""
    raw = getattr(event, "delta", 0)
    if not raw:
        return 0
    if sys.platform == "darwin":
        return -1 if raw > 0 else 1
    steps = int(-raw / 120)
    if steps == 0:
        steps = -1 if raw > 0 else 1
    return steps * 2


def _load_ui_prefs() -> dict[str, Any]:
    try:
        with open(UI_PREFS_PATH, "r", encoding="utf-8") as handle:
            data = json.load(handle)
        if isinstance(data, dict):
            return data
    except Exception:
        pass
    return {"large_font": False}


def _save_ui_prefs(prefs: dict[str, Any]) -> None:
    try:
        with open(UI_PREFS_PATH, "w", encoding="utf-8") as handle:
            json.dump(prefs, handle, ensure_ascii=False, indent=2)
    except Exception:
        pass

