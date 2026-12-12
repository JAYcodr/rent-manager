"""租房管家手机通知模块（QQ 邮箱 SMTP + 微信“QQ邮箱提醒”）。

只使用 Python 3.10+ 标准库，不依赖第三方包，也不依赖 Windows 任务计划。

配置文件 ``notify_config.json`` 与状态文件 ``notify_state.json`` 均放在
**数据目录**（与 rent.db 同目录），不要写程序目录：安装到 Program Files 后
程序目录对普通用户不可写。旧版本写在程序目录的文件会在首次读取时自动迁移。
配置和状态分开保存，方便把配置好的程序复制给家人，而不携带旧的发送状态。
"""

from __future__ import annotations

import datetime as dt
import json
import os
import re
import shutil
import smtplib
import socket
import ssl
import sys
import threading
from email.header import Header
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
from html import escape
from decimal import Decimal
from email.utils import formataddr, formatdate, make_msgid
from typing import Any, Mapping

import database as db
from rentmgr.db.connection_paths import _resolve_db_path


def _application_dir() -> str:
    """返回程序目录：源码运行取本文件目录，打包后取 exe 所在目录。"""
    if getattr(sys, "frozen", False):
        executable = getattr(sys, "executable", "")
        if executable:
            return os.path.dirname(os.path.abspath(executable))
    return os.path.dirname(os.path.abspath(__file__))


APP_DIR = _application_dir()

CONFIG_FILENAME = "notify_config.json"
STATE_FILENAME = "notify_state.json"

# 测试可原地赋值；生产默认写数据目录（见 _config_path/_state_path）。
CONFIG_PATH: str | None = None
STATE_PATH: str | None = None


def _data_dir() -> str:
    return os.path.dirname(os.path.abspath(_resolve_db_path()))


def _migrate_legacy(target: str, filename: str) -> None:
    """把旧版写在程序目录的配置/状态复制到数据目录（仅首次）。"""
    if os.path.exists(target):
        return
    legacy = os.path.join(APP_DIR, filename)
    if not os.path.isfile(legacy):
        return
    try:
        parent = os.path.dirname(target)
        if parent:
            os.makedirs(parent, exist_ok=True)
        shutil.copyfile(legacy, target)
    except OSError:
        pass


def _config_path() -> str:
    target = CONFIG_PATH or os.path.join(_data_dir(), CONFIG_FILENAME)
    _migrate_legacy(target, CONFIG_FILENAME)
    return target


def _state_path() -> str:
    target = STATE_PATH or os.path.join(_data_dir(), STATE_FILENAME)
    _migrate_legacy(target, STATE_FILENAME)
    return target

DEFAULT_CONFIG: dict[str, Any] = {
    "enabled": False,
    "smtp_host": "smtp.qq.com",
    "smtp_port": 465,
    "sender_email": "",
    "auth_code": "",
    "receiver_email": "",
    "send_time": "09:00",
    "pay_days": 0,
    "contract_days": 30,
    "skip_if_empty": True,
}

DEFAULT_STATE: dict[str, str] = {
    "last_sent_date": "",
    "last_attempt_time": "",
    "last_result": "",
}

_SEND_TIME_RE = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_STATE_LOCK = threading.Lock()
# SMTP 已接受但状态落盘失败时，在本次运行中优先补写状态，避免每五分钟重发。
_UNSAVED: dict[str, dict[str, Any]] = {}


class NotificationError(RuntimeError):
    """带中文说明的通知发送异常。"""


def _as_bool(value: Any, default: bool) -> bool:
    if isinstance(value, bool):
        return value
    if value is None:
        return default
    if isinstance(value, (int, float)):
        return bool(value)
    text = str(value).strip().lower()
    if text in {"1", "true", "yes", "on", "是", "开启"}:
        return True
    if text in {"0", "false", "no", "off", "否", "关闭"}:
        return False
    return default


def _as_int(value: Any, default: int) -> int:
    try:
        return int(str(value).strip())
    except (TypeError, ValueError, OverflowError):
        return default


def normalize_config(config: Mapping[str, Any] | None) -> dict[str, Any]:
    """合并默认值并规范字段类型；不负责验证用户是否填完整。"""
    source: Mapping[str, Any] = config or {}
    result = dict(DEFAULT_CONFIG)
    result["enabled"] = _as_bool(
        source.get("enabled"), bool(DEFAULT_CONFIG["enabled"])
    )
    result["smtp_host"] = str(
        source.get("smtp_host") or DEFAULT_CONFIG["smtp_host"]
    ).strip()
    result["smtp_port"] = _as_int(
        source.get("smtp_port"), int(DEFAULT_CONFIG["smtp_port"])
    )
    result["sender_email"] = str(source.get("sender_email") or source.get("smtp_user") or "").strip()
    # QQ 邮箱授权码是 16 位连续字符；从网页复制时常夹带空格或换行，统一去掉。
    result["auth_code"] = "".join(
        str(source.get("auth_code") or source.get("smtp_password") or "").split()
    )
    result["receiver_email"] = str(
        source.get("receiver_email") or source.get("to_email") or ""
    ).strip()
    result["send_time"] = str(
        source.get("send_time") or DEFAULT_CONFIG["send_time"]
    ).strip()
    result["pay_days"] = _as_int(
        source.get("pay_days"), int(DEFAULT_CONFIG["pay_days"])
    )
    result["contract_days"] = _as_int(
        source.get("contract_days"), int(DEFAULT_CONFIG["contract_days"])
    )
    result["skip_if_empty"] = _as_bool(
        source.get("skip_if_empty"), bool(DEFAULT_CONFIG["skip_if_empty"])
    )
    return result


def _atomic_write_json(path: str, payload: Mapping[str, Any]) -> None:
    directory = os.path.dirname(os.path.abspath(path))
    if directory:
        os.makedirs(directory, exist_ok=True)
    temporary = f"{path}.tmp"
    try:
        with open(temporary, "w", encoding="utf-8", newline="\n") as handle:
            json.dump(
                payload,
                handle,
                ensure_ascii=False,
                indent=2,
            )
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            try:
                os.remove(temporary)
            except OSError:
                pass


def save_config(config: Mapping[str, Any]) -> str:
    """保存通知配置，返回配置文件路径。"""
    target = _config_path()
    _atomic_write_json(target, normalize_config(config))
    return target


def load_config() -> dict[str, Any]:
    """读取配置；文件缺失或损坏时返回默认值，不覆盖原文件。"""
    try:
        with open(_config_path(), "r", encoding="utf-8") as handle:
            raw = json.load(handle)
    except FileNotFoundError:
        return dict(DEFAULT_CONFIG)
    except (OSError, ValueError, TypeError):
        return dict(DEFAULT_CONFIG)
    if not isinstance(raw, dict):
        return dict(DEFAULT_CONFIG)
    return normalize_config(raw)


def _history(state):
    entries = state.get("reminded", {})
    if not isinstance(entries, dict):
        return {}
    return {key: value for key, value in entries.items()
            if isinstance(key, str) and isinstance(value, str)}


def save_state(state: Mapping[str, Any]) -> str:
    normalized = dict(DEFAULT_STATE)
    for key in DEFAULT_STATE:
        normalized[key] = str(state.get(key) or "")
    normalized["reminded"] = _history(state)
    target = _state_path()
    _atomic_write_json(target, normalized)
    return target


def load_state() -> dict[str, Any]:
    """读取运行状态；文件缺失或损坏时返回空状态。"""
    try:
        with open(_state_path(), "r", encoding="utf-8") as handle:
            raw = json.load(handle)
    except FileNotFoundError:
        return dict(DEFAULT_STATE)
    except (OSError, ValueError, TypeError):
        return dict(DEFAULT_STATE)
    if not isinstance(raw, dict):
        return dict(DEFAULT_STATE)
    result = dict(DEFAULT_STATE)
    for key in DEFAULT_STATE:
        result[key] = str(raw.get(key) or "")
    result["reminded"] = _history(raw)
    return result


def ensure_files() -> None:
    """首次运行时创建默认配置文件与空状态文件。"""
    if not os.path.exists(_config_path()):
        save_config(DEFAULT_CONFIG)
    if not os.path.exists(_state_path()):
        save_state(DEFAULT_STATE)


def validate_config(
    config: Mapping[str, Any], require_credentials: bool = True
) -> dict[str, Any]:
    """校验配置并返回规范后的副本。

    require_credentials=False 适合“暂未启用”的保存场景；启用或发送邮件时
    必须提供发件邮箱、授权码等完整信息。
    """
    normalized = normalize_config(config)
    send_time = str(normalized["send_time"])
    if not _SEND_TIME_RE.fullmatch(send_time):
        raise NotificationError("每日推送时间格式不正确，请填写 HH:MM，例如 09:00。")
    if not 1 <= int(normalized["smtp_port"]) <= 65535:
        raise NotificationError("SMTP 端口必须是 1~65535 之间的整数。")
    if not str(normalized["smtp_host"]).strip():
        raise NotificationError("SMTP 服务器不能为空。")
    if int(normalized["pay_days"]) < 0:
        raise NotificationError("交租提前提醒天数不能为负数。")
    if int(normalized["contract_days"]) < 0:
        raise NotificationError("合同提前提醒天数不能为负数。")

    sender = str(normalized["sender_email"])
    receiver = str(normalized["receiver_email"])
    if sender and not _EMAIL_RE.fullmatch(sender):
        raise NotificationError("发件 QQ 邮箱格式不正确。")
    if receiver and not _EMAIL_RE.fullmatch(receiver):
        raise NotificationError("收件邮箱格式不正确；留空表示发给自己。")
    if require_credentials:
        if not sender:
            raise NotificationError("请填写发件 QQ 邮箱。")
        if not str(normalized["auth_code"]):
            raise NotificationError(
                "请填写 QQ 邮箱 SMTP 授权码。授权码不是 QQ 密码，"
                "需要在 QQ 邮箱网页版设置中生成。"
            )
    return normalized


def _money_text(value: Any) -> str:
    """通知邮件金额与界面一致：Decimal 四舍五入到分后再格式化。"""
    return db.format_money(value)


def _date_text(value: Any) -> str:
    text = str(value or "").strip()
    return text or "—"


def _name_text(value: Any) -> str:
    text = str(value or "").strip()
    return text or "—"


def _room_text(row: Mapping[str, Any]) -> str:
    room_no = str(row.get("room_no") or "").strip() or "—"
    tenant = _name_text(row.get("tenant_name"))
    return f"房号 {room_no} · 租客 {tenant}"


def _upcoming_days_text(value: Any) -> str:
    try:
        days = int(value)
    except (TypeError, ValueError, OverflowError):
        return "日期异常"
    if days < 0:
        return f"已逾期 {abs(days)} 天"
    if days == 0:
        return "今天"
    return f"还剩 {days} 天"


def _contract_days_text(value: Any) -> str:
    try:
        days = int(value)
    except (TypeError, ValueError, OverflowError):
        return "日期异常"
    if days < 0:
        return f"已过期 {abs(days)} 天"
    if days == 0:
        return "今天到期"
    return f"还剩 {days} 天"


def _overdue_days_text(value: Any) -> str:
    try:
        days = int(value)
    except (TypeError, ValueError, OverflowError):
        return "天数异常"
    if days <= 0:
        return "今天到期"
    return f"已逾期 {days} 天"


def _remaining(row):
    if row.get("outstanding_amount") is not None:
        return row["outstanding_amount"]
    from rentmgr.services.payments import bill_outstanding
    return bill_outstanding(row)


def _daily_data(config):
    warnings = db.get_startup_warnings(pay_days=config["pay_days"], contract_days=config["contract_days"])
    # 已开单（包括延期到提醒窗口之外的账单）不再重复提示出账。
    warnings["upcoming_pay_rooms"] = db.split_home_warnings(warnings)["issue_rooms"]
    return warnings


def sample_data():
    today = dt.date.today()
    def day(n):
        return (today + dt.timedelta(days=n)).isoformat()
    return dict(today=day(0),
        overdue_bills=[dict(room_no="301", tenant_name="陈女士", due_date=day(-3),
                            days_overdue=3, total_amount=1500, paid_amount=600)],
        due_soon_bills=[dict(room_no="502", tenant_name="王先生", due_date=day(0),
                             days_left=0, total_amount=1800)],
        upcoming_pay_rooms=[dict(room_no="203", tenant_name="李女士", next_pay_date=day(3),
                                 days_left=3, monthly_rent=1600)],
        expiring_contracts=[dict(room_no="406", tenant_name="周先生", end_date=day(12),
                                 days_left=12, monthly_rent=2100)])


def build_warning_html(data, *, sample=False):
    """单列、内联样式，无脚本、远程图片或外部字体。"""
    overdue = data.get("overdue_bills") or []
    soon = data.get("due_soon_bills") or []
    bills = [*overdue, *soon]
    total = sum((Decimal(str(_remaining(row))) for row in bills), Decimal(0))
    today = str(data.get("today") or dt.date.today())
    heading = "虚构示例" if sample else "租房管家"
    parts = [f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<body style="margin:0;background:#fff;color:#162f30;font:18px/1.45 'Microsoft YaHei',sans-serif">
<div style="max-width:530px;margin:auto;padding:16px;overflow-wrap:anywhere">
<div style="color:#145c51;font-size:16px;font-weight:bold">{heading}　{escape(today)}</div>
<h1 style="font-size:26px;margin:8px 0">收租清单</h1>
<b style="font-size:24px">本次待收合计　{_money_text(total)}</b>"""]
    groups = [
        ("已逾期", overdue, "due_date", "#a8331a"),
        ("近期收", soon, "due_date", "#136151"),
        ("待算租", data.get("upcoming_pay_rooms"), "next_pay_date", "#195481"),
        ("合同到期", data.get("expiring_contracts"), "end_date", "#704314"),
    ]
    if not any(rows for _, rows, *_ in groups):
        parts.append("<p>今天没有需要处理的事。</p>")
    for title, rows, field, color in groups:
        for row in rows or []:
            room = escape(_name_text(row.get("room_no")))
            tenant = escape(_name_text(row.get("tenant_name")))
            when = _date_text(row.get(field))
            label = title
            if field == "due_date" and when == today:
                label = "今天收"
            elif field == "end_date" and when != "—" and when < today:
                label = "合同已过期"
            try:
                date = dt.date.fromisoformat(when)
                day = date.strftime("%m月%d日" if when[:4] == today[:4] else "%Y年%m月%d日")
            except ValueError:
                day = "日期待核对"
            amount = ("还差 " + _money_text(_remaining(row)) if field == "due_date"
                      else "月租 " + _money_text(row.get("monthly_rent")))
            parts.append(f"""<div style="border-top:1px solid #b5ccc8;margin-top:12px;padding-top:10px"><b style="color:{color}">{label}</b>　{room} 室 · {tenant}<br><span style="color:#455f5d">{day}</span>　<b>{amount}</b></div>""")
    if sample:
        parts.append('<p style="font-size:16px">仅供比较排版，无需收款。</p>')
    parts.append("</div></body></html>")
    return "".join(parts)


def build_warning_message(
    warnings: Mapping[str, Any] | None,
) -> tuple[str, str, int]:
    """根据 db.get_startup_warnings() 的结果生成标题、正文和待办总数。

    正文只包含房号、租客、日期、金额和天数，不包含手机号、备注等隐私字段。
    """
    data: Mapping[str, Any] = warnings or {}
    today = str(data.get("today") or dt.date.today().isoformat())
    overdue = list(data.get("overdue_bills") or [])
    due_soon = list(data.get("due_soon_bills") or [])
    upcoming = list(data.get("upcoming_pay_rooms") or [])
    expiring = list(data.get("expiring_contracts") or [])

    sections: list[tuple[str, list[str]]] = [
        ("【未收账单（逾期/即将到期）】", []),
        ("【待交租/已逾期交租】", []),
        ("【合同即将到期/已过期】", []),
    ]

    for index, row in enumerate(overdue, start=1):
        sections[0][1].append(
            f"{index}. {_room_text(row)} · 应交日期 "
            f"{_date_text(row.get('due_date'))} · 金额 "
            f"{_money_text(_remaining(row))} · "
            f"{_overdue_days_text(row.get('days_overdue'))}"
        )
    for offset, row in enumerate(due_soon, start=1):
        index = len(overdue) + offset
        sections[0][1].append(
            f"{index}. {_room_text(row)} · 应交日期 "
            f"{_date_text(row.get('due_date'))} · 金额 "
            f"{_money_text(_remaining(row))} · "
            f"{_upcoming_days_text(row.get('days_left'))}"
        )

    for index, row in enumerate(upcoming, start=1):
        sections[1][1].append(
            f"{index}. {_room_text(row)} · 交租日 "
            f"{_date_text(row.get('next_pay_date'))} · 月租 "
            f"{_money_text(row.get('monthly_rent'))} · "
            f"{_upcoming_days_text(row.get('days_left'))}"
        )

    for index, row in enumerate(expiring, start=1):
        sections[2][1].append(
            f"{index}. {_room_text(row)} · 到期日 "
            f"{_date_text(row.get('end_date'))} · 月租 "
            f"{_money_text(row.get('monthly_rent'))} · "
            f"{_contract_days_text(row.get('days_left'))}"
        )

    total_count = (
        len(overdue) + len(due_soon) + len(upcoming) + len(expiring)
    )
    if total_count:
        subject = f"【租房管家】{today} 待办提醒（{total_count} 项）"
    else:
        subject = f"【租房管家】{today} 今日暂无待办"

    lines = [
        "租房管家每日提醒",
        f"日期：{today}",
        "",
    ]
    for heading, items in sections:
        lines.append(heading)
        if items:
            lines.extend(items)
        else:
            lines.append("无")
        lines.append("")

    if total_count:
        lines.append(f"共 {total_count} 项待办，请及时处理。")
    else:
        lines.append("今日暂无待办事项。")
    lines.append("")
    lines.append("本邮件由租房管家自动生成，请勿直接回复。")
    return subject, "\n".join(lines), total_count


def _recipient_email(config: Mapping[str, Any]) -> str:
    return (
        str(config.get("receiver_email") or "").strip()
        or str(config.get("sender_email") or "").strip()
    )


def _build_email_message(
    config: Mapping[str, Any], subject: str, body: str, *, html_body: str = ""
) -> tuple[Any, str, str]:
    sender = str(config.get("sender_email") or "").strip()
    receiver = _recipient_email(config)
    plain = MIMEText(body, "plain", "utf-8")
    if html_body:
        message = MIMEMultipart("alternative")
        message.attach(plain)
        message.attach(MIMEText(html_body, "html", "utf-8"))
    else:
        message = plain
    message["From"] = formataddr(
        (str(Header("租房管家", "utf-8")), sender)
    )
    message["To"] = receiver
    message["Subject"] = Header(subject, "utf-8")
    message["Date"] = formatdate(localtime=True)
    domain = sender.rsplit("@", 1)[-1] if "@" in sender else "qq.com"
    message["Message-ID"] = make_msgid(domain=domain)
    message["X-Mailer"] = "RentManager/1.0"
    return message, sender, receiver


def send_email_notification(
    config: Mapping[str, Any], subject: str, body: str, *, html_body: str = ""
) -> None:
    """通过 QQ 邮箱 SMTP_SSL 发送邮件（保留纯文本兼容版本）。

    失败时统一抛出 NotificationError，异常信息为可操作的中文提示。
    """
    normalized = validate_config(config, require_credentials=True)
    sender = str(normalized["sender_email"])
    receiver = _recipient_email(normalized)
    message, _sender, _receiver = _build_email_message(
        normalized, subject, body, html_body=html_body
    )
    host = str(normalized["smtp_host"])
    port = int(normalized["smtp_port"])
    auth_code = str(normalized["auth_code"])

    server: Any = None
    try:
        context = ssl.create_default_context()
        server = smtplib.SMTP_SSL(
            host,
            port,
            timeout=15,
            context=context,
        )
        server.login(sender, auth_code)
        server.sendmail(sender, [receiver], message.as_string())
    except smtplib.SMTPAuthenticationError as exc:
        raise NotificationError(
            "QQ 邮箱 SMTP 认证失败：请检查发件QQ邮箱和 SMTP授权码，"
            "授权码不是 QQ 登录密码；并确认 QQ 邮箱已开启 SMTP 服务。"
        ) from exc
    except smtplib.SMTPRecipientsRefused as exc:
        raise NotificationError(
            "收件邮箱被邮件服务器拒绝，请检查收件地址是否正确。"
        ) from exc
    except smtplib.SMTPSenderRefused as exc:
        raise NotificationError(
            "发件邮箱被邮件服务器拒绝，请检查发件邮箱和 SMTP 授权码。"
        ) from exc
    except smtplib.SMTPConnectError as exc:
        raise NotificationError(
            "无法连接 QQ 邮箱 SMTP 服务器，请检查网络是否正常。"
        ) from exc
    except smtplib.SMTPServerDisconnected as exc:
        raise NotificationError(
            "QQ 邮箱 SMTP 连接已断开，请检查网络后重试。"
        ) from exc
    except smtplib.SMTPException as exc:
        raise NotificationError(
            f"邮件服务器返回错误，发送失败：{exc}。"
            "请检查发件邮箱、收件邮箱和 SMTP 授权码。"
        ) from exc
    except ssl.SSLError as exc:
        raise NotificationError(
            "QQ 邮箱 SSL 加密连接失败，请检查端口是否为 465，"
            "以及电脑网络/代理是否正常。"
        ) from exc
    except socket.gaierror as exc:
        raise NotificationError(
            "无法解析 QQ 邮箱服务器地址，请检查网络连接和 SMTP 地址。"
        ) from exc
    except (socket.timeout, TimeoutError) as exc:
        raise NotificationError(
            "连接 QQ 邮箱 SMTP 服务器超时，请检查网络后重试。"
        ) from exc
    except OSError as exc:
        raise NotificationError(
            f"网络连接失败，无法发送邮件：{exc}"
        ) from exc
    except UnicodeError as exc:
        raise NotificationError(
            "邮件内容编码失败，请检查收件人地址后重试。"
        ) from exc
    finally:
        # QQ 邮箱在部分网络环境下会在 QUIT 时返回异常数据。邮件已经通过
        # sendmail 发出后，退出连接失败不能反过来把本次发送判定为失败，
        # 否则状态不会写入日期，下一轮会重复推送。
        if server is not None:
            try:
                server.quit()
            except (smtplib.SMTPException, OSError):
                try:
                    server.close()
                except (smtplib.SMTPException, OSError):
                    pass


def send_test_notification(config: Mapping[str, Any]) -> str:
    """发送一封测试邮件；成功返回给用户看的中文提示。"""
    normalized = validate_config(config, require_credentials=True)
    warnings = sample_data()
    _, body, _ = build_warning_message(warnings)
    send_email_notification(normalized, "【测试】租房管家 · 以下是虚构示例",
                            "仅供测试，以下均为虚构数据。\n" + body,
                            html_body=build_warning_html(warnings, sample=True))
    receiver = _recipient_email(normalized)
    return f"测试邮件已发送至 {receiver}。请查看收件箱和微信提醒。"


def _parse_send_minutes(send_time: str) -> int:
    text = str(send_time or "").strip()
    if not _SEND_TIME_RE.fullmatch(text):
        raise NotificationError(
            "每日推送时间格式不正确，请填写 HH:MM，例如 09:00。"
        )
    hour, minute = text.split(":", 1)
    return int(hour) * 60 + int(minute)


def _record_failure(state: dict[str, str], message: str) -> None:
    state["last_attempt_time"] = dt.datetime.now().strftime(
        "%Y-%m-%d %H:%M:%S"
    )
    state["last_result"] = f"失败：{message}"


# 账单从即将到期变为逾期时仍是同一条；改应收日、续约则开始新周期。
_REMINDER_TYPES = (
    ("overdue_bills", "bill", "due_date"),
    ("due_soon_bills", "bill", "due_date"),
    ("upcoming_pay_rooms", "room", "next_pay_date"),
    ("expiring_contracts", "contract", "end_date"),
)


def _select_reminders(data, history, today, force=False):
    """只选本次该发的事项。候选发送记录仅在 SMTP 成功后提交。"""
    selected = dict(data)
    active, pending = {}, {}
    for group, kind, field in _REMINDER_TYPES:
        selected[group] = []
        for row in data.get(group) or []:
            due = dt.date.fromisoformat(row[field])
            key = f"{kind}:{row['id']}:{due.isoformat()}"
            try:
                last = dt.date.fromisoformat(history.get(key, ""))
            except ValueError:
                last = None
            if last:
                active[key] = last.isoformat()
            # 到期前只预告一次；到期后从实际发送日算七个自然日，离线不补历史轮次。
            if force or not last or (today >= due and (last < due or (today - last).days >= 7)):
                selected[group].append(row)
                pending[key] = today.isoformat()
    return selected, active, pending


def run_scheduled_check(force: bool = False) -> tuple[bool, str]:
    """执行一次通知检查并视情况发送邮件。

    返回值 ``(ok, message)``：

    * ``ok=True``：检查完成；包括未启用、未到时间、今日已发送、无待办跳过，
      这些情况都不算失败；
    * ``ok=False``：实际发送或读取数据失败，调用方可选择稍后重试。

    自动推送失败时不会写入 ``last_sent_date``，因此下一轮轮询可以补发；
    成功发送后才写入当天日期，保证同一天只自动推送一次。
    """
    with _STATE_LOCK:
        config = load_config()
        path = _state_path()
        if path in _UNSAVED:
            try:
                save_state(_UNSAVED[path])
            except OSError:
                return False, "上次邮件已发，发送记录仍无法保存，暂停重复推送。"
            del _UNSAVED[path]
        state = load_state()
        if not bool(config.get("enabled")):
            return True, "自动通知未开启，已跳过。"
        try:
            send_minutes = _parse_send_minutes(str(config.get("send_time")))
        except NotificationError as exc:
            return False, str(exc)

        now = dt.datetime.now()
        today = now.date().isoformat()
        if not force:
            current_minutes = now.hour * 60 + now.minute
            if current_minutes < send_minutes:
                return (
                    True,
                    f"未到每日推送时间（{config.get('send_time')}），已跳过。",
                )
            if str(state.get("last_sent_date") or "") == today:
                return True, "今天已经成功推送过，已跳过。"

        try:
            normalized = validate_config(config, require_credentials=True)
        except NotificationError as exc:
            _record_failure(state, str(exc))
            try:
                save_state(state)
            except OSError:
                pass
            return False, str(exc)

        try:
            warnings = _daily_data(normalized)
        except Exception as exc:
            message = f"读取待办数据失败：{exc}"
            _record_failure(state, message)
            try:
                save_state(state)
            except OSError:
                pass
            return False, message

        warnings, active, pending = _select_reminders(
            warnings, _history(state), now.date(), force)
        subject, body, total_count = build_warning_message(warnings)
        # 间隔期内即使用户允许空日报，也不能把暂缓提醒误报为“无待办”。
        if total_count == 0 and (active or normalized["skip_if_empty"]):
            reason = "还没到下次提醒日" if active else "无待办"
            if (state.get("last_attempt_time", "").startswith(today)
                    and state.get("last_result") == reason + "，跳过发送"
                    and _history(state) == active):
                return True, reason + "，已跳过发送。"
            state["reminded"] = active
            state["last_attempt_time"] = now.strftime("%Y-%m-%d %H:%M:%S")
            state["last_result"] = reason + "，跳过发送"
            try:
                save_state(state)
            except OSError as exc:
                return False, f"状态文件写入失败：{exc}"
            return True, "还没到下次提醒日，已跳过发送。" if active else "今天暂无待办，已跳过发送。"

        try:
            send_email_notification(normalized, subject, body, html_body=build_warning_html(warnings))
        except Exception as exc:
            _record_failure(state, str(exc))
            try:
                save_state(state)
            except OSError:
                pass
            return False, str(exc)

        state["reminded"] = {**active, **pending}
        state["last_sent_date"] = today
        state["last_attempt_time"] = now.strftime("%Y-%m-%d %H:%M:%S")
        state["last_result"] = f"成功发送（{total_count} 项）"
        try:
            save_state(state)
        except OSError as exc:
            _UNSAVED[path] = state
            return False, f"邮件已发送，发送记录保存失败，下次检查会重试保存：{exc}"
        return True, f"已发送手机通知，共 {total_count} 项待办。"


__all__ = [
    "APP_DIR",
    "CONFIG_FILENAME",
    "CONFIG_PATH",
    "DEFAULT_CONFIG",
    "DEFAULT_STATE",
    "NotificationError",
    "STATE_FILENAME",
    "STATE_PATH",
    "build_warning_message",
    "ensure_files",
    "load_config",
    "load_state",
    "normalize_config",
    "run_scheduled_check",
    "save_config",
    "save_state",
    "send_email_notification",
    "send_test_notification",
    "validate_config",
]
