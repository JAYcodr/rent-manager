"""启动预警编排（门面 re-export）。"""

from __future__ import annotations

from rentmgr.repos.reminders import get_startup_warnings

__all__ = ["get_startup_warnings"]