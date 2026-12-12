"""出账 / 收款 / 账单列表页。"""

from __future__ import annotations

import datetime as dt
import math
import os
import tkinter as tk
from tkinter import messagebox, simpledialog, ttk
from typing import TYPE_CHECKING, Any

import database as db
import exporter

from rentmgr.ui.dialogs.meter import MeterReadingDialog
from rentmgr.ui.dialogs.meter_history import MeterHistoryDialog
from rentmgr.ui.formatters import (
    ReadingValidationError,
    add_months,
    add_one_month,
    chinese_month_text,
    date_text,
    default_rent_end_date,
    money_text,
    qty_text,
    should_offer_next_pay_advance,
)
from rentmgr.domain.norms import parse_user_date, parse_user_month
from rentmgr.ui.theme import (
    BORDER,
    CARD,
    GREEN_TEXT,
    INFO_BG,
    ISO_DATE_PATTERN,
    ISO_MONTH_PATTERN,
    MUTED,
    ORANGE_BG,
    ORANGE_TEXT,
    PRIMARY,
    PRIMARY_LIGHT,
    RED_TEXT,
    TEXT,
    ZEBRA_BG,
)

if TYPE_CHECKING:
    from rentmgr.ui.app import RentApp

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
        try:
            self._last_payee_name = str(db.load_receipt_prefs().get("payee_name") or "")
        except Exception:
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
        self.extra_fee_note_var = tk.StringVar()
        self.filter_var = tk.StringVar(value="全部")
        self.bill_search_var = tk.StringVar()
        self.bill_month_filter_var = tk.StringVar()
        self.only_current_room_var = tk.BooleanVar(value=False)
        self._bill_filter_status = "全部"
        self._generated_bill_id: int | None = None
        self._live_after_id: str | None = None
        self.replace_vars = {
            "water": tk.BooleanVar(value=False),
            "hot": tk.BooleanVar(value=False),
            "electric": tk.BooleanVar(value=False),
        }
        self.replace_old_vars = {
            "water": tk.StringVar(),
            "hot": tk.StringVar(),
            "electric": tk.StringVar(),
        }
        self.replace_new_vars = {
            "water": tk.StringVar(),
            "hot": tk.StringVar(),
            "electric": tk.StringVar(),
        }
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
            text="选房源 → 填读数，金额会马上算出来 → 核对后生成账单",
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

        summary = tk.Frame(upper_inner, bg=INFO_BG)
        summary.pack(fill="x", pady=(10, 0))
        for column, (key, caption) in enumerate(
            (
                ("last_date", "上次抄表"),
                ("rent", "月租金"),
                ("fixed", "固定杂费"),
            )
        ):
            summary.grid_columnconfigure(column, weight=1)
            self._make_info_cell(summary, column, key, caption)

        form = tk.Frame(upper_inner, bg=CARD)
        form.pack(fill="x", pady=(10, 0))
        headers = ("项目", "上期读数", "单价", "本次读数")
        for column, text in enumerate(headers):
            form.grid_columnconfigure(column, weight=1 if column == 3 else 0)
            tk.Label(
                form,
                text=text,
                bg=CARD,
                fg=MUTED,
                font=self.app.font_small_bold,
                anchor="w",
            ).grid(row=0, column=column, sticky="w", padx=(0, 12), pady=(0, 4))
        meter_rows = (
            ("冷水", "last_water", "water_price", "water", self.water_var),
            ("热水", "last_hot", "hot_price", "hot", self.hot_water_var),
            ("电表", "last_electric", "electric_price", "electric", self.electric_var),
        )
        for row_index, (name, last_key, price_key, entry_key, variable) in enumerate(
            meter_rows, start=1
        ):
            tk.Label(
                form, text=name, bg=CARD, fg=TEXT, font=self.app.font_body_bold, anchor="w"
            ).grid(row=row_index, column=0, sticky="w", padx=(0, 12), pady=3)
            tk.Label(
                form,
                textvariable=self.info_vars[last_key],
                bg=CARD,
                fg=TEXT,
                font=self.app.font_body,
                anchor="w",
            ).grid(row=row_index, column=1, sticky="w", padx=(0, 12))
            tk.Label(
                form,
                textvariable=self.info_vars[price_key],
                bg=CARD,
                fg=TEXT,
                font=self.app.font_body,
                anchor="w",
            ).grid(row=row_index, column=2, sticky="w", padx=(0, 12))
            entry = ttk.Entry(form, textvariable=variable, width=16)
            entry.grid(row=row_index, column=3, sticky="ew", pady=3)
            entry.bind("<Return>", lambda _event: self.preview_bill())
            entry.bind("<KeyRelease>", self._on_form_edited)
            self.entry_widgets[entry_key] = entry
            self.input_entries.append(entry)

        replace_row = tk.Frame(form, bg=CARD)
        replace_row.grid(row=4, column=0, columnspan=4, sticky="ew", pady=(4, 0))
        for key, title in (("water", "冷水"), ("hot", "热水"), ("electric", "电表")):
            box = tk.Frame(replace_row, bg=CARD)
            box.pack(side="left", padx=(0, 12))
            tk.Checkbutton(
                box,
                text=f"{title}这次换表了",
                variable=self.replace_vars[key],
                command=self._schedule_live_calc,
                bg=CARD,
                fg=TEXT,
                activebackground=CARD,
                font=self.app.font_small,
            ).pack(anchor="w")
            tk.Label(box, text="旧表最后读数", bg=CARD, fg=MUTED, font=self.app.font_small).pack(anchor="w")
            old_entry = ttk.Entry(box, textvariable=self.replace_old_vars[key], width=12)
            old_entry.pack(anchor="w")
            old_entry.bind("<KeyRelease>", self._on_form_edited)
            tk.Label(box, text="新表起始读数", bg=CARD, fg=MUTED, font=self.app.font_small).pack(anchor="w")
            new_entry = ttk.Entry(box, textvariable=self.replace_new_vars[key], width=12)
            new_entry.pack(anchor="w")
            new_entry.bind("<KeyRelease>", self._on_form_edited)
            self.input_entries.extend((old_entry, new_entry))

        date_row = tk.Frame(form, bg=CARD)
        date_row.grid(row=5, column=0, columnspan=4, sticky="ew", pady=(8, 0))
        for column in range(5):
            date_row.grid_columnconfigure(column, weight=1, uniform="billing_dates")
        self.entry_widgets["extra"] = self._make_input_field(
            date_row, 0, "其他临时费用（元）", self.extra_fee_var
        )
        note_row = tk.Frame(form, bg=CARD)
        note_row.grid(row=6, column=0, columnspan=4, sticky="ew", pady=(6, 0))
        tk.Label(
            note_row, text="杂费说明", bg=CARD, fg=MUTED, font=self.app.font_small
        ).pack(side="left")
        ttk.Entry(note_row, textvariable=self.extra_fee_note_var).pack(
            side="left", fill="x", expand=True, padx=(8, 0)
        )
        self.entry_widgets["month"] = self._make_input_field(
            date_row, 1, "账单月份", self.bill_month_var
        )
        month_nav = tk.Frame(date_row, bg=CARD)
        month_nav.grid(row=1, column=1, sticky="w", pady=(2, 0))
        ttk.Button(
            month_nav,
            text="上个月",
            style="Ghost.TButton",
            command=lambda: self._shift_bill_month(-1),
        ).pack(side="left")
        ttk.Button(
            month_nav,
            text="下个月",
            style="Ghost.TButton",
            command=lambda: self._shift_bill_month(1),
        ).pack(side="left", padx=(6, 0))
        self.entry_widgets["due"] = self._make_input_field(
            date_row, 2, "应交日期", self.due_date_var
        )
        self.entry_widgets["rent_start"] = self._make_input_field(
            date_row, 3, "租金开始日", self.rent_start_var
        )
        self.entry_widgets["rent_end"] = self._make_input_field(
            date_row, 4, "租金结束日", self.rent_end_var, last=True
        )
        tk.Label(
            form,
            text="日期可写成 2026-1-2、2026/1/2 或 2026.1.2，保存时会整理成标准日期。",
            bg=CARD,
            fg=MUTED,
            font=self.app.font_small,
            anchor="w",
        ).grid(row=6, column=0, columnspan=4, sticky="w", pady=(6, 0))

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
            text="重新计算",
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

        self.result_card = tk.Frame(
            upper_inner,
            bg=INFO_BG,
            highlightbackground=BORDER,
            highlightthickness=1,
        )
        self.result_card_var = tk.StringVar(value="")
        tk.Label(
            self.result_card,
            textvariable=self.result_card_var,
            bg=INFO_BG,
            fg=TEXT,
            font=self.app.font_body_bold,
            anchor="w",
            justify="left",
        ).pack(side="left", fill="x", expand=True, padx=10, pady=8)
        self.result_copy_btn = ttk.Button(
            self.result_card,
            text="复制微信账单",
            style="Ghost.TButton",
            command=self.copy_generated_bill,
        )
        self.result_copy_btn.pack(side="left", padx=(0, 8), pady=6)
        self.result_print_btn = ttk.Button(
            self.result_card,
            text="打印收据",
            style="Ghost.TButton",
            command=self.print_generated_bill,
        )
        self.result_print_btn.pack(side="left", padx=(0, 8), pady=6)
        self.result_next_btn = ttk.Button(
            self.result_card,
            text="继续下一间",
            style="Primary.TButton",
            command=self.focus_next_room,
        )
        self.result_next_btn.pack(side="left", padx=(0, 10), pady=6)
        self.result_card.pack_forget()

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
        self._bill_filter_btns: dict[str, tk.Label] = {}
        for status_val in ("全部", "未收", "部分收", "已收"):
            pill = tk.Label(
                list_head,
                text=status_val,
                bg=CARD,
                fg=TEXT,
                font=self.app.font_small_bold,
                padx=12,
                pady=4,
                cursor="hand2",
                highlightbackground=BORDER,
                highlightthickness=1,
            )
            pill.pack(side="left", padx=(12 if status_val == "全部" else 0, 6))
            pill.bind("<Button-1>", lambda _e, s=status_val: self._set_bill_filter(s))
            self._bill_filter_btns[status_val] = pill
        self._refresh_bill_filter_pills()
        tk.Checkbutton(
            list_head,
            text="只看当前房源",
            variable=self.only_current_room_var,
            command=self.refresh_bill_list,
            bg=CARD,
            fg=TEXT,
            activebackground=CARD,
            font=self.app.font_small,
        ).pack(side="left", padx=(8, 0))
        ttk.Entry(list_head, textvariable=self.bill_month_filter_var, width=9).pack(
            side="left", padx=(10, 0)
        )
        tk.Label(
            list_head, text="月份", bg=CARD, fg=MUTED, font=self.app.font_small
        ).pack(side="left", padx=(4, 0))
        ttk.Entry(list_head, textvariable=self.bill_search_var, width=12).pack(
            side="left", padx=(8, 0)
        )
        tk.Label(
            list_head, text="房号或租客", bg=CARD, fg=MUTED, font=self.app.font_small
        ).pack(side="left", padx=(4, 0))
        self.bill_month_filter_var.trace_add("write", lambda *_: self.refresh_bill_list())
        ttk.Button(
            list_head,
            text="批量抄表出账",
            style="Ghost.TButton",
            command=self.open_batch_bills,
        ).pack(side="left", padx=(12, 0))
        self.bill_search_var.trace_add("write", lambda *_: self.refresh_bill_list())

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
        self.collect_btn = ttk.Button(
            list_actions,
            text="收款",
            style="Ghost.TButton",
            command=self.collect_bill,
        )
        self.collect_btn.pack(side="left", padx=(0, 8))
        self.waive_btn = ttk.Button(
            list_actions,
            text="抹零",
            style="Ghost.TButton",
            command=self.waive_bill,
        )
        self.waive_btn.pack(side="left", padx=(0, 8))
        self.undo_paid_btn = ttk.Button(
            list_actions,
            text="撤销收款",
            style="Ghost.TButton",
            command=self.undo_bill_payment,
        )
        self.undo_paid_btn.pack(side="left", padx=(0, 8))
        self.undo_advance_btn = ttk.Button(
            list_actions,
            text="撤销顺延",
            style="Ghost.TButton",
            command=self.undo_pay_advance,
        )
        self.undo_advance_btn.pack(side="left", padx=(0, 8))
        self.delete_bill_btn = ttk.Button(
            list_actions,
            text="删除账单",
            style="Danger.TButton",
            command=self.delete_bill,
        )
        self.delete_bill_btn.pack(side="left", before=self.print_bill_btn)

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
            ("tenant", "租客", 88, "w"),
            ("bill_month", "账单月份", 86, "center"),
            ("rent", "房租", 90, "e"),
            ("water", "冷水费", 80, "e"),
            ("hot", "热水费", 80, "e"),
            ("electric", "电费", 80, "e"),
            ("other", "杂费", 76, "e"),
            ("total", "合计", 96, "e"),
            ("paid", "已收", 88, "e"),
            ("due_left", "尚欠", 88, "e"),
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
            text="导出全部账单到表格",
            style="Ghost.TButton",
            command=self.export_all_bills_csv,
        )
        self.export_all_bills_btn.pack(side="right")
        self.export_bill_ics_btn = ttk.Button(
            footer,
            text="导出这张账单的日历提醒",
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
            room_id = int(room["id"])
            with db.get_connection() as conn:
                last = db.get_latest_meter_reading(room_id, conn=conn)
                utilities = db.get_latest_utility_readings(room_id, conn=conn)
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
            self._clear_replacement_inputs()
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
            self._set_status("填写本次读数后，金额会马上算出来。", "info")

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
        try:
            return parse_user_month(raw)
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
                bill_month, pay_day, db.pay_cycle_months(room)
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
                    bill_month, pay_day, db.pay_cycle_months(room)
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
        months = db.pay_cycle_months(room)
        if months > 1:
            end = db._period_full_month_end(start, months)
        return start.isoformat(), end.isoformat()

    def _update_reading_buttons(
        self, has_room: bool, has_reading: bool
    ) -> None:
        self.backfill_btn.pack_forget()
        self.manage_readings_btn.pack_forget()
        if not has_room:
            return
        self.manage_readings_btn.pack(side="right", padx=(8, 0))
        self.backfill_btn.pack(side="right", padx=(8, 0))
        self.manage_readings_btn.state(["!disabled"] if has_reading else ["disabled"])
        self.backfill_btn.state(["disabled"] if has_reading else ["!disabled"])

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
        self._clear_replacement_inputs()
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
        self._schedule_live_calc()

    def _schedule_live_calc(self) -> None:
        if self._live_after_id is not None:
            try:
                self.after_cancel(self._live_after_id)
            except tk.TclError:
                pass
        self._live_after_id = self.after(200, self._run_live_calc)

    def _run_live_calc(self) -> None:
        self._live_after_id = None
        if not self._calc_enabled or self.current_room is None:
            return
        try:
            data = self._calculate()
        except Exception as exc:
            self._reset_preview()
            self._set_status(str(exc) or "还没算出来，请检查读数和日期。", "info")
            return
        self._apply_preview(data)

    def _shift_bill_month(self, delta: int) -> None:
        current = self._current_bill_month_or_none() or dt.date.today().strftime("%Y-%m")
        year, month = (int(part) for part in current.split("-"))
        month += delta
        while month < 1:
            month += 12
            year -= 1
        while month > 12:
            month -= 12
            year += 1
        self.bill_month_var.set(f"{year:04d}-{month:02d}")
        self._on_bill_month_edited()
        self._schedule_live_calc()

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
                "账单月份已变更，已按该月重算应交日与租金周期。",
                "info",
            )
            self._schedule_live_calc()
        elif preview_was_shown:
            self._reset_preview()
            self._set_status("月份还没写完整，金额先不算。", "info")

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

    def _meter_replacement_payload(self) -> dict[str, Any]:
        payload: dict[str, Any] = {}
        mapping = (("water", "water"), ("hot", "hot_water"), ("electric", "electric"))
        for ui_key, prefix in mapping:
            replaced = bool(self.replace_vars[ui_key].get())
            payload[f"{prefix}_replaced"] = replaced
            if replaced:
                payload[f"{prefix}_old_final"] = self.replace_old_vars[ui_key].get().strip()
                payload[f"{prefix}_new_start"] = self.replace_new_vars[ui_key].get().strip()
            else:
                payload[f"{prefix}_old_final"] = None
                payload[f"{prefix}_new_start"] = None
        return payload

    def _clear_replacement_inputs(self) -> None:
        for key in ("water", "hot", "electric"):
            self.replace_vars[key].set(False)
            self.replace_old_vars[key].set("")
            self.replace_new_vars[key].set("")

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

    def _extra_fee_note_text(self) -> str:
        note = self.extra_fee_note_var.get().strip()
        if note:
            return note
        room = self.current_room or {}
        return str(room.get("fixed_fee_note") or "").strip()

    def open_batch_bills(self) -> None:
        from rentmgr.ui.dialogs.checkout import BatchBillDialog

        dialog = BatchBillDialog(self)
        self.wait_window(dialog)
        self.refresh_bill_list()
        self.app.refresh_home()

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
            raise ValueError("请填写账单月份，例如 2026-01 或 2026/1。")
        try:
            return parse_user_month(raw)
        except (ValueError, OverflowError):
            raise ValueError("账单月份看不懂，例如可以写 2026-01 或 2026/1。") from None

    def _parse_due_date(self) -> str:
        raw = self.due_date_var.get().strip()
        if not raw:
            raise ValueError("请填写应交日期，例如 2026-01-05 或 2026/1/5。")
        try:
            return parse_user_date(raw).isoformat()
        except (ValueError, OverflowError):
            raise ValueError("应交日期看不懂，例如可以写 2026-01-05 或 2026/1/5。") from None

    def _parse_rent_date(
        self, variable: tk.StringVar, label: str
    ) -> str:
        raw = variable.get().strip()
        if not raw:
            raise ValueError(f"请填写{label}，例如 2026-01-05 或 2026/1/5。")
        try:
            return parse_user_date(raw).isoformat()
        except (ValueError, OverflowError):
            raise ValueError(f"{label}看不懂，例如可以写 2026-01-05 或 2026/1/5。") from None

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
            replace_key: str,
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
            replaced = bool(self.replace_vars[replace_key].get())
            if replaced:
                try:
                    old_final = self._parse_reading(
                        self.replace_old_vars[replace_key], f"{short_label}旧表最后读数"
                    )
                    new_start = self._parse_reading(
                        self.replace_new_vars[replace_key], f"{short_label}新表起始读数"
                    )
                except ValueError as exc:
                    errors.append(str(exc))
                    return previous, current, 0.0, 0.0
                if old_final < previous:
                    errors.append(
                        f"{short_label}旧表最后读数不能小于上期底数 {qty_text(previous)}。"
                    )
                    return previous, current, 0.0, 0.0
                if current < new_start:
                    errors.append(
                        f"{short_label}本次读数不能小于新表起始读数 {qty_text(new_start)}。"
                    )
                    return previous, current, 0.0, 0.0
                usage = db.money_float(
                    (db.to_decimal(old_final, label) - db.to_decimal(previous, label))
                    + (db.to_decimal(current, label) - db.to_decimal(new_start, label)),
                    f"{label}用量",
                )
                fee = db.calc_utility_fee(usage, price)
                return previous, current, usage, fee
            if current < previous:
                errors.append(
                    f"{label} {qty_text(current)} 不能小于"
                    f"上期底数 {qty_text(previous)}。"
                    "如果换了表，请勾选“这次换表了”。"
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
            "water",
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
            "hot",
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
            "electric",
        )

        if errors:
            raise ReadingValidationError("\n".join(errors))

        usage_warnings: list[str] = []
        previous_bill = None
        try:
            prior = db.list_bills(room_id=room_id, limit=1)
            previous_bill = prior[0] if prior else None
        except Exception:
            previous_bill = None
        if previous_bill is not None:
            for label, key, usage in (
                ("冷水", "water_usage", water_usage),
                ("热水", "hot_water_usage", hot_water_usage),
                ("电", "electric_usage", electric_usage),
            ):
                old_usage = float(previous_bill.get(key) or 0)
                if old_usage >= 1 and usage >= old_usage * 3:
                    usage_warnings.append(
                        f"{label}用量 {qty_text(usage)} 达到上期 {qty_text(old_usage)} 的 3 倍，请核对。"
                    )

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
            "usage_warnings": usage_warnings,
            "meter_replacement": self._meter_replacement_payload(),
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
        warnings = data.get("usage_warnings") or []
        if warnings:
            notice = f"{notice} {' '.join(warnings)}".strip()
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
                meter_replacement=data.get("meter_replacement"),
                extra_fee_note=self._extra_fee_note_text(),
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
        self._bill_filter_status = "全部"
        self.filter_var.set("全部")
        self._refresh_bill_filter_pills()
        self.refresh_bill_list(select_id=bill_id)
        self._show_result_card(bill_id, room, data)

        self.water_var.set("")
        self.electric_var.set("")
        self.hot_water_var.set("")
        self._clear_replacement_inputs()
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

        filter_text = self.filter_var.get() or self._bill_filter_status
        self._bill_filter_status = filter_text
        status = {
            "未收": db.BILL_STATUS_UNPAID,
            "部分收": db.BILL_STATUS_PARTIAL,
            "已收": db.BILL_STATUS_PAID,
        }.get(filter_text)
        room_id = None
        if self.only_current_room_var.get() and self.current_room is not None:
            room_id = int(self.current_room["id"])
        month_raw = self.bill_month_filter_var.get().strip()
        month_filter = ""
        if month_raw:
            try:
                month_filter = parse_user_month(month_raw)
            except (ValueError, OverflowError):
                month_filter = month_raw
        search = self.bill_search_var.get().strip().lower()

        try:
            bills = db.list_bills(room_id=room_id, status=status, bill_month=month_filter or None)
        except Exception as exc:
            self.bill_footer_var.set(f"读取账单失败：{exc}")
            return
        if search:
            bills = [
                bill
                for bill in bills
                if search in str(bill.get("room_no") or "").lower()
                or search in str(bill.get("tenant_name") or "").lower()
            ]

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
            outstanding = db.bill_outstanding(bill)
            if status_text in (db.BILL_STATUS_UNPAID, db.BILL_STATUS_PARTIAL):
                unpaid_count += 1
            amount_parts.append(bill.get("total_amount") or 0)
            if status_text in (db.BILL_STATUS_UNPAID, db.BILL_STATUS_PARTIAL):
                row_tag = "unpaid"
            else:
                row_tag = "paid_alt" if row_idx % 2 == 1 else "paid"
            self.bill_tree.insert(
                "",
                "end",
                iid=str(bill_id),
                values=(
                    str(bill.get("room_no") or ""),
                    str(bill.get("tenant_name") or ""),
                    str(bill.get("bill_month") or ""),
                    money_text(bill.get("rent_amount")),
                    money_text(bill.get("water_fee")),
                    money_text(bill.get("hot_water_fee")),
                    money_text(bill.get("electric_fee")),
                    money_text(bill.get("other_fee")),
                    money_text(bill.get("total_amount")),
                    money_text(bill.get("paid_amount") or 0),
                    money_text(outstanding),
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
            "部分收": "当前没有部分收款的账单。",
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

    def _set_bill_filter(self, status: str) -> None:
        self._bill_filter_status = status
        self.filter_var.set(status)
        self._refresh_bill_filter_pills()
        self.refresh_bill_list()

    def _refresh_bill_filter_pills(self) -> None:
        current = self.filter_var.get()
        for status, pill in self._bill_filter_btns.items():
            active = status == current
            pill.configure(
                bg=PRIMARY if active else CARD,
                fg="#ffffff" if active else TEXT,
            )

    def focus_bill(self, bill_id: int | None, room_id: int | None = None) -> None:
        self._bill_filter_status = "全部"
        self.filter_var.set("全部")
        self._refresh_bill_filter_pills()
        self.only_current_room_var.set(False)
        self.bill_search_var.set("")
        self.bill_month_filter_var.set("")
        if room_id is not None:
            self._select_room_id(room_id)
        self.refresh_bill_list(select_id=bill_id)

    def focus_room(self, room_id: int) -> None:
        self._select_room_id(room_id)
        if "water" in self.entry_widgets:
            self.entry_widgets["water"].focus_set()

    def show_room_bills(self, room_id: int) -> None:
        self._select_room_id(room_id)
        self.only_current_room_var.set(True)
        self.refresh_bill_list()

    def _select_room_id(self, room_id: int) -> None:
        self.refresh_room_choices()
        for label, room in self.room_by_label.items():
            if int(room["id"]) == int(room_id):
                self.room_choice_var.set(label)
                self._load_room(room, reset_inputs=True)
                return

    def _show_result_card(self, bill_id: int | None, room: dict, data: dict) -> None:
        self._generated_bill_id = bill_id
        self.result_card_var.set(
            f"已生成 {room.get('room_no')} {chinese_month_text(data['bill_month'])}账单，"
            f"合计 {money_text(data['total'])}。"
        )
        self.result_card.pack(fill="x", pady=(8, 0), before=self.status_label.master)

    def copy_generated_bill(self) -> None:
        if self._generated_bill_id is None:
            return
        self.bill_tree.selection_set(str(self._generated_bill_id))
        self.copy_bill()

    def print_generated_bill(self) -> None:
        if self._generated_bill_id is None:
            return
        self.bill_tree.selection_set(str(self._generated_bill_id))
        self.print_selected_bill()

    def focus_next_room(self) -> None:
        labels = list(self.room_by_label.keys())
        if not labels:
            return
        current = self.room_choice_var.get()
        try:
            index = labels.index(current)
        except ValueError:
            index = -1
        next_label = labels[(index + 1) % len(labels)]
        self.room_choice_var.set(next_label)
        room = self.room_by_label.get(next_label)
        if room is not None:
            self._load_room(room, reset_inputs=True)
        self.result_card.pack_forget()
        if "water" in self.entry_widgets:
            self.entry_widgets["water"].focus_set()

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

        status_now = self.bill_status_by_id.get(bill_id) if has_selection else ""
        open_bill = status_now in (db.BILL_STATUS_UNPAID, db.BILL_STATUS_PARTIAL)
        collected = status_now in (db.BILL_STATUS_PARTIAL, db.BILL_STATUS_PAID)
        self.mark_paid_btn.state(["!disabled"] if open_bill else ["disabled"])
        self.collect_btn.state(["!disabled"] if open_bill else ["disabled"])
        self.waive_btn.state(["!disabled"] if open_bill else ["disabled"])
        self.undo_paid_btn.state(["!disabled"] if collected else ["disabled"])
        can_undo_advance = False
        if has_selection and bill_id is not None:
            try:
                bill = db.get_bill(bill_id)
                room = db.get_room(int(bill["room_id"])) if bill else None
            except Exception:
                bill = None
                room = None
            can_undo_advance = bool(
                bill
                and int(bill.get("pay_advanced") or 0) == 1
                and room is not None
            )
        self.undo_advance_btn.state(
            ["!disabled"] if can_undo_advance else ["disabled"]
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
        tenant = (
            str(bill.get("tenant_name") or "").strip()
            or str(room.get("tenant_name") or "").strip()
        )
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
            unit_price: Any,
        ) -> list[str]:
            price_text = f"，单价 {money_text(unit_price)}/{unit}"
            if previous is None and current is None:
                return [
                    f"{label}：未抄表（{money_text(fee)}）{price_text}",
                    f"{fee_label}：{money_text(fee)}",
                ]
            if previous is None:
                return [
                    f"{label}：首次底数 {qty_text(current)}"
                    f"（本期用量 0 {unit}，不计费）{price_text}",
                    f"{fee_label}：{money_text(fee)}",
                ]
            if current is None:
                return [
                    f"{label}：读数不完整（上期 {qty_text(previous)}，"
                    f"本期不计费）{price_text}",
                    f"{fee_label}：{money_text(fee)}",
                ]
            return [
                f"{label}（上期 → 本期）："
                f"{qty_text(previous)} → {qty_text(current)}"
                f"（用量 {qty_text(usage)} {unit}）{price_text}",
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
                room.get("water_price"),
            )
        )
        hot_prev = bill.get("prev_hot_water_reading")
        hot_cur = bill.get("current_hot_water_reading")
        hot_fee = bill.get("hot_water_fee") or 0
        if not (hot_prev is None and hot_cur is None and float(hot_fee) == 0):
            lines.extend(
                utility_lines(
                    "热水表",
                    "热水费",
                    hot_prev,
                    hot_cur,
                    bill.get("hot_water_usage"),
                    "吨",
                    hot_fee,
                    room.get("hot_water_price"),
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
                room.get("electric_price"),
            )
        )
        lines.append(f"杂费：{money_text(bill.get('other_fee'))}")
        fee_note = str(bill.get("extra_fee_note") or "").strip()
        if fee_note:
            lines.append(f"杂费说明：{fee_note}")
        lines.append("-" * 24)
        lines.append(f"合计：{money_text(bill.get('total_amount'))}")
        lines.append(f"应交日期：{date_text(bill.get('due_date'))}")
        paid_date = date_text(bill.get("paid_date"))
        outstanding = db.bill_outstanding(bill)
        waived = bill.get("waive_amount") or 0
        if bill.get("status") == db.BILL_STATUS_PAID:
            lines.append(f"收款状态：已收（实收日期：{paid_date}）")
        elif bill.get("status") == db.BILL_STATUS_PARTIAL:
            lines.append(
                f"收款状态：部分收（已收 {money_text(bill.get('paid_amount'))}，"
                f"尚欠 {money_text(outstanding)}，实收日期：{paid_date}）"
            )
        else:
            lines.append("收款状态：未收")
        if float(waived or 0) > 0:
            lines.append(f"抹零：{money_text(waived)}（不改房租和水电分项）")
        method = str(bill.get("payment_method") or "").strip()
        if method:
            lines.append(f"收款方式：{method}")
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
        self._set_status("已复制，可以直接粘贴到微信。", "success")
        self.copy_bill_btn.configure(text="已复制")
        self.after(1600, lambda: self.copy_bill_btn.configure(text="复制微信账单"))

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
            db.save_payee_name(self._last_payee_name)
        except Exception:
            pass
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

    def _ask_collect_form(
        self, title: str, amount_label: str, default_amount: str, with_method: bool
    ) -> tuple[str, str, str] | None:
        dialog = tk.Toplevel(self)
        dialog.title(title)
        dialog.transient(self.winfo_toplevel())
        dialog.grab_set()
        result: dict[str, str] = {}

        tk.Label(dialog, text=amount_label, font=self.app.font_body).grid(
            row=0, column=0, sticky="w", padx=12, pady=(12, 4)
        )
        amount_var = tk.StringVar(value=default_amount)
        tk.Entry(dialog, textvariable=amount_var, font=self.app.font_body, width=16).grid(
            row=0, column=1, sticky="w", padx=12, pady=(12, 4)
        )
        tk.Label(dialog, text="实收日期", font=self.app.font_body).grid(
            row=1, column=0, sticky="w", padx=12, pady=4
        )
        date_var = tk.StringVar(value=dt.date.today().isoformat())
        date_entry = tk.Entry(
            dialog, textvariable=date_var, font=self.app.font_body, width=16
        )
        date_entry.grid(row=1, column=1, sticky="w", padx=12, pady=4)
        method_var = tk.StringVar(value="微信")
        if with_method:
            tk.Label(dialog, text="收款方式", font=self.app.font_body).grid(
                row=2, column=0, sticky="w", padx=12, pady=4
            )
            ttk.Combobox(
                dialog,
                textvariable=method_var,
                values=list(db.PAYMENT_METHODS),
                state="readonly",
                width=14,
                font=self.app.font_body,
            ).grid(row=2, column=1, sticky="w", padx=12, pady=4)
        else:
            date_entry.grid_remove()

        def accept() -> None:
            result["amount"] = amount_var.get()
            result["date"] = date_var.get()
            result["method"] = method_var.get()
            dialog.destroy()

        def cancel() -> None:
            dialog.destroy()

        buttons = tk.Frame(dialog)
        buttons.grid(row=3, column=0, columnspan=2, pady=12)
        ttk.Button(buttons, text="确定", command=accept).pack(side="left", padx=6)
        ttk.Button(buttons, text="取消", command=cancel).pack(side="left", padx=6)
        dialog.bind("<Return>", lambda _e: accept())
        dialog.wait_window()
        if "amount" not in result:
            return None
        return result["amount"], result["date"], result["method"]

    def _advance_next_pay_after_settle(self, bill: dict, room: dict, paid_date: str) -> None:
        due_text = (bill.get("due_date") or "").strip()
        existing_next = (room.get("next_pay_date") or "").strip()
        # 红线：补收旧账不得从当前已超前的 next_pay_date 再顺延，否则漏周期。
        if not should_offer_next_pay_advance(due_text, existing_next):
            self._set_status(
                f"账单已收齐（实收日期 {paid_date}）。"
                f"下次交租日仍为 {existing_next or '未设置'}"
                f"（本账单应交日 {due_text or '未填'} 不是当前交租锚点，未顺延）。",
                "success",
            )
            return
        base_text = due_text or existing_next or paid_date
        try:
            base_date = dt.date.fromisoformat(base_text)
        except (ValueError, OverflowError):
            base_date = dt.date.today()
        try:
            new_next = add_months(base_date, db.pay_cycle_months(room)).isoformat()
        except ValueError as exc:
            self._set_status("账单已收齐，但无法自动顺延下次交租日。", "warning")
            messagebox.showwarning(
                "无法顺延交租日",
                f"{exc}\n\n账单已收齐，请到【房源管理】手动修改下次交租日。",
                parent=self,
            )
            return
        try:
            updated = db.update_room(room["id"], next_pay_date=new_next)
        except Exception as exc:
            messagebox.showerror(
                "更新失败", f"无法更新下次交租日：\n{exc}", parent=self
            )
            return
        if not updated:
            messagebox.showwarning(
                "房源不存在", "该房源可能已被删除。", parent=self
            )
            return
        db.remember_pay_advance(int(bill["id"]), existing_next, new_next)
        self._set_status(
            f"账单已收齐，下次交租日已顺延为 {new_next}。如顺延错了，可点「撤销顺延」。",
            "success",
        )
        self.app.refresh_rooms()
        self.app.refresh_home()
        self.refresh_bill_list(select_id=int(bill["id"]))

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
        self._advance_next_pay_after_settle(bill, room, today)

    def collect_bill(self) -> None:
        bill, room = self._get_selected_bill_and_room()
        if bill is None or room is None:
            return
        if bill.get("status") == db.BILL_STATUS_PAID:
            messagebox.showinfo("已收齐", "该账单已经收齐。", parent=self)
            return
        left = db.bill_outstanding(bill)
        asked = self._ask_collect_form("登记收款", "本次收款", f"{left:.2f}", True)
        if asked is None:
            return
        amount_text, date_text_value, method = asked
        try:
            paid_date = parse_user_date(date_text_value).isoformat()
            updated = db.record_bill_payment(
                int(bill["id"]), float(amount_text), paid_date, method
            )
        except Exception as exc:
            messagebox.showerror("收款失败", str(exc), parent=self)
            return
        self.refresh_bill_list(select_id=int(bill["id"]))
        self.app.refresh_home()
        if updated.get("status") == db.BILL_STATUS_PAID:
            self._advance_next_pay_after_settle(bill, room, paid_date)
        else:
            self._set_status(
                f"已登记部分收款。尚欠 {money_text(db.bill_outstanding(updated))}。",
                "success",
            )

    def waive_bill(self) -> None:
        bill, _room = self._get_selected_bill_and_room()
        if bill is None:
            return
        if bill.get("status") == db.BILL_STATUS_PAID:
            messagebox.showinfo("已收齐", "该账单已经收齐，不能再抹零。", parent=self)
            return
        left = db.bill_outstanding(bill)
        asked = self._ask_collect_form("抹零", "抹零金额", f"{left:.2f}", False)
        if asked is None:
            return
        try:
            updated = db.waive_bill_amount(int(bill["id"]), float(asked[0]))
        except Exception as exc:
            messagebox.showerror("抹零失败", str(exc), parent=self)
            return
        self.refresh_bill_list(select_id=int(bill["id"]))
        self.app.refresh_home()
        self._set_status(
            f"已抹零。应收合计仍为 {money_text(updated.get('total_amount'))}，"
            f"尚欠 {money_text(db.bill_outstanding(updated))}。",
            "success",
        )
        if updated.get("status") == db.BILL_STATUS_PAID and _room is not None:
            self._advance_next_pay_after_settle(bill, _room, str(updated.get("paid_date") or ""))

    def undo_bill_payment(self) -> None:
        bill, room = self._get_selected_bill_and_room()
        if bill is None:
            return
        if not messagebox.askyesno(
            "撤销收款",
            "将清空这张账单的已收金额和抹零，账单回到未收。\n"
            "如果当时顺延过下次交租日，且现在仍是顺延后的日期，会一并改回。",
            parent=self,
        ):
            return
        try:
            self._restore_advance_if_unchanged(bill, room)
            db.mark_bill_unpaid(int(bill["id"]))
        except Exception as exc:
            messagebox.showerror("撤销失败", str(exc), parent=self)
            return
        self.refresh_bill_list(select_id=int(bill["id"]))
        self.app.refresh_rooms()
        self.app.refresh_home()
        self._set_status("已撤销收款，账单回到未收。", "success")

    def _restore_advance_if_unchanged(self, bill: dict, room: dict | None) -> bool:
        if room is None or int(bill.get("pay_advanced") or 0) != 1:
            return False
        previous = str(bill.get("pay_advance_from") or "").strip()
        stored_advanced = str(bill.get("pay_advance_to") or "").strip()
        if stored_advanced:
            advanced = stored_advanced
        else:
            # 升级前已顺延、还没撤销的账单没有记下顺延结果，仍按当时的月付规则重算。
            due_text = str(bill.get("due_date") or "").strip()
            base_text = due_text or previous
            if not base_text:
                return False
            try:
                advanced = add_one_month(dt.date.fromisoformat(base_text)).isoformat()
            except (ValueError, OverflowError):
                return False
        current = str(room.get("next_pay_date") or "").strip()
        if current != advanced:
            return False
        db.update_room(int(room["id"]), next_pay_date=previous)
        db.clear_pay_advance(int(bill["id"]))
        return True

    def undo_pay_advance(self) -> None:
        bill, room = self._get_selected_bill_and_room()
        if bill is None or room is None:
            return
        if not self._restore_advance_if_unchanged(bill, room):
            messagebox.showwarning(
                "不能撤销顺延",
                "下次交租日已经不是这次顺延后的日期，没有改动。请到房源页核对。",
                parent=self,
            )
            return
        self.app.refresh_rooms()
        self.app.refresh_home()
        self.refresh_bill_list(select_id=int(bill["id"]))
        previous = str(bill.get("pay_advance_from") or "").strip() or "未设置"
        self._set_status(f"已撤销顺延，下次交租日改回 {previous}。", "success")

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
        if str(bill.get("status") or "") == db.BILL_STATUS_PAID:
            messagebox.showwarning(
                "不能删除已收账单",
                "已收账单不能删除，以免对账记录丢失。",
                parent=self,
            )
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

