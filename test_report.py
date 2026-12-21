import json
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path


ROOT = Path(__file__).resolve().parent
EVENTS = json.loads((ROOT / "events.json").read_text(encoding="utf-8"))
DAY = "2026-06-15"
NEXT = "2026-06-16"
FORM = next(e for e in EVENTS if e.get("lead_id") == "F1")
VISIT = next(e for e in EVENTS if e["type"] == "visit")
BOOKING = next(e for e in EVENTS if e["type"] == "booking")
PAYMENT = next(e for e in EVENTS if e.get("payment_id") == "P1")


class ReportTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.db = Path(temp.name) / "test.db"

    def run_import(self, events, day=DAY):
        path = self.db.with_suffix(".json")
        path.write_text(json.dumps(events), encoding="utf-8")
        return subprocess.run(
            [sys.executable, "-X", "utf8", str(ROOT / "main.py"),
             "--db", str(self.db), "--input", str(path), "--date", day],
            cwd=self.db.parent, capture_output=True, encoding="utf-8", timeout=10,
        )

    def report(self, events, day=DAY):
        result = self.run_import(events, day)
        self.assertEqual(result.returncode, 0, result.stderr)
        row = json.loads(result.stdout)
        self.assertEqual(row["date"], day)
        return row["unique_leads"], row["first_prepayments"], row["sold_nights"]

    def query(self, sql):
        with closing(sqlite3.connect(self.db)) as db:
            return db.execute(sql).fetchall()

    def test_duplicates_and_repeated_import(self):
        self.assertEqual(self.report(EVENTS), (3, 1, 2))
        self.assertEqual(self.report(EVENTS), (3, 1, 2))
        self.assertEqual(self.query("SELECT payment_id FROM payments ORDER BY payment_id"),
                         [("P1",), ("P2",)])
        self.assertEqual(self.query("SELECT source FROM leads WHERE lead_id='42' ORDER BY source"),
                         [("vk:1",), ("vk:2",)])

    def test_reverse_delivery(self):
        self.assertEqual(self.report(EVENTS[::-1]), (3, 1, 2))

    def test_form_counts_before_visit_and_links_later(self):
        sql = "SELECT lead_id, visit_at FROM leads_with_visits"
        self.assertEqual(self.report([FORM]), (1, 0, 0))
        self.assertEqual(self.query(sql), [("F1", None)])
        self.assertEqual(self.report([VISIT, VISIT]), (1, 0, 0))
        self.assertEqual(self.query(sql), [("F1", "2026-06-15T10:08:00.000000+03:00")])

    def test_late_payment_changes_first_day_across_moscow_midnight(self):
        later = dict(PAYMENT, payment_id="P2", at="2026-06-15T21:00:00Z")
        earlier = dict(PAYMENT, at="2026-06-15T20:59:59Z")
        self.assertEqual(self.report([later], NEXT), (0, 0, 0))
        self.assertEqual(self.report([EVENTS[0], BOOKING], NEXT), (0, 1, 2))
        self.assertEqual(self.report([earlier]), (1, 1, 2))
        self.assertEqual(self.report([], NEXT), (0, 0, 0))

    def test_cancellation_precedes_payment_even_if_delivered_last(self):
        late = dict(PAYMENT, booking_id="B2", at="2026-06-15T12:00:00+03:00")
        b2 = [e for e in EVENTS if e.get("booking_id") == "B2"]
        self.assertEqual(self.report([EVENTS[2], late, *b2]), (1, 0, 0))

    def test_cancellation_after_payment_preserves_sale(self):
        cancel = {"type": "cancellation", "booking_id": "B1", "at": "2026-06-15T12:00:00+03:00"}
        self.assertEqual(self.report([cancel, *EVENTS]), (3, 1, 2))

    def test_distinct_bookings_with_equal_nights_both_count(self):
        more = [dict(BOOKING, booking_id="B3"),
                dict(PAYMENT, booking_id="B3", payment_id="P3")]
        self.assertEqual(self.report(EVENTS + more), (3, 2, 4))

    def test_invalid_batch_rolls_back_but_preserves_prior_import(self):
        self.assertEqual(self.report([FORM]), (1, 0, 0))
        for bad in (dict(BOOKING, nights=0), dict(PAYMENT, at="bad"),
                    dict(PAYMENT, at="2026-06-15T10:00:00"), dict(VISIT, visit_id=""),
                    dict(FORM, visit_id="changed"), dict(FORM, type="unknown")):
            with self.subTest(bad=bad):
                result = self.run_import([EVENTS[0], bad])
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("#2", result.stderr)
                self.assertEqual(self.report([]), (1, 0, 0))

    def test_import_stats_are_per_batch(self):
        for added, duplicates in [(9, 2), (0, 11)]:
            result = self.run_import(EVENTS)
            self.assertEqual(result.returncode, 0)
            stats = json.loads(result.stderr)
            self.assertEqual(stats["import"], dict(received=11, added=added, duplicates=duplicates, errors=0))
            self.assertEqual(sum(stats["unmatched"].values()), 0)

    def test_missing_links_resolve_across_files(self):
        first = self.run_import([FORM, BOOKING, dict(PAYMENT, booking_id="B2"),
                                 next(e for e in EVENTS if e["type"] == "cancellation")])
        self.assertIn("unmatched", first.stderr)
        self.assertEqual(json.loads(first.stderr)["unmatched"],
                         dict(visits=1, leads=1, payments=1, cancellations=1))
        second = self.run_import([VISIT, EVENTS[0], EVENTS[2], next(
            e for e in EVENTS if e.get("booking_id") == "B2" and e["type"] == "booking")])
        self.assertEqual(sum(json.loads(second.stderr)["unmatched"].values()), 0)

    def test_dashboard_links_and_payments(self):
        import dashboard
        self.report([FORM])
        self.assertIn("Ожидается", dashboard.render(DAY, self.db))
        self.report(EVENTS)
        page = dashboard.render(DAY, self.db)
        for label in ("Связан", "10:08", "P1", "P2", "Доплата", "Первая предоплата"):
            self.assertIn(label, page)
        self.assertNotIn("Ожидается", page)
        self.assertIn("Нет платежей", dashboard.render(NEXT, self.db))

    def test_tied_payments_and_last_microsecond(self):
        last = dict(PAYMENT, at="2026-06-15T23:59:59.999999+03:00")
        self.assertEqual(self.report([BOOKING, dict(last, payment_id="P2"), last]), (0, 1, 2))
        self.assertEqual(self.query("SELECT payment_id FROM payment_details WHERE counted=1"), [("P1",)])
