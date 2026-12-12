"""P1 红线：删除护栏、备份恢复、数据目录迁移、升级备份失败中止。"""

from __future__ import annotations

import os
import sqlite3
import tempfile
import unittest
from unittest import mock

import database as db


class P1SafetyTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory(
            prefix="rent_p1_", ignore_cleanup_errors=True
        )
        self._original_db = db.DB_PATH
        db.DB_PATH = os.path.join(self._tmpdir.name, db.DB_FILENAME)
        db.init_db()

    def tearDown(self) -> None:
        db.DB_PATH = self._original_db
        self._tmpdir.cleanup()

    def test_delete_room_with_history_keeps_bills(self) -> None:
        room_id = db.add_room(room_no="P1-101", tenant_name="甲", monthly_rent=1000)
        db.add_meter_reading(room_id, "2026-12-01", 10, 100)
        bill_id = db.add_bill(room_id, "2026-12", rent_amount=1000, due_date="2026-12-05")
        with self.assertRaises(ValueError):
            db.delete_room(room_id)
        self.assertIsNotNone(db.get_room(room_id))
        self.assertIsNotNone(db.get_bill(bill_id))
        self.assertEqual(len(db.list_meter_readings(room_id)), 1)

    def test_deactivate_keeps_history(self) -> None:
        room_id = db.add_room(
            room_no="P1-102",
            tenant_name="乙",
            monthly_rent=900,
            status=db.ROOM_STATUS_RENTED,
        )
        bill_id = db.add_bill(room_id, "2026-12", rent_amount=900)
        self.assertTrue(db.deactivate_room(room_id))
        room = db.get_room(room_id) or {}
        self.assertEqual(room.get("status"), db.ROOM_STATUS_VACANT)
        self.assertIsNotNone(db.get_bill(bill_id))

    def test_empty_room_can_be_deleted(self) -> None:
        room_id = db.add_room(room_no="P1-EMPTY", monthly_rent=0)
        self.assertTrue(db.delete_room(room_id))
        self.assertIsNone(db.get_room(room_id))

    def test_paid_bill_cannot_be_deleted(self) -> None:
        room_id = db.add_room(room_no="P1-103", monthly_rent=800)
        bill_id = db.add_bill(
            room_id, "2026-12", rent_amount=800, status=db.BILL_STATUS_PAID
        )
        with self.assertRaises(ValueError):
            db.delete_bill(bill_id)
        self.assertEqual((db.get_bill(bill_id) or {}).get("status"), db.BILL_STATUS_PAID)

    def test_unpaid_bill_can_be_deleted(self) -> None:
        room_id = db.add_room(room_no="P1-104", monthly_rent=800)
        bill_id = db.add_bill(room_id, "2026-12", rent_amount=800)
        self.assertTrue(db.delete_bill(bill_id))
        self.assertIsNone(db.get_bill(bill_id))

    def test_backup_roundtrip_preserves_money(self) -> None:
        room_id = db.add_room(room_no="P1-105", monthly_rent=1234.56)
        db.add_bill(room_id, "2026-12", rent_amount=1234.56, other_fee=10)
        dest = os.path.join(self._tmpdir.name, "out", "rent-backup.bak")
        saved = db.export_database_backup(dest)
        self.assertTrue(os.path.isfile(saved))
        self.assertTrue(saved.endswith(".bak"))
        conn = sqlite3.connect(saved)
        try:
            total = conn.execute("SELECT SUM(total_amount) FROM bills").fetchone()[0]
        finally:
            conn.close()
        self.assertAlmostEqual(float(total), 1244.56, places=2)

        db.add_bill(room_id, "2027-01", rent_amount=1)
        db.restore_database_from_backup(saved)
        bills = db.list_bills()
        self.assertEqual(len(bills), 1)
        self.assertAlmostEqual(float(bills[0]["total_amount"]), 1244.56, places=2)

    def test_shutdown_rotation_keeps_seven(self) -> None:
        paths = []
        for _ in range(9):
            path = db.rotate_shutdown_backups(keep=7)
            self.assertTrue(path and os.path.isfile(path))
            paths.append(path)
        directory = os.path.dirname(db.DB_PATH)
        autos = [
            name
            for name in os.listdir(directory)
            if name.startswith(os.path.basename(db.DB_PATH) + ".auto-")
        ]
        self.assertLessEqual(len(autos), 7)
        self.assertGreaterEqual(len(autos), 1)

    def test_upgrade_aborts_when_backup_fails(self) -> None:
        path = db.DB_PATH
        conn = sqlite3.connect(path)
        conn.execute("PRAGMA user_version = 4")
        conn.commit()
        conn.close()
        with mock.patch(
            "rentmgr.db.connection._backup_db_before_upgrade", return_value=None
        ):
            with self.assertRaises(db.UpgradeBackupError):
                db.init_db()
        verify = sqlite3.connect(path)
        try:
            version = int(verify.execute("PRAGMA user_version").fetchone()[0])
        finally:
            verify.close()
        self.assertEqual(version, 4)

    def test_migrate_legacy_db_to_documents_and_keep_old_file(self) -> None:
        legacy_dir = os.path.join(self._tmpdir.name, "legacy")
        target_dir = os.path.join(self._tmpdir.name, "docs", "租房管家数据")
        os.makedirs(legacy_dir)
        legacy = os.path.join(legacy_dir, "rent.db")
        target = os.path.join(target_dir, "rent.db")
        db.DB_PATH = legacy
        db.init_db()
        room_id = db.add_room(room_no="MIG-1", monthly_rent=500)
        db.add_bill(room_id, "2026-12", rent_amount=500)
        db.DB_PATH = target

        with mock.patch(
            "rentmgr.db.datadir.preferred_db_path", return_value=target
        ), mock.patch(
            "rentmgr.db.datadir._legacy_db_path", return_value=legacy
        ):
            prepared = db.prepare_data_home()

        self.assertEqual(os.path.abspath(prepared), os.path.abspath(target))
        self.assertTrue(os.path.isfile(target))
        self.assertFalse(os.path.isfile(legacy))
        retired = [
            name
            for name in os.listdir(legacy_dir)
            if name.startswith("rent.db.migrated-")
        ]
        self.assertTrue(retired)
        db.DB_PATH = target
        bills = db.list_bills()
        self.assertEqual(len(bills), 1)
        self.assertAlmostEqual(float(bills[0]["total_amount"]), 500.0, places=2)

    def test_conflicting_two_dbs_refuse_to_merge(self) -> None:
        legacy_dir = os.path.join(self._tmpdir.name, "legacy2")
        target_dir = os.path.join(self._tmpdir.name, "docs2")
        os.makedirs(legacy_dir)
        os.makedirs(target_dir)
        legacy = os.path.join(legacy_dir, "rent.db")
        target = os.path.join(target_dir, "rent.db")

        db.DB_PATH = legacy
        db.init_db()
        old_id = db.add_room(room_no="OLD", monthly_rent=100)
        db.add_bill(old_id, "2026-11", rent_amount=100)

        db.DB_PATH = target
        db.init_db()
        new_id = db.add_room(room_no="NEW", monthly_rent=200)
        db.add_bill(new_id, "2026-12", rent_amount=200)

        db.DB_PATH = target
        with mock.patch(
            "rentmgr.db.datadir.preferred_db_path", return_value=target
        ), mock.patch(
            "rentmgr.db.datadir._legacy_db_path", return_value=legacy
        ):
            with self.assertRaises(db.DataHomeConflictError):
                db.prepare_data_home()
        self.assertTrue(os.path.isfile(legacy))
        self.assertTrue(os.path.isfile(target))

    def test_payment_difference_refuses_legacy_retire(self) -> None:
        legacy_dir = os.path.join(self._tmpdir.name, "legacy-pay")
        target_dir = os.path.join(self._tmpdir.name, "docs-pay")
        os.makedirs(legacy_dir)
        os.makedirs(target_dir)
        legacy = os.path.join(legacy_dir, "rent.db")
        target = os.path.join(target_dir, "rent.db")

        db.DB_PATH = legacy
        db.init_db()
        room_id = db.add_room(room_no="同房", monthly_rent=100)
        bill_id = db.add_bill(room_id, "2026-12", rent_amount=100)
        import shutil

        shutil.copy2(legacy, target)
        db.DB_PATH = target
        db.mark_bill_paid(bill_id)

        db.DB_PATH = target
        with mock.patch(
            "rentmgr.db.datadir.preferred_db_path", return_value=target
        ), mock.patch(
            "rentmgr.db.datadir._legacy_db_path", return_value=legacy
        ):
            with self.assertRaises(db.DataHomeConflictError):
                db.prepare_data_home()
        self.assertTrue(os.path.isfile(legacy))
        self.assertTrue(os.path.isfile(target))
        conn = sqlite3.connect(legacy)
        try:
            paid = conn.execute(
                "SELECT paid_amount FROM bills WHERE id = ?", (bill_id,)
            ).fetchone()[0]
        finally:
            conn.close()
        self.assertAlmostEqual(float(paid or 0), 0.0, places=2)

    def test_failed_restore_puts_previous_database_back(self) -> None:
        room_id = db.add_room(room_no="恢-1", monthly_rent=800)
        db.add_bill(room_id, "2026-12", rent_amount=800)
        too_new = os.path.join(self._tmpdir.name, "too-new.db")
        conn = sqlite3.connect(db.DB_PATH)
        try:
            conn.execute("PRAGMA user_version = 99")
            conn.commit()
        finally:
            conn.close()
        import shutil

        shutil.copy2(db.DB_PATH, too_new)
        conn = sqlite3.connect(db.DB_PATH)
        try:
            conn.execute("PRAGMA user_version = 11")
            conn.commit()
        finally:
            conn.close()
        db.add_bill(room_id, "2027-01", rent_amount=50)
        with self.assertRaises(db.SchemaTooNewError):
            db.restore_database_from_backup(too_new)
        bills = db.list_bills()
        self.assertEqual(len(bills), 2)
        months = sorted(str(row["bill_month"]) for row in bills)
        self.assertEqual(months, ["2026-12", "2027-01"])


def main() -> int:
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(P1SafetyTests)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    return 0 if result.wasSuccessful() else 1


if __name__ == "__main__":
    raise SystemExit(main())
