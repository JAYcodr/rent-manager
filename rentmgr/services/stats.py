"""年度收支看板。只汇总账单上已有的已收（按收款流水）和尚欠，不重算房租或水电。"""

from __future__ import annotations

from rentmgr.domain.money import money_float, sum_money
from rentmgr.repos.bills import list_bills
from rentmgr.repos.ledger import list_expenses
from rentmgr.services.payments import bill_outstanding, collected_amount_for_period


def year_summary(year: int) -> dict:
    """返回某年的已收、欠收、支出和净收入。

    已收按不可变收款流水的实际收款年份合计，不被后续跨年收款回溯改写。
    欠收按账单月份所在年份合计尚欠，尚欠 = 应收 − 已收 − 抹零。
    净收入 = 已收 − 支出。欠收单独列出，不计入净收入。
    """
    year_text = f"{int(year):04d}"
    outstanding_parts: list[float] = []
    for bill in list_bills():
        month = str(bill.get("bill_month") or "")
        if month.startswith(year_text):
            left = bill_outstanding(bill)
            if left > 0:
                outstanding_parts.append(left)
    expense_parts = [
        float(row.get("amount") or 0) for row in list_expenses(int(year))
    ]
    collected = collected_amount_for_period(year_text)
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
