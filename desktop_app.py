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
import tempfile
import threading
from pathlib import Path

# WebView2 自带的月份/日期选择器跟随浏览器界面语言；不指定时在中文系统上也会
# 显示 "March 2026" 这类英文月份，对长辈不友好。必须在创建窗口之前设置。
os.environ.setdefault("WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS", "--lang=zh-CN")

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
    """仅在桌面程序运行期间检查，首次延迟 10 秒，之后每 5 分钟检查。"""
    def _worker() -> None:
        import time
        time.sleep(10)
        while True:
            try:
                notifier.run_scheduled_check()
            except Exception:
                # 不让一次磁盘或数据库异常终止余下的定时检查。
                pass
            time.sleep(300)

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


def _write_selftest_log(message: str) -> None:
    """窗口版 exe 没有控制台，自检结果写到临时文件供 CI 读取。"""
    try:
        path = os.path.join(tempfile.gettempdir(), "rentmgr_selftest.log")
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(message + "\n")
    except OSError:
        pass


def _run_selftest() -> int:
    """打包后的冒烟自检：临时库 + 前端资源 + pywebview 平台模块，不打开窗口。"""
    old_db_path = db.DB_PATH
    tmp_dir = tempfile.mkdtemp(prefix="rentmgr_selftest_")
    try:
        db.DB_PATH = os.path.join(tmp_dir, "rent.db")
        db.init_db()
        if sys.platform == "win32":
            # 显式导入 Windows 后端，验证 PyInstaller 是否带上了 pythonnet/WebView2 DLL。
            import webview.platforms.edgechromium  # noqa: F401
        url, use_http_server = _resolve_frontend_target()
        api = RentManagerApi()
        result = api.get_dashboard()
        if not result.get("ok"):
            raise RuntimeError(str(result.get("error") or "get_dashboard failed"))
        kpis = result["data"]["kpis"]
        _write_selftest_log(
            "OK frontend=%s http_server=%s rooms=%s"
            % (url, use_http_server, kpis.get("total_rooms"))
        )
        return 0
    except Exception as exc:  # 打包缺模块/缺前端资源都走这里
        _write_selftest_log("FAILED %s: %s" % (type(exc).__name__, exc))
        return 1
    finally:
        db.DB_PATH = old_db_path


def _resolve_icon_path() -> str | None:
    """窗口图标：打包后从 exe 同级取，源码运行时从 installer/ 取。

    不传时 pywebview 会退回 ``sys.executable`` 的图标，源码运行就会显示
    Python 的蛇形图标，看起来不像正式程序。
    """
    bases: list[Path] = []
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        bases.append(Path(meipass))
    bases.append(Path(__file__).resolve().parent)
    for base in bases:
        for rel in ("app.ico", os.path.join("installer", "app.ico")):
            candidate = base / rel
            if candidate.is_file():
                return str(candidate)
    return None


def main() -> int:
    if "--selftest" in sys.argv:
        return _run_selftest()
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
            icon=_resolve_icon_path(),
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
