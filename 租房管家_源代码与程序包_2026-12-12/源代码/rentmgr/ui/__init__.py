"""桌面 UI 层（阶段 B5 从 main 迁出）。"""

from rentmgr.ui.app import RentApp
from rentmgr.ui.billing import BillingPage
from rentmgr.ui.dialogs import (
    MeterHistoryDialog,
    MeterReadingDialog,
    NotifySettingsDialog,
    RoomDialog,
)
from rentmgr.ui.formatters import (
    ReadingValidationError,
    add_one_month,
    chinese_month_text,
    chinese_today,
    date_text,
    days_text,
    default_rent_end_date,
    money_text,
    name_text,
    number_to_text,
    qty_text,
    should_offer_next_pay_advance,
)
from rentmgr.ui.theme import (
    APP_TITLE,
    BG,
    WEEKDAYS,
    _enable_windows_dpi_awareness,
)
from rentmgr.ui.widgets import WarningSection

__all__ = [
    "APP_TITLE",
    "BG",
    "BillingPage",
    "MeterHistoryDialog",
    "MeterReadingDialog",
    "NotifySettingsDialog",
    "ReadingValidationError",
    "RentApp",
    "RoomDialog",
    "WEEKDAYS",
    "WarningSection",
    "add_one_month",
    "chinese_month_text",
    "chinese_today",
    "date_text",
    "days_text",
    "default_rent_end_date",
    "money_text",
    "name_text",
    "number_to_text",
    "qty_text",
    "should_offer_next_pay_advance",
    "_enable_windows_dpi_awareness",
]
