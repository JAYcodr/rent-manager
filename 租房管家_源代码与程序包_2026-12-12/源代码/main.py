"""本地租房管理软件 V1.0 —— 桌面主程序。

运行：python main.py
依赖：Python 3.10+ 标准库（tkinter / ttk / sqlite3 等），不需要第三方库。
"""

from __future__ import annotations

import calendar
import ctypes
import datetime as dt
import json
import math
import os
import queue
import re
import subprocess
import sys
import threading
import tkinter as tk
from tkinter import font as tkfont
from tkinter import messagebox, simpledialog, ttk
from typing import Any, Callable

import database as db
import exporter
import notifier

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


# ---------------------------------------------------------------------------
# 小工具
# ---------------------------------------------------------------------------


def money_text(value: Any) -> str:
    """金额显示统一走 database.format_money（Decimal + ROUND_HALF_UP）。"""
    return db.format_money(value)


def date_text(value: Any) -> str:
    text = str(value or "").strip()
    return text or "—"


def name_text(value: Any) -> str:
    text = str(value or "").strip()
    return text or "—"


def days_text(value: Any, overdue_label: str | None = None) -> str:
    try:
        days = int(value)
    except (TypeError, ValueError, OverflowError):
        return "—"
    if days < 0:
        if overdue_label:
            return f"{overdue_label} {abs(days)} 天"
        return f"{days} 天"
    return "今天" if days == 0 else f"{days} 天"


def number_to_text(value: Any) -> str:
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return ""
    if not math.isfinite(number):
        return ""
    text = f"{number:.2f}".rstrip("0").rstrip(".")
    return text or "0"


def chinese_today() -> str:
    today = dt.date.today()
    return (
        f"{today.year}年{today.month}月{today.day}日 "
        f"{WEEKDAYS[today.weekday()]}"
    )


def qty_text(value: Any) -> str:
    """把水电读数/用量格式化为简短数字，缺省显示为破折号。"""
    if value is None or str(value).strip() == "":
        return "—"
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return "—"
    if not math.isfinite(number):
        return "—"
    text = f"{number:.2f}".rstrip("0").rstrip(".")
    return text or "0"


def chinese_month_text(value: Any) -> str:
    try:
        parsed = dt.datetime.strptime(str(value or "").strip(), "%Y-%m")
    except (ValueError, OverflowError):
        return str(value or "—")
    return f"{parsed.year}年{parsed.month}月"


def add_one_month(value: dt.date) -> dt.date:
    """返回下个月的同一天；月末自动取目标月份最后一天。

    例如 2026-01-31 -> 2026-02-28，2024-01-31 -> 2024-02-29。
    """
    if not isinstance(value, dt.date):
        raise ValueError("日期无效，无法顺延一个月。")
    try:
        year = value.year + (value.month // 12)
        month = value.month % 12 + 1
        day = min(value.day, calendar.monthrange(year, month)[1])
        return dt.date(year, month, day)
    except (ValueError, OverflowError):
        raise ValueError("日期超出可处理范围，无法顺延一个月。") from None


def should_offer_next_pay_advance(
    bill_due_date: str | None, room_next_pay_date: str | None
) -> bool:
    """标记已收后是否应询问顺延下次交租日。

    仅当本账单应交日就是当前下次交租日（或房源尚未设置下次交租日）时返回 True。
    补收更早旧账时返回 False，避免从已超前的 next_pay_date 再 +1 月而漏掉一期。
    """
    due = str(bill_due_date or "").strip()
    existing_next = str(room_next_pay_date or "").strip()
    if not existing_next:
        return True
    if not due:
        return False
    return due == existing_next


def default_rent_end_date(start: dt.date) -> dt.date:
    """返回从 start 起满 1 个对日结算月的最后一天。

    统一按对日满月：目标月存在 start.day 时取该日前一天；
    只有目标月没有这个日号（如 31 日遇到 2 月）时才取月末。
    例如 2026-04-30 -> 2026-05-29，2026-02-28 -> 2026-03-27，
    2026-01-31 -> 2026-02-28。
    """
    if not isinstance(start, dt.date):
        return dt.date.today()
    try:
        target = add_one_month(start)
        last_day = calendar.monthrange(target.year, target.month)[1]
        if start.day > last_day:
            return dt.date(target.year, target.month, last_day)
        return target - dt.timedelta(days=1)
    except (ValueError, OverflowError):
        return start


class ReadingValidationError(ValueError):
    """本次读数小于上次读数时使用，便于界面区分错误标题。"""


# ---------------------------------------------------------------------------
# 首页预警分区
# ---------------------------------------------------------------------------


class WarningSection:
    """一个带彩色标题与柔和行底色的预警表格分区。"""

    def __init__(
        self,
        parent: tk.Misc,
        *,
        title: str,
        unit: str,
        accent: str,
        row_bg: str,
        row_fg: str,
        columns: tuple[tuple[str, str, int, str], ...],
        empty_text: str,
        on_open: Callable[[int], None],
        font_family: str,
        empty_width: int = 360,
        title_font: Any = None,
        badge_font: Any = None,
        empty_font: Any = None,
    ) -> None:
        self._unit = unit
        self._on_open = on_open
        self._row_rooms: dict[str, int] = {}

        self.container = tk.Frame(
            parent, bg=CARD, highlightbackground=BORDER, highlightthickness=1
        )

        header = tk.Frame(self.container, bg=CARD, height=48)
        header.pack(fill="x")
        header.pack_propagate(False)

        tk.Frame(header, bg=accent, width=5).pack(side="left", fill="y")
        tk.Label(
            header,
            text=title,
            bg=CARD,
            fg=TEXT,
            font=title_font or (font_family, 12, "bold"),
            anchor="w",
        ).pack(side="left", padx=(14, 10), pady=10)

        self.count_label = tk.Label(
            header,
            text=f"0 {unit}",
            bg=row_bg,
            fg=row_fg,
            font=badge_font or (font_family, 10, "bold"),
            padx=12,
            pady=4,
        )
        self.count_label.pack(side="right", padx=14)

        tk.Frame(self.container, bg=BORDER, height=1).pack(fill="x")

        body = tk.Frame(self.container, bg=CARD)
        body.pack(fill="both", expand=True, padx=2, pady=2)
        body.rowconfigure(0, weight=1)
        body.columnconfigure(0, weight=1)

        column_ids = [column[0] for column in columns]
        self.tree = ttk.Treeview(
            body,
            columns=column_ids,
            show="headings",
            selectmode="browse",
            height=4,
        )
        for key, heading, width, anchor in columns:
            self.tree.heading(key, text=heading, anchor=anchor)
            min_width = max(55, int(width * 0.65))
            if key == "days" and heading == "剩余":
                # 逾期文案会比“数字 天”长，保留足够宽度避免被截断。
                min_width = max(min_width, 104)
            self.tree.column(
                key,
                width=width,
                minwidth=min_width,
                anchor=anchor,
                stretch=True,
            )
        self.tree.grid(row=0, column=0, sticky="nsew")
        scrollbar = ttk.Scrollbar(
            body, orient="vertical", command=self.tree.yview
        )
        scrollbar.grid(row=0, column=1, sticky="ns")
        self.tree.configure(yscrollcommand=scrollbar.set)
        self.tree.tag_configure("warning", background=row_bg, foreground=row_fg)

        self.empty_label = tk.Label(
            body,
            text=empty_text,
            bg=CARD,
            fg=MUTED,
            font=empty_font or (font_family, 11),
            wraplength=empty_width,
            justify="center",
        )
        self.empty_label.place(relx=0.5, rely=0.56, anchor="center")
        self.empty_label.lift()

        self.tree.bind("<Double-1>", self._on_double_click)

    def _on_double_click(self, event: tk.Event) -> None:
        iid = self.tree.identify_row(event.y)
        if not iid:
            return
        self.tree.selection_set(iid)
        room_id = self._row_rooms.get(iid)
        if room_id is not None:
            self._on_open(room_id)

    def update_rows(
        self,
        rows: list[dict],
        build: Callable[[dict], tuple[str, int, tuple[str, ...]]],
    ) -> None:
        children = self.tree.get_children()
        if children:
            self.tree.delete(*children)
        self._row_rooms.clear()

        for row in rows:
            iid, room_id, values = build(row)
            self.tree.insert(
                "", "end", iid=iid, values=values, tags=("warning",)
            )
            self._row_rooms[iid] = room_id

        self.count_label.configure(text=f"{len(rows)} {self._unit}")
        if rows:
            self.empty_label.place_forget()
        else:
            self.empty_label.place(relx=0.5, rely=0.55, anchor="center")
            self.empty_label.lift()


# ---------------------------------------------------------------------------
# 房源新增 / 编辑弹窗
# ---------------------------------------------------------------------------


class RoomDialog(tk.Toplevel):
    """房源表单弹窗；新增时支持同时录入入住初始水电读数。"""

    def __init__(self, master: tk.Misc, room_id: int | None = None) -> None:
        super().__init__(master)
        self.master_app = master
        self.mode = "edit" if room_id is not None else "add"
        self.room_id = room_id
        self.saved = False
        self._saving = False
        self._existing: dict | None = None
        self._font_family = getattr(master, "ui_font_family", "Microsoft YaHei")
        self._font_delta = getattr(master, "font_scale_offset", 0)
        base_pt = 11 + _platform_pt_offset() + self._font_delta
        self._body_font = (self._font_family, base_pt)
        self._small_font = (self._font_family, max(10, base_pt - 1))
        self._section_font = (self._font_family, base_pt + 1, "bold")
        self._title_font = tkfont.Font(
            self, family=self._font_family, size=base_pt + 6, weight="bold"
        )

        self._dialog_width = 960
        self._dialog_height = 700 if self.mode == "add" else 630

        if self.mode == "edit":
            if room_id is None:
                self.destroy()
                return
            try:
                self._existing = db.get_room(room_id)
            except Exception as exc:
                messagebox.showerror(
                    "读取失败", f"无法读取房源信息：\n{exc}", parent=master
                )
                self.destroy()
                return
            if self._existing is None:
                messagebox.showerror(
                    "房源不存在", "该房源可能已被删除。", parent=master
                )
                self.destroy()
                return

        self.title("新增房源" if self.mode == "add" else "编辑房源")
        self.configure(bg=BG)
        self.transient(master)
        self.resizable(True, True)
        self.minsize(860, 520)
        self.protocol("WM_DELETE_WINDOW", self._cancel)
        self.bind("<Escape>", lambda _event: self._cancel())
        self.bind("<Control-Return>", lambda _event: self._save())

        self._build_ui()
        self._center_on_parent()
        try:
            self.grab_set()
        except tk.TclError:
            pass
        self.after_idle(self._focus_room_no)

    # -- UI -----------------------------------------------------------------

    def _build_ui(self) -> None:
        self.columnconfigure(0, weight=1)
        self.rowconfigure(0, weight=1)

        outer = tk.Frame(self, bg=BG)
        outer.grid(row=0, column=0, sticky="nsew")
        outer.columnconfigure(0, weight=1)
        outer.rowconfigure(1, weight=1)

        # 顶部标题
        header = tk.Frame(outer, bg=BG)
        header.grid(row=0, column=0, sticky="ew", padx=20, pady=(14, 8))
        tk.Label(
            header,
            text="新增房源" if self.mode == "add" else "编辑房源",
            bg=BG,
            fg=TEXT,
            font=self._title_font,
            anchor="w",
        ).pack(anchor="w")
        subtitle = (
            "录入房源、合同与入住初始读数；带 * 的字段必填。"
            if self.mode == "add"
            else "修改房源资料；历史抄表记录与账单保持不变。"
        )
        tk.Label(
            header,
            text=subtitle,
            bg=BG,
            fg=MUTED,
            font=self._small_font,
            anchor="w",
        ).pack(anchor="w", pady=(4, 0))

        # 中间表单放进可滚动区域，底部保存/取消始终固定可见。
        scroll_host = tk.Frame(outer, bg=BG)
        scroll_host.grid(row=1, column=0, sticky="nsew")
        scroll_host.columnconfigure(0, weight=1)
        scroll_host.rowconfigure(0, weight=1)

        canvas = tk.Canvas(
            scroll_host,
            bg=BG,
            borderwidth=0,
            highlightthickness=0,
        )
        canvas.grid(row=0, column=0, sticky="nsew")
        scrollbar = ttk.Scrollbar(
            scroll_host, orient="vertical", command=canvas.yview
        )
        scrollbar.grid(row=0, column=1, sticky="ns")
        canvas.configure(yscrollcommand=scrollbar.set)
        self._scroll_canvas = canvas

        form_body = tk.Frame(canvas, bg=BG)
        form_body.columnconfigure(0, weight=1)
        self._canvas_window = canvas.create_window(
            (0, 0), window=form_body, anchor="nw"
        )

        def sync_scroll_region(_event: tk.Event | None = None) -> None:
            canvas.configure(scrollregion=canvas.bbox("all"))

        def sync_canvas_width(event: tk.Event) -> None:
            canvas.itemconfigure(self._canvas_window, width=event.width)

        form_body.bind("<Configure>", sync_scroll_region)
        canvas.bind("<Configure>", sync_canvas_width)
        self.bind("<MouseWheel>", self._on_mousewheel)

        # 两张主卡片
        content = tk.Frame(form_body, bg=BG)
        content.grid(row=0, column=0, sticky="ew", padx=20)
        content.columnconfigure(0, weight=1, uniform="dialog")
        content.columnconfigure(1, weight=1, uniform="dialog")
        content.rowconfigure(0, weight=1)

        left = tk.Frame(
            content, bg=CARD, highlightbackground=BORDER, highlightthickness=1
        )
        left.grid(row=0, column=0, sticky="nsew", padx=(0, 5))
        left_body = self._card(left, "基本信息与合同")

        self.vars: dict[str, tk.StringVar] = {
            key: tk.StringVar()
            for key in (
                "room_no",
                "status",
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
                "init_water",
                "init_electric",
                "init_hot_water",
            )
        }
        self.vars["status"].set(db.ROOM_STATUS_RENTED)
        if self.mode == "add":
            self.vars["start_date"].set(dt.date.today().isoformat())

        self.room_no_entry = self._add_text_row(
            left_body, 0, "房号 *", "room_no", required=True
        )
        self._add_combo_row(
            left_body,
            1,
            "状态",
            "status",
            values=list(db.ROOM_STATUSES),
        )
        self._add_text_row(left_body, 2, "租客姓名", "tenant_name")
        self._add_text_row(left_body, 3, "联系电话", "phone")
        self._add_text_row(left_body, 4, "起租日", "start_date")
        self._add_text_row(left_body, 5, "合同到期日", "end_date")
        self._add_text_row(left_body, 6, "下次交租日", "next_pay_date")
        tk.Label(
            left_body,
            text="提示：空置房源不参与预警；填写交租日/到期日后，首页才会提醒。",
            bg=CARD,
            fg=MUTED,
            font=(self._font_family, 9),
            anchor="w",
            justify="left",
            wraplength=330,
        ).grid(row=7, column=0, columnspan=2, sticky="w", pady=(10, 0))

        right = tk.Frame(content, bg=BG)
        right.grid(row=0, column=1, sticky="nsew", padx=(5, 0))
        right.columnconfigure(0, weight=1)

        fee_card = tk.Frame(
            right, bg=CARD, highlightbackground=BORDER, highlightthickness=1
        )
        fee_card.grid(row=0, column=0, sticky="ew")
        fee_body = self._card(fee_card, "费用设置")
        self._add_text_row(fee_body, 0, "月租金（元）", "monthly_rent")
        self._add_text_row(fee_body, 1, "押金（元）", "deposit")
        self._add_text_row(fee_body, 2, "水费单价（元/吨）", "water_price")
        self._add_text_row(
            fee_body, 3, "电费单价（元/度）", "electric_price"
        )
        self._add_text_row(
            fee_body, 4, "热水费单价（元/吨）", "hot_water_price"
        )
        self._add_text_row(fee_body, 5, "每月固定杂费（元）", "fixed_fee")

        if self.mode == "add":
            initial_card = tk.Frame(
                right, bg=CARD, highlightbackground=BORDER, highlightthickness=1
            )
            initial_card.grid(row=1, column=0, sticky="ew", pady=(10, 0))
            initial_body = self._card(initial_card, "入住初始抄表（选填）")
            initial_body.columnconfigure(0, weight=1)
            initial_body.columnconfigure(1, weight=1)
            initial_body.columnconfigure(2, weight=1)

            tk.Label(
                initial_body,
                text="水表底数",
                bg=CARD,
                fg=MUTED,
                font=(self._font_family, 9),
                anchor="w",
            ).grid(row=0, column=0, sticky="w", padx=(0, 4))
            tk.Label(
                initial_body,
                text="电表底数",
                bg=CARD,
                fg=MUTED,
                font=(self._font_family, 9),
                anchor="w",
            ).grid(row=0, column=1, sticky="w", padx=4)
            tk.Label(
                initial_body,
                text="热水表底数",
                bg=CARD,
                fg=MUTED,
                font=(self._font_family, 9),
                anchor="w",
            ).grid(row=0, column=2, sticky="w", padx=(4, 0))
            ttk.Entry(
                initial_body, textvariable=self.vars["init_water"]
            ).grid(row=1, column=0, sticky="ew", padx=(0, 4), pady=(2, 0))
            ttk.Entry(
                initial_body, textvariable=self.vars["init_electric"]
            ).grid(row=1, column=1, sticky="ew", padx=4, pady=(2, 0))
            ttk.Entry(
                initial_body, textvariable=self.vars["init_hot_water"]
            ).grid(row=1, column=2, sticky="ew", padx=(4, 0), pady=(2, 0))
            tk.Label(
                initial_body,
                text=(
                    "可只填水表、电表、热水表中的任意一项或多项；"
                    "全部留空则不建初始抄表记录。未填项会保存为空（NULL），"
                    "下期开始独立计费。"
                ),
                bg=CARD,
                fg=MUTED,
                font=(self._font_family, 9),
                justify="left",
                anchor="w",
                wraplength=350,
            ).grid(
                row=2,
                column=0,
                columnspan=3,
                sticky="w",
                pady=(8, 0),
            )
        else:
            info_card = tk.Frame(
                right, bg=CARD, highlightbackground=BORDER, highlightthickness=1
            )
            info_card.grid(row=1, column=0, sticky="ew", pady=(10, 0))
            info_inner = tk.Frame(info_card, bg=CARD)
            info_inner.pack(fill="both", expand=True, padx=14, pady=12)
            tk.Label(
                info_inner,
                text="关于抄表与账单",
                bg=CARD,
                fg=TEXT,
                font=(self._font_family, 10, "bold"),
                anchor="w",
            ).pack(anchor="w")
            tk.Label(
                info_inner,
                text=(
                    "编辑房源只修改房源资料，不会改动已有抄表记录和账单。"
                    "初始抄表读数仅在新增房源时录入。"
                ),
                bg=CARD,
                fg=MUTED,
                font=(self._font_family, 9),
                justify="left",
                anchor="w",
                wraplength=340,
            ).pack(anchor="w", pady=(6, 0))

        # 备注
        note_wrap = tk.Frame(form_body, bg=BG)
        note_wrap.grid(
            row=1, column=0, sticky="ew", padx=20, pady=(10, 10)
        )
        note_wrap.columnconfigure(0, weight=1)
        tk.Label(
            note_wrap,
            text="备注",
            bg=BG,
            fg=TEXT,
            font=(self._font_family, 10),
            anchor="w",
        ).grid(row=0, column=0, sticky="w", pady=(0, 4))
        self.notes_text = tk.Text(
            note_wrap,
            height=2,
            wrap="word",
            bg=CARD,
            fg=TEXT,
            insertbackground=TEXT,
            relief="flat",
            highlightthickness=1,
            highlightbackground=BORDER,
            highlightcolor=PRIMARY,
            font=(self._font_family, 10),
            padx=8,
            pady=6,
        )
        self.notes_text.grid(row=1, column=0, sticky="ew")

        # 底部按钮
        footer = tk.Frame(outer, bg=BG)
        footer.grid(row=2, column=0, sticky="ew", padx=20, pady=(8, 12))
        tk.Label(
            footer,
            text="* 为必填项；金额留空按 0 计算；日期格式 YYYY-MM-DD。",
            bg=BG,
            fg=MUTED,
            font=(self._font_family, 9),
            anchor="w",
        ).pack(side="left")
        self.save_btn = ttk.Button(
            footer, text="保存", style="Primary.TButton", command=self._save
        )
        self.save_btn.pack(side="right")
        ttk.Button(
            footer, text="取消", style="Ghost.TButton", command=self._cancel
        ).pack(side="right", padx=(0, 8))

        self._populate_existing()

    def _on_mousewheel(self, event: tk.Event) -> None:
        """在表单区域滚动，鼠标滚轮事件通常从子控件冒泡到 Toplevel。"""
        try:
            delta = _normalize_mousewheel_delta(event)
            if delta:
                self._scroll_canvas.yview_scroll(delta, "units")
        except (AttributeError, tk.TclError):
            pass

    def _card(self, parent: tk.Misc, title: str) -> tk.Frame:
        inner = tk.Frame(parent, bg=CARD)
        inner.pack(fill="both", expand=True, padx=16, pady=(14, 14))
        head = tk.Frame(inner, bg=CARD)
        head.pack(fill="x", pady=(0, 10))
        tk.Frame(head, bg=PRIMARY, width=4, height=18).pack(
            side="left", padx=(0, 8)
        )
        tk.Label(
            head,
            text=title,
            bg=CARD,
            fg=TEXT,
            font=self._section_font,
            anchor="w",
        ).pack(side="left")
        body = tk.Frame(inner, bg=CARD)
        body.pack(fill="both", expand=True)
        body.columnconfigure(1, weight=1)
        return body

    def _add_text_row(
        self,
        parent: tk.Misc,
        row: int,
        label: str,
        key: str,
        required: bool = False,
    ) -> ttk.Entry:
        tk.Label(
            parent,
            text=label,
            bg=CARD,
            fg=TEXT,
            font=(
                self._font_family,
                11 + _platform_pt_offset() + self._font_delta,
                "bold" if required else "normal",
            ),
            anchor="e",
        ).grid(row=row, column=0, sticky="e", padx=(0, 12), pady=4)
        entry = ttk.Entry(parent, textvariable=self.vars[key])
        entry.grid(row=row, column=1, sticky="ew", pady=4)
        return entry

    def _add_combo_row(
        self,
        parent: tk.Misc,
        row: int,
        label: str,
        key: str,
        values: list[str],
    ) -> ttk.Combobox:
        tk.Label(
            parent,
            text=label,
            bg=CARD,
            fg=TEXT,
            font=self._body_font,
            anchor="e",
        ).grid(row=row, column=0, sticky="e", padx=(0, 12), pady=4)
        combo = ttk.Combobox(
            parent,
            textvariable=self.vars[key],
            values=values,
            state="readonly",
        )
        combo.grid(row=row, column=1, sticky="ew", pady=4)
        return combo

    def _populate_existing(self) -> None:
        if self.mode != "edit" or not self._existing:
            return
        room = self._existing
        text_fields = (
            "room_no",
            "tenant_name",
            "phone",
            "start_date",
            "end_date",
            "next_pay_date",
            "status",
        )
        for key in text_fields:
            self.vars[key].set(str(room.get(key) or ""))
        if self.vars["status"].get() not in db.ROOM_STATUSES:
            self.vars["status"].set(db.ROOM_STATUS_RENTED)
        for key in (
            "monthly_rent",
            "deposit",
            "water_price",
            "electric_price",
            "hot_water_price",
            "fixed_fee",
        ):
            self.vars[key].set(number_to_text(room.get(key)))
        self.notes_text.delete("1.0", "end")
        self.notes_text.insert("1.0", str(room.get("notes") or ""))

    def _center_on_parent(self) -> None:
        self.update_idletasks()
        screen_width = self.winfo_screenwidth()
        screen_height = self.winfo_screenheight()

        # 依据实际字体尺寸留出余量，避免不同 DPI 下内容被裁切。
        width = max(self._dialog_width, self.winfo_reqwidth() + 20)
        height = max(self._dialog_height, self.winfo_reqheight() + 8)
        width = min(width, screen_width - 20)
        height = min(height, screen_height - 80)

        parent = self.master
        parent.update_idletasks()
        x = parent.winfo_rootx() + (parent.winfo_width() - width) // 2
        y = parent.winfo_rooty() + (parent.winfo_height() - height) // 2
        x = max(10, min(x, screen_width - width - 10))
        y = max(10, min(y, screen_height - height - 60))
        self.geometry(f"{width}x{height}+{x}+{y}")

    def _focus_room_no(self) -> None:
        if not self.winfo_exists():
            return
        self.room_no_entry.focus_set()
        self.room_no_entry.selection_range(0, "end")
        self.room_no_entry.icursor("end")

    # -- 表单处理 -----------------------------------------------------------

    def _read_money(
        self, key: str, label: str, *, required: bool = False
    ) -> float:
        raw = self.vars[key].get().strip()
        if not raw:
            if required:
                raise ValueError(f"请填写{label}")
            return 0.0
        try:
            return db._norm_money(raw, label)
        except ValueError as exc:
            message = str(exc)
            if "必须是数字" in message:
                raise ValueError(f"{label}必须是数字，收到：{raw}") from None
            if "有限数字" in message:
                raise ValueError(f"{label}必须是有限数字") from None
            if "不能为负数" in message:
                raise ValueError(f"{label}不能为负数") from None
            raise ValueError(message) from None

    def _read_date(self, key: str, label: str) -> str:
        raw = self.vars[key].get().strip()
        if not raw:
            return ""
        if not ISO_DATE_PATTERN.fullmatch(raw):
            raise ValueError(f"{label}格式不正确，应为 YYYY-MM-DD")
        try:
            return dt.date.fromisoformat(raw).isoformat()
        except (ValueError, OverflowError):
            raise ValueError(f"{label}格式不正确，应为 YYYY-MM-DD") from None

    def _collect(self) -> tuple[dict[str, Any], dict[str, Any] | None]:
        room_no = self.vars["room_no"].get().strip()
        if not room_no:
            raise ValueError("房号不能为空")

        start_date = self._read_date("start_date", "起租日")
        end_date = self._read_date("end_date", "合同到期日")
        next_pay_date = self._read_date("next_pay_date", "下次交租日")
        if start_date and end_date and end_date < start_date:
            raise ValueError("合同到期日不能早于起租日")

        values: dict[str, Any] = {
            "room_no": room_no,
            "tenant_name": self.vars["tenant_name"].get().strip(),
            "phone": self.vars["phone"].get().strip(),
            "monthly_rent": self._read_money(
                "monthly_rent", "月租金", required=True
            ),
            "deposit": self._read_money("deposit", "押金"),
            "water_price": self._read_money("water_price", "水费单价"),
            "electric_price": self._read_money(
                "electric_price", "电费单价"
            ),
            "hot_water_price": self._read_money(
                "hot_water_price", "热水费单价"
            ),
            "fixed_fee": self._read_money("fixed_fee", "每月固定杂费"),
            "start_date": start_date,
            "end_date": end_date,
            "next_pay_date": next_pay_date,
            "status": self.vars["status"].get().strip(),
            "notes": self.notes_text.get("1.0", "end-1c").strip(),
        }

        initial: dict[str, Any] | None = None
        if self.mode == "add":
            water_raw = self.vars["init_water"].get().strip()
            electric_raw = self.vars["init_electric"].get().strip()
            hot_raw = self.vars["init_hot_water"].get().strip()
            if water_raw or electric_raw or hot_raw:
                raw_values = (
                    ("water", water_raw, "初始水表底数"),
                    ("electric", electric_raw, "初始电表底数"),
                    ("hot_water", hot_raw, "初始热水表底数"),
                )
                initial_values: dict[str, Any] = {}
                for key, raw, label in raw_values:
                    if not raw:
                        initial_values[key] = None
                        continue
                    try:
                        value = float(raw)
                    except (ValueError, OverflowError):
                        raise ValueError(f"{label}必须是数字") from None
                    if not math.isfinite(value):
                        raise ValueError(f"{label}必须是有限数字")
                    if value < 0:
                        raise ValueError(f"{label}不能为负数")
                    initial_values[key] = round(value, 2)
                initial = {
                    "record_date": start_date or dt.date.today().isoformat(),
                    "water": initial_values["water"],
                    "electric": initial_values["electric"],
                    "hot_water": initial_values["hot_water"],
                }
        return values, initial

    def _save(self) -> None:
        if self._saving:
            return
        try:
            values, initial = self._collect()
        except (ValueError, OverflowError) as exc:
            messagebox.showwarning("请检查输入", str(exc), parent=self)
            return

        self._saving = True
        try:
            if self.mode == "add":
                new_id = db.add_room(**values)
                try:
                    if initial is not None:
                        db.add_meter_reading(
                            new_id,
                            initial["record_date"],
                            initial["water"],
                            initial["electric"],
                            "入住初始读数",
                            hot_water_reading=initial["hot_water"],
                        )
                except Exception:
                    # 初始读数写入失败时回滚刚新增的房源，避免半条数据。
                    try:
                        db.delete_room(new_id)
                    except Exception:
                        pass
                    raise
                self.room_id = new_id
            else:
                if self.room_id is None or not db.update_room(
                    self.room_id, **values
                ):
                    raise ValueError("房源不存在，可能已被删除")
        except Exception as exc:
            self._saving = False
            messagebox.showerror(
                "保存失败", f"保存房源时出错：\n{exc}", parent=self
            )
            return

        self.saved = True
        self.destroy()

    def _cancel(self) -> None:
        self.destroy()


# ---------------------------------------------------------------------------
# 主窗口
# ---------------------------------------------------------------------------


class MeterReadingDialog(tk.Toplevel):
    """补录初始底数或修改一条已有抄表记录。"""

    def __init__(
        self,
        master: tk.Misc,
        room: dict,
        reading: dict | None = None,
    ) -> None:
        super().__init__(master)
        self.room = room
        self.reading = reading
        self.mode = "edit" if reading is not None else "add"
        self.saved = False
        self.family = (
            getattr(master, "family", None)
            or getattr(getattr(master, "app", None), "ui_font_family", None)
            or "Microsoft YaHei"
        )
        font_delta = getattr(
            getattr(master, "app", master), "font_scale_offset", 0
        )
        base_pt = 11 + _platform_pt_offset() + font_delta
        self._body_font = (self.family, base_pt)
        self._small_font = (self.family, max(10, base_pt - 1))
        self._title_font = tkfont.Font(
            self, family=self.family, size=base_pt + 5, weight="bold"
        )
        self._width = 580
        self._height = 540

        self.title("修改抄表记录" if self.mode == "edit" else "补录初始底数")
        self.configure(bg=BG)
        self.transient(master)
        self.resizable(False, False)
        self.protocol("WM_DELETE_WINDOW", self._cancel)
        self.bind("<Escape>", lambda _event: self._cancel())
        self.bind("<Control-Return>", lambda _event: self._save())

        room_no = str(room.get("room_no") or "")
        tenant = str(room.get("tenant_name") or "").strip() or "未填租客"
        today = dt.date.today().isoformat()
        default_date = today
        if self.mode == "edit" and reading is not None:
            default_date = str(reading.get("record_date") or today)
        elif room.get("start_date"):
            candidate = str(room.get("start_date") or "").strip()
            if ISO_DATE_PATTERN.fullmatch(candidate):
                try:
                    dt.date.fromisoformat(candidate)
                    default_date = candidate
                except ValueError:
                    default_date = today

        self.date_var = tk.StringVar(value=default_date)
        self.water_var = tk.StringVar(
            value=(
                number_to_text(reading.get("water_reading"))
                if reading is not None
                else ""
            )
        )
        self.electric_var = tk.StringVar(
            value=(
                number_to_text(reading.get("electric_reading"))
                if reading is not None
                else ""
            )
        )
        self.hot_water_var = tk.StringVar(
            value=(
                number_to_text(reading.get("hot_water_reading"))
                if reading is not None
                else ""
            )
        )

        self._build_ui(
            room_no=room_no,
            tenant=tenant,
        )
        self._center_on_parent()
        try:
            self.grab_set()
        except tk.TclError:
            pass
        self.after_idle(self.water_entry.focus_set)

    def _build_ui(self, room_no: str, tenant: str) -> None:
        self.columnconfigure(0, weight=1)
        self.rowconfigure(0, weight=1)

        outer = tk.Frame(self, bg=BG)
        outer.grid(row=0, column=0, sticky="nsew")
        outer.columnconfigure(0, weight=1)

        header = tk.Frame(outer, bg=BG)
        header.pack(fill="x", padx=20, pady=(14, 10))
        tk.Label(
            header,
            text="修改抄表记录" if self.mode == "edit" else "补录初始底数",
            bg=BG,
            fg=TEXT,
            font=self._title_font,
            anchor="w",
        ).pack(anchor="w")
        tk.Label(
            header,
            text=(
                f"房号 {room_no} · {tenant} · 保存后会立即更新出账页读数"
                if self.mode == "add"
                else f"房号 {room_no} · {tenant}"
            ),
            bg=BG,
            fg=MUTED,
            font=(self.family, 9),
            anchor="w",
        ).pack(anchor="w", pady=(3, 0))

        card = tk.Frame(
            outer, bg=CARD, highlightbackground=BORDER, highlightthickness=1
        )
        card.pack(fill="x", padx=20)
        inner = tk.Frame(card, bg=CARD)
        inner.pack(fill="x", padx=16, pady=(14, 12))

        form = tk.Frame(inner, bg=CARD)
        form.pack(fill="x")
        form.columnconfigure(1, weight=1)
        self._form_row(form, 0, "抄表日期 *", self.date_var, "date")
        self._form_row(form, 1, "水表读数", self.water_var, "water")
        self._form_row(form, 2, "电表读数", self.electric_var, "electric")
        self._form_row(
            form, 3, "热水表读数", self.hot_water_var, "hot_water"
        )

        tk.Label(
            inner,
            text="备注",
            bg=CARD,
            fg=MUTED,
            font=(self.family, 9),
            anchor="w",
        ).pack(fill="x", pady=(10, 4))
        self.notes_text = tk.Text(
            inner,
            height=3,
            wrap="word",
            bg=BG,
            fg=TEXT,
            insertbackground=TEXT,
            relief="flat",
            highlightthickness=1,
            highlightbackground=BORDER,
            highlightcolor=PRIMARY,
            font=(self.family, 10),
            padx=8,
            pady=6,
        )
        self.notes_text.pack(fill="x")
        if self.reading is not None:
            self.notes_text.insert(
                "1.0", str(self.reading.get("notes") or "")
            )

        footer = tk.Frame(outer, bg=BG)
        footer.pack(fill="x", padx=20, pady=(12, 14), side="bottom")
        tk.Label(
            footer,
            text="日期格式 YYYY-MM-DD；读数必须为非负数字；至少填写一项。",
            bg=BG,
            fg=MUTED,
            font=(self.family, 9),
            anchor="w",
        ).pack(side="left")
        ttk.Button(
            footer,
            text="保存",
            style="Primary.TButton",
            command=self._save,
        ).pack(side="right")
        ttk.Button(
            footer,
            text="取消",
            style="Ghost.TButton",
            command=self._cancel,
        ).pack(side="right", padx=(0, 8))

    def _form_row(
        self,
        parent: tk.Misc,
        row: int,
        label: str,
        variable: tk.StringVar,
        key: str,
    ) -> None:
        tk.Label(
            parent,
            text=label,
            bg=CARD,
            fg=TEXT,
            font=self._body_font,
            anchor="e",
        ).grid(row=row, column=0, sticky="e", padx=(0, 12), pady=6)
        entry = ttk.Entry(parent, textvariable=variable)
        entry.grid(row=row, column=1, sticky="ew", pady=6)
        if key == "water":
            self.water_entry = entry
        elif key == "hot_water":
            self.hot_water_entry = entry
        elif key == "date":
            self.date_entry = entry

    def _center_on_parent(self) -> None:
        self.update_idletasks()
        parent = self.master
        parent.update_idletasks()
        width = self._width
        height = self._height
        screen_width = self.winfo_screenwidth()
        screen_height = self.winfo_screenheight()
        width = min(width, screen_width - 20)
        height = min(height, screen_height - 80)
        x = parent.winfo_rootx() + (parent.winfo_width() - width) // 2
        y = parent.winfo_rooty() + (parent.winfo_height() - height) // 2
        x = max(10, min(x, screen_width - width - 10))
        y = max(10, min(y, screen_height - height - 60))
        self.geometry(f"{width}x{height}+{x}+{y}")

    def _read_reading(self, variable: tk.StringVar, label: str) -> float:
        raw = variable.get().strip()
        if not raw:
            raise ValueError(f"请填写{label}。")
        try:
            value = float(raw)
        except (ValueError, OverflowError):
            raise ValueError(f"{label}必须是数字。") from None
        if not math.isfinite(value) or value < 0:
            raise ValueError(f"{label}必须是非负数字。")
        return round(value, 2)

    def _read_optional_reading(
        self, variable: tk.StringVar, label: str
    ) -> float | None:
        if not variable.get().strip():
            return None
        return self._read_reading(variable, label)

    def _save(self) -> None:
        raw_date = self.date_var.get().strip()
        if not ISO_DATE_PATTERN.fullmatch(raw_date):
            messagebox.showwarning(
                "请检查输入",
                "抄表日期格式应为 YYYY-MM-DD。",
                parent=self,
            )
            return
        try:
            record_date = dt.date.fromisoformat(raw_date).isoformat()
        except ValueError:
            messagebox.showwarning(
                "请检查输入",
                "抄表日期不是有效日期。",
                parent=self,
            )
            return
        try:
            water = self._read_optional_reading(
                self.water_var, "水表读数"
            )
            electric = self._read_optional_reading(
                self.electric_var, "电表读数"
            )
            hot_water = self._read_optional_reading(
                self.hot_water_var, "热水表读数"
            )
        except ValueError as exc:
            messagebox.showwarning("请检查输入", str(exc), parent=self)
            return
        if water is None and electric is None and hot_water is None:
            messagebox.showwarning(
                "请检查输入",
                "冷水、电、热水表读数至少需要填写一项。",
                parent=self,
            )
            return

        notes = self.notes_text.get("1.0", "end-1c").strip()
        try:
            if self.mode == "add":
                db.add_meter_reading(
                    int(self.room["id"]),
                    record_date,
                    water,
                    electric,
                    notes or "补录初始底数",
                    hot_water_reading=hot_water,
                )
            else:
                if self.reading is None:
                    raise ValueError("抄表记录不存在。")
                updated = db.update_meter_reading(
                    int(self.reading["id"]),
                    record_date=record_date,
                    water_reading=water,
                    electric_reading=electric,
                    hot_water_reading=hot_water,
                    notes=notes,
                )
                if not updated:
                    raise ValueError("抄表记录不存在，可能已被删除。")
        except ValueError as exc:
            messagebox.showwarning("保存失败", str(exc), parent=self)
            return
        except Exception as exc:
            messagebox.showerror(
                "保存失败", f"保存抄表记录时出错：\n{exc}", parent=self
            )
            return

        self.saved = True
        self.destroy()

    def _cancel(self) -> None:
        self.destroy()


class MeterHistoryDialog(tk.Toplevel):
    """查看、修改或删除当前房源的历史抄表记录。"""

    def __init__(self, master: tk.Misc, room: dict) -> None:
        super().__init__(master)
        self.room = room
        self.changed = False
        self.family = (
            getattr(master, "family", None)
            or getattr(getattr(master, "app", None), "ui_font_family", None)
            or "Microsoft YaHei"
        )
        font_delta = getattr(
            getattr(master, "app", master), "font_scale_offset", 0
        )
        base_pt = 11 + _platform_pt_offset() + font_delta
        self._title_font = tkfont.Font(
            self, family=self.family, size=base_pt + 5, weight="bold"
        )
        self.readings_by_id: dict[int, dict] = {}

        self.title("管理/修正抄表记录")
        self.configure(bg=BG)
        self.transient(master)
        self.resizable(True, True)
        self.minsize(680, 380)
        self.protocol("WM_DELETE_WINDOW", self._close)
        self.bind("<Escape>", lambda _event: self._close())

        self._build_ui()
        self._center_on_parent()
        try:
            self.grab_set()
        except tk.TclError:
            pass
        self.refresh()

    def _build_ui(self) -> None:
        self.columnconfigure(0, weight=1)
        self.rowconfigure(0, weight=1)

        outer = tk.Frame(self, bg=BG)
        outer.grid(row=0, column=0, sticky="nsew")
        outer.columnconfigure(0, weight=1)
        outer.rowconfigure(1, weight=1)

        room_no = str(self.room.get("room_no") or "")
        tenant = str(self.room.get("tenant_name") or "").strip() or "未填租客"
        header = tk.Frame(outer, bg=BG)
        header.grid(row=0, column=0, sticky="ew", padx=20, pady=(14, 8))
        tk.Label(
            header,
            text="管理 / 修正抄表记录",
            bg=BG,
            fg=TEXT,
            font=self._title_font,
            anchor="w",
        ).pack(anchor="w")
        tk.Label(
            header,
            text=f"房号 {room_no} · {tenant} · 删除或修改后出账页会立即刷新",
            bg=BG,
            fg=MUTED,
            font=(self.family, 9),
            anchor="w",
        ).pack(anchor="w", pady=(3, 0))

        table_card = tk.Frame(
            outer, bg=CARD, highlightbackground=BORDER, highlightthickness=1
        )
        table_card.grid(row=1, column=0, sticky="nsew", padx=20)
        table_card.rowconfigure(0, weight=1)
        table_card.columnconfigure(0, weight=1)

        columns = (
            ("date", "抄表日期", 110, "center"),
            ("water", "水表读数", 90, "e"),
            ("electric", "电表读数", 90, "e"),
            ("hot_water", "热水表读数", 100, "e"),
            ("notes", "备注", 240, "w"),
        )
        self.tree = ttk.Treeview(
            table_card,
            columns=[column[0] for column in columns],
            show="headings",
            selectmode="browse",
            height=8,
        )
        for key, heading, width, anchor in columns:
            self.tree.heading(key, text=heading, anchor=anchor)
            self.tree.column(
                key,
                width=width,
                minwidth=max(65, int(width * 0.6)),
                anchor=anchor,
                stretch=True,
            )
        self.tree.grid(row=0, column=0, sticky="nsew")
        scrollbar = ttk.Scrollbar(
            table_card, orient="vertical", command=self.tree.yview
        )
        scrollbar.grid(row=0, column=1, sticky="ns")
        self.tree.configure(yscrollcommand=scrollbar.set)
        self.tree.bind("<<TreeviewSelect>>", self._update_buttons)
        self.tree.bind("<Double-1>", self._on_double_click)

        self.empty_label = tk.Label(
            table_card,
            text="暂无抄表记录。",
            bg=CARD,
            fg=MUTED,
            font=(self.family, 10),
        )
        self.empty_label.place(relx=0.5, rely=0.5, anchor="center")
        self.empty_label.lift()

        footer = tk.Frame(outer, bg=BG)
        footer.grid(row=2, column=0, sticky="ew", padx=20, pady=(10, 14))
        tk.Label(
            footer,
            text="提示：可随时新增或修正任一项读数。",
            bg=BG,
            fg=MUTED,
            font=(self.family, 9),
            anchor="w",
        ).pack(side="left")
        ttk.Button(
            footer,
            text="关闭",
            style="Ghost.TButton",
            command=self._close,
        ).pack(side="right")
        self.delete_btn = ttk.Button(
            footer,
            text="删除选中",
            style="Danger.TButton",
            command=self._delete_selected,
        )
        self.delete_btn.pack(side="right", padx=(8, 0))
        self.edit_btn = ttk.Button(
            footer,
            text="修改选中",
            style="Ghost.TButton",
            command=self._edit_selected,
        )
        self.edit_btn.pack(side="right", padx=(8, 0))
        self.add_btn = ttk.Button(
            footer,
            text="新增/补录记录",
            style="Primary.TButton",
            command=self._add_reading,
        )
        self.add_btn.pack(side="right", padx=(8, 0))
        self._update_buttons()

    def _center_on_parent(self) -> None:
        self.update_idletasks()
        parent = self.master
        parent.update_idletasks()
        width = max(700, self.winfo_reqwidth() + 20)
        height = max(440, self.winfo_reqheight() + 10)
        screen_width = self.winfo_screenwidth()
        screen_height = self.winfo_screenheight()
        width = min(width, screen_width - 20)
        height = min(height, screen_height - 80)
        x = parent.winfo_rootx() + (parent.winfo_width() - width) // 2
        y = parent.winfo_rooty() + (parent.winfo_height() - height) // 2
        x = max(10, min(x, screen_width - width - 10))
        y = max(10, min(y, screen_height - height - 60))
        self.geometry(f"{width}x{height}+{x}+{y}")

    def refresh(self, select_id: int | None = None) -> None:
        if select_id is None:
            selected = self._selected_id()
            if selected is not None:
                select_id = selected
        try:
            readings = db.list_meter_readings(int(self.room["id"]))
        except Exception as exc:
            messagebox.showerror(
                "读取失败", f"无法读取抄表记录：\n{exc}", parent=self
            )
            return

        self.tree.delete(*self.tree.get_children())
        self.readings_by_id.clear()
        for reading in readings:
            reading_id = int(reading["id"])
            self.readings_by_id[reading_id] = reading
            self.tree.insert(
                "",
                "end",
                iid=str(reading_id),
                values=(
                    date_text(reading.get("record_date")),
                    qty_text(reading.get("water_reading")),
                    qty_text(reading.get("electric_reading")),
                    qty_text(reading.get("hot_water_reading")),
                    str(reading.get("notes") or "—"),
                ),
            )
        if readings:
            self.empty_label.place_forget()
        else:
            self.empty_label.place(relx=0.5, rely=0.5, anchor="center")
            self.empty_label.lift()
        if select_id is not None and self.tree.exists(str(select_id)):
            self.tree.selection_set(str(select_id))
            self.tree.see(str(select_id))
        self._update_buttons()

    def _selected_id(self) -> int | None:
        selection = self.tree.selection()
        if not selection:
            return None
        try:
            return int(selection[0])
        except (TypeError, ValueError):
            return None

    def _update_buttons(self, _event: tk.Event | None = None) -> None:
        enabled = self._selected_id() is not None
        state = ["!disabled"] if enabled else ["disabled"]
        self.edit_btn.state(state)
        self.delete_btn.state(state)

    def _on_double_click(self, event: tk.Event) -> None:
        if self.tree.identify_row(event.y):
            self._edit_selected()

    def _edit_selected(self) -> None:
        reading_id = self._selected_id()
        if reading_id is None:
            return
        reading = self.readings_by_id.get(reading_id)
        if reading is None:
            return
        dialog = MeterReadingDialog(self, self.room, reading)
        self.wait_window(dialog)
        try:
            self.grab_set()
        except tk.TclError:
            pass
        if dialog.saved:
            self.changed = True
            self.refresh(select_id=reading_id)

    def _add_reading(self) -> None:
        dialog = MeterReadingDialog(self, self.room)
        self.wait_window(dialog)
        try:
            self.grab_set()
        except tk.TclError:
            pass
        if dialog.saved:
            self.changed = True
            latest = db.get_latest_meter_reading(int(self.room["id"]))
            self.refresh(
                select_id=int(latest["id"]) if latest is not None else None
            )

    def _delete_selected(self) -> None:
        reading_id = self._selected_id()
        if reading_id is None:
            return
        reading = self.readings_by_id.get(reading_id) or {}
        confirmed = messagebox.askyesno(
            "删除抄表记录",
            f"确定删除 {date_text(reading.get('record_date'))} 的抄表记录吗？\n\n"
            f"水表：{qty_text(reading.get('water_reading'))}，"
            f"电表：{qty_text(reading.get('electric_reading'))}，"
            f"热水表：{qty_text(reading.get('hot_water_reading'))}\n"
            "删除后不可恢复。",
            icon="warning",
            parent=self,
        )
        if not confirmed:
            return
        try:
            deleted = db.delete_meter_reading(reading_id)
        except Exception as exc:
            messagebox.showerror(
                "删除失败", f"删除抄表记录时出错：\n{exc}", parent=self
            )
            return
        if deleted:
            self.changed = True
            self.refresh()
        else:
            messagebox.showwarning(
                "记录不存在", "该抄表记录可能已被删除。", parent=self
            )
            self.refresh()

    def _close(self) -> None:
        self.destroy()


class BillingPage(ttk.Frame):
    """抄表出账、微信对账文本与账单收款/删除。"""

    def __init__(self, master: tk.Misc, app: "RentApp") -> None:
        super().__init__(master, style="App.TFrame", padding=(22, 16, 22, 16))
        self.app = app
        self.family = app.ui_font_family

        self.room_by_label: dict[str, dict] = {}
        self.current_room: dict | None = None
        self.last_reading: dict | None = None
        self.bill_status_by_id: dict[int, str] = {}
        self._calc_enabled = False
        self._preview_shown = False
        self._saving = False
        self._last_payee_name = ""
        # 仅在账单月份真正变化时重算应交日/周期，避免 FocusOut 覆盖手改。
        self._last_synced_bill_month: str | None = None
        # 选房源时锁定交租日号，避免跨月对齐把 31 日冲成 28 后再丢失。
        self._locked_pay_day: int | None = None

        today = dt.date.today()
        self.room_choice_var = tk.StringVar()
        self.water_var = tk.StringVar()
        self.electric_var = tk.StringVar()
        self.hot_water_var = tk.StringVar()
        self.bill_month_var = tk.StringVar(value=today.strftime("%Y-%m"))
        self.due_date_var = tk.StringVar(value=today.isoformat())
        self.rent_start_var = tk.StringVar()
        self.rent_end_var = tk.StringVar()
        self.extra_fee_var = tk.StringVar(value="0")
        self.filter_var = tk.StringVar(value="全部")
        self.status_var = tk.StringVar(value="正在加载...")
        self.bill_footer_var = tk.StringVar(value="当前显示 0 条")
        self.result_meta_var = tk.StringVar(value="租金周期：—")

        self.info_vars = {
            "last_date": tk.StringVar(value="—"),
            "last_water": tk.StringVar(value="—"),
            "last_electric": tk.StringVar(value="—"),
            "last_hot": tk.StringVar(value="—"),
            "water_price": tk.StringVar(value="—"),
            "electric_price": tk.StringVar(value="—"),
            "hot_price": tk.StringVar(value="—"),
            "rent": tk.StringVar(value="—"),
            "fixed": tk.StringVar(value="—"),
        }
        self.result_vars = {
            "rent": tk.StringVar(value="—"),
            "water_fee": tk.StringVar(value="—"),
            "hot_fee": tk.StringVar(value="—"),
            "electric_fee": tk.StringVar(value="—"),
            "other_fee": tk.StringVar(value="—"),
            "total": tk.StringVar(value="—"),
            "water_usage": tk.StringVar(value="—"),
            "hot_water_usage": tk.StringVar(value="—"),
            "electric_usage": tk.StringVar(value="—"),
        }

        self.entry_widgets: dict[str, ttk.Entry] = {}
        self.input_entries: list[ttk.Entry] = []

        self._build_ui()
        self._reset_preview()
        self._update_bill_buttons()
        self.on_tab_activated()

    # -- UI -----------------------------------------------------------------

    def _build_ui(self) -> None:
        self.columnconfigure(0, weight=1)
        self.rowconfigure(0, weight=0)
        self.rowconfigure(1, weight=1)

        upper = tk.Frame(
            self, bg=CARD, highlightbackground=BORDER, highlightthickness=1
        )
        upper.grid(row=0, column=0, sticky="ew")
        upper_inner = tk.Frame(upper, bg=CARD)
        upper_inner.pack(fill="x", padx=18, pady=14)

        # 第 1 行：标题 + 选择房源
        top = tk.Frame(upper_inner, bg=CARD)
        top.pack(fill="x")
        title_wrap = tk.Frame(top, bg=CARD)
        title_wrap.pack(side="left")
        tk.Frame(title_wrap, bg=PRIMARY, width=4, height=20).pack(
            side="left", padx=(0, 10)
        )
        tk.Label(
            title_wrap,
            text="抄表与出账",
            bg=CARD,
            fg=TEXT,
            font=self.app.font_section,
            anchor="w",
        ).pack(side="left")
        tk.Label(
            title_wrap,
            text="选房源 → 填读数 → 预览核对 → 生成账单",
            bg=CARD,
            fg=MUTED,
            font=self.app.font_small,
            anchor="w",
        ).pack(side="left", padx=(12, 0))

        room_box = tk.Frame(top, bg=CARD)
        room_box.pack(side="right")
        tk.Label(
            room_box,
            text="选择在租房源",
            bg=CARD,
            fg=TEXT,
            font=self.app.font_small_bold,
        ).pack(side="left", padx=(0, 8))
        self.room_combo = ttk.Combobox(
            room_box,
            textvariable=self.room_choice_var,
            state="disabled",
            width=28,
        )
        self.room_combo.pack(side="left")
        self.room_combo.bind(
            "<<ComboboxSelected>>", self._on_room_changed
        )

        # 上期底数与收费标准参考条
        info_strip = tk.Frame(
            upper_inner,
            bg=INFO_BG,
            highlightbackground=BORDER,
            highlightthickness=1,
        )
        info_strip.pack(fill="x", pady=(12, 0))
        info_rows = (
            (
                ("last_water", "冷水底数"),
                ("last_hot", "热水底数"),
                ("last_electric", "电表底数"),
                ("last_date", "上次抄表"),
                ("hot_price", "热水单价"),
            ),
            (
                ("water_price", "水费单价"),
                ("electric_price", "电费单价"),
                ("rent", "月租金"),
                ("fixed", "固定杂费"),
            ),
        )
        for row_index, row_specs in enumerate(info_rows):
            if row_index > 0:
                tk.Frame(info_strip, bg=BORDER, height=1).pack(
                    fill="x", padx=10
                )
            info_row = tk.Frame(info_strip, bg=INFO_BG)
            info_row.pack(fill="x", padx=4, pady=2)
            for column in range(len(row_specs)):
                info_row.grid_columnconfigure(
                    column,
                    weight=1,
                    uniform=f"billing_info_{row_index}",
                )
            for column, (key, caption) in enumerate(row_specs):
                self._make_info_cell(info_row, column, key, caption)

        # 输入区：上置标签 + 宽大输入框，老人看字更清楚、输入更从容
        form = tk.Frame(upper_inner, bg=CARD)
        form.pack(fill="x", pady=(12, 0))
        input_rows = (
            (
                ("water", "本次冷水表读数", self.water_var),
                ("hot", "本次热水表读数", self.hot_water_var),
                ("electric", "本次电表读数", self.electric_var),
                ("extra", "其他临时费用（元）", self.extra_fee_var),
            ),
            (
                ("month", "账单月份（YYYY-MM）", self.bill_month_var),
                ("due", "应交日期", self.due_date_var),
                ("rent_start", "租金结算开始日", self.rent_start_var),
                ("rent_end", "租金结算结束日", self.rent_end_var),
            ),
        )
        for row_index, row_specs in enumerate(input_rows):
            form_row = tk.Frame(form, bg=CARD)
            form_row.pack(fill="x", pady=(0, 8 if row_index == 0 else 0))
            for column in range(len(row_specs)):
                form_row.grid_columnconfigure(
                    column,
                    weight=1,
                    uniform=f"billing_input_{row_index}",
                )
            for column, (key, caption, variable) in enumerate(row_specs):
                self.entry_widgets[key] = self._make_input_field(
                    form_row,
                    column,
                    caption,
                    variable,
                    last=(column == len(row_specs) - 1),
                )

        # 汇总预览与出账按钮
        bottom = tk.Frame(upper_inner, bg=CARD)
        bottom.pack(fill="x", pady=(12, 0))
        result_panel = tk.Frame(
            bottom,
            bg=INFO_BG,
            highlightbackground=BORDER,
            highlightthickness=1,
        )
        result_panel.pack(side="left", fill="x", expand=True)
        result_specs = (
            ("rent", "本期房租"),
            ("water_fee", "冷水费"),
            ("hot_fee", "热水费"),
            ("electric_fee", "电费"),
            ("other_fee", "杂费"),
            ("total", "本次合计"),
        )
        for column in range(len(result_specs)):
            result_panel.grid_columnconfigure(
                column,
                weight=(19, 17, 17, 17, 16, 28)[column],
            )
        for column, (key, caption) in enumerate(result_specs):
            self._make_result_cell(
                result_panel, column, key, caption, emphasize=(key == "total")
            )
        tk.Label(
            result_panel,
            textvariable=self.result_meta_var,
            bg=INFO_BG,
            fg=MUTED,
            font=self.app.font_small,
            anchor="w",
            justify="left",
            wraplength=760,
        ).grid(
            row=1,
            column=0,
            columnspan=len(result_specs),
            sticky="ew",
            padx=10,
            pady=(0, 6),
        )

        actions = tk.Frame(bottom, bg=CARD)
        actions.pack(side="right", padx=(14, 0))
        self.preview_btn = ttk.Button(
            actions,
            text="预览计算",
            style="Ghost.TButton",
            command=self.preview_bill,
        )
        self.preview_btn.pack(side="left", padx=(0, 10))
        self.generate_btn = ttk.Button(
            actions,
            text="生成账单",
            style="Primary.TButton",
            command=self.generate_bill,
        )
        self.generate_btn.pack(side="left")

        status_row = tk.Frame(upper_inner, bg=CARD)
        status_row.pack(fill="x", pady=(10, 0))
        self.status_label = tk.Label(
            status_row,
            textvariable=self.status_var,
            bg=CARD,
            fg=MUTED,
            font=self.app.font_small,
            anchor="w",
        )
        self.status_label.pack(side="left", fill="x", expand=True)
        self.backfill_btn = ttk.Button(
            status_row,
            text="补录初始底数",
            style="Ghost.TButton",
            command=self._on_backfill_reading,
        )
        self.manage_readings_btn = ttk.Button(
            status_row,
            text="管理/修正抄表记录",
            style="Ghost.TButton",
            command=self._on_manage_readings,
        )

        # 下半区：账单记录卡片
        lower = tk.Frame(
            self, bg=CARD, highlightbackground=BORDER, highlightthickness=1
        )
        lower.grid(row=1, column=0, sticky="nsew", pady=(12, 0))
        lower_inner = tk.Frame(lower, bg=CARD)
        lower_inner.pack(fill="both", expand=True, padx=18, pady=14)
        lower_inner.columnconfigure(0, weight=1)
        lower_inner.rowconfigure(1, weight=1)

        list_head = tk.Frame(lower_inner, bg=CARD)
        list_head.grid(row=0, column=0, sticky="ew", pady=(0, 10))
        tk.Frame(list_head, bg=PRIMARY, width=4, height=18).pack(
            side="left", padx=(0, 10)
        )
        tk.Label(
            list_head,
            text="账单记录",
            bg=CARD,
            fg=TEXT,
            font=self.app.font_section,
            anchor="w",
        ).pack(side="left")
        tk.Label(
            list_head,
            text="状态筛选",
            bg=CARD,
            fg=MUTED,
            font=self.app.font_small,
        ).pack(side="left", padx=(18, 6))
        self.filter_combo = ttk.Combobox(
            list_head,
            textvariable=self.filter_var,
            values=("全部", "未收", "已收"),
            state="readonly",
            width=7,
        )
        self.filter_combo.pack(side="left")
        self.filter_combo.bind(
            "<<ComboboxSelected>>", self._on_filter_changed
        )

        list_actions = tk.Frame(list_head, bg=CARD)
        list_actions.pack(side="right")
        self.print_bill_btn = ttk.Button(
            list_actions,
            text="打印账单",
            style="Ghost.TButton",
            command=self.print_selected_bill,
        )
        self.print_bill_btn.pack(side="left", padx=(0, 8))
        self.copy_bill_btn = ttk.Button(
            list_actions,
            text="一键复制微信账单",
            style="Ghost.TButton",
            command=self.copy_bill,
        )
        self.copy_bill_btn.pack(side="left", padx=(0, 8))
        self.mark_paid_btn = ttk.Button(
            list_actions,
            text="标记已收",
            style="Success.TButton",
            command=self.mark_bill_paid,
        )
        self.mark_paid_btn.pack(side="left", padx=(0, 8))
        self.delete_bill_btn = ttk.Button(
            list_actions,
            text="删除账单",
            style="Danger.TButton",
            command=self.delete_bill,
        )
        self.delete_bill_btn.pack(side="left")

        table_wrap = tk.Frame(
            lower_inner,
            bg=CARD,
            highlightbackground=BORDER,
            highlightthickness=1,
        )
        table_wrap.grid(row=1, column=0, sticky="nsew")
        table_wrap.rowconfigure(0, weight=1)
        table_wrap.columnconfigure(0, weight=1)

        columns = (
            ("room_no", "房号", 66, "center"),
            ("bill_month", "账单月份", 86, "center"),
            ("rent", "房租", 90, "e"),
            ("water", "冷水费", 80, "e"),
            ("hot", "热水费", 80, "e"),
            ("electric", "电费", 80, "e"),
            ("other", "杂费", 76, "e"),
            ("total", "合计", 104, "e"),
            ("due", "应交日期", 108, "center"),
            ("status", "状态", 68, "center"),
        )
        self.bill_tree = ttk.Treeview(
            table_wrap,
            columns=[item[0] for item in columns],
            show="headings",
            selectmode="browse",
            height=10,
        )
        for key, heading, width, anchor in columns:
            self.bill_tree.heading(key, text=heading, anchor=anchor)
            self.bill_tree.column(
                key,
                width=width,
                minwidth=max(58, int(width * 0.7)),
                anchor=anchor,
                stretch=True,
            )
        self.bill_tree.grid(row=0, column=0, sticky="nsew")
        scrollbar = ttk.Scrollbar(
            table_wrap, orient="vertical", command=self.bill_tree.yview
        )
        scrollbar.grid(row=0, column=1, sticky="ns")
        self.bill_tree.configure(yscrollcommand=scrollbar.set)
        self.bill_tree.tag_configure(
            "unpaid", background=ORANGE_BG, foreground=ORANGE_TEXT
        )
        self.bill_tree.tag_configure(
            "paid", background=CARD, foreground="#3F4854"
        )
        self.bill_tree.tag_configure(
            "paid_alt", background=ZEBRA_BG, foreground="#3F4854"
        )

        self.bill_empty_label = tk.Label(
            table_wrap,
            text="暂无账单记录",
            bg=CARD,
            fg=MUTED,
            font=self.app.font_body,
        )
        self.bill_empty_label.place(relx=0.5, rely=0.5, anchor="center")
        self.bill_empty_label.lift()

        self.bill_tree.bind(
            "<<TreeviewSelect>>", self._on_bill_selection_changed
        )

        footer = tk.Frame(lower_inner, bg=CARD)
        footer.grid(row=2, column=0, sticky="ew", pady=(10, 0))
        tk.Label(
            footer,
            textvariable=self.bill_footer_var,
            bg=CARD,
            fg=MUTED,
            font=self.app.font_small,
            anchor="w",
        ).pack(side="left")
        self.export_all_bills_btn = ttk.Button(
            footer,
            text="导出全部账单(Excel/CSV)",
            style="Ghost.TButton",
            command=self.export_all_bills_csv,
        )
        self.export_all_bills_btn.pack(side="right")
        self.export_bill_ics_btn = ttk.Button(
            footer,
            text="导出该账单日历(.ics)",
            style="Ghost.TButton",
            command=self.export_selected_bill_ics,
        )
        self.export_bill_ics_btn.pack(side="right", padx=(0, 8))
        self.export_bill_ics_btn.state(["disabled"])

    def _make_info_cell(
        self, parent: tk.Misc, column: int, key: str, caption: str
    ) -> None:
        cell = tk.Frame(parent, bg=INFO_BG)
        cell.grid(row=0, column=column, sticky="nsew", padx=8, pady=4)
        tk.Label(
            cell,
            text=caption,
            bg=INFO_BG,
            fg=MUTED,
            font=self.app.font_small,
            anchor="w",
        ).pack(side="left")
        tk.Label(
            cell,
            textvariable=self.info_vars[key],
            bg=INFO_BG,
            fg=TEXT,
            font=self.app.font_body_bold,
            anchor="w",
        ).pack(side="left", padx=(6, 0))

    def _make_input_field(
        self,
        parent: tk.Misc,
        column: int,
        caption: str,
        variable: tk.StringVar,
        last: bool = False,
    ) -> ttk.Entry:
        cell = tk.Frame(parent, bg=CARD)
        cell.grid(
            row=0,
            column=column,
            sticky="ew",
            padx=(0, 0 if last else 12),
        )
        tk.Label(
            cell,
            text=caption,
            bg=CARD,
            fg=TEXT,
            font=self.app.font_small_bold,
            anchor="w",
        ).pack(anchor="w", pady=(0, 4))
        entry = ttk.Entry(cell, textvariable=variable)
        entry.pack(fill="x", expand=True)
        entry.bind("<Return>", lambda _event: self.preview_bill())
        if caption.startswith("账单月份"):
            entry.bind("<KeyRelease>", self._on_bill_month_edited)
            entry.bind("<FocusOut>", self._on_bill_month_edited)
        else:
            entry.bind("<KeyRelease>", self._on_form_edited)
        self.input_entries.append(entry)
        return entry

    def _make_result_cell(
        self,
        parent: tk.Misc,
        column: int,
        key: str,
        caption: str,
        emphasize: bool = False,
    ) -> None:
        bg_color = PRIMARY_LIGHT if emphasize else INFO_BG
        cell = tk.Frame(parent, bg=bg_color)
        cell.grid(row=0, column=column, sticky="nsew", padx=4, pady=4)
        inner = tk.Frame(cell, bg=bg_color)
        inner.pack(fill="both", expand=True, padx=8, pady=4)
        tk.Label(
            inner,
            text=caption,
            bg=bg_color,
            fg=PRIMARY if emphasize else MUTED,
            font=self.app.font_small_bold if emphasize else self.app.font_small,
            anchor="w",
        ).pack(anchor="w")
        tk.Label(
            inner,
            textvariable=self.result_vars[key],
            bg=bg_color,
            fg=PRIMARY if emphasize else TEXT,
            font=self.app.font_total if emphasize else self.app.font_body_bold,
            anchor="w",
        ).pack(anchor="w", pady=(2, 0))

    # -- 数据加载 -----------------------------------------------------------

    def on_tab_activated(self) -> None:
        self.refresh_room_choices()
        self.refresh_bill_list()

    def refresh_room_choices(self) -> None:
        current_id = (
            int(self.current_room["id"]) if self.current_room else None
        )
        try:
            rooms = db.list_rooms(db.ROOM_STATUS_RENTED)
        except Exception as exc:
            self._set_status(f"读取在租房源失败：{exc}", "error")
            self._set_form_enabled(False)
            return

        self.room_by_label.clear()
        labels: list[str] = []
        for room in rooms:
            tenant = (room.get("tenant_name") or "").strip() or "未填租客"
            label = f"{room.get('room_no')} · {tenant}"
            labels.append(label)
            self.room_by_label[label] = room

        self.room_combo.configure(values=labels)
        if not rooms:
            self.room_combo.configure(state="disabled")
            self.room_choice_var.set("")
            self.current_room = None
            self.last_reading = None
            self._last_synced_bill_month = None
            self._locked_pay_day = None
            self._clear_info()
            self._clear_form()
            self._set_form_enabled(False)
            self._reset_preview()
            self._update_reading_buttons(False, False)
            self._set_status(
                "暂无在租房源，请先在【房源管理】中新增在租房源。",
                "warning",
            )
            return

        self.room_combo.configure(state="readonly")
        selected_room = None
        if current_id is not None:
            selected_room = next(
                (room for room in rooms if room["id"] == current_id), None
            )
        if selected_room is None:
            selected_room = rooms[0]
        tenant = (
            selected_room.get("tenant_name") or ""
        ).strip() or "未填租客"
        selected_label = f"{selected_room.get('room_no')} · {tenant}"
        self.room_choice_var.set(selected_label)
        changed = current_id != selected_room["id"]
        self._load_room(selected_room, reset_inputs=changed)

    def _load_room(self, room: dict, reset_inputs: bool) -> None:
        self.current_room = room
        try:
            last = db.get_latest_meter_reading(int(room["id"]))
            utilities = db.get_latest_utility_readings(int(room["id"]))
        except Exception as exc:
            self.last_reading = None
            self._set_form_enabled(False)
            self._update_reading_buttons(False, False)
            self._set_status(f"读取抄表记录失败：{exc}", "error")
            return

        self.last_reading = last
        self._update_info(room, utilities)
        if reset_inputs:
            self.water_var.set("")
            self.electric_var.set("")
            self.hot_water_var.set("")
            self.extra_fee_var.set("0")
            # 换房源时重置同步标记，并锁定本房源交租日号。
            self._last_synced_bill_month = None
            self._locked_pay_day = self._resolve_pay_day(room, lock=True)
            self._sync_due_and_rent_period(room, force=True)
        self._reset_preview()

        # 没有历史底数也允许直接出账；只有没有房源时才禁用。
        self._set_form_enabled(True)
        self._update_reading_buttons(True, last is not None)
        if last is None:
            self._set_status(
                "该房间还没有任何抄表记录；可直接填写本次读数出账，"
                "未填项按 0 计费。也可先用“补录初始底数”录入历史底数。",
                "info",
            )
        else:
            self._set_status("填写本次读数后点击“预览计算”。", "info")

    def _resolve_pay_day(
        self, room: dict | None = None, *, lock: bool = False
    ) -> int:
        """解析交租日号；lock=True 时写入 `_locked_pay_day`。"""
        pay_day = 1
        if room is not None:
            next_pay_text = str(room.get("next_pay_date") or "").strip()
            if ISO_DATE_PATTERN.fullmatch(next_pay_text):
                try:
                    pay_day = dt.date.fromisoformat(next_pay_text).day
                except (ValueError, OverflowError):
                    pay_day = 1
        if lock:
            self._locked_pay_day = pay_day
        return pay_day

    def _pay_day_from_room(self, room: dict | None) -> int:
        """优先使用选房源时锁定的交租日号，避免跨月对齐丢失原日号。"""
        if self._locked_pay_day is not None:
            return self._locked_pay_day
        return self._resolve_pay_day(room, lock=False)

    def _current_bill_month_or_none(self) -> str | None:
        raw = self.bill_month_var.get().strip()
        if not ISO_MONTH_PATTERN.fullmatch(raw):
            return None
        try:
            return dt.datetime.strptime(raw, "%Y-%m").strftime("%Y-%m")
        except (ValueError, OverflowError):
            return None

    def _sync_due_and_rent_period(
        self,
        room: dict | None = None,
        *,
        force: bool = False,
    ) -> bool:
        """按当前账单月份重算应交日与默认租金周期。

        默认仅在月份相对上次同步发生变化时改写，避免 FocusOut 覆盖用户手改。
        """
        bill_month = self._current_bill_month_or_none()
        if bill_month is None:
            return False
        if (
            not force
            and self._last_synced_bill_month == bill_month
        ):
            return False
        room = room if room is not None else self.current_room
        pay_day = self._pay_day_from_room(room)
        try:
            due = db.align_pay_day_to_month(bill_month, pay_day)
            start, end = db.default_rent_period_for_pay_day(
                bill_month, pay_day
            )
        except (ValueError, OverflowError):
            return False
        self.due_date_var.set(due)
        self.rent_start_var.set(start)
        self.rent_end_var.set(end)
        self._last_synced_bill_month = bill_month
        return True

    def _default_rent_period(self, room: dict) -> tuple[str, str]:
        """按账单月份 + 交租日号推算默认结算周期；月份非法时回退旧逻辑。"""
        bill_month = self._current_bill_month_or_none()
        pay_day = self._pay_day_from_room(room)
        if bill_month is not None:
            try:
                return db.default_rent_period_for_pay_day(
                    bill_month, pay_day
                )
            except (ValueError, OverflowError):
                pass
        today = dt.date.today()
        start = today.replace(day=1)
        next_pay_text = str(room.get("next_pay_date") or "").strip()
        if ISO_DATE_PATTERN.fullmatch(next_pay_text):
            try:
                start = dt.date.fromisoformat(next_pay_text)
            except (ValueError, OverflowError):
                start = today.replace(day=1)
        end = default_rent_end_date(start)
        return start.isoformat(), end.isoformat()

    def _update_reading_buttons(
        self, has_room: bool, has_reading: bool
    ) -> None:
        self.backfill_btn.pack_forget()
        self.manage_readings_btn.pack_forget()
        if not has_room:
            return
        if has_reading:
            self.manage_readings_btn.pack(
                side="right", padx=(8, 0)
            )
        else:
            self.backfill_btn.pack(side="right", padx=(8, 0))

    def _on_backfill_reading(self) -> None:
        if self.current_room is None:
            return
        dialog = MeterReadingDialog(self, self.current_room)
        self.wait_window(dialog)
        if not dialog.saved:
            return
        self._refresh_after_reading_change(
            "初始底数已补录，可以开始出账了。"
        )

    def _on_manage_readings(self) -> None:
        if self.current_room is None:
            return
        dialog = MeterHistoryDialog(self, self.current_room)
        self.wait_window(dialog)
        if not dialog.changed:
            return
        self._refresh_after_reading_change(
            "抄表记录已更新，请重新填写本次读数。"
        )

    def _refresh_after_reading_change(self, message: str) -> None:
        if self.current_room is None:
            return
        room_id = int(self.current_room["id"])
        try:
            room = db.get_room(room_id)
            last = db.get_latest_meter_reading(room_id)
            utilities = db.get_latest_utility_readings(room_id)
        except Exception as exc:
            self._set_status(f"读取抄表记录失败：{exc}", "error")
            return
        if room is None:
            self.refresh_room_choices()
            self.refresh_bill_list()
            return
        self.current_room = room
        self.last_reading = last
        self._update_info(room, utilities)
        self.water_var.set("")
        self.electric_var.set("")
        self.hot_water_var.set("")
        self.extra_fee_var.set("0")
        self._reset_preview()
        self._set_form_enabled(True)
        self._update_reading_buttons(True, last is not None)
        if last is None:
            self._set_status(
                "该房间当前没有任何抄表记录；可直接填写本次读数出账，"
                "未填项按 0 计费。",
                "warning",
            )
        else:
            self._set_status(message, "success")

    def _update_info(self, room: dict, utilities: dict[str, Any]) -> None:
        utilities = utilities or {}
        water = utilities.get("water")
        hot_water = utilities.get("hot_water")
        electric = utilities.get("electric")

        def reading_text(item: dict | None) -> str:
            if item is None:
                return "未填(可留空)"
            return qty_text(item.get("reading"))

        self.info_vars["last_water"].set(reading_text(water))
        self.info_vars["last_hot"].set(reading_text(hot_water))
        self.info_vars["last_electric"].set(reading_text(electric))
        dates = [
            str(item.get("record_date") or "")
            for item in (water, hot_water, electric)
            if item is not None
        ]
        dates = [value for value in dates if value]
        self.info_vars["last_date"].set(
            date_text(max(dates)) if dates else "暂无记录"
        )
        self.info_vars["water_price"].set(
            f"{money_text(room.get('water_price'))}/吨"
        )
        self.info_vars["electric_price"].set(
            f"{money_text(room.get('electric_price'))}/度"
        )
        self.info_vars["hot_price"].set(
            f"{money_text(room.get('hot_water_price'))}/吨"
        )
        self.info_vars["rent"].set(money_text(room.get("monthly_rent")))
        self.info_vars["fixed"].set(money_text(room.get("fixed_fee")))

    def _clear_info(self) -> None:
        self.info_vars["last_date"].set("—")
        self.info_vars["last_water"].set("—")
        self.info_vars["last_electric"].set("—")
        self.info_vars["last_hot"].set("—")
        self.info_vars["water_price"].set("—")
        self.info_vars["electric_price"].set("—")
        self.info_vars["hot_price"].set("—")
        self.info_vars["rent"].set("—")
        self.info_vars["fixed"].set("—")

    def _clear_form(self) -> None:
        self.water_var.set("")
        self.electric_var.set("")
        self.hot_water_var.set("")
        self.extra_fee_var.set("0")
        self.rent_start_var.set("")
        self.rent_end_var.set("")

    def _on_room_changed(self, _event: tk.Event | None = None) -> None:
        label = self.room_choice_var.get()
        room = self.room_by_label.get(label)
        if room is None:
            return
        self._load_room(room, reset_inputs=True)

    def _on_form_edited(self, _event: tk.Event | None = None) -> None:
        if self._preview_shown:
            self._reset_preview()
            self._set_status(
                "参数已修改，请重新点击“预览计算”。", "info"
            )

    def _on_bill_month_edited(
        self, _event: tk.Event | None = None
    ) -> None:
        """账单月份变更时同步应交日与租金周期，并清空旧预览。"""
        preview_was_shown = self._preview_shown
        synced = self._sync_due_and_rent_period()
        if preview_was_shown and synced:
            self._reset_preview()
        if synced:
            self._set_status(
                "账单月份已变更，已按该月重算应交日与租金周期；"
                "请核对后重新预览。",
                "info",
            )
        elif preview_was_shown:
            # 月份文本未形成新的有效同步（例如仍在输入中），但仍应提示重预览。
            self._reset_preview()
            self._set_status(
                "参数已修改，请重新点击“预览计算”。", "info"
            )

    def _set_form_enabled(self, enabled: bool) -> None:
        self._calc_enabled = enabled
        state = "normal" if enabled else "disabled"
        for entry in self.input_entries:
            entry.configure(state=state)
        self._sync_calc_buttons()

    def _sync_calc_buttons(self) -> None:
        enabled = self._calc_enabled and not self._saving
        state = ["!disabled"] if enabled else ["disabled"]
        self.preview_btn.state(state)
        self.generate_btn.state(state)

    def _reset_preview(self) -> None:
        for variable in self.result_vars.values():
            variable.set("—")
        self.result_meta_var.set("租金周期：—")
        self._preview_shown = False

    def _set_status(self, message: str, kind: str = "info") -> None:
        colors = {
            "info": MUTED,
            "success": GREEN_TEXT,
            "warning": ORANGE_TEXT,
            "error": RED_TEXT,
        }
        self.status_var.set(message)
        self.status_label.configure(fg=colors.get(kind, MUTED))

    # -- 计算与出账 ---------------------------------------------------------

    def _parse_reading(self, variable: tk.StringVar, label: str) -> float:
        raw = variable.get().strip()
        if not raw:
            raise ValueError(f"请填写{label}。")
        try:
            return db._norm_money(raw, label)
        except ValueError:
            raise ValueError(f"{label}必须是非负数字。") from None

    def _parse_optional_reading(
        self, variable: tk.StringVar, label: str
    ) -> float | None:
        if not variable.get().strip():
            return None
        return self._parse_reading(variable, label)

    def _parse_extra_fee(self) -> float:
        raw = self.extra_fee_var.get().strip()
        if not raw:
            return 0.0
        try:
            return db._norm_money(raw, "其他临时费用")
        except ValueError as exc:
            message = str(exc)
            if "必须是数字" in message:
                raise ValueError("其他临时费用必须是数字。") from None
            raise ValueError("其他临时费用必须是非负数字。") from None

    def _parse_bill_month(self) -> str:
        raw = self.bill_month_var.get().strip()
        if not raw:
            raise ValueError("请填写账单月份（格式 YYYY-MM）。")
        if not ISO_MONTH_PATTERN.fullmatch(raw):
            raise ValueError("账单月份格式应为 YYYY-MM。")
        try:
            parsed = dt.datetime.strptime(raw, "%Y-%m")
        except (ValueError, OverflowError):
            raise ValueError("账单月份格式应为 YYYY-MM。") from None
        return parsed.strftime("%Y-%m")

    def _parse_due_date(self) -> str:
        raw = self.due_date_var.get().strip()
        if not raw:
            raise ValueError("请填写应交日期（格式 YYYY-MM-DD）。")
        if not ISO_DATE_PATTERN.fullmatch(raw):
            raise ValueError("应交日期格式应为 YYYY-MM-DD。")
        try:
            return dt.date.fromisoformat(raw).isoformat()
        except (ValueError, OverflowError):
            raise ValueError("应交日期格式应为 YYYY-MM-DD。") from None

    def _parse_rent_date(
        self, variable: tk.StringVar, label: str
    ) -> str:
        raw = variable.get().strip()
        if not raw:
            raise ValueError(f"请填写{label}（格式 YYYY-MM-DD）。")
        if not ISO_DATE_PATTERN.fullmatch(raw):
            raise ValueError(f"{label}格式应为 YYYY-MM-DD。")
        try:
            return dt.date.fromisoformat(raw).isoformat()
        except (ValueError, OverflowError):
            raise ValueError(f"{label}格式应为 YYYY-MM-DD。") from None

    def _calculate(self) -> dict[str, Any]:
        if self.current_room is None:
            raise ValueError("请先选择在租房源。")

        room_id = int(self.current_room["id"])
        try:
            room = db.get_room(room_id)
            last = db.get_latest_meter_reading(room_id)
            utilities = db.get_latest_utility_readings(room_id)
        except Exception as exc:
            raise RuntimeError(f"读取房间或抄表数据失败：{exc}") from exc

        if room is None:
            raise ValueError("房源不存在，可能已被删除。")
        if room.get("status") != db.ROOM_STATUS_RENTED:
            raise ValueError("该房源已不在租，无法出账。")

        self.current_room = room
        self.last_reading = last
        self._update_info(room, utilities)

        try:
            monthly_rent = db.money_float(
                room.get("monthly_rent") or 0, "monthly_rent"
            )
            water_price = db.money_float(
                room.get("water_price") or 0, "water_price"
            )
            electric_price = db.money_float(
                room.get("electric_price") or 0, "electric_price"
            )
            hot_water_price = db.money_float(
                room.get("hot_water_price") or 0, "hot_water_price"
            )
            fixed_fee = db.money_float(
                room.get("fixed_fee") or 0, "fixed_fee"
            )
        except (TypeError, ValueError, OverflowError):
            raise ValueError(
                "房源费用资料异常，请检查月租金、水/电/热水单价。"
            ) from None

        try:
            current_water = self._parse_optional_reading(
                self.water_var, "本次水表读数"
            )
            current_electric = self._parse_optional_reading(
                self.electric_var, "本次电表读数"
            )
            current_hot = self._parse_optional_reading(
                self.hot_water_var, "本次热水表读数"
            )
        except ValueError as exc:
            raise ValueError(str(exc)) from None

        bill_month = self._parse_bill_month()
        due_date = self._parse_due_date()
        extra_fee = self._parse_extra_fee()
        rent_start = self._parse_rent_date(
            self.rent_start_var, "租金结算开始日"
        )
        rent_end = self._parse_rent_date(
            self.rent_end_var, "租金结算结束日"
        )

        def previous_value(key: str) -> float | None:
            item = utilities.get(key)
            if item is None:
                return None
            value = item.get("reading")
            if value is None:
                return None
            try:
                return db.money_float(value, "上期抄表读数")
            except (TypeError, ValueError, OverflowError):
                raise ValueError(
                    "上期抄表读数异常，请检查该房间的抄表记录。"
                ) from None

        previous_water = previous_value("water")
        previous_hot = previous_value("hot_water")
        previous_electric = previous_value("electric")

        errors: list[str] = []
        first_base_items: list[tuple[str, float]] = []

        def resolve_utility(
            label: str,
            short_label: str,
            previous: float | None,
            current: float | None,
            unit: str,
            price: float,
        ) -> tuple[float | None, float | None, float, float]:
            if previous is None:
                if current is None:
                    return None, None, 0.0, 0.0
                first_base_items.append((short_label, current))
                return None, current, 0.0, 0.0
            if current is None:
                errors.append(
                    f"{label}已有上期底数 {qty_text(previous)}，本次必须填写。"
                )
                return previous, None, 0.0, 0.0
            if current < previous:
                errors.append(
                    f"{label} {qty_text(current)} 不能小于"
                    f"上期底数 {qty_text(previous)}。"
                )
                return previous, current, 0.0, 0.0
            # 用量与费用均走 Decimal：用量先量化到分位精度，再 × 单价四舍五入到分。
            usage = db.money_float(
                db.to_decimal(current, label)
                - db.to_decimal(previous, label),
                f"{label}用量",
            )
            fee = db.calc_utility_fee(usage, price)
            return previous, current, usage, fee

        (
            previous_water_snapshot,
            current_water_snapshot,
            water_usage,
            water_fee,
        ) = resolve_utility(
            "本次水表读数",
            "冷水表",
            previous_water,
            current_water,
            "吨",
            water_price,
        )
        (
            previous_hot_snapshot,
            current_hot_snapshot,
            hot_water_usage,
            hot_water_fee,
        ) = resolve_utility(
            "本次热水表读数",
            "热水表",
            previous_hot,
            current_hot,
            "吨",
            hot_water_price,
        )
        (
            previous_electric_snapshot,
            current_electric_snapshot,
            electric_usage,
            electric_fee,
        ) = resolve_utility(
            "本次电表读数",
            "电表",
            previous_electric,
            current_electric,
            "度",
            electric_price,
        )

        if errors:
            raise ReadingValidationError("\n".join(errors))

        try:
            rent_data = db.calculate_period_rent(
                monthly_rent, rent_start, rent_end
            )
        except ValueError as exc:
            raise ValueError(f"租金结算周期有误：{exc}") from None

        rent_amount = db.money_float(
            rent_data["rent_amount"], "rent_amount"
        )
        other_fee = db.sum_money(
            (fixed_fee, extra_fee), field="other_fee"
        )
        total = db._bill_total(
            rent_amount,
            water_fee,
            electric_fee,
            other_fee,
            hot_water_fee,
        )
        if not all(
            math.isfinite(number)
            for number in (
                rent_amount,
                water_usage,
                water_fee,
                electric_usage,
                electric_fee,
                hot_water_usage,
                hot_water_fee,
                other_fee,
                total,
            )
        ):
            raise ValueError("金额或用量过大，请检查输入。")

        has_any_current = any(
            value is not None
            for value in (
                current_water_snapshot,
                current_hot_snapshot,
                current_electric_snapshot,
            )
        )
        if first_base_items:
            first_base_detail = "、".join(
                f"{label} {qty_text(value)}"
                for label, value in first_base_items
            )
            # 预览阶段尚未写入数据库，措辞必须是“将记录”，避免误导。
            first_base_notice = (
                f"将记录首次底数：{first_base_detail}；"
                "本期按 0 计费，下期开始计费。"
            )
            first_base_saved_notice = (
                f"已记录首次底数：{first_base_detail}；"
                "本期按 0 计费，下期开始计费。"
            )
        else:
            first_base_notice = ""
            first_base_saved_notice = ""

        return {
            "room": room,
            "last": last,
            "utilities": utilities,
            "bill_month": bill_month,
            "due_date": due_date,
            "previous_water": previous_water_snapshot,
            "previous_electric": previous_electric_snapshot,
            "previous_hot": previous_hot_snapshot,
            "current_water": current_water_snapshot,
            "current_electric": current_electric_snapshot,
            "current_hot": current_hot_snapshot,
            "water_usage": water_usage,
            "water_fee": water_fee,
            "electric_usage": electric_usage,
            "electric_fee": electric_fee,
            "hot_water_usage": hot_water_usage,
            "hot_water_fee": hot_water_fee,
            "rent_start_date": rent_start,
            "rent_end_date": rent_end,
            "rent_full_months": int(rent_data["full_months"]),
            "rent_extra_days": int(rent_data["extra_days"]),
            "rent_calc_note": str(rent_data["calc_note"]),
            "monthly_rent": monthly_rent,
            "rent_amount": rent_amount,
            "hot_water_price": hot_water_price,
            "fixed_fee": fixed_fee,
            "extra_fee": extra_fee,
            "other_fee": other_fee,
            "total": total,
            "has_any_current": has_any_current,
            "first_base_items": first_base_items,
            "first_base_notice": first_base_notice,
            "first_base_saved_notice": first_base_saved_notice,
        }

    def _apply_preview(self, data: dict[str, Any]) -> None:
        self.result_vars["rent"].set(money_text(data["rent_amount"]))
        self.result_vars["water_fee"].set(
            money_text(data["water_fee"])
        )
        self.result_vars["hot_fee"].set(
            money_text(data["hot_water_fee"])
        )
        self.result_vars["electric_fee"].set(
            money_text(data["electric_fee"])
        )
        self.result_vars["other_fee"].set(
            money_text(data["other_fee"])
        )
        self.result_vars["total"].set(money_text(data["total"]))
        self.result_vars["water_usage"].set(qty_text(data["water_usage"]))
        self.result_vars["hot_water_usage"].set(
            qty_text(data["hot_water_usage"])
        )
        self.result_vars["electric_usage"].set(
            qty_text(data["electric_usage"])
        )
        self.result_meta_var.set(
            f"租金周期：{data['rent_calc_note']} ｜ "
            f"水 {qty_text(data['water_usage'])} 吨 · "
            f"热水 {qty_text(data['hot_water_usage'])} 吨 · "
            f"电 {qty_text(data['electric_usage'])} 度"
        )
        self._preview_shown = True
        notice = str(data.get("first_base_notice") or "").strip()
        if not data.get("has_any_current"):
            no_reading_note = (
                "本次未填写任何读数，水/电/热水费均按 0 计，"
                "可直接生成账单（不会新增抄表记录）。"
            )
            notice = f"{notice} {no_reading_note}".strip()
        message = (
            f"预览完成：本期房租 {money_text(data['rent_amount'])}，"
            f"热水费 {money_text(data['hot_water_fee'])}，"
            f"本次合计 {money_text(data['total'])}。"
            "确认后点击“生成账单”。"
        )
        if notice:
            message = f"{message} {notice}"
        self._set_status(message, "success")

    def _handle_calculation_error(self, exc: Exception) -> None:
        if isinstance(exc, ReadingValidationError):
            title = "读数校验失败"
        elif isinstance(exc, RuntimeError):
            title = "读取失败"
        else:
            title = "请检查输入"
        self._reset_preview()
        message = str(exc) or "无法完成计算。"
        self._set_status(message, "error")
        messagebox.showerror(title, message, parent=self)

    def preview_bill(self) -> None:
        try:
            data = self._calculate()
        except Exception as exc:
            self._handle_calculation_error(exc)
            return
        self._apply_preview(data)

    def generate_bill(self) -> None:
        if self._saving:
            return
        try:
            data = self._calculate()
        except Exception as exc:
            self._handle_calculation_error(exc)
            return

        room = data["room"]
        room_id = int(room["id"])
        bill_month = data["bill_month"]
        existing = None
        try:
            existing = db.get_bill_by_month(room_id, bill_month)
        except Exception as exc:
            messagebox.showerror(
                "读取账单失败",
                f"检查该月账单时出错：\n{exc}",
                parent=self,
            )
            return
        if existing is not None:
            message = (
                f"房号 {room['room_no']} 的 "
                f"{chinese_month_text(bill_month)}账单已存在"
                f"（合计 {money_text(existing.get('total_amount'))}），"
                "不能重复生成。"
            )
            self._set_status(message, "warning")
            messagebox.showwarning("无法生成账单", message, parent=self)
            return

        self._apply_preview(data)
        self._saving = True
        self._sync_calc_buttons()
        self._set_status("正在保存抄表记录与账单...", "info")

        # 抄表日必须是实际出账日，不能用未来的结算结束日：
        # 否则 get_latest_utility_readings 按日期倒序会把未来底数当成最新，导致后续水电算错。
        # 同日多期靠 id 倒序区分；备注里带上结算结束日便于人工辨认。
        record_date = dt.date.today().isoformat()
        rent_end = str(data.get("rent_end_date") or "").strip()
        meter_notes = (
            f"抄表出账（结算至 {rent_end}）" if rent_end else "抄表出账"
        )
        reading_id: int | None = None
        bill_id: int | None = None
        has_any_current = bool(data["has_any_current"])
        try:
            reading_id, bill_id = db.create_bill_with_optional_reading(
                room_id=room_id,
                bill_month=bill_month,
                rent_amount=data["rent_amount"],
                water_usage=data["water_usage"],
                water_fee=data["water_fee"],
                electric_usage=data["electric_usage"],
                electric_fee=data["electric_fee"],
                hot_water_usage=data["hot_water_usage"],
                hot_water_fee=data["hot_water_fee"],
                other_fee=data["other_fee"],
                total_amount=data["total"],
                due_date=data["due_date"],
                reading_date=record_date if has_any_current else "",
                prev_water_reading=data["previous_water"],
                prev_electric_reading=data["previous_electric"],
                current_water_reading=data["current_water"],
                current_electric_reading=data["current_electric"],
                prev_hot_water_reading=data["previous_hot"],
                current_hot_water_reading=data["current_hot"],
                rent_start_date=data["rent_start_date"],
                rent_end_date=data["rent_end_date"],
                rent_calc_note=data["rent_calc_note"],
                save_meter_reading=has_any_current,
                meter_notes=meter_notes,
            )
        except Exception as exc:
            self._saving = False
            self._sync_calc_buttons()
            self._set_status("生成失败，请查看错误提示。", "error")
            messagebox.showerror(
                "生成账单失败",
                f"保存抄表记录或账单时出错：\n{exc}",
                parent=self,
            )
            return

        self._saving = False
        self._sync_calc_buttons()
        self.filter_var.set("全部")
        self.refresh_bill_list(select_id=bill_id)

        self.water_var.set("")
        self.electric_var.set("")
        self.hot_water_var.set("")
        self.extra_fee_var.set("0")
        self._reset_preview()
        try:
            room_now = db.get_room(room_id)
            last_now = db.get_latest_meter_reading(room_id)
            utilities_now = db.get_latest_utility_readings(room_id)
            if room_now is not None:
                self.current_room = room_now
                self.last_reading = last_now
                self._update_info(room_now, utilities_now)
                self._set_form_enabled(True)
                self._update_reading_buttons(True, last_now is not None)
        except Exception:
            pass

        saved_note = (
            "本次抄表已保存。"
            if reading_id is not None
            else "本次未填写读数，未新增抄表记录，水电费用按 0 计。"
        )
        first_base_notice = str(
            data.get("first_base_saved_notice")
            or data.get("first_base_notice")
            or ""
        ).strip()
        result_message = (
            f"已生成房号 {room['room_no']} 的 "
            f"{chinese_month_text(bill_month)}账单，"
            f"合计 {money_text(data['total'])}；{saved_note}"
        )
        if first_base_notice:
            result_message = f"{result_message} {first_base_notice}"
        self._set_status(result_message, "success")
        self.app.refresh_home()
        self.entry_widgets["water"].focus_set()

    # -- 账单列表与操作 -----------------------------------------------------

    def refresh_bill_list(self, select_id: int | None = None) -> None:
        if select_id is None:
            selection = self.bill_tree.selection()
            if selection:
                try:
                    select_id = int(selection[0])
                except (TypeError, ValueError):
                    select_id = None

        filter_text = self.filter_var.get()
        status = {
            "未收": db.BILL_STATUS_UNPAID,
            "已收": db.BILL_STATUS_PAID,
        }.get(filter_text)

        try:
            bills = db.list_bills(status=status)
        except Exception as exc:
            self.bill_footer_var.set(f"读取账单失败：{exc}")
            return

        children = self.bill_tree.get_children()
        if children:
            self.bill_tree.delete(*children)
        self.bill_status_by_id.clear()

        unpaid_count = 0
        amount_parts: list[Any] = []
        for row_idx, bill in enumerate(bills):
            bill_id = int(bill["id"])
            status_text = str(bill.get("status") or "")
            self.bill_status_by_id[bill_id] = status_text
            if status_text == db.BILL_STATUS_UNPAID:
                unpaid_count += 1
            amount_parts.append(bill.get("total_amount") or 0)
            if status_text == db.BILL_STATUS_UNPAID:
                row_tag = "unpaid"
            else:
                row_tag = "paid_alt" if row_idx % 2 == 1 else "paid"
            self.bill_tree.insert(
                "",
                "end",
                iid=str(bill_id),
                values=(
                    str(bill.get("room_no") or ""),
                    str(bill.get("bill_month") or ""),
                    money_text(bill.get("rent_amount")),
                    money_text(bill.get("water_fee")),
                    money_text(bill.get("hot_water_fee")),
                    money_text(bill.get("electric_fee")),
                    money_text(bill.get("other_fee")),
                    money_text(bill.get("total_amount")),
                    date_text(bill.get("due_date")),
                    status_text,
                ),
                tags=(row_tag,),
            )

        try:
            total_amount = db.sum_money(
                amount_parts, field="total_amount"
            )
        except ValueError:
            total_amount = 0.0

        self.bill_footer_var.set(
            f"当前显示 {len(bills)} 条 · 未收 {unpaid_count} 条 · "
            f"金额合计 {money_text(total_amount)}"
        )

        empty_text = {
            "未收": "当前没有未收账单。",
            "已收": "当前没有已收账单。",
        }.get(filter_text, "暂无账单记录。")
        if bills:
            self.bill_empty_label.place_forget()
        else:
            self.bill_empty_label.configure(text=empty_text)
            self.bill_empty_label.place(
                relx=0.5, rely=0.5, anchor="center"
            )
            self.bill_empty_label.lift()

        if select_id is not None and self.bill_tree.exists(str(select_id)):
            iid = str(select_id)
            self.bill_tree.selection_set(iid)
            self.bill_tree.focus(iid)
            self.bill_tree.see(iid)
        else:
            current_selection = self.bill_tree.selection()
            if current_selection:
                self.bill_tree.selection_remove(*current_selection)
        self._update_bill_buttons()

    def _on_filter_changed(self, _event: tk.Event | None = None) -> None:
        self.refresh_bill_list()

    def _selected_bill_id(self) -> int | None:
        selection = self.bill_tree.selection()
        if not selection:
            return None
        try:
            return int(selection[0])
        except (TypeError, ValueError):
            return None

    def _on_bill_selection_changed(
        self, _event: tk.Event | None = None
    ) -> None:
        self._update_bill_buttons()

    def _update_bill_buttons(self) -> None:
        bill_id = self._selected_bill_id()
        has_selection = bill_id is not None
        copy_state = ["!disabled"] if has_selection else ["disabled"]
        self.copy_bill_btn.state(copy_state)
        self.print_bill_btn.state(copy_state)
        self.delete_bill_btn.state(copy_state)
        self.export_bill_ics_btn.state(copy_state)

        can_mark = (
            has_selection
            and self.bill_status_by_id.get(bill_id)
            == db.BILL_STATUS_UNPAID
        )
        self.mark_paid_btn.state(
            ["!disabled"] if can_mark else ["disabled"]
        )

    def _get_selected_bill_and_room(
        self,
    ) -> tuple[dict | None, dict | None]:
        bill_id = self._selected_bill_id()
        if bill_id is None:
            return None, None
        try:
            bill = db.get_bill(bill_id)
        except Exception as exc:
            messagebox.showerror(
                "读取账单失败", f"无法读取账单：\n{exc}", parent=self
            )
            return None, None
        if bill is None:
            self.refresh_bill_list()
            messagebox.showwarning(
                "账单不存在", "该账单可能已被删除。", parent=self
            )
            return None, None
        try:
            room = db.get_room(int(bill["room_id"]))
        except Exception as exc:
            messagebox.showerror(
                "读取房源失败", f"无法读取房源：\n{exc}", parent=self
            )
            return None, None
        return bill, room

    def _build_wechat_text(self, bill: dict, room: dict) -> str:
        month_cn = chinese_month_text(bill.get("bill_month"))
        tenant = (room.get("tenant_name") or "").strip()
        lines = [
            "【房租账单】",
            f"房号：{room.get('room_no')}    月份：{month_cn}",
        ]
        if tenant:
            lines.append(f"租客：{tenant}")
        lines.append("-" * 24)
        lines.append(f"房租：{money_text(bill.get('rent_amount'))}")

        rent_start = str(bill.get("rent_start_date") or "").strip()
        rent_end = str(bill.get("rent_end_date") or "").strip()
        rent_note = str(bill.get("rent_calc_note") or "").strip()
        if rent_start or rent_end:
            lines.append(
                f"租金结算周期：{rent_start or '未填写'} 至 "
                f"{rent_end or '未填写'}"
            )
        if rent_note:
            lines.append(f"租金计算说明：{rent_note}")

        if bill.get("reading_date"):
            lines.append(f"抄表日期：{bill.get('reading_date')}")

        def utility_lines(
            label: str,
            fee_label: str,
            previous: Any,
            current: Any,
            usage: Any,
            unit: str,
            fee: Any,
        ) -> list[str]:
            if previous is None and current is None:
                return [
                    f"{label}：未抄表（{money_text(fee)}）",
                    f"{fee_label}：{money_text(fee)}",
                ]
            if previous is None:
                return [
                    f"{label}：首次底数 {qty_text(current)}"
                    f"（本期用量 0 {unit}，不计费）",
                    f"{fee_label}：{money_text(fee)}",
                ]
            if current is None:
                return [
                    f"{label}：读数不完整（上期 {qty_text(previous)}，"
                    "本期不计费）",
                    f"{fee_label}：{money_text(fee)}",
                ]
            return [
                f"{label}（上期 → 本期）："
                f"{qty_text(previous)} → {qty_text(current)}"
                f"（用量 {qty_text(usage)} {unit}）",
                f"{fee_label}：{money_text(fee)}",
            ]

        lines.extend(
            utility_lines(
                "冷水表",
                "冷水费",
                bill.get("prev_water_reading"),
                bill.get("current_water_reading"),
                bill.get("water_usage"),
                "吨",
                bill.get("water_fee"),
            )
        )
        lines.extend(
            utility_lines(
                "热水表",
                "热水费",
                bill.get("prev_hot_water_reading"),
                bill.get("current_hot_water_reading"),
                bill.get("hot_water_usage"),
                "吨",
                bill.get("hot_water_fee"),
            )
        )
        lines.extend(
            utility_lines(
                "电表",
                "电费",
                bill.get("prev_electric_reading"),
                bill.get("current_electric_reading"),
                bill.get("electric_usage"),
                "度",
                bill.get("electric_fee"),
            )
        )
        lines.append(f"杂费：{money_text(bill.get('other_fee'))}")
        lines.append("-" * 24)
        lines.append(f"合计：{money_text(bill.get('total_amount'))}")
        lines.append(f"应交日期：{date_text(bill.get('due_date'))}")
        if bill.get("status") == db.BILL_STATUS_PAID:
            paid_date = date_text(bill.get("paid_date"))
            lines.append(
                f"收款状态：已收（实收日期：{paid_date}）"
            )
            lines.append("收款人签章/确认：请收款人签字或盖章确认。")
        else:
            lines.append("收款状态：未收")
        lines.append("请核对，谢谢！")
        return "\n".join(lines)

    def copy_bill(self) -> None:
        bill, room = self._get_selected_bill_and_room()
        if bill is None or room is None:
            return
        text = self._build_wechat_text(bill, room)
        try:
            self.clipboard_clear()
            self.clipboard_append(text)
            self.update_idletasks()
        except tk.TclError as exc:
            messagebox.showerror(
                "复制失败", f"无法写入剪贴板：\n{exc}", parent=self
            )
            return
        self._set_status("微信账单文本已复制到剪贴板。", "success")
        messagebox.showinfo(
            "已复制",
            "微信账单文本已复制到剪贴板。",
            parent=self,
        )

    def print_selected_bill(self) -> None:
        bill, room = self._get_selected_bill_and_room()
        if bill is None:
            return
        payee = simpledialog.askstring(
            "打印账单",
            "请输入收款人姓名（可留空，将显示签章留白）：",
            initialvalue=self._last_payee_name,
            parent=self,
        )
        if payee is None:
            return
        self._last_payee_name = payee.strip()
        try:
            path = exporter.print_bill(
                int(bill["id"]),
                payee_name=self._last_payee_name,
            )
        except ValueError as exc:
            messagebox.showwarning(
                "无法打印账单", str(exc), parent=self
            )
            return
        except Exception as exc:
            messagebox.showerror(
                "打印失败",
                f"生成账单打印单时出错：\n{exc}",
                parent=self,
            )
            return
        self._set_status(
            f"账单打印单已生成：{os.path.basename(path)}，"
            "浏览器正在打开打印预览。",
            "success",
        )

    def export_selected_bill_ics(self) -> None:
        bill_id = self._selected_bill_id()
        if bill_id is None:
            messagebox.showinfo(
                "请选择账单", "请先在账单列表中选择一条账单。", parent=self
            )
            return
        try:
            path = exporter.export_bill_ics(bill_id)
        except ValueError as exc:
            messagebox.showwarning(
                "无法导出日历", str(exc), parent=self
            )
            return
        except Exception as exc:
            messagebox.showerror(
                "导出失败",
                f"生成账单日历文件时出错：\n{exc}",
                parent=self,
            )
            return
        self._set_status("账单日历已导出。", "success")
        self.app.notify_export(path, "账单日历")

    def export_all_bills_csv(self) -> None:
        try:
            path = exporter.export_bills_csv()
        except Exception as exc:
            messagebox.showerror(
                "导出失败",
                f"生成账单 CSV 文件时出错：\n{exc}",
                parent=self,
            )
            return
        self._set_status("全部账单 CSV 已导出。", "success")
        self.app.notify_export(path, "账单 CSV")

    def mark_bill_paid(self) -> None:
        bill, room = self._get_selected_bill_and_room()
        if bill is None:
            return
        bill_id = int(bill["id"])
        if bill.get("status") == db.BILL_STATUS_PAID:
            messagebox.showinfo(
                "已收账单", "该账单已经标记为已收。", parent=self
            )
            return
        if room is None:
            self.refresh_bill_list()
            return

        today = dt.date.today().isoformat()
        try:
            marked = db.mark_bill_paid(bill_id, today)
        except Exception as exc:
            messagebox.showerror(
                "标记失败", f"无法标记账单为已收：\n{exc}", parent=self
            )
            return
        if not marked:
            self.refresh_bill_list()
            messagebox.showwarning(
                "账单不存在", "该账单可能已被删除。", parent=self
            )
            return

        self.refresh_bill_list(select_id=bill_id)
        self._set_status(f"账单已标记为已收（实收日期 {today}）。", "success")
        self.app.refresh_home()

        due_text = (bill.get("due_date") or "").strip()
        existing_next = (room.get("next_pay_date") or "").strip()
        # 红线：补收旧账不得从当前已超前的 next_pay_date 再顺延，否则漏周期。
        if not should_offer_next_pay_advance(due_text, existing_next):
            self._set_status(
                f"账单已标记为已收（实收日期 {today}）。"
                f"下次交租日仍为 {existing_next}"
                f"（本账单应交日 {due_text or '未填'} 不是当前交租锚点，未顺延）。",
                "success",
            )
            return

        base_text = due_text or existing_next or today
        try:
            base_date = dt.date.fromisoformat(base_text)
        except (ValueError, OverflowError):
            base_date = dt.date.today()
        try:
            new_next = add_one_month(base_date).isoformat()
        except ValueError as exc:
            self._set_status(
                "账单已标记为已收，但无法自动顺延下次交租日。",
                "warning",
            )
            messagebox.showwarning(
                "无法顺延交租日",
                f"{exc}\n\n账单已标记为已收，"
                "请到【房源管理】手动修改下次交租日。",
                parent=self,
            )
            return

        if existing_next:
            question = (
                f"账单已标记为已收（实收日期 {today}）。\n\n"
                f"是否将房号 {room.get('room_no')} 的下次交租日从 "
                f"{existing_next} 顺延一个月至 {new_next}？"
            )
        else:
            question = (
                f"账单已标记为已收（实收日期 {today}）。\n\n"
                f"该房源尚未设置下次交租日，是否设置为 {new_next}？"
            )

        if not messagebox.askyesno(
            "顺延下次交租日", question, parent=self
        ):
            return

        try:
            updated = db.update_room(room["id"], next_pay_date=new_next)
        except Exception as exc:
            messagebox.showerror(
                "更新失败",
                f"无法更新下次交租日：\n{exc}",
                parent=self,
            )
            return
        if not updated:
            messagebox.showwarning(
                "房源不存在", "该房源可能已被删除。", parent=self
            )
            return

        self._set_status(
            f"账单已收，下次交租日已更新为 {new_next}。", "success"
        )
        self.app.refresh_rooms()
        self.app.refresh_home()

    def _matching_latest_reading(
        self, bill: dict, room_id: int
    ) -> dict | None:
        """找出与本账单出账快照相符的最新抄表记录。"""
        try:
            latest = db.get_latest_meter_reading(room_id)
        except Exception:
            return None
        if latest is None:
            return None
        bill_date = str(bill.get("reading_date") or "").strip()
        if not bill_date or str(latest.get("record_date") or "") != bill_date:
            return None
        current_fields = (
            ("current_water_reading", "water_reading"),
            ("current_electric_reading", "electric_reading"),
            ("current_hot_water_reading", "hot_water_reading"),
        )
        if all(
            bill.get(bill_field) is None
            for bill_field, _reading_field in current_fields
        ):
            # 本次没有抄表记录（或旧账单无快照），不自动回退抄表记录。
            return None
        for bill_field, reading_field in current_fields:
            bill_value = bill.get(bill_field)
            reading_value = latest.get(reading_field)
            if bill_value is None or reading_value is None:
                if bill_value is not None or reading_value is not None:
                    return None
                continue
            try:
                if abs(float(bill_value) - float(reading_value)) > 1e-6:
                    return None
            except (TypeError, ValueError, OverflowError):
                return None
        return latest

    def delete_bill(self) -> None:
        bill, room = self._get_selected_bill_and_room()
        if bill is None or room is None:
            return
        bill_id = int(bill["id"])
        month_cn = chinese_month_text(bill.get("bill_month"))
        linked_reading = self._matching_latest_reading(
            bill, int(room["id"])
        )
        detail = (
            "如存在对应的最新抄表记录，下一步可选择一并回退删除。"
            if linked_reading is not None
            else "对应的抄表记录会保留。"
        )
        confirmed = messagebox.askyesno(
            "删除账单",
            f"确定删除房号 {room.get('room_no')} 的{month_cn}账单吗？\n\n"
            f"合计：{money_text(bill.get('total_amount'))}\n"
            f"删除后不可恢复，{detail}",
            icon="warning",
            parent=self,
        )
        if not confirmed:
            return
        try:
            deleted = db.delete_bill(bill_id)
        except Exception as exc:
            messagebox.showerror(
                "删除失败", f"删除账单时出错：\n{exc}", parent=self
            )
            return
        if not deleted:
            self.refresh_bill_list()
            messagebox.showwarning(
                "账单不存在", "该账单可能已被删除。", parent=self
            )
            return

        self.refresh_bill_list()
        self.app.refresh_home()
        status_message = "账单已删除。"
        reading_delete_failed = False

        if linked_reading is not None:
            remove_reading = messagebox.askyesno(
                "回退抄表记录",
                "该账单对应最新抄表记录：\n"
                f"抄表日期：{date_text(linked_reading.get('record_date'))}\n"
                f"水表：{qty_text(linked_reading.get('water_reading'))}，"
                f"电表：{qty_text(linked_reading.get('electric_reading'))}，"
                f"热水表：{qty_text(linked_reading.get('hot_water_reading'))}\n\n"
                "是否同时删除这条抄表记录？\n"
                "选择“否”将只删除账单，保留抄表读数。",
                icon="warning",
                parent=self,
            )
            if remove_reading:
                try:
                    removed = db.delete_meter_reading(
                        int(linked_reading["id"])
                    )
                except Exception as exc:
                    reading_delete_failed = True
                    status_message = "账单已删除，但抄表记录删除失败。"
                    messagebox.showwarning(
                        "抄表记录删除失败",
                        f"账单已删除，但抄表记录删除失败：\n{exc}",
                        parent=self,
                    )
                else:
                    if removed:
                        status_message = "账单及对应抄表记录已删除。"
                        if (
                            self.current_room is not None
                            and int(self.current_room["id"])
                            == int(room["id"])
                        ):
                            self._refresh_after_reading_change(
                                status_message
                            )
                            return
                    else:
                        reading_delete_failed = True
                        status_message = "账单已删除，对应抄表记录已不存在。"
                        messagebox.showwarning(
                            "抄表记录不存在",
                            "账单已删除，但该抄表记录已不存在。",
                            parent=self,
                        )
            else:
                status_message = "账单已删除，对应抄表记录已保留。"

        self._set_status(
            status_message,
            "warning" if reading_delete_failed else "success",
        )


class NotifySettingsDialog(tk.Toplevel):
    """手机通知配置弹窗：QQ 邮箱 SMTP + 微信 QQ邮箱提醒。"""

    def __init__(self, app: "RentApp") -> None:
        super().__init__(app)
        self.app = app
        self.family = app.ui_font_family
        self.saved = False
        self._busy = False
        self._closing = False
        self._background_results: queue.Queue[
            tuple[bool, str, str]
        ] = queue.Queue()
        self._config = notifier.load_config()
        self._state = notifier.load_state()

        self.withdraw()
        self.title("手机通知设置")
        self.configure(bg=BG)
        self.resizable(False, True)
        self.transient(app)
        self.protocol("WM_DELETE_WINDOW", self._cancel)

        self.enabled_var = tk.BooleanVar(
            value=bool(self._config.get("enabled"))
        )
        self.send_time_var = tk.StringVar(
            value=str(self._config.get("send_time") or "09:00")
        )
        self.sender_var = tk.StringVar(
            value=str(self._config.get("sender_email") or "")
        )
        self.auth_var = tk.StringVar(
            value=str(self._config.get("auth_code") or "")
        )
        self.receiver_var = tk.StringVar(
            value=str(self._config.get("receiver_email") or "")
        )
        self.pay_days_var = tk.StringVar(
            value=str(self._config.get("pay_days", 7))
        )
        self.contract_days_var = tk.StringVar(
            value=str(self._config.get("contract_days", 30))
        )
        self.skip_empty_var = tk.BooleanVar(
            value=bool(self._config.get("skip_if_empty", True))
        )
        self.show_auth_var = tk.BooleanVar(value=False)
        self.status_var = tk.StringVar(value=self._initial_state_text())

        self._build_ui()
        self._center_over_parent()
        self.deiconify()
        try:
            self.grab_set()
        except tk.TclError:
            pass
        self.after(80, self._focus_first_field)

    def _build_ui(self) -> None:
        header = tk.Frame(self, bg=BG)
        header.pack(fill="x", padx=22, pady=(18, 10))
        self._header = header
        tk.Label(
            header,
            text="手机通知设置",
            bg=BG,
            fg=TEXT,
            font=(self.family, 16, "bold"),
            anchor="w",
        ).pack(anchor="w")
        tk.Label(
            header,
            text="通过 QQ 邮箱发送，微信“QQ邮箱提醒”接收；软件需保持运行。",
            bg=BG,
            fg=MUTED,
            font=(self.family, 9),
            anchor="w",
        ).pack(anchor="w", pady=(4, 0))

        # 底部按钮固定，不参与内容滚动，保证小屏上始终可见。
        footer = tk.Frame(self, bg=BG)
        footer.pack(side="bottom", fill="x", padx=22, pady=(12, 16))
        self._footer = footer
        self.test_btn = ttk.Button(
            footer,
            text="发送测试通知",
            style="Ghost.TButton",
            command=self._start_test,
        )
        self.test_btn.pack(side="left")
        self.check_btn = ttk.Button(
            footer,
            text="立即检查并推送一次",
            style="Ghost.TButton",
            command=self._start_check,
        )
        self.check_btn.pack(side="left", padx=(8, 0))
        self.cancel_btn = ttk.Button(
            footer,
            text="取消",
            style="Ghost.TButton",
            command=self._cancel,
        )
        self.cancel_btn.pack(side="right")
        self.save_btn = ttk.Button(
            footer,
            text="保存设置",
            style="Primary.TButton",
            command=self._save,
        )
        self.save_btn.pack(side="right", padx=(0, 8))

        body = tk.Frame(self, bg=BG)
        body.pack(fill="both", expand=True)
        canvas = tk.Canvas(
            body,
            bg=BG,
            highlightthickness=0,
            bd=0,
        )
        scrollbar = ttk.Scrollbar(
            body,
            orient="vertical",
            command=canvas.yview,
        )
        canvas.configure(yscrollcommand=scrollbar.set)
        scrollbar.pack(side="right", fill="y")
        canvas.pack(side="left", fill="both", expand=True)
        self._body_canvas = canvas
        inner = tk.Frame(canvas, bg=BG)
        self._body_inner = inner
        window_id = canvas.create_window((0, 0), window=inner, anchor="nw")

        def update_scroll_region(_event: tk.Event | None = None) -> None:
            try:
                canvas.configure(scrollregion=canvas.bbox("all"))
            except tk.TclError:
                pass

        def resize_inner_width(event: tk.Event) -> None:
            try:
                canvas.itemconfigure(window_id, width=event.width)
            except tk.TclError:
                pass

        inner.bind("<Configure>", update_scroll_region)
        canvas.bind("<Configure>", resize_inner_width)
        canvas.bind("<MouseWheel>", self._on_body_mousewheel)
        inner.bind("<MouseWheel>", self._on_body_mousewheel)

        card = tk.Frame(
            inner,
            bg=CARD,
            highlightbackground=BORDER,
            highlightthickness=1,
        )
        card.pack(fill="x", padx=22, pady=(0, 10))
        card.columnconfigure(1, weight=1)

        self._check_row(
            card, 0, "启用每日自动手机通知", self.enabled_var
        )

        row = 1
        time_entry = self._field_row(
            card, row, "每日推送时间", self.send_time_var, "例如 09:00"
        )
        time_entry.configure(width=12)
        row += 1
        self._field_row(
            card,
            row,
            "发件 QQ 邮箱",
            self.sender_var,
            "例如 12345678@qq.com",
        )
        row += 1
        self._auth_row(card, row)
        row += 1
        self._field_row(
            card,
            row,
            "收件邮箱",
            self.receiver_var,
            "留空则发给发件邮箱自己",
        )
        row += 1
        pay_entry = self._field_row(
            card, row, "交租提前提醒", self.pay_days_var, "天"
        )
        pay_entry.configure(width=8)
        row += 1
        contract_entry = self._field_row(
            card, row, "合同提前提醒", self.contract_days_var, "天"
        )
        contract_entry.configure(width=8)
        row += 1
        self._check_row(
            card, row, "无待办时不发送", self.skip_empty_var
        )

        guide = tk.Frame(inner, bg=BG)
        guide.pack(fill="x", padx=22)
        tk.Label(
            guide,
            text=(
                "配置指引：\n"
                "1. QQ 邮箱网页版 → 设置 → 账户 → 开启 POP3/SMTP 服务，"
                "生成“授权码”（不是 QQ 登录密码）。\n"
                "2. 微信 → 设置 → 通用 → 辅助功能 → QQ邮箱提醒 → 开启，"
                "并允许通知。\n"
                "3. 先点“发送测试通知”确认能收到，再点“保存设置”。"
            ),
            bg=BG,
            fg=MUTED,
            font=(self.family, 9),
            justify="left",
            anchor="w",
            wraplength=700,
        ).pack(fill="x")

        status = tk.Frame(inner, bg=INFO_BG)
        status.pack(fill="x", padx=22, pady=(10, 10))
        tk.Label(
            status,
            textvariable=self.status_var,
            bg=INFO_BG,
            fg=MUTED,
            font=(self.family, 9),
            anchor="w",
            justify="left",
            wraplength=700,
            padx=10,
            pady=6,
        ).pack(fill="x")

        self.bind("<Escape>", lambda _event: self._cancel())

    def _on_body_mousewheel(self, event: tk.Event) -> None:
        delta = _normalize_mousewheel_delta(event)
        if not delta:
            return
        try:
            self._body_canvas.yview_scroll(delta, "units")
        except tk.TclError:
            pass

    def _check_row(
        self,
        parent: tk.Misc,
        row: int,
        text: str,
        variable: tk.BooleanVar,
    ) -> None:
        base_pt = (
            11
            + _platform_pt_offset()
            + getattr(self.app, "font_scale_offset", 0)
        )
        tk.Checkbutton(
            parent,
            text=text,
            variable=variable,
            bg=CARD,
            activebackground=CARD,
            fg=TEXT,
            activeforeground=TEXT,
            selectcolor=CARD,
            font=(self.family, base_pt, "bold"),
            anchor="w",
            padx=0,
            pady=2,
        ).grid(
            row=row,
            column=0,
            columnspan=2,
            sticky="w",
            padx=18,
            pady=(14 if row == 0 else 6, 6),
        )

    def _field_row(
        self,
        parent: tk.Misc,
        row: int,
        label: str,
        variable: tk.StringVar,
        hint: str = "",
    ) -> ttk.Entry:
        base_pt = (
            11
            + _platform_pt_offset()
            + getattr(self.app, "font_scale_offset", 0)
        )
        tk.Label(
            parent,
            text=label,
            bg=CARD,
            fg=TEXT,
            font=(self.family, base_pt),
            anchor="w",
        ).grid(
            row=row,
            column=0,
            sticky="w",
            padx=(18, 12),
            pady=6,
        )
        control = tk.Frame(parent, bg=CARD)
        control.grid(row=row, column=1, sticky="ew", padx=(0, 18), pady=6)
        entry = ttk.Entry(control, textvariable=variable, width=32)
        entry.pack(side="left", fill="x", expand=True)
        if hint:
            tk.Label(
                control,
                text=hint,
                bg=CARD,
                fg=MUTED,
                font=(self.family, max(9, base_pt - 1)),
                anchor="w",
            ).pack(side="left", padx=(8, 0))
        return entry

    def _auth_row(self, parent: tk.Misc, row: int) -> ttk.Entry:
        base_pt = (
            11
            + _platform_pt_offset()
            + getattr(self.app, "font_scale_offset", 0)
        )
        tk.Label(
            parent,
            text="SMTP 授权码",
            bg=CARD,
            fg=TEXT,
            font=(self.family, base_pt),
            anchor="w",
        ).grid(
            row=row,
            column=0,
            sticky="w",
            padx=(18, 12),
            pady=6,
        )
        control = tk.Frame(parent, bg=CARD)
        control.grid(row=row, column=1, sticky="ew", padx=(0, 18), pady=6)
        entry = ttk.Entry(
            control,
            textvariable=self.auth_var,
            width=28,
            show="*",
        )
        entry.pack(side="left", fill="x", expand=True)
        self.auth_entry = entry
        tk.Checkbutton(
            control,
            text="显示",
            variable=self.show_auth_var,
            command=self._toggle_auth_visible,
            bg=CARD,
            activebackground=CARD,
            fg=MUTED,
            activeforeground=TEXT,
            selectcolor=CARD,
            font=(self.family, max(9, base_pt - 1)),
            padx=0,
        ).pack(side="left", padx=(8, 0))
        return entry

    def _toggle_auth_visible(self) -> None:
        self.auth_entry.configure(
            show="" if self.show_auth_var.get() else "*"
        )

    def _initial_state_text(self) -> str:
        last_time = str(self._state.get("last_attempt_time") or "").strip()
        result = str(self._state.get("last_result") or "").strip()
        if last_time:
            return f"上次自动检查：{last_time}" + (
                f" · {result}" if result else ""
            )
        return "尚未自动发送过；软件需保持运行才能定时检查。"

    def _center_over_parent(self) -> None:
        self.update_idletasks()
        width = max(700, min(760, self.winfo_screenwidth() - 40))
        header_height = self._header.winfo_reqheight()
        footer_height = self._footer.winfo_reqheight()
        content_height = self._body_inner.winfo_reqheight()
        desired_height = header_height + footer_height + content_height + 80
        available_height = self.winfo_screenheight() - 80
        # 小屏/高 DPI 时不再强行保持 640 高度；中间内容可滚动，
        # 底部按钮始终固定在窗口底部。
        height = min(desired_height, max(280, available_height))
        height = max(280, height)
        x = self.app.winfo_rootx() + max(
            0, (self.app.winfo_width() - width) // 2
        )
        y = self.app.winfo_rooty() + max(
            0, (self.app.winfo_height() - height) // 2
        )
        self.geometry(f"{width}x{height}+{x}+{y}")
        try:
            self._body_canvas.yview_moveto(0)
        except tk.TclError:
            pass

    def _focus_first_field(self) -> None:
        if self.winfo_exists():
            try:
                self.focus_set()
            except tk.TclError:
                pass

    def _collect_config(self, require_credentials: bool) -> dict[str, Any]:
        send_time = self.send_time_var.get().strip()
        if not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", send_time):
            raise ValueError("每日推送时间格式应为 HH:MM，例如 09:00。")
        try:
            pay_days = int(self.pay_days_var.get().strip())
            contract_days = int(self.contract_days_var.get().strip())
        except (TypeError, ValueError, OverflowError):
            raise ValueError("交租/合同提前提醒天数必须是整数。") from None
        if pay_days < 0 or contract_days < 0:
            raise ValueError("提前提醒天数不能为负数。")

        config = dict(self._config)
        config.update(
            {
                "enabled": bool(self.enabled_var.get()),
                "sender_email": self.sender_var.get().strip(),
                "auth_code": self.auth_var.get().strip(),
                "receiver_email": self.receiver_var.get().strip(),
                "send_time": send_time,
                "pay_days": pay_days,
                "contract_days": contract_days,
                "skip_if_empty": bool(self.skip_empty_var.get()),
            }
        )
        try:
            return notifier.validate_config(
                config, require_credentials=require_credentials
            )
        except notifier.NotificationError as exc:
            raise ValueError(str(exc)) from None

    def _save(self) -> None:
        if self._busy:
            return
        try:
            config = self._collect_config(
                require_credentials=bool(self.enabled_var.get())
            )
            notifier.save_config(config)
        except ValueError as exc:
            messagebox.showwarning("请检查设置", str(exc), parent=self)
            return
        except Exception as exc:
            messagebox.showerror(
                "保存失败",
                f"通知配置无法保存：\n{exc}",
                parent=self,
            )
            return
        self.saved = True
        self._update_app_status()
        self._close()

    def _start_test(self) -> None:
        if self._busy:
            return
        try:
            config = self._collect_config(require_credentials=True)
        except ValueError as exc:
            messagebox.showwarning("请检查设置", str(exc), parent=self)
            return
        self._start_background(
            lambda: notifier.send_test_notification(config),
            "测试通知已发送",
            "正在发送测试邮件，请稍候...",
        )

    def _start_check(self) -> None:
        if self._busy:
            return
        if not bool(self.enabled_var.get()):
            messagebox.showwarning(
                "请先启用",
                "请先勾选“启用每日自动手机通知”并保存，再执行立即检查。",
                parent=self,
            )
            return
        try:
            config = self._collect_config(require_credentials=True)
            notifier.save_config(config)
        except ValueError as exc:
            messagebox.showwarning("请检查设置", str(exc), parent=self)
            return
        except Exception as exc:
            messagebox.showerror(
                "保存失败",
                f"通知配置无法保存：\n{exc}",
                parent=self,
            )
            return

        def run_check() -> str:
            ok, message = notifier.run_scheduled_check(force=True)
            if not ok:
                raise notifier.NotificationError(message)
            return message

        self._start_background(
            run_check,
            "检查完成",
            "正在检查待办并尝试推送，请稍候...",
        )

    def _start_background(
        self,
        action: Callable[[], str],
        success_title: str,
        busy_message: str,
    ) -> None:
        self._busy = True
        self._set_busy_controls(True)
        self.status_var.set(busy_message)

        def worker() -> None:
            try:
                message = action()
            except Exception as exc:
                ok = False
                message = str(exc) or "操作失败。"
            else:
                ok = True
                message = str(message or "操作完成。")
            # 后台线程不直接触碰 Tk；结果交给主线程的轮询回调处理。
            self._background_results.put((ok, message, success_title))

        threading.Thread(target=worker, daemon=True).start()
        try:
            self.after(120, self._poll_background_results)
        except tk.TclError:
            pass

    def _poll_background_results(self) -> None:
        if self._closing or not self._alive():
            return
        try:
            ok, message, title = self._background_results.get_nowait()
        except queue.Empty:
            if self._busy:
                try:
                    self.after(120, self._poll_background_results)
                except tk.TclError:
                    pass
            return
        self._finish_background(ok, message, title)

    def _finish_background(
        self, ok: bool, message: str, success_title: str
    ) -> None:
        if self._closing or not self._alive():
            return
        self._busy = False
        self._set_busy_controls(False)
        self.status_var.set(message)
        self._update_app_status()
        if ok:
            messagebox.showinfo(success_title, message, parent=self)
        else:
            messagebox.showerror("操作失败", message, parent=self)

    def _set_busy_controls(self, busy: bool) -> None:
        state = ["disabled"] if busy else ["!disabled"]
        for button in (
            self.test_btn,
            self.check_btn,
            self.save_btn,
            self.cancel_btn,
        ):
            try:
                button.state(state)
            except tk.TclError:
                pass

    def _update_app_status(self) -> None:
        try:
            self.app._notify_config = notifier.load_config()
            self.app._notify_runtime_note = ""
            self.app._update_home_subtitle()
        except Exception:
            pass

    def _alive(self) -> bool:
        try:
            return bool(self.winfo_exists())
        except tk.TclError:
            return False

    def _cancel(self) -> None:
        self._closing = True
        self._close()

    def _close(self) -> None:
        self._closing = True
        try:
            self.grab_release()
        except tk.TclError:
            pass
        self.destroy()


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

        self._pages: dict[str, tk.Widget] = {
            "home": self.home_tab,
            "rooms": self.rooms_tab,
            "billing": self.billing_page,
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
                "包含逾期账单、近期交租与合同到期",
                RED,
                None,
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
            title="未收账单（逾期/7天内）",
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
            empty_text="✓ 没有逾期或即将到期的未收账单。",
            on_open=self.open_room_from_warning,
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
            title="7 天内或已逾期交租",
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
            empty_text="✓ 暂无近期交租提醒。",
            on_open=self.open_room_from_warning,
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
            text="小贴士：双击任意预警行，即可直接跳转到该房源查看或修改；按 F5 可随时刷新。",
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
        self.delete_room_btn = ttk.Button(
            actions,
            text="删除房源",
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
            text="导出合同/交租日历(.ics)",
            style="Ghost.TButton",
            command=self._on_export_room_ics,
        )
        self.export_room_btn.pack(side="right")
        self.export_room_btn.state(["disabled"])
        tk.Label(
            footer,
            text="双击房源行即可编辑 · Delete 删除",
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

        overdue = warnings.get("overdue_bills", [])
        due_soon = warnings.get("due_soon_bills", [])
        upcoming = warnings.get("upcoming_pay_rooms", [])
        expiring = warnings.get("expiring_contracts", [])
        unpaid_reminders = list(overdue) + list(due_soon)

        self.warning_sections["overdue"].update_rows(
            unpaid_reminders, self._build_overdue_row
        )
        self.warning_sections["upcoming"].update_rows(
            upcoming, self._build_upcoming_row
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

        pending = (
            len(overdue) + len(due_soon) + len(upcoming) + len(expiring)
        )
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
            money_text(row.get("total_amount")),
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

    def _on_edit_room(self) -> None:
        room_id = self._selected_room_id()
        if room_id is None:
            messagebox.showinfo(
                "请选择房源", "请先在列表中选择一套房源。", parent=self
            )
            return
        self._open_room_dialog(room_id)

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
        confirmed = messagebox.askyesno(
            "确认删除房源",
            f"确定要删除房源 {label} 吗？\n\n"
            "该房源的抄表记录和账单也会一并删除，操作不可撤销。",
            icon="warning",
            parent=self,
        )
        if not confirmed:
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

    def open_room_from_warning(self, room_id: int) -> None:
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


# ---------------------------------------------------------------------------
# 入口
# ---------------------------------------------------------------------------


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
        # 单实例锁：避免双开同时改同一 rent.db；崩溃后 OS 会释放锁，不会永久锁死。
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
            db.init_db()
        except db.SchemaTooNewError as exc:
            _startup_error("数据库版本过新", str(exc))
            return 1
        except db.DatabaseIntegrityError as exc:
            _startup_error("数据库可能已损坏", str(exc))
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
