"""租房管理 V1.0 —— iCalendar (.ics)、账单 CSV 与可打印账单 HTML 导出。

仅使用 Python 标准库。默认导出目录为程序目录下的 ``exports/``：
源码运行时是项目目录，PyInstaller 打包后是 ``.exe`` 所在目录。

导出的 .ics 使用 UTF-8 编码和 CRLF 换行，事件定在日期当天 09:00，
VALARM 使用 ``TRIGGER;RELATED=START:-P1D``，即提前一天 09:00 提醒。
账单 CSV 使用 ``utf-8-sig`` 编码，方便 Windows Excel 双击打开。
账单打印 HTML 使用 UTF-8 编码，包含 A4/A5 打印样式、自动打印脚本，
并可在程序目录存在 ``stamp.png`` 时把收款人印章以 base64 内嵌到签章区。
"""

from __future__ import annotations

import base64
import csv
import datetime as dt
import html
import math
import os
import re
import sys
import webbrowser
from pathlib import Path
from typing import Any, Mapping, Sequence

import database as db


def _application_dir() -> str:
    """返回程序目录：源码运行取本文件目录，打包后取 exe 所在目录。"""
    if getattr(sys, "frozen", False):
        executable = getattr(sys, "executable", "")
        if executable:
            return os.path.dirname(os.path.abspath(executable))
    return os.path.dirname(os.path.abspath(__file__))


APP_DIR = _application_dir()
EXPORT_DIR = os.path.join(APP_DIR, "exports")

_INVALID_FILENAME_CHARS = re.compile(r'[\\/:*?"<>|\r\n]+')
_ISO_DATE_PATTERN = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_ICS_LINE_LIMIT = 75
_UID_DOMAIN = "rent-manager.local"

_PRINT_STYLE = """
:root { color-scheme: light; }
* { box-sizing: border-box; }
html, body { margin: 0; padding: 0; }
body {
  background: #F5F3EE;
  color: #1B222C;
  font-family: "PingFang SC", "Microsoft YaHei UI", "Microsoft YaHei",
               "Noto Sans CJK SC", "Source Han Sans SC", sans-serif;
  font-size: 15px;
  line-height: 1.68;
  padding: 28px 18px 52px;
}
.toolbar {
  max-width: 192mm;
  margin: 0 auto 16px;
  display: flex;
  align-items: center;
  gap: 14px;
  background: #FFFFFF;
  border: 1px solid #E3DED4;
  border-radius: 12px;
  padding: 12px 16px;
  box-shadow: 0 8px 24px rgba(27, 34, 44, .06);
}
.toolbar button {
  border: 0;
  border-radius: 8px;
  background: #1E4E79;
  color: #FFFFFF;
  padding: 10px 22px;
  font: inherit;
  font-weight: 700;
  cursor: pointer;
  transition: background .15s ease;
}
.toolbar button:hover { background: #163B5C; }
.toolbar span { color: #5C6470; font-size: 13px; }
.receipt {
  max-width: 192mm;
  margin: 0 auto;
  background: #FFFFFF;
  color: #1B222C;
  padding: 15mm 17mm;
  border: 1px solid #E3DED4;
  border-top: 5px solid #1E4E79;
  border-radius: 6px;
  box-shadow: 0 20px 54px rgba(27, 34, 44, .10);
}
.head {
  text-align: center;
  padding-bottom: 12px;
  border-bottom: 2px solid #1E4E79;
}
h1 {
  margin: 0;
  font-size: 26px;
  line-height: 1.35;
  letter-spacing: 3px;
  font-weight: 800;
  color: #1B222C;
}
.subhead {
  margin-top: 10px;
  display: flex;
  flex-wrap: wrap;
  justify-content: center;
  gap: 6px 24px;
  color: #5C6470;
  font-size: 14px;
}
.subhead strong { color: #1B222C; font-weight: 700; }
.cycle {
  margin: 18px 0 16px;
  padding: 14px 18px;
  border: 1px solid #E3DED4;
  border-left: 5px solid #1E4E79;
  border-radius: 4px;
  background: #F8F6F1;
}
.cycle-title {
  color: #5C6470;
  font-size: 12px;
  font-weight: 700;
  letter-spacing: 1px;
}
.cycle-range {
  margin-top: 3px;
  font-size: 20px;
  font-weight: 800;
  color: #1E4E79;
  letter-spacing: .3px;
}
.cycle-note {
  margin-top: 4px;
  color: #3F4854;
  font-size: 13px;
  white-space: pre-wrap;
}
table.fees {
  width: 100%;
  border-collapse: collapse;
  table-layout: fixed;
}
table.fees th, table.fees td {
  border: 1px solid #DDD8CE;
  padding: 10px 12px;
  vertical-align: top;
}
table.fees th {
  background: #F8F6F1;
  color: #3F4854;
  text-align: left;
  font-size: 14px;
  font-weight: 700;
}
table.fees td.item { width: 20%; font-weight: 700; color: #1B222C; }
table.fees td.detail { width: 50%; color: #3F4854; font-size: 14px; }
table.fees td.amount {
  width: 30%;
  text-align: right;
  white-space: nowrap;
  font-variant-numeric: tabular-nums;
  font-weight: 600;
}
.detail .sub { color: #5C6470; font-size: 12.5px; }
table.fees tfoot td { background: #F8F6F1; font-weight: 700; }
table.fees tfoot .total-label {
  text-align: right;
  font-size: 16px;
  color: #1B222C;
}
table.fees tfoot .total {
  font-size: 22px;
  font-weight: 800;
  color: #1E4E79;
}
.payment {
  margin-top: 18px;
  padding: 14px 16px;
  border: 1px solid #DDD8CE;
  border-radius: 4px;
  display: flex;
  flex-wrap: wrap;
  justify-content: space-between;
  gap: 16px;
  page-break-inside: avoid;
}
.payment-main { flex: 1 1 320px; min-width: 260px; }
.status {
  display: inline-block;
  font-size: 16px;
  font-weight: 800;
  padding: 4px 12px;
  border-radius: 6px;
}
.status.paid { color: #0F5132; background: #E7F6EE; }
.status.unpaid { color: #8A3D06; background: #FEF4E6; }
.pay-hint { margin-top: 8px; color: #5C6470; font-size: 13px; }
.signature {
  flex: 0 1 220px;
  text-align: center;
  border-left: 1px dashed #CFC9BC;
  padding-left: 16px;
}
.sig-title {
  color: #1B222C;
  font-size: 14px;
  font-weight: 700;
  letter-spacing: 1px;
}
.payee { margin-top: 4px; color: #3F4854; font-size: 13.5px; }
.pay-qr { margin-top: 16px; }
.qr-img { width: 132px; height: 132px; object-fit: contain; }
.stamp-box {
  position: relative;
  width: 132px;
  height: 132px;
  margin: 8px auto 0;
  border: 1px dashed #B5AEA1;
  border-radius: 4px;
  display: flex;
  align-items: center;
  justify-content: center;
  background: #FFFFFF;
}
.stamp-img {
  width: 100%;
  height: 100%;
  object-fit: contain;
  padding: 6px;
}
.stamp-empty {
  color: #8C8578;
  font-size: 12.5px;
  letter-spacing: 1px;
}
.sig-date { margin-top: 6px; color: #5C6470; font-size: 12.5px; }
.foot {
  margin-top: 18px;
  padding-top: 10px;
  border-top: 1px solid #E3DED4;
  color: #5C6470;
  font-size: 12px;
  text-align: center;
}
@media print {
  @page { size: auto; margin: 12mm; }
  html, body { background: #FFFFFF !important; }
  body { padding: 0 !important; font-size: 12.5px; }
  .no-print { display: none !important; }
  .receipt {
    max-width: none;
    width: 100%;
    margin: 0;
    padding: 0;
    border: 0;
    border-top: 4px solid #1E4E79;
    border-radius: 0;
    box-shadow: none;
  }
  .cycle, table.fees, .payment { page-break-inside: avoid; }
  .stamp-box, .status, table.fees, .cycle, .receipt {
    -webkit-print-color-adjust: exact;
    print-color-adjust: exact;
  }
  h1 { font-size: 23px; }
}
"""

_PRINT_AUTO_SCRIPT = """
<script>
  window.addEventListener("load", function () {
    window.setTimeout(function () {
      window.print();
    }, 450);
  });
</script>
"""


# ---------------------------------------------------------------------------
# 路径与格式辅助
# ---------------------------------------------------------------------------


_DEFAULT_APP_EXPORT_DIR = EXPORT_DIR


def _ensure_export_dir(folder: str | os.PathLike[str] | None = None) -> str:
    if folder is not None:
        base = folder
    elif EXPORT_DIR != _DEFAULT_APP_EXPORT_DIR:
        base = EXPORT_DIR
    else:
        db_dir = os.path.dirname(os.path.abspath(str(getattr(db, "DB_PATH", "") or "")))
        base = os.path.join(db_dir, "exports") if db_dir else EXPORT_DIR
    path = os.path.abspath(os.path.expanduser(os.fspath(base)))
    os.makedirs(path, exist_ok=True)
    return path


def ensure_export_dir() -> str:
    """创建并返回默认的 exports 目录。"""
    return _ensure_export_dir()


def _safe_filename_part(value: Any, fallback: str = "未命名") -> str:
    text = _INVALID_FILENAME_CHARS.sub("_", str(value or "")).strip()
    text = text.strip(" .")
    return text[:80] or fallback


def _unique_path(folder: str, base: str, extension: str) -> str:
    base = _safe_filename_part(base)
    candidate = os.path.join(folder, f"{base}{extension}")
    if not os.path.exists(candidate):
        return candidate
    index = 2
    while True:
        candidate = os.path.join(folder, f"{base}_{index}{extension}")
        if not os.path.exists(candidate):
            return candidate
        index += 1


def _parse_date(value: Any, label: str) -> dt.date:
    text = str(value or "").strip()
    if not text:
        raise ValueError(f"{label}为空，无法生成日历事件。")
    if not _ISO_DATE_PATTERN.fullmatch(text):
        raise ValueError(f"{label}格式不正确，应为 YYYY-MM-DD：{text}")
    try:
        return dt.date.fromisoformat(text)
    except (ValueError, OverflowError):
        raise ValueError(
            f"{label}格式不正确，应为 YYYY-MM-DD：{text}"
        ) from None


def _room_label(room: Mapping[str, Any]) -> str:
    room_no = str(room.get("room_no") or "").strip() or "未知房号"
    return room_no if room_no.endswith("室") else f"{room_no}室"


def _tenant_label(room: Mapping[str, Any], bill: Mapping[str, Any] | None = None) -> str:
    if bill is not None:
        snapshot = str(bill.get("tenant_name") or "").strip()
        if snapshot:
            return snapshot
    return str(room.get("tenant_name") or "").strip() or "未填租客"


def _money(value: Any) -> str:
    """打印/导出金额与界面一致：Decimal + ROUND_HALF_UP 到分。"""
    return db.format_money(value)


def _amount_for_title(value: Any) -> str:
    try:
        amount = db.quantize_money(value)
    except (ValueError, TypeError, OverflowError):
        return "0"
    if amount == amount.to_integral_value():
        return str(int(amount))
    return f"{amount:.2f}"


def _quantity_text(value: Any) -> str:
    """把读数/用量格式化为简洁文本；无值显示破折号。"""
    if value is None or str(value).strip() == "":
        return "—"
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return "—"
    if not math.isfinite(number):
        return "—"
    if abs(number - round(number)) < 0.005:
        return str(int(round(number)))
    return f"{number:.2f}"


def _html_text(value: Any) -> str:
    """对进入 HTML 的所有业务文本统一转义。"""
    return html.escape("" if value is None else str(value), quote=True)


def _image_data_uri(path: str) -> str:
    """把印章或收款码图片转成可内嵌的 data URI。读失败时返回空串。"""
    try:
        if not path or not os.path.isfile(path):
            return ""
        with open(path, "rb") as handle:
            payload = handle.read()
        if not payload:
            return ""
        if payload.startswith(b"\x89PNG\r\n\x1a\n"):
            mime = "image/png"
        elif payload.startswith(b"\xff\xd8"):
            mime = "image/jpeg"
        elif payload.startswith(b"GIF87a") or payload.startswith(b"GIF89a"):
            mime = "image/gif"
        else:
            return ""
        encoded = base64.b64encode(payload).decode("ascii")
        return f"data:{mime};base64,{encoded}"
    except (OSError, ValueError):
        return ""


def _load_stamp_data_uri() -> str:
    """优先读数据目录里用户选的印章，其次兼容程序目录里的 stamp.png。"""
    from rentmgr.services.receipts import stamp_image_path

    return _image_data_uri(stamp_image_path())


def _load_qr_data_uri() -> str:
    from rentmgr.services.receipts import qr_image_path

    return _image_data_uri(qr_image_path())


def _load_signature_data_uri() -> str:
    from rentmgr.services.receipts import signature_image_path

    return _image_data_uri(signature_image_path())


def _personal_seal_svg(name: str) -> str:
    """生成传统朱红四字方章 SVG（如：张伟之印 / 房东之印）。"""
    clean = "".join(ch for ch in (name or "").strip() if not ch.isspace())
    if not clean:
        clean = "房东"
    if len(clean) == 1:
        chars = [clean, "氏", "之", "印"]
    elif len(clean) == 2:
        chars = [clean[0], clean[1], "之", "印"]
    elif len(clean) == 3:
        chars = [clean[0], clean[1], clean[2], "印"]
    else:
        chars = list(clean[:4])
    # 传统方章自右向左竖排：右上[0] 右下[1] 左上[2] 左下[3]
    c0, c1, c2, c3 = (_html_text(c) for c in chars)
    return (
        '<svg viewBox="0 0 120 120" width="84" height="84" '
        'style="display:block;transform:rotate(-6deg);opacity:.88" '
        'role="img" aria-label="个人收款印章">'
        '<rect x="6" y="6" width="108" height="108" rx="8" fill="none" '
        'stroke="#B83828" stroke-width="5"/>'
        '<rect x="13" y="13" width="94" height="94" rx="4" fill="none" '
        'stroke="#B83828" stroke-width="1.6"/>'
        '<g fill="#B83828" font-family="KaiTi, STKaiti, FangSong, serif" '
        'font-weight="800" font-size="34" text-anchor="middle">'
        f'<text x="82" y="50">{c0}</text>'
        f'<text x="82" y="94">{c1}</text>'
        f'<text x="38" y="50">{c2}</text>'
        f'<text x="38" y="94">{c3}</text>'
        "</g></svg>"
    )


def _reading_detail_html(
    previous: Any, current: Any, usage: Any, unit: str
) -> str:
    """生成读数/用量单元格 HTML；动态值全部转义。

    空读数不要显示成“— → —”，而应明确标注未抄表或首次底数。
    """
    if previous is None and current is None:
        return '<span class="sub">未抄表（本期无需计费）</span>'
    if previous is None:
        return (
            f"首次底数 {_html_text(_quantity_text(current))}"
            f'（<span class="sub">本期用量 0 {_html_text(unit)}，'
            "下期开始计费</span>）"
        )
    if current is None:
        return (
            f"本期未抄表（上期 {_html_text(_quantity_text(previous))}，"
            '<span class="sub">本期不计费</span>）'
        )
    return (
        f"上期 {_html_text(_quantity_text(previous))} "
        f"→ 本期 {_html_text(_quantity_text(current))}"
        f'<br><span class="sub">用量 '
        f"{_html_text(_quantity_text(usage))} {_html_text(unit)}</span>"
    )


# ---------------------------------------------------------------------------
# iCalendar 生成
# ---------------------------------------------------------------------------


def _ics_escape(value: Any) -> str:
    text = "" if value is None else str(value)
    return (
        text.replace("\\", "\\\\")
        .replace(";", "\\;")
        .replace(",", "\\,")
        .replace("\r\n", "\\n")
        .replace("\n", "\\n")
        .replace("\r", "\\n")
    )


def _fold_line(line: str) -> list[str]:
    """按 RFC 5545 的 75 字节限制折行，不切断 UTF-8 字符。"""
    if len(line.encode("utf-8")) <= _ICS_LINE_LIMIT:
        return [line]

    physical: list[str] = []
    current: list[str] = []
    current_bytes = 0
    prefix_bytes = 0

    for char in line:
        char_bytes = len(char.encode("utf-8"))
        if current_bytes + char_bytes > _ICS_LINE_LIMIT - prefix_bytes:
            physical.append((" " if physical else "") + "".join(current))
            current = [char]
            current_bytes = char_bytes
            prefix_bytes = 1
        else:
            current.append(char)
            current_bytes += char_bytes

    if current:
        physical.append((" " if physical else "") + "".join(current))
    return physical


def _serialize_calendar(events: Sequence[Mapping[str, Any]]) -> str:
    stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//Rent Manager V1.0//CN//",
        "CALSCALE:GREGORIAN",
        "METHOD:PUBLISH",
        f"X-WR-CALNAME:{_ics_escape('租房管理提醒')}",
    ]

    for event in events:
        start: dt.datetime = event["start"]
        end: dt.datetime = event["end"]
        summary = str(event["summary"])
        description = str(event["description"])
        lines.extend(
            [
                "BEGIN:VEVENT",
                f"UID:{event['uid']}",
                f"DTSTAMP:{stamp}",
                f"DTSTART:{start.strftime('%Y%m%dT%H%M%S')}",
                f"DTEND:{end.strftime('%Y%m%dT%H%M%S')}",
                f"SUMMARY:{_ics_escape(summary)}",
                f"DESCRIPTION:{_ics_escape(description)}",
                f"LOCATION:{_ics_escape(event.get('location', ''))}",
                "STATUS:CONFIRMED",
                "TRANSP:OPAQUE",
                "BEGIN:VALARM",
                "ACTION:DISPLAY",
                f"DESCRIPTION:{_ics_escape(summary)}",
                "TRIGGER;RELATED=START:-P1D",
                "END:VALARM",
                "END:VEVENT",
            ]
        )

    lines.append("END:VCALENDAR")

    physical: list[str] = []
    for line in lines:
        physical.extend(_fold_line(line))
    return "\r\n".join(physical) + "\r\n"


def _make_event(
    day: dt.date,
    summary: str,
    description: str,
    uid: str,
    location: str = "",
) -> dict[str, Any]:
    start = dt.datetime.combine(day, dt.time(9, 0))
    return {
        "start": start,
        "end": start + dt.timedelta(minutes=30),
        "summary": summary,
        "description": description,
        "uid": uid,
        "location": location,
    }


def _bill_event(bill: Mapping[str, Any], room: Mapping[str, Any]) -> dict[str, Any]:
    due = _parse_date(bill.get("due_date"), "账单应交日期")
    room_label = _room_label(room)
    tenant = _tenant_label(room, bill)
    amount = _amount_for_title(bill.get("total_amount"))
    summary = f"收租提醒：{room_label}（{tenant}）应交{amount}元"
    status = str(bill.get("status") or "")
    rent_start = str(bill.get("rent_start_date") or "").strip()
    rent_end = str(bill.get("rent_end_date") or "").strip()
    if rent_start or rent_end:
        settlement_range = (
            f"{rent_start or '未填写'} 至 {rent_end or '未填写'}"
        )
    else:
        settlement_range = "未填写"
    calc_note = str(bill.get("rent_calc_note") or "").strip() or "未填写"
    description = "\n".join(
        [
            f"房号：{room.get('room_no')}",
            f"租客：{tenant}",
            f"账单月份：{bill.get('bill_month')}",
            f"房租：{_money(bill.get('rent_amount'))}",
            f"结算周期：{settlement_range}",
            f"租金计算说明：{calc_note}",
            f"水费：{_money(bill.get('water_fee'))}",
            f"热水费：{_money(bill.get('hot_water_fee'))}"
            f"（用量 {_quantity_text(bill.get('hot_water_usage'))} 吨）",
            f"电费：{_money(bill.get('electric_fee'))}",
            f"杂费：{_money(bill.get('other_fee'))}",
            f"应收合计：{_money(bill.get('total_amount'))}",
            f"应交日期：{due.isoformat()}",
            f"收款状态：{status}",
        ]
    )
    return _make_event(
        due,
        summary,
        description,
        uid=f"bill-{bill.get('id')}@{_UID_DOMAIN}",
        location=str(room.get("room_no") or ""),
    )


def _room_events(room: Mapping[str, Any]) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = []
    room_label = _room_label(room)
    tenant = _tenant_label(room)
    room_id = room.get("id")
    next_pay_text = str(room.get("next_pay_date") or "").strip()
    end_text = str(room.get("end_date") or "").strip()
    rent_value = room.get("monthly_rent") or 0
    rent_text = _money(rent_value)

    if next_pay_text:
        next_pay = _parse_date(next_pay_text, "下次交租日")
        cycle_months = db.pay_cycle_months(room)
        try:
            monthly_rent = db.money_float(rent_value, "monthly_rent")
            rent_amount = db.money_float(
                db.quantize_money(monthly_rent) * cycle_months, "period_rent"
            )
        except (TypeError, ValueError, OverflowError):
            rent_amount = 0.0
        amount_part = (
            f"应交{_amount_for_title(rent_amount)}元"
            if rent_amount > 0
            else ""
        )
        summary = f"收租提醒：{room_label}（{tenant}）{amount_part}".rstrip()
        description = "\n".join(
            [
                f"房号：{room.get('room_no')}",
                f"租客：{tenant}",
                f"下次交租日：{next_pay.isoformat()}",
                f"月租金：{rent_text}（每 {cycle_months} 个月一付，本期应交 ¥{rent_amount:.2f}）",
                f"合同到期日：{end_text or '未填写'}",
            ]
        )
        events.append(
            _make_event(
                next_pay,
                summary,
                description,
                uid=f"room-{room_id}-rent@{_UID_DOMAIN}",
                location=str(room.get("room_no") or ""),
            )
        )

    if end_text:
        end_date = _parse_date(end_text, "合同到期日")
        summary = f"合同到期提醒：{room_label}（{tenant}）"
        description = "\n".join(
            [
                f"房号：{room.get('room_no')}",
                f"租客：{tenant}",
                f"合同到期日：{end_date.isoformat()}",
                f"月租金：{rent_text}",
                f"下次交租日：{next_pay_text or '未填写'}",
            ]
        )
        events.append(
            _make_event(
                end_date,
                summary,
                description,
                uid=f"room-{room_id}-contract@{_UID_DOMAIN}",
                location=str(room.get("room_no") or ""),
            )
        )

    if not events:
        raise ValueError("该房源没有填写下次交租日或合同到期日，无法导出日历。")
    return events


def _write_ics(
    events: Sequence[Mapping[str, Any]],
    base_name: str,
    export_dir: str | os.PathLike[str] | None = None,
) -> str:
    folder = _ensure_export_dir(export_dir)
    path = _unique_path(folder, base_name, ".ics")
    content = _serialize_calendar(events)
    with open(path, "wb") as handle:
        handle.write(content.encode("utf-8"))
    return path


# ---------------------------------------------------------------------------
# 对外导出接口
# ---------------------------------------------------------------------------


def export_bill_ics(
    bill_id: int, export_dir: str | os.PathLike[str] | None = None
) -> str:
    """导出单条账单的收租提醒日历，返回 .ics 绝对路径。"""
    try:
        bill_id = int(bill_id)
    except (TypeError, ValueError):
        raise ValueError("账单 ID 无效。") from None
    bill = db.get_bill(bill_id)
    if bill is None:
        raise ValueError("账单不存在，可能已被删除。")
    room = db.get_room(int(bill["room_id"]))
    if room is None:
        raise ValueError("账单对应的房源不存在。")

    event = _bill_event(bill, room)
    base_name = f"收租提醒_{room.get('room_no')}_{bill.get('bill_month')}"
    return _write_ics([event], base_name, export_dir)


def export_room_ics(
    room_id: int, export_dir: str | os.PathLike[str] | None = None
) -> str:
    """导出某个房源的“下次交租日 + 合同到期日”日历。"""
    try:
        room_id = int(room_id)
    except (TypeError, ValueError):
        raise ValueError("房源 ID 无效。") from None
    room = db.get_room(room_id)
    if room is None:
        raise ValueError("房源不存在，可能已被删除。")

    events = _room_events(room)
    base_name = f"交租与合同日历_{room.get('room_no')}"
    return _write_ics(events, base_name, export_dir)


def _csv_number(value: Any) -> str:
    if value is None or str(value).strip() == "":
        return ""
    try:
        number = db.quantize_money(value)
    except (TypeError, ValueError, OverflowError):
        return ""
    return f"{number:.2f}"


def export_bills_csv(
    records: Sequence[Mapping[str, Any]] | None = None,
    export_dir: str | os.PathLike[str] | None = None,
) -> str:
    """导出全部账单为 utf-8-sig CSV，返回文件绝对路径。"""
    rows = list(records) if records is not None else db.list_bills()
    folder = _ensure_export_dir(export_dir)
    timestamp = dt.datetime.now().strftime("%Y%m%d_%H%M%S")
    path = _unique_path(folder, f"账单记录_{timestamp}", ".csv")

    headers = (
        "账单ID",
        "房号",
        "租客",
        "账单月份",
        "房租",
        "用水量",
        "水费",
        "用电量",
        "电费",
        "其他费用",
        "合计金额",
        "已收金额",
        "抹零金额",
        "收款方式",
        "应交日期",
        "状态",
        "实收日期",
        "抄表日期",
        "上期水表",
        "本期水表",
        "上期电表",
        "本期电表",
        "结算开始日",
        "结算结束日",
        "租金计算说明",
        "热水用量",
        "热水费",
        "上期热水表",
        "本期热水表",
    )

    with open(path, "w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(headers)
        for bill in rows:
            writer.writerow(
                (
                    bill.get("id", ""),
                    bill.get("room_no", ""),
                    bill.get("tenant_name", ""),
                    bill.get("bill_month", ""),
                    _csv_number(bill.get("rent_amount")),
                    _csv_number(bill.get("water_usage")),
                    _csv_number(bill.get("water_fee")),
                    _csv_number(bill.get("electric_usage")),
                    _csv_number(bill.get("electric_fee")),
                    _csv_number(bill.get("other_fee")),
                    _csv_number(bill.get("total_amount")),
                    _csv_number(bill.get("paid_amount")),
                    _csv_number(bill.get("waive_amount")),
                    bill.get("payment_method", ""),
                    bill.get("due_date", ""),
                    bill.get("status", ""),
                    bill.get("paid_date", ""),
                    bill.get("reading_date", ""),
                    _csv_number(bill.get("prev_water_reading")),
                    _csv_number(bill.get("current_water_reading")),
                    _csv_number(bill.get("prev_electric_reading")),
                    _csv_number(bill.get("current_electric_reading")),
                    bill.get("rent_start_date", ""),
                    bill.get("rent_end_date", ""),
                    bill.get("rent_calc_note", ""),
                    _csv_number(bill.get("hot_water_usage")),
                    _csv_number(bill.get("hot_water_fee")),
                    _csv_number(bill.get("prev_hot_water_reading")),
                    _csv_number(bill.get("current_hot_water_reading")),
                )
            )
    return path


def export_bill_print_html(
    bill_id: int,
    payee_name: str = "",
    export_dir: str | os.PathLike[str] | None = None,
    *,
    include_qr: bool = True,
) -> str:
    """生成适合 A4/A5 直接打印/另存 PDF 的中文房租收据 HTML。

    返回 HTML 文件绝对路径；动态文本全部经过 HTML 转义。
    """
    try:
        bill_id = int(bill_id)
    except (TypeError, ValueError):
        raise ValueError("账单 ID 无效。") from None

    bill = db.get_bill(bill_id)
    if bill is None:
        raise ValueError("账单不存在，可能已被删除。")
    room = db.get_room(int(bill["room_id"]))
    if room is None:
        raise ValueError("账单对应的房源不存在。")

    folder = _ensure_export_dir(export_dir)
    payee = str(payee_name or "").strip()
    room_label = _room_label(room)
    tenant = _tenant_label(room, bill)
    bill_month = str(bill.get("bill_month") or "").strip()
    print_date = dt.date.today().isoformat()

    rent_start = str(bill.get("rent_start_date") or "").strip()
    rent_end = str(bill.get("rent_end_date") or "").strip()
    if rent_start or rent_end:
        settlement_range = (
            f"{rent_start or '未填写'} 至 {rent_end or '未填写'}"
        )
    else:
        settlement_range = "未单独记录（按账单月份计收）"
    calc_note = str(bill.get("rent_calc_note") or "").strip() or "未填写"

    status = str(bill.get("status") or db.BILL_STATUS_UNPAID).strip()
    is_paid = status == db.BILL_STATUS_PAID
    paid_date = str(bill.get("paid_date") or "").strip() or "未填写"
    outstanding = db.bill_outstanding(bill)
    if is_paid:
        payment_text = f"收款状态：已收（实收日期：{paid_date}）"
        status_class = "paid"
        pay_hint = "本结算单对应款项已结清，请收款人签章确认。"
    elif status == db.BILL_STATUS_PARTIAL:
        payment_text = (
            f"收款状态：部分收（已收 {_money(bill.get('paid_amount'))}，"
            f"尚欠 {_money(outstanding)}，实收日期：{paid_date}）"
        )
        status_class = "unpaid"
        pay_hint = "款项尚未收齐，请收款后在下方签章区签字或盖章。"
    else:
        payment_text = f"收款状态：{status}（尚欠 {_money(outstanding)}）"
        status_class = "unpaid"
        pay_hint = "请收款后在下方签章区签字或盖章，并妥善留存。"
    waived = float(bill.get("waive_amount") or 0)
    if waived > 0:
        payment_text += f"；抹零 {_money(waived)}，不改房租和水电分项"
    method = str(bill.get("payment_method") or "").strip()
    if method:
        payment_text += f"；收款方式：{method}"

    fee_rows = [
        (
            "房租",
            _html_text("本期房租（结算周期见上方）"),
            _money(bill.get("rent_amount")),
        ),
        (
            "冷水费",
            _reading_detail_html(
                bill.get("prev_water_reading"),
                bill.get("current_water_reading"),
                bill.get("water_usage"),
                "吨",
            ),
            _money(bill.get("water_fee")),
        ),
        (
            "热水费",
            _reading_detail_html(
                bill.get("prev_hot_water_reading"),
                bill.get("current_hot_water_reading"),
                bill.get("hot_water_usage"),
                "吨",
            ),
            _money(bill.get("hot_water_fee")),
        ),
        (
            "电费",
            _reading_detail_html(
                bill.get("prev_electric_reading"),
                bill.get("current_electric_reading"),
                bill.get("electric_usage"),
                "度",
            ),
            _money(bill.get("electric_fee")),
        ),
        (
            "杂费",
            _html_text(
                str(bill.get("extra_fee_note") or "").strip()
                or "固定杂费及其他费用"
            ),
            _money(bill.get("other_fee")),
        ),
    ]
    rows_html = "\n".join(
        (
            '<tr><td class="item">{}</td>'
            '<td class="detail">{}</td>'
            '<td class="amount">{}</td></tr>'
        ).format(
            _html_text(item),
            detail_html,
            _html_text(amount),
        )
        for item, detail_html, amount in fee_rows
    )

    stamp_uri = _load_stamp_data_uri() if is_paid else ""
    sig_uri = _load_signature_data_uri()
    qr_uri = _load_qr_data_uri() if include_qr else ""
    if qr_uri:
        qr_html = (
            '<section class="pay-qr">'
            '<div class="sig-title">收款码</div>'
            f'<img class="qr-img" src="{qr_uri}" alt="收款码">'
            "<div>请用手机扫码付款。可在软件里把这张收款码另存为图片。</div>"
            "</section>"
        )
    else:
        qr_html = ""
    if stamp_uri:
        stamp_html = (
            f'<img class="stamp-img" src="{stamp_uri}" '
            'alt="收款人签章">'
        )
    elif is_paid or not include_qr:
        stamp_html = _personal_seal_svg(payee or "房东")
    else:
        stamp_html = (
            f'<span class="stamp-empty">'
            f'{_html_text("待收款签章")}'
            f"</span>"
        )
    if sig_uri:
        sig_html = (
            f'<img src="{sig_uri}" alt="电子签名" '
            'style="max-height:54px;max-width:160px;object-fit:contain;display:block;margin:6px auto 2px">'
        )
    else:
        sig_html = (
            '<div style="font-family:KaiTi,STKaiti,cursive,serif;font-size:26px;'
            'font-weight:700;color:#1b2e31;letter-spacing:4px;padding:6px 0 2px">'
            f'{_html_text(payee or "房东")}'
            "</div>"
        )
    payee_html = _html_text(payee or "________")
    sig_date_text = paid_date if is_paid and paid_date != "未填写" else print_date
    doc_title = "房租与水电收款单" if not include_qr else "房租及水电费用结算单"
    due_text = str(bill.get("due_date") or "").strip() or "未填写"

    document = f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{_html_text(doc_title)} - {_html_text(room_label)} {_html_text(bill_month)}</title>
  <style>{_PRINT_STYLE}</style>
</head>
<body>
  <div class="toolbar no-print">
    <button type="button" onclick="window.print()">立即打印 / 另存为 PDF</button>
    <span>页面加载后会自动打开打印窗口；如未弹出，请点击按钮。A4/A5 均可。</span>
  </div>

  <main class="receipt">
    <header class="head">
      <h1>{_html_text(doc_title)}</h1>
      <div class="subhead">
        <span>房号：<strong>{_html_text(room_label)}</strong></span>
        <span>租客：<strong>{_html_text(tenant)}</strong></span>
        <span>账单月份：<strong>{_html_text(bill_month)}</strong></span>
        <span>打印日期：{_html_text(print_date)}</span>
        <span>账单编号：{bill_id}</span>
      </div>
    </header>

    <section class="cycle">
      <div class="cycle-title">租金结算周期</div>
      <div class="cycle-range">{_html_text(settlement_range)}</div>
      <div class="cycle-note">计算说明：{_html_text(calc_note)}</div>
    </section>

    <table class="fees">
      <thead>
        <tr>
          <th>费用项目</th>
          <th>读数 / 用量说明</th>
          <th class="amount">金额（元）</th>
        </tr>
      </thead>
      <tbody>
{rows_html}
      </tbody>
      <tfoot>
        <tr>
          <td colspan="2" class="total-label">应收合计</td>
          <td class="amount total">{_html_text(_money(bill.get("total_amount")))}</td>
        </tr>
        <tr>
          <td colspan="2">应交日期</td>
          <td class="amount">{_html_text(due_text)}</td>
        </tr>
      </tfoot>
    </table>

    <section class="payment">
      <div class="payment-main">
        <div class="status {status_class}">{_html_text(payment_text)}</div>
        <div class="pay-hint">{_html_text(pay_hint)}</div>
      </div>
      <div class="signature">
        <div class="sig-title">收款人电子签名与个人章</div>
        <div class="payee">收款人：{payee_html}</div>
        {sig_html}
        <div class="stamp-box">{stamp_html}</div>
        <div class="sig-date">签署日期：{_html_text(sig_date_text)}</div>
      </div>
    </section>

    {qr_html}
    <footer class="foot">
      本结算单由租房管理软件生成，请核对各项费用后签章留存。
    </footer>
  </main>
  {_PRINT_AUTO_SCRIPT}
</body>
</html>
"""

    filename = (
        f"房租结算单_{bill_id}_"
        f"{_safe_filename_part(room.get('room_no'), '房号')}_"
        f"{_safe_filename_part(bill.get('bill_month'), '月份')}.html"
    )
    path = os.path.join(folder, filename)
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(document)
    return os.path.abspath(path)


def export_settlement_html(data: dict) -> str:
    """写出退租结算单。应退为负时写明租客还应补的金额。"""
    folder = ensure_export_dir()
    room = data.get("room") or {}
    refund = float(data.get("refund_amount") or 0)
    if refund >= 0:
        refund_line = f"应退押金：{_money(refund)}"
    else:
        refund_line = f"押金不够扣，租客还应补：{_money(-refund)}"
    document = f"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8"><title>退租结算单</title></head>
<body>
<h1>退租结算单</h1>
<p>房号：{_html_text(room.get('room_no'))}</p>
<p>租客：{_html_text(data.get('room', {}).get('tenant_name'))}</p>
<p>退租日期：{_html_text(data.get('checkout_date'))}</p>
<p>押金：{_money(data.get('deposit'))}</p>
<p>未结账单尚欠合计：{_money(data.get('unpaid_amount'))}</p>
<p>清洁/维修扣款：{_money(data.get('deduction_amount'))}</p>
<p>扣款说明：{_html_text(data.get('deduction_note'))}</p>
<p>{refund_line}</p>
<p>计算：应退 = 押金 − 未结尚欠 − 扣款。</p>
</body></html>
"""
    stem = (
        f"退租结算_{_safe_filename_part(room.get('room_no'), '房号')}_"
        f"{_safe_filename_part(data.get('checkout_date'), '日期')}"
    )
    path = _unique_path(folder, stem, ".html")
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(document)
    return os.path.abspath(path)


def print_bill(
    bill_id: int,
    payee_name: str = "",
    export_dir: str | os.PathLike[str] | None = None,
) -> str:
    """生成账单打印 HTML，并尝试用系统默认浏览器打开。"""
    path = export_bill_print_html(
        bill_id, payee_name=payee_name, export_dir=export_dir
    )
    try:
        webbrowser.open(Path(path).resolve().as_uri())
    except (webbrowser.Error, OSError):
        # 浏览器不可用时仍返回已生成文件，UI 可提示用户手动打开。
        pass
    return path


__all__ = [
    "APP_DIR",
    "EXPORT_DIR",
    "ensure_export_dir",
    "export_bill_ics",
    "export_room_ics",
    "export_bills_csv",
    "export_bill_print_html",
    "print_bill",
    "export_settlement_html",
]
