"""租房管家 · pywebview + Vue 3 桌面端入口。

运行方式：
- 生产模式（加载 frontend/dist）：python desktop_app.py
- 开发模式（连接 Vite dev server）：RENTMGR_DEV_URL=http://localhost:5173 python desktop_app.py
"""

from __future__ import annotations

import os
import platform
import subprocess
import sys
import threading
from pathlib import Path

import webview

import database as db
import exporter
import notifier
from rentmgr.api import RentManagerApi
from rentmgr.db.lock import InstanceLockError


def _show_startup_error(title: str, message: str) -> None:
    """在主窗口尚未打开时弹出启动错误，避免双开/损坏/缺少前端产物时静默崩溃。"""
    print(f"[{title}] {message}", file=sys.stderr)
    sys_name = platform.system()
    if sys_name == "Windows":
        try:
            import ctypes

            ctypes.windll.user32.MessageBoxW(0, str(message), str(title), 0x10)
            return
        except Exception:
            pass
    elif sys_name == "Darwin":
        try:
            safe_msg = str(message).replace("\\", "\\\\").replace('"', '\\"')
            safe_title = str(title).replace("\\", "\\\\").replace('"', '\\"')
            subprocess.run(
                [
                    "osascript",
                    "-e",
                    f'display dialog "{safe_msg}" with title "{safe_title}" buttons {{"确定"}} default button "确定" with icon stop',
                ],
                check=False,
                timeout=30,
            )
            return
        except Exception:
            pass
    try:
        import tkinter as tk
        from tkinter import messagebox

        root = tk.Tk()
        root.withdraw()
        messagebox.showerror(title, message, parent=root)
        root.destroy()
    except Exception:
        pass


def _start_notifier_thread() -> None:
    """在后台线程执行一次开机提醒检查（未启用邮件通知时直接跳过，不阻塞 UI）。"""
    def _worker() -> None:
        try:
            notifier.run_scheduled_check(force=False)
        except Exception:
            pass

    t = threading.Thread(target=_worker, name="rentmgr-notifier", daemon=True)
    t.start()


def _resolve_frontend_target() -> tuple[str, bool]:
    """返回 (前端入口地址或本地文件路径, 是否启用 pywebview 内置 HTTP 服务)。"""
    dev_url = os.environ.get("RENTMGR_DEV_URL", "").strip()
    if dev_url:
        return dev_url, False
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
    dist_index = base / "frontend" / "dist" / "index.html"
    if not dist_index.is_file():
        raise FileNotFoundError(
            f"未找到前端构建产物：{dist_index}\n"
            "请先在 frontend/ 目录执行 npm run build，或设置 RENTMGR_DEV_URL。"
        )
    # 生产构建使用 ES Module (<script type="module">)，直接走 file:// 会在
    # WKWebView/WebView2 触发 CORS 拦截，必须交给 pywebview 内置 HTTP 服务加载。
    return str(dist_index), True


def main() -> int:
    # P3-5：先抢占单实例锁，再执行数据目录迁移，避免双开首启并发迁移触发冲突。
    instance_lock: db.InstanceLock | None = None
    try:
        instance_lock = db.acquire_instance_lock()
    except InstanceLockError as exc:
        _show_startup_error("无法启动", str(exc))
        return 1
    except Exception as exc:
        _show_startup_error("启动失败", f"无法创建单实例锁：\n{exc}")
        return 1

    try:
        try:
            db.prepare_data_home()
        except db.DataHomeConflictError as exc:
            _show_startup_error("发现两份租房数据", str(exc))
            return 1
        except db.DatabaseIntegrityError as exc:
            _show_startup_error("数据库可能已损坏", str(exc))
            return 1
        except Exception as exc:
            _show_startup_error("启动失败", f"无法准备数据目录：\n{exc}")
            return 1

        try:
            db.init_db()
        except db.SchemaTooNewError as exc:
            _show_startup_error("数据库版本过新", str(exc))
            return 1
        except db.DatabaseIntegrityError as exc:
            _show_startup_error("数据库异常", str(exc))
            return 1
        except db.UpgradeBackupError as exc:
            _show_startup_error("升级前备份失败", str(exc))
            return 1
        except Exception as exc:
            _show_startup_error("初始化数据库失败", str(exc))
            return 1

        try:
            exporter.ensure_export_dir()
        except Exception:
            pass

        try:
            url, use_http_server = _resolve_frontend_target()
        except Exception as exc:
            _show_startup_error("缺少界面资源", str(exc))
            return 1

        _start_notifier_thread()

        api = RentManagerApi()
        window = webview.create_window(
            title="租房管家 · 长辈友好版",
            url=url,
            js_api=api,
            width=1360,
            height=860,
            min_size=(1024, 680),
        )
        api.attach_window(window)
        webview.start(
            debug=bool(os.environ.get("RENTMGR_DEBUG")),
            http_server=use_http_server,
        )
        return 0
    finally:
        try:
            db.rotate_shutdown_backups()
        except Exception:
            pass
        if instance_lock is not None:
            instance_lock.release()


if __name__ == "__main__":
    raise SystemExit(main())
