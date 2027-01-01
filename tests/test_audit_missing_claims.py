import csv
import importlib.util
import sqlite3
import tempfile
import unittest
from datetime import date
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

    def run_audit(self, db=""):
        args = type("Args", (), {
            "orders": str(self.orders),
            "registrations": str(self.registrations),
            "out": str(self.output),
            "db": db,
            "tenant": "t-demo",
            "month": "2026-12",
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


if __name__ == "__main__":
    unittest.main()
