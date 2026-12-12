"""退租结算、新租客入住、批量抄表出账。"""

from __future__ import annotations

import datetime as dt
import os
import tkinter as tk
from tkinter import messagebox, ttk
from typing import Any

import database as db
import exporter

from rentmgr.ui.formatters import money_text


class CheckoutDialog(tk.Toplevel):
    def __init__(self, master: tk.Misc, room: dict) -> None:
        super().__init__(master)
        self.room = room
        self.saved = False
        self.title(f"办理退租 · {room.get('room_no')}")
        self.transient(master.winfo_toplevel())
        font = getattr(master, "font_body", None)
        self.date_var = tk.StringVar(value=dt.date.today().isoformat())
        self.water_var = tk.StringVar()
        self.electric_var = tk.StringVar()
        self.hot_var = tk.StringVar()
        self.deduct_var = tk.StringVar(value="0")
        self.note_var = tk.StringVar()
        self.result_var = tk.StringVar(value="填写退租日和末期读数后，先看应退金额。")
        rows = (
            ("退租日期", self.date_var),
            ("末期水表", self.water_var),
            ("末期电表", self.electric_var),
            ("末期热水表", self.hot_var),
            ("清洁/维修扣款", self.deduct_var),
            ("扣款说明", self.note_var),
        )
        for index, (label, var) in enumerate(rows):
            tk.Label(self, text=label, font=font).grid(row=index, column=0, sticky="w", padx=12, pady=4)
            ttk.Entry(self, textvariable=var, width=22).grid(row=index, column=1, padx=12, pady=4)
        tk.Label(self, textvariable=self.result_var, font=font, wraplength=420, justify="left").grid(
            row=6, column=0, columnspan=2, sticky="w", padx=12, pady=8
        )
        buttons = tk.Frame(self)
        buttons.grid(row=7, column=0, columnspan=2, pady=10)
        ttk.Button(buttons, text="先算应退", command=self._preview).pack(side="left", padx=6)
        ttk.Button(buttons, text="确认退租", command=self._confirm).pack(side="left", padx=6)
        ttk.Button(buttons, text="取消", command=self.destroy).pack(side="left", padx=6)

    def _preview_data(self) -> dict[str, Any]:
        return db.preview_checkout(
            int(self.room["id"]),
            self.date_var.get(),
            self.water_var.get(),
            self.electric_var.get(),
            self.hot_var.get(),
            self.deduct_var.get() or 0,
            self.note_var.get(),
        )

    def _preview(self) -> None:
        try:
            data = self._preview_data()
        except Exception as exc:
            messagebox.showerror("无法计算", str(exc), parent=self)
            return
        refund = float(data["refund_amount"])
        if refund >= 0:
            tail = f"应退押金 {money_text(refund)}"
        else:
            tail = f"押金不够扣，租客还应补 {money_text(-refund)}"
        self.result_var.set(
            f"末期账单 {money_text(data['final_total'])}；"
            f"未结合计 {money_text(data['unpaid_amount'])}；"
            f"押金 {money_text(data['deposit'])}；"
            f"扣款 {money_text(data['deduction_amount'])}。{tail}。"
        )

    def _confirm(self) -> None:
        try:
            data = db.checkout_room(
                int(self.room["id"]),
                self.date_var.get(),
                self.water_var.get(),
                self.electric_var.get(),
                self.hot_var.get(),
                self.deduct_var.get() or 0,
                self.note_var.get(),
            )
        except Exception as exc:
            messagebox.showerror("退租失败", str(exc), parent=self)
            return
        path = exporter.export_settlement_html(data)
        self.saved = True
        messagebox.showinfo(
            "退租完成",
            f"房源已改为空置。结算单已保存：\n{path}",
            parent=self,
        )
        self.destroy()


class MoveInDialog(tk.Toplevel):
    def __init__(self, master: tk.Misc, room: dict) -> None:
        super().__init__(master)
        self.room = room
        self.saved = False
        self.title(f"新租客入住 · {room.get('room_no')}")
        self.transient(master.winfo_toplevel())
        font = getattr(master, "font_body", None)
        today = dt.date.today().isoformat()
        self.vars = {
            "tenant_name": tk.StringVar(),
            "phone": tk.StringVar(),
            "monthly_rent": tk.StringVar(value=str(room.get("monthly_rent") or "")),
            "deposit": tk.StringVar(value=str(room.get("monthly_rent") or "")),
            "start_date": tk.StringVar(value=today),
            "end_date": tk.StringVar(),
            "next_pay_date": tk.StringVar(value=today),
            "water": tk.StringVar(),
            "electric": tk.StringVar(),
            "hot_water": tk.StringVar(),
        }
        labels = (
            ("新租客", "tenant_name"),
            ("电话", "phone"),
            ("月租金", "monthly_rent"),
            ("押金", "deposit"),
            ("起租日", "start_date"),
            ("合同到期日", "end_date"),
            ("下次交租日", "next_pay_date"),
            ("水表底数", "water"),
            ("电表底数", "electric"),
            ("热水表底数", "hot_water"),
        )
        for index, (label, key) in enumerate(labels):
            tk.Label(self, text=label, font=font).grid(row=index, column=0, sticky="w", padx=12, pady=3)
            ttk.Entry(self, textvariable=self.vars[key], width=22).grid(row=index, column=1, padx=12, pady=3)
        buttons = tk.Frame(self)
        buttons.grid(row=len(labels), column=0, columnspan=2, pady=10)
        ttk.Button(buttons, text="确认入住", command=self._save).pack(side="left", padx=6)
        ttk.Button(buttons, text="取消", command=self.destroy).pack(side="left", padx=6)

    def _save(self) -> None:
        try:
            db.move_in_tenant(
                int(self.room["id"]),
                self.vars["tenant_name"].get(),
                self.vars["phone"].get(),
                self.vars["monthly_rent"].get() or 0,
                self.vars["deposit"].get() or 0,
                self.vars["start_date"].get(),
                self.vars["end_date"].get(),
                self.vars["next_pay_date"].get(),
                self.vars["water"].get(),
                self.vars["electric"].get(),
                self.vars["hot_water"].get(),
            )
        except Exception as exc:
            messagebox.showerror("入住失败", str(exc), parent=self)
            return
        self.saved = True
        self.destroy()


class BatchBillDialog(tk.Toplevel):
    def __init__(self, master: tk.Misc) -> None:
        super().__init__(master)
        self.title("本月批量抄表出账")
        self.transient(master.winfo_toplevel())
        self.geometry("760x480")
        font = getattr(master, "font_body", None)
        self.month_var = tk.StringVar(value=dt.date.today().strftime("%Y-%m"))
        top = tk.Frame(self)
        top.pack(fill="x", padx=12, pady=8)
        tk.Label(top, text="账单月份", font=font).pack(side="left")
        ttk.Entry(top, textvariable=self.month_var, width=12).pack(side="left", padx=8)
        self.progress_var = tk.StringVar(value="尚未生成")
        tk.Label(top, textvariable=self.progress_var, font=font).pack(side="left", padx=12)
        self.rows: list[dict[str, Any]] = []
        canvas = tk.Frame(self)
        canvas.pack(fill="both", expand=True, padx=12)
        header = ("房号", "上期水", "本次水", "上期电", "本次电", "上期热水", "本次热水")
        for col, text in enumerate(header):
            tk.Label(canvas, text=text, font=font).grid(row=0, column=col, padx=4, pady=2)
        rooms = db.list_rooms(db.ROOM_STATUS_RENTED)
        for index, room in enumerate(rooms, start=1):
            latest = db.get_latest_utility_readings(int(room["id"]))
            water = tk.StringVar()
            electric = tk.StringVar()
            hot = tk.StringVar()
            self.rows.append(
                {"room_id": int(room["id"]), "water": water, "electric": electric, "hot_water": hot}
            )
            values = (
                str(room.get("room_no") or ""),
                _prev(latest.get("water")),
                water,
                _prev(latest.get("electric")),
                electric,
                _prev(latest.get("hot_water")),
                hot,
            )
            for col, value in enumerate(values):
                if isinstance(value, tk.StringVar):
                    ttk.Entry(canvas, textvariable=value, width=10).grid(row=index, column=col, padx=3, pady=2)
                else:
                    tk.Label(canvas, text=value, font=font).grid(row=index, column=col, padx=3, pady=2)
        self.progress_var.set(f"待处理 {len(rooms)} 套在租房源")
        ttk.Button(self, text="生成这些账单", command=self._generate).pack(pady=8)

    def _generate(self) -> None:
        payload = [
            {
                "room_id": row["room_id"],
                "water": row["water"].get(),
                "electric": row["electric"].get(),
                "hot_water": row["hot_water"].get(),
            }
            for row in self.rows
        ]
        try:
            result = db.batch_create_bills(self.month_var.get(), payload)
        except Exception as exc:
            messagebox.showerror("批量出账失败", str(exc), parent=self)
            return
        done = len(result["done"])
        skipped = result["skipped"]
        self.progress_var.set(f"已生成 {done} / {result['total']}，跳过 {len(skipped)}")
        detail = "\n".join(f"{item['room_no']}：{item['reason']}" for item in skipped) or "全部完成"
        messagebox.showinfo("批量出账结果", detail, parent=self)


def _prev(item: dict | None) -> str:
    if not item or item.get("reading") is None:
        return "—"
    return str(item["reading"])
