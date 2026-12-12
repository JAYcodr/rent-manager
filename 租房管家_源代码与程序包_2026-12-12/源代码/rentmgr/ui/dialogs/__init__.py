"""UI 弹窗集合。"""

from rentmgr.ui.dialogs.meter import MeterReadingDialog
from rentmgr.ui.dialogs.meter_history import MeterHistoryDialog
from rentmgr.ui.dialogs.notify import NotifySettingsDialog
from rentmgr.ui.dialogs.room import RoomDialog

__all__ = [
    "MeterHistoryDialog",
    "MeterReadingDialog",
    "NotifySettingsDialog",
    "RoomDialog",
]
