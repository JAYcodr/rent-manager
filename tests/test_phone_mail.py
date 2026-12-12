"""邮件提醒回归：只使用临时数据与模拟 SMTP。"""
import datetime as dt
import json
import tempfile
import unittest
from email import message_from_string, policy
from pathlib import Path
from unittest.mock import patch

import database as db
import notifier as mail
from rentmgr.api import RentManagerApi


class TestPhoneMail(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        for ctx in (patch.object(db, "DB_PATH", str(root / "rent.db")),
                    patch.multiple(mail, APP_DIR=tmp.name, CONFIG_PATH=str(root / "config.json"),
                                   STATE_PATH=str(root / "state.json"))):
            ctx.start()
            self.addCleanup(ctx.stop)
        smtp = patch("notifier.smtplib.SMTP_SSL")
        self.smtp = smtp.start()
        self.addCleanup(smtp.stop)
        db.init_db()
        self.config = dict(mail.DEFAULT_CONFIG, enabled=True, send_time="00:00",
                           sender_email="sample@example.com", auth_code="dummy")
        mail.save_config(self.config)
        self.api = RentManagerApi()

    def test_partial_balance_and_no_duplicates(self):
        today = dt.date.today()
        rid = db.add_room("301", tenant_name="甲<乙>", phone="13800000000", notes="秘密备注",
                          monthly_rent=1500, next_pay_date=today.isoformat(), status=db.ROOM_STATUS_RENTED)
        bid = db.add_bill(rid, today.strftime("%Y-%m"), rent_amount=1500, due_date=today.isoformat())
        self.assertTrue(self.api.record_payment(bid, 600, 10)["ok"])
        data = mail._daily_data(self.config)
        _, text, count = mail.build_warning_message(data)
        self.assertEqual(count, 1)
        html = mail.build_warning_html(data)
        for body in [html, text]:
            self.assertIn("890.00", body)
            self.assertNotIn("13800000000", body)
            self.assertNotIn("秘密备注", body)
        self.assertIn("甲&lt;乙&gt;", html)
        db.update_bill(bid, due_date=(today + dt.timedelta(days=30)).isoformat())
        self.assertEqual(mail.build_warning_message(mail._daily_data(self.config))[2], 0)

    def test_compact_digest(self):
        data = mail.sample_data()
        data["today"] = "2026-12-31"
        data["due_soon_bills"][0]["due_date"] = "2027-01-01"
        html = mail.build_warning_html(data)
        for text in ("收租清单", "待收合计　¥2,700.00", "近期收", "2027年01月01日"):
            self.assertIn(text, html)
        self.assertNotIn("虚构", html)
        self.assertNotIn("无需收款", html)
        self.assertIn("今天没有需要处理的事", mail.build_warning_html({}))

    def test_weekly_digest_persists_and_batches(self):
        start = dt.date(2027, 1, 1)
        clock = dt.datetime
        data = {"due_soon_bills": [], "overdue_bills": []}
        first = dict(id=1, room_no="301", due_date=start.isoformat(), total_amount=1500)
        second = dict(id=2, room_no="302", due_date="2027-01-03", total_amount=800)
        sent = []
        with patch.object(mail, "_daily_data", return_value=data), patch.object(mail.dt, "datetime") as fake:
            for day in range(23):
                now = start + dt.timedelta(days=day)
                fake.now.return_value = clock.combine(now, dt.time(10))
                data["today"] = now.isoformat()
                data["due_soon_bills"] = [first] if day == 0 else [second] if day == 2 else []
                data["overdue_bills"] = ([first] if 0 < day < 10 else []) + ([second] if day > 2 else [])
                if day == 3:
                    first["paid_amount"] = 500
                if day == 9:
                    second["due_date"] = "2027-01-10"
                    data["due_soon_bills"].append(second)
                    data["overdue_bills"].remove(second)
                if 11 <= day <= 20:
                    continue  # 关机，恢复时不补发多封
                before = self.smtp.return_value.sendmail.call_count
                for _ in range(2):
                    self.assertTrue(mail.run_scheduled_check()[0])
                if self.smtp.return_value.sendmail.call_count > before:
                    self.assertEqual(self.smtp.return_value.sendmail.call_count, before + 1)
                    raw = self.smtp.return_value.sendmail.call_args.args[2]
                    body = message_from_string(raw, policy=policy.default).get_body(("html",)).get_content()
                    sent.append(day)
                    if day == 7:
                        self.assertIn("¥1,000.00", body)
                        self.assertNotIn("302 室", body)
        self.assertEqual(sent, [0, 2, 7, 9, 21])

    def test_early_once_then_due_and_weekly(self):
        due = dt.date(2027, 2, 1)
        row = dict(id=1, end_date=due.isoformat(), next_pay_date=due.isoformat())
        data = dict(expiring_contracts=[row], upcoming_pay_rooms=[row])
        history = {}
        days = []
        for offset in range(-30, 16):
            _, active, pending = mail._select_reminders(data, history, due + dt.timedelta(days=offset))
            if pending:
                days.append(offset)
                self.assertEqual(len(pending), 2)
            history = {**active, **pending}
        self.assertEqual(days, [-30, 0, 7, 14])

    def test_retry_once_and_force(self):
        mail.save_config(dict(self.config, skip_if_empty=False))
        self.smtp.side_effect = TimeoutError()
        self.assertFalse(mail.run_scheduled_check()[0])
        self.assertFalse(mail.load_state()["last_sent_date"])
        self.smtp.side_effect = None
        self.assertTrue(mail.run_scheduled_check()[0])
        self.assertTrue(mail.run_scheduled_check()[0])
        self.assertEqual(self.smtp.return_value.sendmail.call_count, 1)
        self.assertTrue(mail.run_scheduled_check(force=True)[0])
        self.assertEqual(self.smtp.return_value.sendmail.call_count, 2)

    def test_state_write_failure_never_repeats_accepted_message(self):
        mail.save_config(dict(self.config, skip_if_empty=False))
        with patch.object(mail, "save_state", side_effect=OSError("disk full")):
            self.assertFalse(mail.run_scheduled_check()[0])
            self.assertFalse(mail.run_scheduled_check()[0])
        self.assertTrue(mail.run_scheduled_check()[0])
        self.assertEqual(self.smtp.return_value.sendmail.call_count, 1)
        self.assertEqual(mail.load_state()["last_sent_date"], dt.date.today().isoformat())

    def test_empty_and_disabled(self):
        mail.run_scheduled_check()
        self.assertIn("跳过", mail.load_state()["last_result"])
        mail.save_config(dict(self.config, enabled=False, skip_if_empty=False))
        mail.run_scheduled_check(force=True)
        self.smtp.assert_not_called()

    def test_settings_and_sample(self):
        public = self.api.phone_settings()["data"]
        self.assertNotIn("dummy", json.dumps(public))
        self.assertTrue(public["config"]["has_code"])
        self.assertFalse(self.api.phone_action("save", {"sender_email": "other@example.com"})["ok"])
        with patch.object(db, "get_startup_warnings", side_effect=AssertionError):
            self.assertTrue(self.api.phone_action("test", dict(auth_code="", smtp_host="invalid"))["ok"])
        self.assertEqual(self.smtp.call_args.args, ("smtp.qq.com", 465))
        sender, receivers, raw = self.smtp.return_value.sendmail.call_args.args
        msg = message_from_string(raw, policy=policy.default)
        self.assertIn(sender, str(msg["From"]))
        self.assertEqual(receivers, [sender])
        self.assertEqual([p.get_content_type() for p in msg.iter_parts()], ["text/plain", "text/html"])
        self.assertIn("虚构", msg.get_body(("html",)).get_content())
        self.assertFalse(mail.load_state()["last_sent_date"])
