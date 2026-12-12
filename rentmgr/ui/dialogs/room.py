"""房源新增 / 编辑弹窗。"""

from __future__ import annotations

import datetime as dt
import math
import tkinter as tk
from tkinter import font as tkfont
from tkinter import messagebox, ttk
from typing import Any

import database as db

from rentmgr.domain.norms import parse_user_date
from rentmgr.ui.formatters import number_to_text
from rentmgr.ui.theme import (
    BG,
    BORDER,
    CARD,
    ISO_DATE_PATTERN,
    MUTED,
    PRIMARY,
    TEXT,
    _normalize_mousewheel_delta,
    _platform_pt_offset,
)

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
                "fixed_fee_note",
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
        start_entry = self._add_text_row(left_body, 4, "起租日", "start_date")
        start_entry.bind("<FocusOut>", self._suggest_dates_from_start)
        self._add_text_row(left_body, 5, "合同到期日", "end_date")
        self._add_text_row(left_body, 6, "下次交租日", "next_pay_date")
        self.vars["pay_cycle"] = tk.StringVar(value="月付")
        self._add_combo_row(
            left_body,
            7,
            "付款周期",
            "pay_cycle",
            values=["月付", "季付", "半年付", "年付"],
        )
        tk.Label(
            left_body,
            text="提示：空置房源不参与预警；填写交租日/到期日后，首页才会提醒。季付、半年付、年付会把默认结算周期和收齐后的交租日按对应月数顺延。",
            bg=CARD,
            fg=MUTED,
            font=self._small_font,
            anchor="w",
            justify="left",
            wraplength=330,
        ).grid(row=8, column=0, columnspan=2, sticky="w", pady=(10, 0))

        right = tk.Frame(content, bg=BG)
        right.grid(row=0, column=1, sticky="nsew", padx=(5, 0))
        right.columnconfigure(0, weight=1)

        fee_card = tk.Frame(
            right, bg=CARD, highlightbackground=BORDER, highlightthickness=1
        )
        fee_card.grid(row=0, column=0, sticky="ew")
        fee_body = self._card(fee_card, "费用设置")
        self._add_text_row(fee_body, 0, "月租金（元）*", "monthly_rent", required=True)
        self._add_text_row(fee_body, 1, "押金（元）", "deposit")
        ttk.Button(
            fee_body,
            text="押金同月租",
            style="Ghost.TButton",
            command=self._copy_rent_to_deposit,
        ).grid(row=6, column=1, sticky="w", pady=(4, 0))
        self._add_text_row(fee_body, 2, "水费单价（元/吨）", "water_price")
        self._add_text_row(
            fee_body, 3, "电费单价（元/度）", "electric_price"
        )
        self._add_text_row(
            fee_body, 4, "热水费单价（元/吨）", "hot_water_price"
        )
        self._add_text_row(fee_body, 5, "每月固定杂费（元）", "fixed_fee")
        self._add_text_row(fee_body, 7, "固定杂费说明", "fixed_fee_note")
        self._add_template_row(fee_body)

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
                font=self._small_font,
                anchor="w",
            ).grid(row=0, column=0, sticky="w", padx=(0, 4))
            tk.Label(
                initial_body,
                text="电表底数",
                bg=CARD,
                fg=MUTED,
                font=self._small_font,
                anchor="w",
            ).grid(row=0, column=1, sticky="w", padx=4)
            tk.Label(
                initial_body,
                text="热水表底数",
                bg=CARD,
                fg=MUTED,
                font=self._small_font,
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
                font=self._small_font,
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
                font=self._small_font,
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
            text="* 为必填项。在租必须填月租金；空置可不填。日期可写 2026/1/2。Ctrl+回车保存。",
            bg=BG,
            fg=MUTED,
            font=self._small_font,
            anchor="w",
        ).pack(side="left")
        self.save_btn = ttk.Button(
            footer, text="保存", style="Primary.TButton", command=self._save
        )
        self.save_btn.pack(side="right")
        ttk.Button(
            footer, text="取消", style="Ghost.TButton", command=self._cancel
        ).pack(side="right", padx=(0, 8))

        self.bind("<Control-Return>", lambda _event: self._save())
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
        self.vars["fixed_fee_note"].set(str(room.get("fixed_fee_note") or ""))
        cycle = db.pay_cycle_months(room)
        self.vars["pay_cycle"].set(db.PAY_CYCLE_LABELS.get(cycle, "月付"))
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

    def _add_template_row(self, parent: tk.Misc) -> None:
        tk.Label(
            parent,
            text="套用收费模板",
            bg=CARD,
            fg=MUTED,
            font=self._small_font,
            anchor="w",
        ).grid(row=8, column=0, sticky="w", pady=(8, 0))
        self.template_var = tk.StringVar()
        try:
            names = [str(row["name"]) for row in db.list_charge_templates()]
        except Exception:
            names = []
        box = ttk.Combobox(
            parent,
            textvariable=self.template_var,
            values=names,
            state="readonly",
            width=18,
        )
        box.grid(row=8, column=1, sticky="ew", pady=(8, 0))
        ttk.Button(
            parent,
            text="填入单价",
            style="Ghost.TButton",
            command=self._apply_template,
        ).grid(row=9, column=1, sticky="w", pady=(4, 0))

    def _apply_template(self) -> None:
        name = self.template_var.get().strip()
        if not name:
            messagebox.showinfo("请选择模板", "请先选一个收费模板。", parent=self)
            return
        chosen = None
        for row in db.list_charge_templates():
            if str(row.get("name") or "") == name:
                chosen = row
                break
        if chosen is None:
            messagebox.showinfo("模板不存在", "这个模板可能已被删除。", parent=self)
            return
        for key in (
            "monthly_rent",
            "water_price",
            "electric_price",
            "hot_water_price",
            "fixed_fee",
        ):
            self.vars[key].set(number_to_text(chosen.get(key)))

    def _copy_rent_to_deposit(self) -> None:
        rent = self.vars["monthly_rent"].get().strip()
        if rent:
            self.vars["deposit"].set(rent)

    def _suggest_dates_from_start(self, _event: tk.Event | None = None) -> None:
        raw = self.vars["start_date"].get().strip()
        if not raw:
            return
        try:
            start = parse_user_date(raw)
        except (ValueError, OverflowError):
            return
        self.vars["start_date"].set(start.isoformat())
        if not self.vars["next_pay_date"].get().strip():
            self.vars["next_pay_date"].set(start.isoformat())
        if not self.vars["end_date"].get().strip():
            try:
                end = start.replace(year=start.year + 1) - dt.timedelta(days=1)
            except ValueError:
                end = dt.date(start.year + 1, 2, 28)
            self.vars["end_date"].set(end.isoformat())

    def _read_date(self, key: str, label: str) -> str:
        raw = self.vars[key].get().strip()
        if not raw:
            return ""
        try:
            return parse_user_date(raw).isoformat()
        except (ValueError, OverflowError):
            raise ValueError(
                f"{label}看不懂，例如可以写 2026-01-02 或 2026/1/2"
            ) from None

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
                "monthly_rent",
                "月租金",
                required=self.vars["status"].get().strip() == db.ROOM_STATUS_RENTED,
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
            "fixed_fee_note": self.vars["fixed_fee_note"].get().strip(),
            "start_date": start_date,
            "end_date": end_date,
            "next_pay_date": next_pay_date,
            "status": self.vars["status"].get().strip(),
            "notes": self.notes_text.get("1.0", "end-1c").strip(),
            "pay_cycle": self.vars["pay_cycle"].get().strip() or "月付",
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

