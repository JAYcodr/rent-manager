"""水电表历史记录弹窗。"""

from __future__ import annotations

import tkinter as tk
from tkinter import font as tkfont
from tkinter import messagebox, ttk

import database as db

from rentmgr.ui.dialogs.meter import MeterReadingDialog
from rentmgr.ui.formatters import date_text, qty_text
from rentmgr.ui.theme import BG, BORDER, CARD, MUTED, TEXT, _platform_pt_offset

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
            font=(self.family, max(10, 9 + getattr(getattr(self.master, "app", self.master), "font_scale_offset", 0))),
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
            font=(self.family, max(10, 9 + getattr(getattr(self.master, "app", self.master), "font_scale_offset", 0))),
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

