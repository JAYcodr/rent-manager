"""水电表读数录入弹窗。"""

from __future__ import annotations

import datetime as dt
import math
import tkinter as tk
from tkinter import font as tkfont
from tkinter import messagebox, ttk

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
    _platform_pt_offset,
)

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
            font=(self.family, max(10, 9 + getattr(getattr(self.master, "app", self.master), "font_scale_offset", 0))),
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
            font=(self.family, max(10, 9 + getattr(getattr(self.master, "app", self.master), "font_scale_offset", 0))),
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
            font=(self.family, max(10, 9 + getattr(getattr(self.master, "app", self.master), "font_scale_offset", 0))),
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
        try:
            record_date = parse_user_date(raw_date).isoformat()
        except (ValueError, OverflowError):
            messagebox.showwarning(
                "请检查输入",
                "抄表日期看不懂，例如可以写 2026-01-02 或 2026/1/2。",
                parent=self,
            )
            return
        try:
            record_date = parse_user_date(raw_date).isoformat()
        except (ValueError, OverflowError):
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

