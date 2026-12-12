"""租房管家 · pywebview + Vue 3 桌面端入口。

运行方式：
- 生产模式（加载 frontend/dist）：python desktop_app.py
- 开发模式（连接 Vite dev server）：RENTMGR_DEV_URL=http://localhost:5173 python desktop_app.py
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import webview

import database as db
import exporter
from rentmgr.api import RentManagerApi


def _resolve_frontend_url() -> str:
    dev_url = os.environ.get("RENTMGR_DEV_URL", "").strip()
    if dev_url:
        return dev_url
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
    dist_index = base / "frontend" / "dist" / "index.html"
    if not dist_index.is_file():
        raise FileNotFoundError(
            f"未找到前端构建产物：{dist_index}\n"
            "请先在 frontend/ 目录执行 npm run build，或设置 RENTMGR_DEV_URL。"
        )
    return dist_index.as_uri()


def main() -> int:
    db.prepare_data_home()
    instance_lock = db.acquire_instance_lock()
    try:
        db.init_db()
        try:
            exporter.ensure_export_dir()
        except Exception:
            pass

        api = RentManagerApi()
        url = _resolve_frontend_url()
        window = webview.create_window(
            title="租房管家 · 长辈友好版",
            url=url,
            js_api=api,
            width=1360,
            height=860,
            min_size=(1024, 680),
        )
        api.attach_window(window)
        webview.start(debug=bool(os.environ.get("RENTMGR_DEBUG")))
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
