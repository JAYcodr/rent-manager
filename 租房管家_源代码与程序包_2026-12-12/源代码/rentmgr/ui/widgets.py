"""可复用的小型 UI 组件。"""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk
from typing import Any, Callable

from rentmgr.ui.theme import BORDER, CARD, MUTED, TEXT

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
        on_open: Callable[..., None],
        action_text: str = "",
        font_family: str,
        empty_width: int = 360,
        title_font: Any = None,
        badge_font: Any = None,
        empty_font: Any = None,
    ) -> None:
        self._unit = unit
        self._on_open = on_open
        self._action_text = action_text
        self._row_rooms: dict[str, int] = {}

        self.container = tk.Frame(
            parent, bg=CARD, highlightbackground=BORDER, highlightthickness=1
        )

        header = tk.Frame(self.container, bg=CARD, height=52)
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
        if action_text:
            self.action_btn = ttk.Button(
                header,
                text=action_text,
                style="Ghost.TButton",
                command=self._open_selected,
            )
            self.action_btn.pack(side="right", padx=(0, 8))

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
        self.tree.bind("<Return>", lambda _event: self._open_selected())

    def _open_selected(self) -> None:
        selection = self.tree.selection()
        if not selection:
            return
        iid = selection[0]
        room_id = self._row_rooms.get(iid)
        if room_id is not None:
            self._on_open(room_id, iid)

    def _on_double_click(self, event: tk.Event) -> None:
        iid = self.tree.identify_row(event.y)
        if not iid:
            return
        self.tree.selection_set(iid)
        room_id = self._row_rooms.get(iid)
        if room_id is not None:
            self._on_open(room_id, iid)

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
