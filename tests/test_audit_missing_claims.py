import csv
import importlib.util
import json
import sqlite3
import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "audit_missing_claims", ROOT / "scripts" / "audit_missing_claims.py"
)
audit_module = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(audit_module)


class AuditMissingClaimsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.orders = self.root / "orders.csv"
        self.registrations = self.root / "registrations.csv"
        self.output = self.root / "audit.csv"

    def tearDown(self):
        self.tmp.cleanup()

    @staticmethod
    def write_csv(path, fields, rows):
        with path.open("w", encoding="utf-8-sig", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=fields)
            writer.writeheader()
            writer.writerows(rows)

    def run_audit(self, db="", month="2026-12", out=None):
        args = type("Args", (), {
            "orders": str(self.orders),
            "registrations": str(self.registrations),
            "out": str(out or self.output),
            "db": db,
            "tenant": "t-demo",
            "month": month,
        })()
        self.assertEqual(audit_module.audit(args), 0)
        with self.output.open(encoding="utf-8-sig", newline="") as stream:
            return {row["order_no"]: row for row in csv.DictReader(stream)}

    def test_paid_without_registration_is_review_candidate_not_claimability_result(self):
        self.write_csv(self.orders, ["订单号", "支付状态", "支付时间"], [
            {"订单号": "O-1", "支付状态": "已支付", "支付时间": "2026-12-31 23:59:00"},
        ])
        self.write_csv(self.registrations, ["订单号", "登记状态"], [])

        row = self.run_audit()["O-1"]
        self.assertEqual(row["review_class"], "NO_BACKEND_REGISTRATION_REVIEW")
        self.assertIn("逐笔核对", row["action"])

    def test_active_registration_and_refund_are_not_missing_candidates(self):
        self.write_csv(self.orders, ["order_no", "pay_status", "refund_status", "paid_at"], [
            {"order_no": "O-active", "pay_status": "paid", "refund_status": "", "paid_at": "2026-12-15"},
            {"order_no": "O-refund", "pay_status": "paid", "refund_status": "已退款", "paid_at": "2026-12-15"},
        ])
        self.write_csv(self.registrations, ["order_no", "status"], [
            {"order_no": "O-active", "status": "pending"},
        ])

        rows = self.run_audit()
        self.assertEqual(rows["O-active"]["review_class"], "BACKEND_HAS_ACTIVE_REGISTRATION")
        self.assertEqual(rows["O-refund"]["review_class"], "SOURCE_REFUND_OR_CANCEL")

    def test_inactive_registration_history_is_not_treated_as_no_record(self):
        self.write_csv(self.orders, ["order_no", "pay_status", "paid_at"], [
            {"order_no": "O-rejected", "pay_status": "支付成功", "paid_at": "2026-12-15"},
        ])
        self.write_csv(self.registrations, ["order_no", "status"], [
            {"order_no": "O-rejected", "status": "已驳回"},
        ])

        row = self.run_audit()["O-rejected"]
        self.assertEqual(row["review_class"], "BACKEND_HAS_OTHER_HISTORY_REVIEW")

    def test_local_candidate_lookup_is_read_only_and_attached_by_order_number(self):
        self.write_csv(self.orders, ["order_no", "pay_status", "paid_at"], [
            {"order_no": "O-local", "pay_status": "已支付", "paid_at": "2026-12-15"},
        ])
        self.write_csv(self.registrations, ["order_no", "status"], [])
        db_path = self.root / "claims.sqlite"
        conn = sqlite3.connect(db_path)
        conn.execute(
            "CREATE TABLE claim_candidates "
            "(id TEXT, tenant_id TEXT, order_no TEXT, status TEXT, facts TEXT)"
        )
        conn.execute(
            "INSERT INTO claim_candidates VALUES (?, ?, ?, ?, ?)",
            ("candidate-1", "t-demo", "O-local", "eligible", "{}"),
        )
        conn.commit()
        conn.close()

        row = self.run_audit(str(db_path))["O-local"]
        self.assertIn("candidate-1:eligible", row["local_candidates"])
        check = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
        self.assertEqual(check.execute("SELECT COUNT(*) FROM claim_candidates").fetchone()[0], 1)
        check.close()

    def test_only_requested_calendar_month_becomes_review_candidate(self):
        self.write_csv(self.orders, ["order_no", "pay_status", "paid_at"], [
            {"order_no": "O-last-month", "pay_status": "已支付", "paid_at": "2026-12-31 23:59:59"},
            {"order_no": "O-this-month", "pay_status": "已支付", "paid_at": "2027-01-01 00:00:00"},
            {"order_no": "O-no-date", "pay_status": "已支付", "paid_at": ""},
        ])
        self.write_csv(self.registrations, ["order_no", "status"], [])

        rows = self.run_audit()
        self.assertEqual(rows["O-last-month"]["review_class"], "NO_BACKEND_REGISTRATION_REVIEW")
        self.assertEqual(rows["O-this-month"]["review_class"], "SOURCE_OUT_OF_SCOPE_MONTH")
        self.assertEqual(rows["O-no-date"]["review_class"], "SOURCE_DATE_UNKNOWN_REVIEW")

    def test_january_previous_month_rolls_back_to_december(self):
        self.assertEqual(audit_module._previous_month(date(2027, 1, 1)), "2026-12")

    def test_negative_refund_phrases_are_not_excluded(self):
        self.write_csv(self.orders, ["order_no", "pay_status", "refund_status", "paid_at"], [
            {"order_no": "NR-1", "pay_status": "已支付", "refund_status": "未退款", "paid_at": "2026-12-10"},
            {"order_no": "NR-2", "pay_status": "已支付", "refund_status": "退款失败", "paid_at": "2026-12-10"},
            {"order_no": "NR-3", "pay_status": "已支付", "refund_status": "无退款", "paid_at": "2026-12-10"},
            {"order_no": "NR-4", "pay_status": "已支付", "refund_status": "非退款", "paid_at": "2026-12-10"},
        ])
        self.write_csv(self.registrations, ["order_no", "status"], [])

        rows = self.run_audit()
        for order_no in ("NR-1", "NR-2", "NR-3", "NR-4"):
            self.assertEqual(rows[order_no]["review_class"], "NO_BACKEND_REGISTRATION_REVIEW", order_no)

    def test_order_no_normalization_matches_whitespace_case_and_fullwidth(self):
        self.write_csv(self.orders, ["订单号", "支付状态", "支付时间"], [
            {"订单号": " Ab-123 ", "支付状态": "已支付", "支付时间": "2026-12-10"},
            {"订单号": "ab-123", "支付状态": "已支付", "支付时间": "2026-12-10"},
            {"订单号": " 12345 ", "支付状态": "已支付", "支付时间": "2026-12-10"},
            {"订单号": "１２３４５.0", "支付状态": "已支付", "支付时间": "2026-12-10"},
        ])
        self.write_csv(self.registrations, ["订单号", "登记状态"], [
            {"订单号": "ab-123", "登记状态": "待审核"},
            {"订单号": "12345", "登记状态": "待审核"},
        ])

        rows = self.run_audit()
        self.assertEqual(len(rows), 2)
        for row in rows.values():
            self.assertEqual(row["review_class"], "BACKEND_HAS_ACTIVE_REGISTRATION")
            self.assertEqual(row["source_rows"], "2")
        self.assertIn("１２３４５.0", rows["12345"]["raw_order_nos"])

    def test_scientific_notation_order_no_is_excluded(self):
        self.write_csv(self.orders, ["订单号", "支付状态", "支付时间"], [
            {"订单号": "1.23457E+17", "支付状态": "已支付", "支付时间": "2026-12-10"},
            {"订单号": "OK-1", "支付状态": "已支付", "支付时间": "2026-12-10"},
        ])
        self.write_csv(self.registrations, ["订单号", "登记状态"], [])

        rows = self.run_audit()
        self.assertEqual(list(rows), ["OK-1"])
        with (self.root / "audit_excluded.csv").open(encoding="utf-8-sig", newline="") as stream:
            excluded = list(csv.DictReader(stream))
        self.assertEqual(len(excluded), 1)
        self.assertEqual(excluded[0]["reason"], "订单号SCIENTIFIC_NOTATION")

    def test_summary_and_priority_candidates_written(self):
        self.write_csv(self.orders, ["订单号", "支付状态", "支付时间"], [
            {"订单号": "P-1", "支付状态": "已支付", "支付时间": "2026-12-10"},
            {"订单号": "P-2", "支付状态": "已支付", "支付时间": "2026-12-10"},
        ])
        self.write_csv(self.registrations, ["订单号", "登记状态"], [
            {"订单号": "P-2", "登记状态": "已驳回"},
        ])

        self.run_audit()
        summary = json.loads((self.root / "audit_summary.json").read_text(encoding="utf-8"))
        self.assertEqual(summary["target_month"], "2026-12")
        self.assertEqual(summary["priority_candidates_count"], 2)
        self.assertEqual(len(summary["inputs"]["orders"]["sha256"]), 64)
        self.assertIn("paid_at_min", summary["inputs"]["orders"])
        self.assertTrue(summary["warnings"])
        with (self.root / "audit_candidates.csv").open(encoding="utf-8-sig", newline="") as stream:
            priority = {r["order_no"] for r in csv.DictReader(stream)}
        self.assertEqual(priority, {"P-1", "P-2"})

    def test_conflicting_refund_rows_escalate_to_conflict_review(self):
        self.write_csv(self.orders, ["order_no", "pay_status", "refund_status", "paid_at"], [
            {"order_no": "C-1", "pay_status": "已支付", "refund_status": "已退款", "paid_at": "2026-12-10"},
            {"order_no": "C-1", "pay_status": "已支付", "refund_status": "未退款", "paid_at": "2026-12-10"},
        ])
        self.write_csv(self.registrations, ["order_no", "status"], [])

        row = self.run_audit()["C-1"]
        self.assertEqual(row["review_class"], "SOURCE_CONFLICT_REVIEW")

    def test_unknown_registration_status_is_not_missing_candidate(self):
        self.write_csv(self.orders, ["order_no", "pay_status", "paid_at"], [
            {"order_no": "U-1", "pay_status": "已支付", "paid_at": "2026-12-10"},
        ])
        self.write_csv(self.registrations, ["order_no", "status"], [
            {"order_no": "U-1", "status": "已受理"},
        ])

        row = self.run_audit()["U-1"]
        self.assertEqual(row["review_class"], "BACKEND_HAS_ACTIVE_REGISTRATION")
        with (self.root / "audit_candidates.csv").open(encoding="utf-8-sig", newline="") as stream:
            self.assertEqual(list(csv.DictReader(stream)), [])

        self.write_csv(self.registrations, ["order_no", "status"], [
            {"order_no": "U-1", "status": "等待人工复核"},
        ])
        row = self.run_audit()["U-1"]
        self.assertEqual(row["review_class"], "REGISTRATION_STATUS_UNKNOWN_REVIEW")

    def test_cross_month_duplicate_rows_use_target_month_latest_row(self):
        self.write_csv(self.orders, ["order_no", "pay_status", "paid_at", "device_no"], [
            {"order_no": "X-1", "pay_status": "已支付", "paid_at": "2026-11-30", "device_no": "OLD"},
            {"order_no": "X-1", "pay_status": "已支付", "paid_at": "2026-12-05 10:00:00", "device_no": "NEW-1"},
            {"order_no": "X-1", "pay_status": "已支付", "paid_at": "2026-12-20 10:00:00", "device_no": "NEW-2"},
        ])
        self.write_csv(self.registrations, ["order_no", "status"], [])

        row = self.run_audit()["X-1"]
        self.assertEqual(row["paid_at"], "2026-12-20 10:00:00")
        self.assertEqual(row["device_no"], "NEW-2")
        self.assertIn("cross_month_rows", row["source_conflict"])

    def test_output_cannot_overwrite_input(self):
        self.write_csv(self.orders, ["order_no", "pay_status", "paid_at"], [
            {"order_no": "K-1", "pay_status": "已支付", "paid_at": "2026-12-10"},
        ])
        self.write_csv(self.registrations, ["order_no", "status"], [])
        with self.assertRaises(ValueError):
            self.run_audit(out=self.orders)

    def test_month_of_extended_formats(self):
        epoch = int(datetime(2026, 12, 15, 12, 0, tzinfo=timezone(timedelta(hours=8))).timestamp())
        excel_serial = (date(2026, 12, 15) - date(1899, 12, 30)).days
        self.assertEqual(audit_module._month_of(str(epoch)), "2026-12")
        self.assertEqual(audit_module._month_of(str(epoch * 1000)), "2026-12")
        self.assertEqual(audit_module._month_of("20261231"), "2026-12")
        self.assertEqual(audit_module._month_of("12/31/2026"), "2026-12")
        self.assertEqual(audit_module._month_of(str(excel_serial)), "2026-12")


if __name__ == "__main__":
    unittest.main()
