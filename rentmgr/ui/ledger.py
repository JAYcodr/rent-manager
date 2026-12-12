"""收支看板、支出台账、收费模板和收据设置。"""

from __future__ import annotations

import datetime as dt
import os
import tkinter as tk
from tkinter import filedialog, messagebox, simpledialog, ttk
from typing import TYPE_CHECKING

import database as db

from rentmgr.ui.formatters import money_text
from rentmgr.ui.theme import BG, CARD, MUTED, TEXT

if TYPE_CHECKING:
    from rentmgr.ui.app import RentApp


class LedgerPage(ttk.Frame):
    def __init__(self, master: tk.Misc, app: "RentApp") -> None:
        super().__init__(master, style="App.TFrame", padding=(22, 16, 22, 16))
        self.app = app
        self.year_var = tk.StringVar(value=str(dt.date.today().year))
        self.summary_vars = {
            key: tk.StringVar(value="—")
            for key in ("collected", "outstanding", "expenses", "net_income")
        }
        self._expense_ids: dict[str, int] = {}
        self._build()

    def _build(self) -> None:
        self.columnconfigure(0, weight=1)
        self.rowconfigure(2, weight=1)
        header = tk.Frame(self, bg=BG)
        header.grid(row=0, column=0, sticky="ew")
        tk.Label(
            header, text="收支看板", bg=BG, fg=TEXT, font=self.app.font_title, anchor="w"
        ).pack(side="left")
        ttk.Button(
            header, text="收据设置", style="Ghost.TButton", command=self.open_receipt_settings
        ).pack(side="right")
        ttk.Button(
            header, text="收费模板", style="Ghost.TButton", command=self.open_templates
        ).pack(side="right", padx=(0, 8))
        ttk.Button(
            header, text="记一笔支出", style="Primary.TButton", command=self.add_expense
        ).pack(side="right", padx=(0, 8))

        tools = tk.Frame(self, bg=BG)
        tools.grid(row=1, column=0, sticky="ew", pady=(12, 8))
        tk.Label(tools, text="年份", bg=BG, fg=MUTED, font=self.app.font_small).pack(side="left")
        ttk.Entry(tools, textvariable=self.year_var, width=8).pack(side="left", padx=(8, 8))
        ttk.Button(tools, text="查看这一年", style="Ghost.TButton", command=self.refresh).pack(
            side="left"
        )
        tk.Label(
            tools,
            text="已收、欠收只加总账单上已有的金额，不会重算历史房租和水电。净收入 = 已收 − 支出。",
            bg=BG,
            fg=MUTED,
            font=self.app.font_small,
        ).pack(side="left", padx=(16, 0))

        cards = tk.Frame(self, bg=BG)
        cards.grid(row=2, column=0, sticky="nsew")
        cards.columnconfigure(0, weight=1)
        cards.rowconfigure(1, weight=1)
        strip = tk.Frame(cards, bg=BG)
        strip.grid(row=0, column=0, sticky="ew", pady=(0, 10))
        labels = (
            ("collected", "已收"),
            ("outstanding", "欠收"),
            ("expenses", "支出"),
            ("net_income", "净收入"),
        )
        for index, (key, title) in enumerate(labels):
            strip.columnconfigure(index, weight=1)
            card = tk.Frame(strip, bg=CARD, padx=12, pady=10)
            card.grid(row=0, column=index, sticky="ew", padx=(0 if index == 0 else 8, 0))
            tk.Label(card, text=title, bg=CARD, fg=MUTED, font=self.app.font_small).pack(anchor="w")
            tk.Label(
                card,
                textvariable=self.summary_vars[key],
                bg=CARD,
                fg=TEXT,
                font=self.app.font_title,
            ).pack(anchor="w")

        list_host = tk.Frame(cards, bg=BG)
        list_host.grid(row=1, column=0, sticky="nsew")
        list_host.columnconfigure(0, weight=1)
        list_host.rowconfigure(0, weight=1)
        columns = ("date", "category", "room", "amount", "note")
        self.tree = ttk.Treeview(list_host, columns=columns, show="headings", height=12)
        headings = {
            "date": "日期",
            "category": "类别",
            "room": "房号",
            "amount": "金额",
            "note": "说明",
        }
        for key, text in headings.items():
            self.tree.heading(key, text=text)
            self.tree.column(key, width=120, anchor="w")
        self.tree.grid(row=0, column=0, sticky="nsew")
        ttk.Button(
            list_host, text="删除所选支出", style="Ghost.TButton", command=self.delete_selected
        ).grid(row=1, column=0, sticky="w", pady=(8, 0))

    def on_tab_activated(self) -> None:
        self.refresh()

    def refresh(self) -> None:
        try:
            year = int(str(self.year_var.get()).strip())
        except ValueError:
            messagebox.showinfo("年份不对", "请填写四位年份，例如 2026。", parent=self)
            return
        try:
            summary = db.year_summary(year)
            rows = db.list_expenses(year)
        except Exception as exc:
            messagebox.showerror("读取失败", f"无法读取收支：\n{exc}", parent=self)
            return
        for key in self.summary_vars:
            self.summary_vars[key].set(money_text(summary[key]))
        self.tree.delete(*self.tree.get_children())
        self._expense_ids.clear()
        for row in rows:
            iid = str(row["id"])
            self._expense_ids[iid] = int(row["id"])
            self.tree.insert(
                "",
                "end",
                iid=iid,
                values=(
                    row.get("expense_date") or "",
                    row.get("category") or "",
                    row.get("room_no") or "整栋",
                    money_text(row.get("amount")),
                    row.get("note") or "",
                ),
            )

    def add_expense(self) -> None:
        date_text = simpledialog.askstring(
            "记支出",
            "支出日期（例如 2026-12-12）：",
            initialvalue=dt.date.today().isoformat(),
            parent=self,
        )
        if date_text is None:
            return
        amount = simpledialog.askstring("记支出", "金额（元）：", parent=self)
        if amount is None:
            return
        category = simpledialog.askstring(
            "记支出", "类别（维修、物业等，可留空）：", initialvalue="维修", parent=self
        )
        if category is None:
            return
        note = simpledialog.askstring("记支出", "说明（可留空）：", parent=self)
        if note is None:
            return
        room_no = simpledialog.askstring(
            "记支出", "关联房号（整栋支出可留空）：", parent=self
        )
        if room_no is None:
            return
        room_id = None
        room_no = str(room_no).strip()
        if room_no:
            room = db.get_room_by_no(room_no)
            if room is None:
                messagebox.showinfo("没有这套房", f"找不到房号 {room_no}。", parent=self)
                return
            room_id = int(room["id"])
        try:
            db.add_expense(
                expense_date=date_text,
                amount=amount,
                category=category,
                room_id=room_id,
                note=note,
            )
        except Exception as exc:
            messagebox.showerror("没有记上", str(exc), parent=self)
            return
        self.refresh()

    def delete_selected(self) -> None:
        selected = self.tree.selection()
        if not selected:
            messagebox.showinfo("请选择", "请先点选一笔支出。", parent=self)
            return
        expense_id = self._expense_ids.get(selected[0])
        if expense_id is None:
            return
        if not messagebox.askyesno("删除支出", "确定删除这笔支出吗？账单金额不会改。", parent=self):
            return
        db.delete_expense(expense_id)
        self.refresh()

    def open_templates(self) -> None:
        TemplateDialog(self)

    def open_receipt_settings(self) -> None:
        ReceiptSettingsDialog(self)


class TemplateDialog(tk.Toplevel):
    def __init__(self, master: tk.Misc) -> None:
        super().__init__(master)
        self.title("收费模板")
        self.transient(master)
        self.geometry("640x420")
        self.columnconfigure(0, weight=1)
        self.rowconfigure(0, weight=1)
        self.tree = ttk.Treeview(
            self,
            columns=("name", "rent", "water", "electric", "hot", "fee"),
            show="headings",
        )
        for key, text in (
            ("name", "名称"),
            ("rent", "月租"),
            ("water", "水单价"),
            ("electric", "电单价"),
            ("hot", "热水单价"),
            ("fee", "固定杂费"),
        ):
            self.tree.heading(key, text=text)
            self.tree.column(key, width=90)
        self.tree.grid(row=0, column=0, sticky="nsew", padx=12, pady=12)
        bar = tk.Frame(self)
        bar.grid(row=1, column=0, sticky="ew", padx=12, pady=(0, 12))
        ttk.Button(bar, text="新增模板", command=self._add).pack(side="left")
        ttk.Button(bar, text="删除所选", command=self._delete).pack(side="left", padx=8)
        ttk.Button(bar, text="关闭", command=self.destroy).pack(side="right")
        self._reload()

    def _reload(self) -> None:
        self.tree.delete(*self.tree.get_children())
        for row in db.list_charge_templates():
            self.tree.insert(
                "",
                "end",
                iid=str(row["id"]),
                values=(
                    row["name"],
                    money_text(row["monthly_rent"]),
                    money_text(row["water_price"]),
                    money_text(row["electric_price"]),
                    money_text(row["hot_water_price"]),
                    money_text(row["fixed_fee"]),
                ),
            )

    def _ask(self, title: str, prompt: str, initial: str = "") -> str | None:
        return simpledialog.askstring(title, prompt, initialvalue=initial, parent=self)

    def _add(self) -> None:
        name = self._ask("新增模板", "模板名称：")
        if not name:
            return
        rent = self._ask("新增模板", "默认月租金：", "0")
        if rent is None:
            return
        water = self._ask("新增模板", "水费单价：", "0")
        if water is None:
            return
        electric = self._ask("新增模板", "电费单价：", "0")
        if electric is None:
            return
        hot = self._ask("新增模板", "热水费单价：", "0")
        if hot is None:
            return
        fee = self._ask("新增模板", "每月固定杂费：", "0")
        if fee is None:
            return
        try:
            db.add_charge_template(
                name=name,
                monthly_rent=rent,
                water_price=water,
                electric_price=electric,
                hot_water_price=hot,
                fixed_fee=fee,
            )
        except Exception as exc:
            messagebox.showerror("没有保存", str(exc), parent=self)
            return
        self._reload()

    def _delete(self) -> None:
        selected = self.tree.selection()
        if not selected:
            return
        db.delete_charge_template(int(selected[0]))
        self._reload()


class ReceiptSettingsDialog(tk.Toplevel):
    def __init__(self, master: tk.Misc) -> None:
        super().__init__(master)
        self.title("收据设置")
        self.transient(master)
        self.geometry("560x280")
        prefs = db.load_receipt_prefs()
        self.payee_var = tk.StringVar(value=prefs.get("payee_name") or "")
        body = tk.Frame(self, padx=16, pady=16)
        body.pack(fill="both", expand=True)
        tk.Label(body, text="收款人姓名（打印时会记住）", anchor="w").pack(fill="x")
        ttk.Entry(body, textvariable=self.payee_var).pack(fill="x", pady=(4, 12))
        ttk.Button(body, text="选择印章图片", command=lambda: self._pick("stamp")).pack(
            anchor="w"
        )
        ttk.Button(body, text="选择收款码图片", command=lambda: self._pick("qr")).pack(
            anchor="w", pady=(6, 0)
        )
        ttk.Button(body, text="另存收款码图片", command=self._save_qr).pack(
            anchor="w", pady=(6, 0)
        )
        ttk.Button(body, text="保存收款人并关闭", command=self._save).pack(
            anchor="e", pady=(16, 0)
        )

    def _pick(self, kind: str) -> None:
        path = filedialog.askopenfilename(
            parent=self,
            title="选择图片",
            filetypes=(("图片", "*.png *.jpg *.jpeg *.gif"), ("全部", "*.*")),
        )
        if not path:
            return
        try:
            db.install_receipt_image(kind, path)
        except Exception as exc:
            messagebox.showerror("图片没有保存", str(exc), parent=self)
            return
        messagebox.showinfo("已保存", "图片已放到数据目录，下次打印会带上。", parent=self)

    def _save_qr(self) -> None:
        source = db.qr_image_path()
        if not source:
            messagebox.showinfo("还没有收款码", "请先选择收款码图片。", parent=self)
            return
        dest = filedialog.asksaveasfilename(
            parent=self,
            title="另存收款码",
            defaultextension=os.path.splitext(source)[1] or ".png",
            initialfile="收款码" + (os.path.splitext(source)[1] or ".png"),
        )
        if not dest:
            return
        try:
            db.save_qr_copy(dest)
        except Exception as exc:
            messagebox.showerror("没有保存", str(exc), parent=self)
            return
        messagebox.showinfo("已保存", dest, parent=self)

    def _save(self) -> None:
        db.save_payee_name(self.payee_var.get())
        self.destroy()
