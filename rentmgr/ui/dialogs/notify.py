"""手机通知配置弹窗。"""

from __future__ import annotations

import queue
import re
import threading
import tkinter as tk
from tkinter import messagebox, ttk
from typing import TYPE_CHECKING, Any, Callable

import notifier

from rentmgr.ui.theme import (
    BG,
    BORDER,
    CARD,
    INFO_BG,
    MUTED,
    TEXT,
    _normalize_mousewheel_delta,
    _platform_pt_offset,
)

if TYPE_CHECKING:
    from rentmgr.ui.app import RentApp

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
            font=(self.family, max(10, 9 + self.app.font_scale_offset)),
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
            font=(self.family, max(10, 9 + self.app.font_scale_offset)),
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
            font=(self.family, max(10, 9 + self.app.font_scale_offset)),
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

