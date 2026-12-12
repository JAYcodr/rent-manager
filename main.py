"""本地租房管理软件 V1.0 —— 桌面主程序。

运行：python main.py
依赖：Python 3.10+ 标准库（tkinter / ttk / sqlite3 等），不需要第三方库。
"""

from __future__ import annotations

import tkinter as tk
from tkinter import messagebox

import database as db
import exporter

from rentmgr.ui.app import RentApp
from rentmgr.ui.billing import BillingPage
from rentmgr.ui.dialogs import (
    MeterHistoryDialog,
    MeterReadingDialog,
    NotifySettingsDialog,
    RoomDialog,
)
from rentmgr.ui.formatters import (
    ReadingValidationError,
    add_one_month,
    chinese_month_text,
    chinese_today,
    date_text,
    days_text,
    default_rent_end_date,
    money_text,
    name_text,
    number_to_text,
    qty_text,
    should_offer_next_pay_advance,
)
from rentmgr.ui.theme import (
    APP_TITLE,
    BG,
    BORDER,
    BORDER_STRONG,
    CARD,
    DEFAULT_HEIGHT,
    DEFAULT_WIDTH,
    GREEN,
    GREEN_BG,
    GREEN_TEXT,
    INFO_BG,
    ISO_DATE_PATTERN,
    ISO_MONTH_PATTERN,
    MIN_HEIGHT,
    MIN_WIDTH,
    MUTED,
    NAV_BG,
    ORANGE,
    ORANGE_BG,
    ORANGE_TEXT,
    PRIMARY,
    PRIMARY_ACTIVE,
    PRIMARY_LIGHT,
    RED,
    RED_BG,
    RED_TEXT,
    SURFACE,
    TEXT,
    UI_PREFS_PATH,
    WEEKDAYS,
    YELLOW,
    YELLOW_BG,
    YELLOW_TEXT,
    ZEBRA_BG,
    _enable_windows_dpi_awareness,
    _load_ui_prefs,
    _normalize_mousewheel_delta,
    _platform_pt_offset,
    _save_ui_prefs,
)
from rentmgr.ui.widgets import WarningSection


def _startup_error(title: str, message: str) -> None:
    """在无主窗口时弹出启动错误（尽量不依赖 App 已创建）。"""
    root = tk.Tk()
    root.withdraw()
    messagebox.showerror(title, message, parent=root)
    root.destroy()


def main() -> int:
    _enable_windows_dpi_awareness()
    instance_lock: db.InstanceLock | None = None
    try:
        # P3-5：先抢单实例锁，再做数据目录迁移，避免双开首启并发迁移。
        instance_lock = db.acquire_instance_lock()
    except db.InstanceLockError as exc:
        _startup_error("无法启动", str(exc))
        return 1
    except Exception as exc:
        _startup_error(
            "启动失败",
            f"无法创建单实例锁：\n{exc}",
        )
        return 1

    try:
        try:
            db.prepare_data_home()
        except db.DataHomeConflictError as exc:
            _startup_error("发现两份租房数据", str(exc))
            return 1
        except db.DatabaseIntegrityError as exc:
            _startup_error("数据库可能已损坏", str(exc))
            return 1
        except Exception as exc:
            _startup_error("启动失败", f"无法准备数据目录：\n{exc}")
            return 1

        try:
            db.init_db()
        except db.SchemaTooNewError as exc:
            _startup_error("数据库版本过新", str(exc))
            return 1
        except db.DatabaseIntegrityError as exc:
            _startup_error("数据库可能已损坏", str(exc))
            return 1
        except db.UpgradeBackupError as exc:
            _startup_error("升级前备份失败", str(exc))
            return 1
        except Exception as exc:
            _startup_error(
                "启动失败",
                f"无法初始化数据库 rent.db：\n{exc}",
            )
            return 1

        try:
            exporter.ensure_export_dir()
        except Exception:
            # 导出时会再次尝试创建；这里失败不阻塞主程序启动。
            pass

        try:
            app = RentApp()
        except Exception as exc:
            try:
                _startup_error("启动失败", f"界面初始化失败：\n{exc}")
            except Exception:
                pass
            return 1

        app.mainloop()
        return 0
    finally:
        if instance_lock is not None:
            instance_lock.release()


if __name__ == "__main__":
    raise SystemExit(main())
