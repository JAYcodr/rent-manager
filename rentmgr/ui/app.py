"""主窗口 RentApp。"""

from __future__ import annotations

import datetime as dt
import os
import queue
import subprocess
import sys
import threading
import tkinter as tk
from tkinter import filedialog, font as tkfont
from tkinter import messagebox, simpledialog, ttk
from typing import Any, Callable

import database as db
import exporter
import notifier

from rentmgr.ui.billing import BillingPage
from rentmgr.ui.ledger import LedgerPage
from rentmgr.ui.dialogs.notify import NotifySettingsDialog
from rentmgr.ui.dialogs.room import RoomDialog
from rentmgr.ui.formatters import chinese_today, date_text, days_text, money_text, name_text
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
    YELLOW,
    YELLOW_BG,
    YELLOW_TEXT,
    ZEBRA_BG,
    _load_ui_prefs,
    _platform_pt_offset,
    _save_ui_prefs,
)
from rentmgr.ui.widgets import WarningSection

class RentApp(tk.Tk):
    def __init__(self) -> None:
        super().__init__()
        self._ui_ready = False
        self._home_refreshed_at = "--:--:--"
        self._current_tab = "home"
        self._ui_prefs = _load_ui_prefs()
        self._large_font = bool(self._ui_prefs.get("large_font", False))
        self.font_scale_offset = 2 if self._large_font else 0
        self._room_filter_status = "全部"
        self._room_search_var = tk.StringVar()
        self._notify_config: dict[str, Any] = dict(notifier.DEFAULT_CONFIG)
        self._notify_runtime_note = ""
        self._notify_check_running = False
        self._notify_after_id: str | None = None
        self._notify_settings_open = False
        self._notify_result_queue: queue.Queue[
            tuple[bool, str]
        ] = queue.Queue()
        try:
            notifier.ensure_files()
            self._notify_config = notifier.load_config()
        except Exception:
            self._notify_runtime_note = "通知配置读取失败"
        self._setup_window()
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self._setup_fonts()
        self._setup_styles()
        self._build_ui()
        self._bind_shortcuts()
        self._ui_ready = True
        self.switch_tab("home")
        self.refresh_all()
        try:
            self._notify_after_id = self.after(
                10_000, self._notify_auto_tick
            )
        except tk.TclError:
            self._notify_after_id = None

    def report_callback_exception(self, exc, val, tb) -> None:
        """兜底处理 Tk 回调异常，避免界面操作异常时直接闪退。"""
        try:
            messagebox.showerror(
                "操作未完成",
                f"发生了一个未预期的错误：\n{val}",
                parent=self,
            )
        except Exception:
            pass

    # -- 基础设置 -----------------------------------------------------------

    def _setup_window(self) -> None:
        self.title(APP_TITLE)
        self.configure(bg=BG)
        self.resizable(True, True)
        self.minsize(MIN_WIDTH, MIN_HEIGHT)

        screen_width = self.winfo_screenwidth()
        screen_height = self.winfo_screenheight()
        width = min(DEFAULT_WIDTH, max(MIN_WIDTH, screen_width - 80))
        height = min(DEFAULT_HEIGHT, max(MIN_HEIGHT, screen_height - 90))
        x = max(0, (screen_width - width) // 2)
        y = max(0, (screen_height - height) // 2 - 18)
        self.geometry(f"{width}x{height}+{x}+{y}")
        self.option_add("*tearOff", False)

    def notify_export(self, path: str, description: str = "文件") -> None:
        """导出成功后显示保存路径，并询问是否打开所在文件夹。"""
        absolute_path = os.path.abspath(path)
        folder = os.path.dirname(absolute_path)
        open_folder = messagebox.askyesno(
            "导出成功",
            f"{description}已保存到：\n{absolute_path}\n\n"
            "是否打开所在的 exports 文件夹？",
            parent=self,
        )
        if not open_folder:
            return
        try:
            if sys.platform == "win32":
                os.startfile(folder)  # type: ignore[attr-defined]
            elif sys.platform == "darwin":
                subprocess.Popen(["open", folder])
            else:
                subprocess.Popen(["xdg-open", folder])
        except Exception as exc:
            messagebox.showwarning(
                "无法打开文件夹",
                f"请手动打开：\n{folder}\n\n{exc}",
                parent=self,
            )

    def _setup_fonts(self) -> None:
        available = set(tkfont.families(self))
        candidates = (
            ("PingFang SC", "Hiragino Sans GB", "Heiti SC", "STHeiti")
            if sys.platform == "darwin"
            else (
                "Microsoft YaHei UI",
                "Microsoft YaHei",
                "微软雅黑",
                "Segoe UI",
            )
        )
        family = next(
            (candidate for candidate in candidates if candidate in available),
            "TkDefaultFont",
        )
        self.ui_font_family = family

        base = 11 + _platform_pt_offset() + self.font_scale_offset
        self.font_brand = tkfont.Font(
            self, family=family, size=base + 4, weight="bold"
        )
        self.font_nav = tkfont.Font(
            self, family=family, size=base + 1, weight="normal"
        )
        self.font_nav_active = tkfont.Font(
            self, family=family, size=base + 1, weight="bold"
        )
        self.font_title = tkfont.Font(
            self, family=family, size=base + 9, weight="bold"
        )
        self.font_section = tkfont.Font(
            self, family=family, size=base + 2, weight="bold"
        )
        self.font_card_value = tkfont.Font(
            self, family=family, size=base + 13, weight="bold"
        )
        self.font_total = tkfont.Font(
            self, family=family, size=base + 4, weight="bold"
        )
        self.font_body = tkfont.Font(self, family=family, size=base)
        self.font_body_bold = tkfont.Font(
            self, family=family, size=base, weight="bold"
        )
        self.font_small = tkfont.Font(
            self, family=family, size=max(9, base - 1)
        )
        self.font_small_bold = tkfont.Font(
            self, family=family, size=max(9, base - 1), weight="bold"
        )

        self._sync_default_tk_fonts(base)

    def _sync_default_tk_fonts(self, base: int) -> None:
        for name in (
            "TkDefaultFont",
            "TkTextFont",
            "TkHeadingFont",
            "TkMenuFont",
            "TkCaptionFont",
            "TkSmallCaptionFont",
            "TkIconFont",
            "TkTooltipFont",
        ):
            try:
                tkfont.nametofont(name).configure(
                    family=self.ui_font_family, size=base
                )
            except tk.TclError:
                pass

    def toggle_large_font(self) -> None:
        """一键切换「舒适大字 / 标准字号」，实时生效并保存偏好。"""
        self._large_font = not self._large_font
        self.font_scale_offset = 2 if self._large_font else 0
        self._ui_prefs["large_font"] = self._large_font
        _save_ui_prefs(self._ui_prefs)
        self._apply_font_scale()

    def _apply_font_scale(self) -> None:
        base = 11 + _platform_pt_offset() + self.font_scale_offset
        self.font_brand.configure(size=base + 4)
        self.font_nav.configure(size=base + 1)
        self.font_nav_active.configure(size=base + 1)
        self.font_title.configure(size=base + 9)
        self.font_section.configure(size=base + 2)
        self.font_card_value.configure(size=base + 13)
        self.font_total.configure(size=base + 4)
        self.font_body.configure(size=base)
        self.font_body_bold.configure(size=base)
        self.font_small.configure(size=max(9, base - 1))
        self.font_small_bold.configure(size=max(9, base - 1))
        self._sync_default_tk_fonts(base)
        self._apply_ttk_font_styles(base)
        self._refresh_font_toggle_btn()

    def _refresh_font_toggle_btn(self) -> None:
        if not hasattr(self, "font_toggle_btn"):
            return
        if self._large_font:
            self.font_toggle_btn.configure(
                text="Aa 大字：已开启",
                bg=PRIMARY_LIGHT,
                fg=PRIMARY,
                highlightbackground=PRIMARY,
            )
        else:
            self.font_toggle_btn.configure(
                text="Aa 大字模式",
                bg=SURFACE,
                fg=TEXT,
                highlightbackground=BORDER,
            )

    def _setup_styles(self) -> None:
        self._style = ttk.Style(self)
        try:
            self._style.theme_use("clam")
        except tk.TclError:
            pass

        style = self._style
        base = 11 + _platform_pt_offset() + self.font_scale_offset
        style.configure(
            ".",
            background=BG,
            foreground=TEXT,
            font=(self.ui_font_family, base),
        )
        style.configure("App.TFrame", background=BG)
        style.configure("TLabel", background=BG, foreground=TEXT)
        style.configure("Muted.TLabel", background=BG, foreground=MUTED)
        style.configure("TButton", padding=(14, 8), focusthickness=0)
        style.configure(
            "Primary.TButton",
            background=PRIMARY,
            foreground="#ffffff",
            borderwidth=0,
            padding=(18, 9),
        )
        style.map(
            "Primary.TButton",
            background=[
                ("disabled", "#9BB5CD"),
                ("pressed", PRIMARY_ACTIVE),
                ("active", PRIMARY_ACTIVE),
            ],
            foreground=[("disabled", "#EEF4F9")],
        )
        style.configure(
            "Ghost.TButton",
            background=CARD,
            foreground=TEXT,
            bordercolor=BORDER_STRONG,
            borderwidth=1,
            padding=(14, 8),
        )
        style.map(
            "Ghost.TButton",
            background=[("active", SURFACE), ("pressed", "#EBE7DF")],
            foreground=[("disabled", "#A0A6B0")],
            bordercolor=[("active", PRIMARY), ("disabled", BORDER)],
        )
        style.configure(
            "Danger.TButton",
            background=RED_BG,
            foreground=RED_TEXT,
            bordercolor="#EFCAC5",
            borderwidth=1,
            padding=(14, 8),
        )
        style.map(
            "Danger.TButton",
            background=[
                ("active", "#F9DFDC"),
                ("pressed", "#F2C6C1"),
                ("disabled", SURFACE),
            ],
            foreground=[("disabled", "#C4C9D0")],
            bordercolor=[("disabled", BORDER)],
        )
        style.configure(
            "Success.TButton",
            background=GREEN_BG,
            foreground=GREEN_TEXT,
            bordercolor="#B7E4CA",
            borderwidth=1,
            padding=(14, 8),
        )
        style.map(
            "Success.TButton",
            background=[
                ("active", "#D1EFE0"),
                ("pressed", "#B7E4CA"),
                ("disabled", SURFACE),
            ],
            foreground=[("disabled", "#C4C9D0")],
            bordercolor=[("disabled", BORDER)],
        )

        style.configure(
            "TEntry",
            fieldbackground=CARD,
            foreground=TEXT,
            bordercolor=BORDER_STRONG,
            lightcolor=BORDER_STRONG,
            darkcolor=BORDER_STRONG,
            borderwidth=1,
            padding=(10, 7),
            insertcolor=TEXT,
        )
        style.map(
            "TEntry",
            bordercolor=[("focus", PRIMARY)],
            lightcolor=[("focus", PRIMARY)],
            darkcolor=[("focus", PRIMARY)],
        )
        style.configure(
            "TCombobox",
            fieldbackground=CARD,
            background=CARD,
            foreground=TEXT,
            bordercolor=BORDER_STRONG,
            arrowcolor=PRIMARY,
            padding=(8, 6),
        )
        style.map(
            "TCombobox",
            fieldbackground=[("readonly", CARD)],
            selectbackground=[("readonly", CARD)],
            selectforeground=[("readonly", TEXT)],
            bordercolor=[("focus", PRIMARY)],
        )
        self.option_add("*TCombobox*Listbox.background", CARD)
        self.option_add("*TCombobox*Listbox.foreground", TEXT)
        self.option_add("*TCombobox*Listbox.selectBackground", PRIMARY_LIGHT)
        self.option_add("*TCombobox*Listbox.selectForeground", PRIMARY)

        style.configure(
            "Treeview",
            background=CARD,
            fieldbackground=CARD,
            foreground=TEXT,
            borderwidth=0,
        )
        style.configure(
            "Treeview.Heading",
            background=SURFACE,
            foreground=MUTED,
            relief="flat",
            borderwidth=0,
            padding=(10, 9),
        )
        style.map(
            "Treeview",
            background=[("selected", PRIMARY_LIGHT)],
            foreground=[("selected", PRIMARY)],
        )
        style.map(
            "Treeview.Heading", background=[("active", "#ECE8DF")]
        )
        style.configure(
            "Vertical.TScrollbar",
            background=BORDER_STRONG,
            troughcolor=SURFACE,
            bordercolor=SURFACE,
            arrowcolor=MUTED,
            relief="flat",
        )
        self._apply_ttk_font_styles(base)

    def _apply_ttk_font_styles(self, base: int) -> None:
        style = self._style
        row_height = max(36, self.font_body.metrics("linespace") + 16)
        style.configure(
            ".", font=(self.ui_font_family, base)
        )
        style.configure(
            "TButton", font=(self.ui_font_family, base)
        )
        style.configure(
            "Primary.TButton", font=(self.ui_font_family, base, "bold")
        )
        style.configure(
            "Ghost.TButton", font=(self.ui_font_family, base)
        )
        style.configure(
            "Danger.TButton", font=(self.ui_font_family, base)
        )
        style.configure(
            "Success.TButton", font=(self.ui_font_family, base, "bold")
        )
        style.configure(
            "TEntry", font=(self.ui_font_family, base)
        )
        style.configure(
            "TCombobox", font=(self.ui_font_family, base)
        )
        style.configure(
            "Treeview",
            rowheight=row_height,
            font=(self.ui_font_family, base),
        )
        style.configure(
            "Treeview.Heading",
            font=(self.ui_font_family, max(9, base - 1), "bold"),
        )
        self.option_add(
            "*TCombobox*Listbox.font", (self.ui_font_family, base)
        )

    # -- 主框架（现代顶部导航栏 + 页面容器） ---------------------------------

    def _build_ui(self) -> None:
        self.columnconfigure(0, weight=1)
        self.rowconfigure(0, weight=0)
        self.rowconfigure(1, weight=1)

        # 顶部高级导航栏
        nav_wrap = tk.Frame(self, bg=NAV_BG)
        nav_wrap.grid(row=0, column=0, sticky="ew")
        nav_bar = tk.Frame(nav_wrap, bg=NAV_BG, height=66)
        nav_bar.pack(fill="x", padx=22)
        nav_bar.pack_propagate(False)
        tk.Frame(nav_wrap, bg=BORDER, height=1).pack(fill="x")

        # 左侧品牌标识
        brand = tk.Frame(nav_bar, bg=NAV_BG)
        brand.pack(side="left", pady=12)
        badge = tk.Label(
            brand,
            text="租",
            bg=PRIMARY,
            fg="#FFFFFF",
            font=self.font_body_bold,
            width=2,
            pady=4,
        )
        badge.pack(side="left", padx=(0, 10))
        tk.Label(
            brand,
            text="租房管家",
            bg=NAV_BG,
            fg=TEXT,
            font=self.font_brand,
        ).pack(side="left")

        # 分隔竖线
        tk.Frame(nav_bar, bg=BORDER, width=1, height=28).pack(
            side="left", padx=(20, 16)
        )

        # 中央三项主导航
        tabs_bar = tk.Frame(nav_bar, bg=NAV_BG)
        tabs_bar.pack(side="left", fill="y")
        self._nav_items: dict[str, dict[str, Any]] = {}
        nav_specs = (
            ("home", "首页预警"),
            ("rooms", "房源管理"),
            ("billing", "抄表与账单"),
            ("ledger", "收支"),
        )
        for key, label_text in nav_specs:
            self._create_nav_item(tabs_bar, key, label_text)

        # 右侧快捷工具：大字模式切换 + 手机通知设置
        right_tools = tk.Frame(nav_bar, bg=NAV_BG)
        right_tools.pack(side="right", pady=14)

        self.notify_nav_btn = tk.Label(
            right_tools,
            text="○ 手机通知",
            bg=SURFACE,
            fg=TEXT,
            font=self.font_small_bold,
            padx=14,
            pady=7,
            cursor="hand2",
            highlightbackground=BORDER,
            highlightthickness=1,
        )
        self.notify_nav_btn.pack(side="right")
        self.notify_nav_btn.bind(
            "<Button-1>", lambda _e: self.open_notify_settings()
        )
        self.notify_nav_btn.bind(
            "<Enter>",
            lambda _e: self.notify_nav_btn.configure(
                highlightbackground=PRIMARY
            ),
        )
        self.notify_nav_btn.bind(
            "<Leave>",
            lambda _e: self._refresh_notify_nav_btn(),
        )

        self.font_toggle_btn = tk.Label(
            right_tools,
            text="Aa 大字模式",
            bg=SURFACE,
            fg=TEXT,
            font=self.font_small_bold,
            padx=14,
            pady=7,
            cursor="hand2",
            highlightbackground=BORDER,
            highlightthickness=1,
        )
        self.restore_nav_btn = tk.Label(
            right_tools,
            text="从备份恢复",
            bg=SURFACE,
            fg=TEXT,
            font=self.font_small_bold,
            padx=12,
            pady=7,
            cursor="hand2",
            highlightbackground=BORDER,
            highlightthickness=1,
        )
        self.restore_nav_btn.pack(side="right", padx=(0, 10))
        self.restore_nav_btn.bind(
            "<Button-1>", lambda _e: self._on_restore_backup()
        )

        self.backup_nav_btn = tk.Label(
            right_tools,
            text="备份数据",
            bg=SURFACE,
            fg=TEXT,
            font=self.font_small_bold,
            padx=12,
            pady=7,
            cursor="hand2",
            highlightbackground=BORDER,
            highlightthickness=1,
        )
        self.backup_nav_btn.pack(side="right", padx=(0, 10))
        self.backup_nav_btn.bind(
            "<Button-1>", lambda _e: self._on_backup_data()
        )

        self.font_toggle_btn.pack(side="right", padx=(0, 10))
        self.font_toggle_btn.bind(
            "<Button-1>", lambda _e: self.toggle_large_font()
        )
        self.font_toggle_btn.bind(
            "<Enter>",
            lambda _e: self.font_toggle_btn.configure(
                highlightbackground=PRIMARY
            ),
        )
        self.font_toggle_btn.bind(
            "<Leave>",
            lambda _e: self._refresh_font_toggle_btn(),
        )
        self._refresh_font_toggle_btn()
        self._refresh_notify_nav_btn()

        # 页面内容容器
        self._page_host = tk.Frame(self, bg=BG)
        self._page_host.grid(row=1, column=0, sticky="nsew")
        self._page_host.rowconfigure(0, weight=1)
        self._page_host.columnconfigure(0, weight=1)

        self.home_tab = ttk.Frame(
            self._page_host, style="App.TFrame", padding=(22, 16, 22, 16)
        )
        self.rooms_tab = ttk.Frame(
            self._page_host, style="App.TFrame", padding=(22, 16, 22, 16)
        )
        self._build_home_tab()
        self._build_rooms_tab()
        self.billing_page = BillingPage(self._page_host, self)
        self.ledger_page = LedgerPage(self._page_host, self)

        self._pages: dict[str, tk.Widget] = {
            "home": self.home_tab,
            "rooms": self.rooms_tab,
            "billing": self.billing_page,
            "ledger": self.ledger_page,
        }
        for page in self._pages.values():
            page.grid(row=0, column=0, sticky="nsew")

    def _create_nav_item(
        self, parent: tk.Misc, key: str, text: str
    ) -> None:
        item = tk.Frame(parent, bg=NAV_BG, cursor="hand2")
        item.pack(side="left", fill="y", padx=(0, 6))

        inner = tk.Frame(item, bg=NAV_BG, cursor="hand2")
        inner.pack(fill="both", expand=True, padx=4, pady=(10, 6))

        label = tk.Label(
            inner,
            text=text,
            bg=NAV_BG,
            fg=MUTED,
            font=self.font_nav,
            padx=14,
            pady=6,
            cursor="hand2",
        )
        label.pack(side="left")

        badge: tk.Label | None = None
        if key == "home":
            badge = tk.Label(
                inner,
                text="",
                bg=RED,
                fg="#FFFFFF",
                font=self.font_small_bold,
                padx=6,
                pady=1,
                cursor="hand2",
            )
            # 仅在有待办时显示

        indicator = tk.Frame(item, bg=NAV_BG, height=3)
        indicator.pack(side="bottom", fill="x", padx=12)

        def on_click(_event: tk.Event) -> None:
            self.switch_tab(key)

        def on_enter(_event: tk.Event) -> None:
            if self._current_tab != key:
                inner.configure(bg=SURFACE)
                label.configure(bg=SURFACE, fg=TEXT)

        def on_leave(_event: tk.Event) -> None:
            if self._current_tab != key:
                inner.configure(bg=NAV_BG)
                label.configure(bg=NAV_BG, fg=MUTED)

        for widget in (item, inner, label):
            widget.bind("<Button-1>", on_click)
            widget.bind("<Enter>", on_enter)
            widget.bind("<Leave>", on_leave)
        if badge is not None:
            badge.bind("<Button-1>", on_click)

        self._nav_items[key] = {
            "item": item,
            "inner": inner,
            "label": label,
            "badge": badge,
            "indicator": indicator,
        }

    def _refresh_notify_nav_btn(self) -> None:
        if not hasattr(self, "notify_nav_btn"):
            return
        enabled = bool((self._notify_config or {}).get("enabled"))
        if enabled:
            self.notify_nav_btn.configure(
                text="● 手机通知",
                bg=GREEN_BG,
                fg=GREEN_TEXT,
                highlightbackground="#B7E4CA",
            )
        else:
            self.notify_nav_btn.configure(
                text="○ 手机通知",
                bg=SURFACE,
                fg=TEXT,
                highlightbackground=BORDER,
            )

    def switch_tab(self, key: str) -> None:
        if key not in self._pages:
            return
        self._current_tab = key
        for tab_key, widgets in self._nav_items.items():
            active = tab_key == key
            bg = PRIMARY_LIGHT if active else NAV_BG
            fg = PRIMARY if active else MUTED
            font = self.font_nav_active if active else self.font_nav
            widgets["inner"].configure(bg=bg)
            widgets["label"].configure(bg=bg, fg=fg, font=font)
            widgets["indicator"].configure(
                bg=PRIMARY if active else NAV_BG
            )
        self._pages[key].tkraise()
        if self._ui_ready:
            if key == "home":
                self.refresh_home()
            elif key == "rooms":
                self.refresh_rooms()
            elif key == "billing":
                self.billing_page.on_tab_activated()
            elif key == "ledger":
                self.ledger_page.on_tab_activated()

    # -- 首页预警 -----------------------------------------------------------

    def _build_home_tab(self) -> None:
        tab = self.home_tab
        tab.columnconfigure(0, weight=1)
        tab.rowconfigure(0, weight=0)
        tab.rowconfigure(1, weight=0)
        tab.rowconfigure(2, weight=1)
        tab.rowconfigure(3, weight=0)

        header = tk.Frame(tab, bg=BG)
        header.grid(row=0, column=0, sticky="ew")

        title_area = tk.Frame(header, bg=BG)
        tk.Label(
            title_area,
            text="今日租务总览",
            bg=BG,
            fg=TEXT,
            font=self.font_title,
            anchor="w",
        ).pack(anchor="w")
        self.home_subtitle_var = tk.StringVar(value="正在加载...")
        tk.Label(
            title_area,
            textvariable=self.home_subtitle_var,
            bg=BG,
            fg=MUTED,
            font=self.font_small,
            anchor="w",
        ).pack(anchor="w", pady=(4, 0))

        actions = tk.Frame(header, bg=BG)
        actions.pack(side="right", anchor="n", pady=4)
        title_area.pack(side="left", fill="x", expand=True)
        self.alert_label = tk.Label(
            actions,
            text="● 加载中",
            bg=SURFACE,
            fg=MUTED,
            font=self.font_small_bold,
            padx=14,
            pady=7,
        )
        self.alert_label.pack(side="left", padx=(0, 12))
        ttk.Button(
            actions,
            text="刷新预警",
            style="Primary.TButton",
            command=self.refresh_home,
        ).pack(side="left")

        # 3 张可点击 KPI 统计卡片
        stats = tk.Frame(tab, bg=BG)
        stats.grid(row=1, column=0, sticky="ew", pady=(14, 14))
        for index in range(3):
            stats.columnconfigure(index, weight=1, uniform="stat")

        self.stat_value_labels: dict[str, tk.Label] = {}
        card_specs = (
            (
                "rented",
                "在租房间",
                "点击查看在租房源 →",
                PRIMARY,
                lambda: self._open_rooms_filtered(db.ROOM_STATUS_RENTED),
            ),
            (
                "vacant",
                "空置房间",
                "点击查看空置房源 →",
                MUTED,
                lambda: self._open_rooms_filtered(db.ROOM_STATUS_VACANT),
            ),
            (
                "pending",
                "待处理提醒",
                "该收款、该出账和合同到期，点这里回到本页",
                RED,
                lambda: self.switch_tab("home"),
            ),
        )
        for column, (key, caption, hint, accent, on_click) in enumerate(
            card_specs
        ):
            card, value_label = self._make_stat_card(
                stats, caption, hint, accent, on_click
            )
            card.grid(
                row=0,
                column=column,
                sticky="nsew",
                padx=(0, 12) if column < 2 else 0,
            )
            self.stat_value_labels[key] = value_label

        # 三大预警表格区
        content = tk.Frame(tab, bg=BG)
        content.grid(row=2, column=0, sticky="nsew")
        content.columnconfigure(0, weight=11, uniform="warn")
        content.columnconfigure(1, weight=9, uniform="warn")
        content.rowconfigure(0, weight=1)

        self.warning_sections: dict[str, WarningSection] = {}
        overdue = WarningSection(
            content,
            title="该收款",
            unit="笔",
            accent=RED,
            row_bg=RED_BG,
            row_fg=RED_TEXT,
            columns=(
                ("room_no", "房号", 74, "center"),
                ("tenant", "租客", 110, "w"),
                ("due_date", "应交日期", 112, "center"),
                ("amount", "金额", 108, "e"),
                ("days", "天数", 68, "center"),
            ),
            empty_text="✓ 没有需要收款的账单。",
            on_open=self.open_collect_from_warning,
            action_text="去收款",
            font_family=self.ui_font_family,
            title_font=self.font_section,
            badge_font=self.font_small_bold,
            empty_font=self.font_body,
        )
        overdue.container.grid(
            row=0, column=0, sticky="nsew", padx=(0, 8)
        )
        self.warning_sections["overdue"] = overdue

        right = tk.Frame(content, bg=BG)
        right.grid(row=0, column=1, sticky="nsew", padx=(8, 0))
        right.columnconfigure(0, weight=1)
        right.rowconfigure(0, weight=1, uniform="right")
        right.rowconfigure(1, weight=1, uniform="right")

        upcoming = WarningSection(
            right,
            title="该出账",
            unit="套",
            accent=ORANGE,
            row_bg=ORANGE_BG,
            row_fg=ORANGE_TEXT,
            columns=(
                ("room_no", "房号", 58, "center"),
                ("tenant", "租客", 74, "w"),
                ("date", "交租日", 102, "center"),
                ("rent", "月租金", 90, "e"),
                ("days", "剩余", 92, "center"),
            ),
            empty_text="✓ 暂时没有要出账的房子。",
            on_open=self.open_issue_from_warning,
            action_text="去出账",
            font_family=self.ui_font_family,
            empty_width=280,
            title_font=self.font_section,
            badge_font=self.font_small_bold,
            empty_font=self.font_body,
        )
        upcoming.container.grid(
            row=0, column=0, sticky="nsew", pady=(0, 6)
        )
        self.warning_sections["upcoming"] = upcoming

        expiring = WarningSection(
            right,
            title="30 天内或已过期合同",
            unit="套",
            accent=YELLOW,
            row_bg=YELLOW_BG,
            row_fg=YELLOW_TEXT,
            columns=(
                ("room_no", "房号", 58, "center"),
                ("tenant", "租客", 74, "w"),
                ("date", "到期日", 102, "center"),
                ("rent", "月租金", 90, "e"),
                ("days", "剩余", 92, "center"),
            ),
            empty_text="✓ 暂无合同到期提醒。",
            on_open=self.open_room_from_warning,
            action_text="看房源",
            font_family=self.ui_font_family,
            empty_width=280,
            title_font=self.font_section,
            badge_font=self.font_small_bold,
            empty_font=self.font_body,
        )
        expiring.container.grid(
            row=1, column=0, sticky="nsew", pady=(6, 0)
        )
        self.warning_sections["expiring"] = expiring

        tk.Label(
            tab,
            text="先点一行，再点「去收款」或「去出账」；也可以双击这一行。按 F5 刷新。",
            bg=BG,
            fg=MUTED,
            font=self.font_small,
            anchor="w",
        ).grid(row=3, column=0, sticky="ew", pady=(10, 0))

    def _make_stat_card(
        self,
        parent: tk.Misc,
        caption: str,
        hint: str,
        accent: str,
        on_click: Callable[[], None] | None = None,
    ) -> tuple[tk.Frame, tk.Label]:
        cursor = "hand2" if on_click else ""
        card = tk.Frame(
            parent,
            bg=CARD,
            highlightbackground=BORDER,
            highlightthickness=1,
            cursor=cursor,
        )
        bar = tk.Frame(card, bg=accent, width=5)
        bar.pack(side="left", fill="y")
        inner = tk.Frame(card, bg=CARD, cursor=cursor)
        inner.pack(
            side="left", fill="both", expand=True, padx=16, pady=12
        )
        cap_label = tk.Label(
            inner,
            text=caption,
            bg=CARD,
            fg=MUTED,
            font=self.font_small_bold,
            anchor="w",
            cursor=cursor,
        )
        cap_label.pack(anchor="w")
        value_label = tk.Label(
            inner,
            text="0",
            bg=CARD,
            fg=TEXT,
            font=self.font_card_value,
            anchor="w",
            cursor=cursor,
        )
        value_label.pack(anchor="w", pady=(2, 2))
        hint_label = tk.Label(
            inner,
            text=hint,
            bg=CARD,
            fg=MUTED,
            font=self.font_small,
            anchor="w",
            cursor=cursor,
        )
        hint_label.pack(anchor="w")

        if on_click is not None:
            widgets = (card, bar, inner, cap_label, value_label, hint_label)
            for widget in widgets:
                widget.bind("<Button-1>", lambda _e: on_click())
                widget.bind(
                    "<Enter>",
                    lambda _e: card.configure(highlightbackground=PRIMARY),
                )
                widget.bind(
                    "<Leave>",
                    lambda _e: card.configure(highlightbackground=BORDER),
                )

        return card, value_label

    def _open_rooms_filtered(self, status: str) -> None:
        self._set_room_filter(status)
        self.switch_tab("rooms")

    # -- 房源管理 -----------------------------------------------------------

    def _build_rooms_tab(self) -> None:
        tab = self.rooms_tab
        tab.columnconfigure(0, weight=1)
        tab.rowconfigure(0, weight=0)
        tab.rowconfigure(1, weight=0)
        tab.rowconfigure(2, weight=1)
        tab.rowconfigure(3, weight=0)

        header = tk.Frame(tab, bg=BG)
        header.grid(row=0, column=0, sticky="ew", pady=(0, 12))

        title_area = tk.Frame(header, bg=BG)
        title_area.pack(side="left", fill="x", expand=True)
        tk.Label(
            title_area,
            text="房源管理",
            bg=BG,
            fg=TEXT,
            font=self.font_title,
            anchor="w",
        ).pack(anchor="w")
        tk.Label(
            title_area,
            text="集中查看与维护房号、租客信息、月租金及合同日期",
            bg=BG,
            fg=MUTED,
            font=self.font_small,
            anchor="w",
        ).pack(anchor="w", pady=(4, 0))

        actions = tk.Frame(header, bg=BG)
        actions.pack(side="right", anchor="n", pady=4)
        ttk.Button(
            actions,
            text="刷新列表",
            style="Ghost.TButton",
            command=self.refresh_rooms,
        ).pack(side="left", padx=(0, 8))
        self.edit_room_btn = ttk.Button(
            actions,
            text="编辑房源",
            style="Ghost.TButton",
            command=self._on_edit_room,
        )
        self.edit_room_btn.pack(side="left", padx=(0, 8))
        self.bill_room_btn = ttk.Button(
            actions,
            text="去出账",
            style="Ghost.TButton",
            command=self._on_bill_selected_room,
        )
        self.bill_room_btn.pack(side="left", padx=(0, 8))
        self.view_room_bills_btn = ttk.Button(
            actions,
            text="看该房账单",
            style="Ghost.TButton",
            command=self._on_view_selected_room_bills,
        )
        self.view_room_bills_btn.pack(side="left", padx=(0, 8))
        self.checkout_btn = ttk.Button(
            actions,
            text="办理退租",
            style="Ghost.TButton",
            command=self._on_checkout_room,
        )
        self.checkout_btn.pack(side="left", padx=(0, 8))
        self.move_in_btn = ttk.Button(
            actions,
            text="新租客入住",
            style="Ghost.TButton",
            command=self._on_move_in_room,
        )
        self.move_in_btn.pack(side="left", padx=(0, 8))
        self.renew_btn = ttk.Button(
            actions,
            text="续签一年",
            style="Ghost.TButton",
            command=self._on_renew_room,
        )
        self.renew_btn.pack(side="left", padx=(0, 8))
        self.delete_room_btn = ttk.Button(
            actions,
            text="停用/删除",
            style="Danger.TButton",
            command=self._on_delete_room,
        )
        self.delete_room_btn.pack(side="left", padx=(0, 8))
        self.add_room_btn = ttk.Button(
            actions,
            text="+ 新增房源",
            style="Primary.TButton",
            command=self._on_add_room,
        )
        self.add_room_btn.pack(side="left")
        self._set_room_actions_enabled(False)

        # 简洁适老的筛选与搜索条
        filter_bar = tk.Frame(
            tab,
            bg=CARD,
            highlightbackground=BORDER,
            highlightthickness=1,
        )
        filter_bar.grid(row=1, column=0, sticky="ew", pady=(0, 10))
        filter_inner = tk.Frame(filter_bar, bg=CARD)
        filter_inner.pack(fill="x", padx=14, pady=9)

        tk.Label(
            filter_inner,
            text="房源状态",
            bg=CARD,
            fg=MUTED,
            font=self.font_small_bold,
        ).pack(side="left", padx=(0, 10))

        self._room_filter_btns: dict[str, tk.Label] = {}
        for status_val in ("全部", db.ROOM_STATUS_RENTED, db.ROOM_STATUS_VACANT):
            pill = tk.Label(
                filter_inner,
                text=status_val,
                bg=SURFACE,
                fg=TEXT,
                font=self.font_small_bold,
                padx=14,
                pady=5,
                cursor="hand2",
                highlightbackground=BORDER,
                highlightthickness=1,
            )
            pill.pack(side="left", padx=(0, 8))
            pill.bind(
                "<Button-1>",
                lambda _e, s=status_val: self._set_room_filter(s),
            )
            self._room_filter_btns[status_val] = pill
        self._update_room_filter_pills()

        search_box = tk.Frame(filter_inner, bg=CARD)
        search_box.pack(side="right")
        tk.Label(
            search_box,
            text="快速查找",
            bg=CARD,
            fg=MUTED,
            font=self.font_small_bold,
        ).pack(side="left", padx=(0, 8))
        self.room_search_entry = ttk.Entry(
            search_box, textvariable=self._room_search_var, width=22
        )
        tk.Label(
            search_box,
            text="房号 / 租客 / 电话",
            bg=CARD,
            fg=MUTED,
            font=self.font_small,
        ).pack(side="left", padx=(8, 0))
        self.room_search_entry.pack(side="left")
        self.room_search_entry.bind(
            "<KeyRelease>", lambda _e: self.refresh_rooms()
        )
        ttk.Button(
            search_box,
            text="清空",
            style="Ghost.TButton",
            command=self._clear_room_search,
        ).pack(side="left", padx=(8, 0))

        table_card = tk.Frame(
            tab,
            bg=CARD,
            highlightbackground=BORDER,
            highlightthickness=1,
        )
        table_card.grid(row=2, column=0, sticky="nsew")
        table_card.rowconfigure(0, weight=1)
        table_card.columnconfigure(0, weight=1)

        columns = (
            ("room_no", "房号", 110, "center"),
            ("status", "状态", 96, "center"),
            ("tenant", "租客", 170, "w"),
            ("rent", "月租金", 145, "e"),
            ("next_pay", "下次交租日", 155, "center"),
            ("end_date", "合同到期日", 155, "center"),
        )
        self.room_tree = ttk.Treeview(
            table_card,
            columns=[item[0] for item in columns],
            show="headings",
            selectmode="browse",
        )
        for key, heading, width, anchor in columns:
            self.room_tree.heading(key, text=heading, anchor=anchor)
            self.room_tree.column(
                key,
                width=width,
                minwidth=max(70, int(width * 0.7)),
                anchor=anchor,
                stretch=True,
            )
        self.room_tree.grid(row=0, column=0, sticky="nsew")
        scrollbar = ttk.Scrollbar(
            table_card, orient="vertical", command=self.room_tree.yview
        )
        scrollbar.grid(row=0, column=1, sticky="ns")
        self.room_tree.configure(yscrollcommand=scrollbar.set)
        self.room_tree.tag_configure(
            "rented_even", background=CARD, foreground=TEXT
        )
        self.room_tree.tag_configure(
            "rented_odd", background=ZEBRA_BG, foreground=TEXT
        )
        self.room_tree.tag_configure(
            "vacant_even", background=CARD, foreground=MUTED
        )
        self.room_tree.tag_configure(
            "vacant_odd", background=ZEBRA_BG, foreground=MUTED
        )

        self.room_empty_label = tk.Label(
            table_card,
            text="暂无房源，点击右上角“+ 新增房源”开始录入。",
            bg=CARD,
            fg=MUTED,
            font=self.font_body,
        )
        self.room_empty_label.place(relx=0.5, rely=0.5, anchor="center")
        self.room_empty_label.lift()

        self.room_tree.bind(
            "<<TreeviewSelect>>", self._on_room_selection_changed
        )
        self.room_tree.bind("<Double-1>", self._on_room_double_click)
        self.room_tree.bind("<Return>", lambda _event: self._on_edit_room())
        self.room_tree.bind("<Delete>", lambda _event: self._on_delete_room())

        footer = tk.Frame(tab, bg=BG)
        footer.grid(row=3, column=0, sticky="ew", pady=(10, 0))
        self.room_footer_var = tk.StringVar(value="共 0 套房源")
        tk.Label(
            footer,
            textvariable=self.room_footer_var,
            bg=BG,
            fg=MUTED,
            font=self.font_small,
            anchor="w",
        ).pack(side="left")
        self.export_room_btn = ttk.Button(
            footer,
            text="导出合同/交租日历",
            style="Ghost.TButton",
            command=self._on_export_room_ics,
        )
        self.export_room_btn.pack(side="right")
        self.export_room_btn.state(["disabled"])
        tk.Label(
            footer,
            text="先点一行，再编辑、出账或查看账单",
            bg=BG,
            fg=MUTED,
            font=self.font_small,
            anchor="e",
        ).pack(side="right", padx=(0, 12))

    def _set_room_filter(self, status: str) -> None:
        self._room_filter_status = status
        self._update_room_filter_pills()
        self.refresh_rooms()

    def _update_room_filter_pills(self) -> None:
        for status_val, pill in self._room_filter_btns.items():
            active = status_val == self._room_filter_status
            pill.configure(
                bg=PRIMARY if active else SURFACE,
                fg="#FFFFFF" if active else TEXT,
                highlightbackground=PRIMARY if active else BORDER,
            )

    def _clear_room_search(self) -> None:
        self._room_search_var.set("")
        self._room_filter_status = "全部"
        self._update_room_filter_pills()
        self.refresh_rooms()

    # -- 快捷键 -------------------------------------------------------------

    def _bind_shortcuts(self) -> None:
        self.bind("<F5>", self._on_f5)
        self.bind("<Control-n>", self._on_ctrl_n)

    def _on_f5(self, _event: tk.Event) -> str:
        if self._current_tab == "home":
            self.refresh_home()
        elif self._current_tab == "rooms":
            self.refresh_rooms()
        elif self._current_tab == "billing":
            self.billing_page.on_tab_activated()
        return "break"

    def _on_ctrl_n(self, _event: tk.Event) -> str:
        self.switch_tab("rooms")
        self._on_add_room()
        return "break"

    # -- 刷新 ---------------------------------------------------------------

    def refresh_all(self) -> None:
        self.refresh_rooms()
        self.refresh_home()

    def refresh_home(self) -> None:
        try:
            warnings = db.get_startup_warnings()
            rented = db.list_rooms(db.ROOM_STATUS_RENTED)
            vacant = db.list_rooms(db.ROOM_STATUS_VACANT)
        except Exception as exc:
            self.home_subtitle_var.set(f"数据读取失败：{exc}")
            return

        split = db.split_home_warnings(warnings)
        collect_bills = split["collect_bills"]
        issue_rooms = split["issue_rooms"]
        expiring = split["expiring_contracts"]

        self.warning_sections["overdue"].update_rows(
            collect_bills, self._build_overdue_row
        )
        self.warning_sections["upcoming"].update_rows(
            issue_rooms, self._build_upcoming_row
        )
        self.warning_sections["expiring"].update_rows(
            expiring, self._build_expiring_row
        )

        self.stat_value_labels["rented"].configure(
            text=f"{len(rented)} 套", fg=PRIMARY
        )
        self.stat_value_labels["vacant"].configure(
            text=f"{len(vacant)} 套", fg=TEXT
        )

        pending = int(split["pending_count"])
        pending_label = self.stat_value_labels["pending"]
        pending_label.configure(
            text=f"{pending} 项", fg=RED if pending else GREEN
        )
        if pending:
            self.alert_label.configure(
                text=f"● 待处理 {pending} 项", bg=RED_BG, fg=RED_TEXT
            )
        else:
            self.alert_label.configure(
                text="✓ 全部正常 · 暂无待办", bg=GREEN_BG, fg=GREEN_TEXT
            )

        # 同步顶部导航栏「首页预警」小红点计数
        home_badge = self._nav_items.get("home", {}).get("badge")
        if home_badge is not None:
            if pending > 0:
                home_badge.configure(text=str(pending))
                home_badge.pack(side="left", padx=(0, 8))
            else:
                home_badge.pack_forget()

        refreshed_at = dt.datetime.now().strftime("%H:%M:%S")
        self._home_refreshed_at = refreshed_at
        self._update_home_subtitle()

    def _notify_status_text(self) -> str:
        config = self._notify_config or {}
        if bool(config.get("enabled")):
            status = (
                "手机自动通知：已开启（每日 "
                f"{config.get('send_time') or '09:00'}）"
            )
        else:
            status = "手机自动通知：未开启"
        if self._notify_runtime_note:
            status = f"{status} · {self._notify_runtime_note}"
        return status

    def _update_home_subtitle(self) -> None:
        self._refresh_notify_nav_btn()
        if not hasattr(self, "home_subtitle_var"):
            return
        try:
            self.home_subtitle_var.set(
                f"今天是 {chinese_today()} · 上次刷新 "
                f"{self._home_refreshed_at} · {self._notify_status_text()}"
            )
        except tk.TclError:
            pass

    def open_notify_settings(self) -> None:
        if self._notify_settings_open:
            return
        self._notify_settings_open = True
        try:
            dialog = NotifySettingsDialog(self)
            self.wait_window(dialog)
        finally:
            self._notify_settings_open = False
        try:
            self._notify_config = notifier.load_config()
        except Exception:
            pass
        self._notify_runtime_note = ""
        self._update_home_subtitle()

    def _notify_auto_tick(self) -> None:
        """每 5 分钟静默检查一次；首次由启动后 10 秒触发。"""
        self._notify_after_id = None
        try:
            self._start_auto_notify_check()
        except Exception:
            pass
        try:
            self._notify_after_id = self.after(
                300_000, self._notify_auto_tick
            )
        except tk.TclError:
            self._notify_after_id = None

    def _start_auto_notify_check(self) -> None:
        if self._notify_check_running:
            return
        try:
            config = notifier.load_config()
        except Exception:
            self._notify_runtime_note = "通知配置读取失败"
            self._update_home_subtitle()
            return
        self._notify_config = config
        if not bool(config.get("enabled")):
            self._notify_runtime_note = ""
            self._update_home_subtitle()
            return
        self._notify_check_running = True
        threading.Thread(
            target=self._notify_auto_worker,
            daemon=True,
        ).start()
        try:
            self.after(150, self._poll_notify_result)
        except tk.TclError:
            pass

    def _notify_auto_worker(self) -> None:
        try:
            ok, message = notifier.run_scheduled_check(force=False)
        except Exception as exc:
            ok, message = False, str(exc) or "自动检查失败"
        # 后台线程不直接触碰 Tk；由主线程轮询结果。
        self._notify_result_queue.put((ok, message))

    def _poll_notify_result(self) -> None:
        try:
            if not self.winfo_exists():
                return
        except tk.TclError:
            return
        try:
            ok, message = self._notify_result_queue.get_nowait()
        except queue.Empty:
            if self._notify_check_running:
                try:
                    self.after(150, self._poll_notify_result)
                except tk.TclError:
                    pass
            return
        self._notify_check_running = False
        try:
            self._notify_config = notifier.load_config()
        except Exception:
            pass
        if not ok:
            # 无人值守时不弹模态窗口，只更新首页状态，下一轮自动重试。
            self._notify_runtime_note = "推送失败"
        elif "已发送手机通知" in message:
            self._notify_runtime_note = "今日已推送"
        elif self._notify_runtime_note == "推送失败":
            # 网络恢复后若只是正常跳过（如无待办），清除旧的失败标记，
            # 避免首页一直挂着“推送失败”。
            self._notify_runtime_note = ""
        self._update_home_subtitle()

    def _build_overdue_row(
        self, row: dict
    ) -> tuple[str, int, tuple[str, ...]]:
        iid = f"bill-{row['id']}"
        if row.get("days_overdue") is not None:
            try:
                overdue_days = int(row["days_overdue"])
            except (TypeError, ValueError, OverflowError):
                day_label = "—"
            else:
                day_label = (
                    "今天到期"
                    if overdue_days <= 0
                    else f"逾期 {overdue_days} 天"
                )
        else:
            day_label = days_text(row.get("days_left"))
        values = (
            str(row.get("room_no", "")),
            name_text(row.get("tenant_name")),
            date_text(row.get("due_date")),
            money_text(
                row.get("outstanding_amount")
                if row.get("outstanding_amount") is not None
                else row.get("total_amount")
            ),
            day_label,
        )
        return iid, int(row["room_id"]), values

    def _build_upcoming_row(
        self, row: dict
    ) -> tuple[str, int, tuple[str, ...]]:
        iid = f"room-{row['id']}"
        values = (
            str(row.get("room_no", "")),
            name_text(row.get("tenant_name")),
            date_text(row.get("next_pay_date")),
            money_text(row.get("monthly_rent")),
            days_text(row.get("days_left"), "已过"),
        )
        return iid, int(row["id"]), values

    def _build_expiring_row(
        self, row: dict
    ) -> tuple[str, int, tuple[str, ...]]:
        iid = f"room-{row['id']}"
        values = (
            str(row.get("room_no", "")),
            name_text(row.get("tenant_name")),
            date_text(row.get("end_date")),
            money_text(row.get("monthly_rent")),
            days_text(row.get("days_left"), "已过期"),
        )
        return iid, int(row["id"]), values

    def refresh_rooms(self, select_id: int | None = None) -> None:
        if select_id is None:
            select_id = self._selected_room_id()
        try:
            all_rooms = db.list_rooms()
        except Exception as exc:
            self.room_footer_var.set(f"读取房源失败：{exc}")
            return

        keyword = self._room_search_var.get().strip().lower()
        rooms: list[dict] = []
        for room in all_rooms:
            status = str(room.get("status") or "")
            if (
                self._room_filter_status != "全部"
                and status != self._room_filter_status
            ):
                continue
            if keyword:
                haystack = (
                    f"{room.get('room_no') or ''} "
                    f"{room.get('tenant_name') or ''} "
                    f"{room.get('phone') or ''}"
                ).lower()
                if keyword not in haystack:
                    continue
            rooms.append(room)

        children = self.room_tree.get_children()
        if children:
            self.room_tree.delete(*children)

        for idx, room in enumerate(rooms):
            is_vacant = room.get("status") == db.ROOM_STATUS_VACANT
            status_display = "○ 空置" if is_vacant else "● 在租"
            parity = "odd" if idx % 2 == 1 else "even"
            row_tag = f"{'vacant' if is_vacant else 'rented'}_{parity}"
            self.room_tree.insert(
                "",
                "end",
                iid=str(room["id"]),
                values=(
                    str(room.get("room_no") or ""),
                    status_display,
                    name_text(room.get("tenant_name")),
                    money_text(room.get("monthly_rent")),
                    date_text(room.get("next_pay_date")),
                    date_text(room.get("end_date")),
                ),
                tags=(row_tag,),
            )

        rented_count = sum(
            1
            for room in all_rooms
            if room.get("status") == db.ROOM_STATUS_RENTED
        )
        vacant_count = sum(
            1
            for room in all_rooms
            if room.get("status") == db.ROOM_STATUS_VACANT
        )
        if len(rooms) != len(all_rooms):
            self.room_footer_var.set(
                f"当前筛选显示 {len(rooms)} 套（共 {len(all_rooms)} 套 · "
                f"在租 {rented_count} 套 · 空置 {vacant_count} 套）"
            )
        else:
            self.room_footer_var.set(
                f"共 {len(all_rooms)} 套房源 · 在租 {rented_count} 套 · "
                f"空置 {vacant_count} 套"
            )

        if rooms:
            self.room_empty_label.place_forget()
        else:
            empty_msg = (
                "没有找到匹配的房源，点击“清空”可查看全部房源。"
                if all_rooms
                else "暂无房源，点击右上角“+ 新增房源”开始录入。"
            )
            self.room_empty_label.configure(text=empty_msg)
            self.room_empty_label.place(
                relx=0.5, rely=0.5, anchor="center"
            )
            self.room_empty_label.lift()

        if select_id is not None and self.room_tree.exists(str(select_id)):
            iid = str(select_id)
            self.room_tree.selection_set(iid)
            self.room_tree.focus(iid)
            self.room_tree.see(iid)
            self._set_room_actions_enabled(True)
        else:
            self.room_tree.selection_remove(
                self.room_tree.selection()
            )
            self._set_room_actions_enabled(False)

    # -- 房源交互 -----------------------------------------------------------

    def _selected_room_id(self) -> int | None:
        selection = self.room_tree.selection()
        if not selection:
            return None
        try:
            return int(selection[0])
        except (TypeError, ValueError):
            return None

    def _on_room_selection_changed(self, _event: tk.Event | None = None) -> None:
        self._set_room_actions_enabled(
            self._selected_room_id() is not None
        )

    def _set_room_actions_enabled(self, enabled: bool) -> None:
        state = ["!disabled"] if enabled else ["disabled"]
        self.edit_room_btn.state(state)
        self.delete_room_btn.state(state)
        if hasattr(self, "bill_room_btn"):
            self.bill_room_btn.state(state)
        if hasattr(self, "view_room_bills_btn"):
            self.view_room_bills_btn.state(state)
        if hasattr(self, "checkout_btn"):
            self.checkout_btn.state(state)
        if hasattr(self, "move_in_btn"):
            self.move_in_btn.state(state)
        if hasattr(self, "renew_btn"):
            self.renew_btn.state(state)
        if hasattr(self, "export_room_btn"):
            self.export_room_btn.state(state)

    def _on_room_double_click(self, event: tk.Event) -> None:
        iid = self.room_tree.identify_row(event.y)
        if not iid:
            return
        self.room_tree.selection_set(iid)
        self._on_edit_room()

    def _on_add_room(self) -> None:
        self._open_room_dialog(None)

    def _on_bill_selected_room(self) -> None:
        room_id = self._selected_room_id()
        if room_id is None:
            messagebox.showinfo(
                "请选择房源", "请先在列表中选择一套房源。", parent=self
            )
            return
        room = db.get_room(room_id)
        if room is None:
            self.refresh_rooms()
            return
        if room.get("status") != db.ROOM_STATUS_RENTED:
            messagebox.showinfo(
                "这套房现在空置",
                "空置房不能出账。请先把状态改成在租。",
                parent=self,
            )
            return
        self.switch_tab("billing")
        self.billing_page.focus_room(room_id)

    def _on_view_selected_room_bills(self) -> None:
        room_id = self._selected_room_id()
        if room_id is None:
            messagebox.showinfo(
                "请选择房源", "请先在列表中选择一套房源。", parent=self
            )
            return
        self.switch_tab("billing")
        self.billing_page.show_room_bills(room_id)

    def _on_edit_room(self) -> None:
        room_id = self._selected_room_id()
        if room_id is None:
            messagebox.showinfo(
                "请选择房源", "请先在列表中选择一套房源。", parent=self
            )
            return
        self._open_room_dialog(room_id)

    def _selected_room_record(self) -> dict | None:
        room_id = self._selected_room_id()
        if room_id is None:
            messagebox.showinfo("请选择房源", "请先在列表中选择一套房源。", parent=self)
            return None
        room = db.get_room(room_id)
        if room is None:
            messagebox.showwarning("房源不存在", "该房源可能已被删除。", parent=self)
            return None
        return room

    def _on_checkout_room(self) -> None:
        from rentmgr.ui.dialogs.checkout import CheckoutDialog

        room = self._selected_room_record()
        if room is None:
            return
        if room.get("status") != db.ROOM_STATUS_RENTED:
            messagebox.showinfo("不能退租", "只有在租房源可以办理退租。", parent=self)
            return
        dialog = CheckoutDialog(self, room)
        self.wait_window(dialog)
        if dialog.saved:
            self.refresh_rooms()
            self.refresh_home()

    def _on_move_in_room(self) -> None:
        from rentmgr.ui.dialogs.checkout import MoveInDialog

        room = self._selected_room_record()
        if room is None:
            return
        if room.get("status") != db.ROOM_STATUS_VACANT:
            messagebox.showinfo("不能入住", "只有空置房源可以办理新租客入住。请先办理退租。", parent=self)
            return
        dialog = MoveInDialog(self, room)
        self.wait_window(dialog)
        if dialog.saved:
            self.refresh_rooms(select_id=int(room["id"]))
            self.refresh_home()

    def _on_renew_room(self) -> None:
        room = self._selected_room_record()
        if room is None:
            return
        if room.get("status") != db.ROOM_STATUS_RENTED:
            messagebox.showinfo("不能续签", "只有在租房源可以续签。", parent=self)
            return
        old_end = str(room.get("end_date") or "").strip() or "未填写"
        if not messagebox.askyesno(
            "续签一年",
            f"将把房号 {room.get('room_no')} 的合同到期日从 {old_end} 顺延 12 个月。\n"
            "月租、押金、下次交租日和已有账单都不会改。",
            parent=self,
        ):
            return
        try:
            result = db.renew_room(int(room["id"]), 12)
        except Exception as exc:
            messagebox.showerror("续签失败", str(exc), parent=self)
            return
        self.refresh_rooms(select_id=int(room["id"]))
        self.refresh_home()
        messagebox.showinfo(
            "已续签",
            f"合同到期日已改为 {result['end_date']}。",
            parent=self,
        )

    def _open_room_dialog(self, room_id: int | None) -> None:
        try:
            dialog = RoomDialog(self, room_id)
        except Exception as exc:
            messagebox.showerror(
                "无法打开表单", f"打开房源表单时出错：\n{exc}", parent=self
            )
            return
        try:
            if dialog.winfo_exists():
                self.wait_window(dialog)
        except tk.TclError:
            pass
        if not dialog.saved:
            return
        self.switch_tab("rooms")
        if dialog.room_id is not None:
            self.refresh_rooms(select_id=dialog.room_id)
            self.room_tree.focus_set()
        else:
            self.refresh_rooms()
        self.refresh_home()

    def _on_delete_room(self) -> None:
        room_id = self._selected_room_id()
        if room_id is None:
            messagebox.showinfo(
                "请选择房源", "请先在列表中选择一套房源。", parent=self
            )
            return
        try:
            room = db.get_room(room_id)
        except Exception as exc:
            messagebox.showerror(
                "读取失败", f"无法读取房源信息：\n{exc}", parent=self
            )
            return
        if room is None:
            self.refresh_all()
            return

        label = room.get("room_no") or str(room_id)
        tenant = (room.get("tenant_name") or "").strip()
        if tenant:
            label = f"{label}（{tenant}）"
        try:
            history = db.room_history_counts(room_id)
        except Exception as exc:
            messagebox.showerror(
                "读取失败", f"无法检查该房源的历史记录：\n{exc}", parent=self
            )
            return

        if history["bills"] or history["meters"]:
            confirmed = messagebox.askyesno(
                "停用房源",
                f"房源 {label} 已有 {history['bills']} 笔账单、"
                f"{history['meters']} 条抄表。\n\n"
                "为避免历史账被清空，不能直接删除。\n"
                "是否停用这套房？停用后变为空置，旧账仍保留。",
                icon="warning",
                parent=self,
            )
            if not confirmed:
                return
            try:
                updated = db.deactivate_room(room_id)
            except Exception as exc:
                messagebox.showerror(
                    "停用失败", f"无法停用房源：\n{exc}", parent=self
                )
                return
            if not updated:
                messagebox.showwarning(
                    "房源不存在", "该房源可能已被删除。", parent=self
                )
            self.refresh_all()
            self.room_tree.focus_set()
            return

        typed = simpledialog.askstring(
            "确认删除空房",
            f"这套房还没有账单和抄表。\n"
            f"请输入房号 {room.get('room_no')} 以确认删除：",
            parent=self,
        )
        if typed is None:
            return
        if typed.strip() != str(room.get("room_no") or "").strip():
            messagebox.showwarning(
                "未删除", "输入的房号不一致，已取消删除。", parent=self
            )
            return

        try:
            deleted = db.delete_room(room_id)
        except Exception as exc:
            messagebox.showerror(
                "删除失败", f"删除房源时出错：\n{exc}", parent=self
            )
            return
        if not deleted:
            messagebox.showwarning(
                "房源不存在", "该房源可能已被删除。", parent=self
            )
        self.refresh_all()
        self.room_tree.focus_set()

    def _on_backup_data(self) -> None:
        stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
        path = filedialog.asksaveasfilename(
            parent=self,
            title="备份房租数据",
            defaultextension=".bak",
            initialfile=f"rent-backup-{stamp}.bak",
            filetypes=(("备份文件", "*.bak"), ("数据库", "*.db"), ("全部", "*.*")),
        )
        if not path:
            return
        try:
            saved = db.export_database_backup(path)
        except Exception as exc:
            messagebox.showerror("备份失败", f"无法写出备份：\n{exc}", parent=self)
            return
        messagebox.showinfo(
            "备份完成",
            f"房租数据已备份到：\n{saved}\n\n"
            "备份不含手机通知授权码。请把文件另存到 U 盘或其他安全位置。",
            parent=self,
        )

    def _on_restore_backup(self) -> None:
        path = filedialog.askopenfilename(
            parent=self,
            title="选择要恢复的备份",
            filetypes=(("备份文件", "*.bak"), ("数据库", "*.db"), ("全部", "*.*")),
        )
        if not path:
            return
        confirmed = messagebox.askyesno(
            "确认恢复",
            "恢复会用备份替换当前全部房租数据。\n"
            "程序会先把当前数据另存一份，再写入备份。\n\n"
            "确定继续吗？",
            icon="warning",
            parent=self,
        )
        if not confirmed:
            return
        try:
            db.restore_database_from_backup(path)
        except Exception as exc:
            messagebox.showerror(
                "恢复失败",
                f"未能恢复。当前数据未被这份备份替换成功时，请先不要继续录入。\n\n{exc}",
                parent=self,
            )
            return
        self.refresh_all()
        messagebox.showinfo(
            "恢复完成",
            "已按备份恢复。请核对方源和账单金额是否正确。",
            parent=self,
        )

    def _on_close(self) -> None:
        try:
            db.rotate_shutdown_backups()
        except Exception as exc:
            messagebox.showwarning(
                "关闭前备份未完成",
                f"这次自动备份没有成功，当前房租数据仍在原处。\n"
                f"建议点右上角「备份数据」另存一份后再关。\n\n{exc}",
                parent=self,
            )
        self.destroy()

    def _on_export_room_ics(self) -> None:
        room_id = self._selected_room_id()
        if room_id is None:
            messagebox.showinfo(
                "请选择房源", "请先在列表中选择一套房源。", parent=self
            )
            return
        try:
            path = exporter.export_room_ics(room_id)
        except ValueError as exc:
            messagebox.showwarning(
                "无法导出日历", str(exc), parent=self
            )
            return
        except Exception as exc:
            messagebox.showerror(
                "导出失败",
                f"生成合同/交租日历文件时出错：\n{exc}",
                parent=self,
            )
            return
        self.notify_export(path, "合同/交租日历")

    def open_collect_from_warning(self, room_id: int, iid: str = "") -> None:
        bill_id = None
        if iid.startswith("bill-"):
            try:
                bill_id = int(iid.split("-", 1)[1])
            except (TypeError, ValueError):
                bill_id = None
        self.switch_tab("billing")
        self.billing_page.focus_bill(bill_id, room_id)

    def open_issue_from_warning(self, room_id: int, iid: str = "") -> None:
        self.switch_tab("billing")
        self.billing_page.focus_room(room_id)

    def open_room_from_warning(self, room_id: int, iid: str = "") -> None:
        try:
            room = db.get_room(room_id)
        except Exception as exc:
            messagebox.showerror(
                "读取失败", f"无法读取房源信息：\n{exc}", parent=self
            )
            return
        if room is None:
            self.refresh_home()
            return
        self._room_filter_status = "全部"
        self._room_search_var.set("")
        self._update_room_filter_pills()
        self.switch_tab("rooms")
        self.refresh_rooms(select_id=room_id)
        self.room_tree.focus_set()

