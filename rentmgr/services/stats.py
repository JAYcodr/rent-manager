"""年度收支看板。只汇总账单上已有的已收和尚欠，不重算房租或水电。"""

from __future__ import annotations

from rentmgr.domain.money import money_float, sum_money
from rentmgr.repos.bills import list_bills
from rentmgr.repos.ledger import list_expenses
from rentmgr.services.payments import bill_outstanding


def _bill_collect_year(bill: dict) -> str:
    paid_date = str(bill.get("paid_date") or "").strip()
    if len(paid_date) >= 4 and paid_date[:4].isdigit():
        return paid_date[:4]
    month = str(bill.get("bill_month") or "")
    return month[:4]


def year_summary(year: int) -> dict:
    """返回某年的已收、欠收、支出和净收入。

    已收按实收日期所在年份合计 paid_amount；没有实收日期时改用账单月份。
    欠收按账单月份所在年份合计尚欠，尚欠 = 应收 − 已收 − 抹零。
    净收入 = 已收 − 支出。欠收单独列出，不计入净收入。
    """
    year_text = f"{int(year):04d}"
    collected_parts: list[float] = []
    outstanding_parts: list[float] = []
    for bill in list_bills():
        paid = float(bill.get("paid_amount") or 0)
        if paid > 0 and _bill_collect_year(bill) == year_text:
            collected_parts.append(paid)
        month = str(bill.get("bill_month") or "")
        if month.startswith(year_text):
            left = bill_outstanding(bill)
            if left > 0:
                outstanding_parts.append(left)
    expense_parts = [
        float(row.get("amount") or 0) for row in list_expenses(int(year))
    ]
    collected = money_float(sum_money(collected_parts, field="collected"))
    outstanding = money_float(sum_money(outstanding_parts, field="outstanding"))
    expenses = money_float(sum_money(expense_parts, field="expenses"))
    net = money_float(
        sum_money([collected, -expenses], field="net_income")
    )
    return {
        "year": int(year),
        "collected": collected,
        "outstanding": outstanding,
        "expenses": expenses,
        "net_income": net,
    }
