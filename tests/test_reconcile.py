"""Reconciliation tests.

The pack ships its own Summary tab. Every figure the assistant computes is
checked against it here, so a change to the loader that breaks a tie fails the
build instead of reaching a customer.

    python3 -m unittest discover -s tests -v
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import metrics, util  # noqa: E402
from app.data import AGGREGATORS, AS_OF, get_data  # noqa: E402
from app.engine import Engine  # noqa: E402


class TestSummaryTieOut(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.d = get_data()

    def test_net_sales_by_outlet_and_month(self):
        for outlet, vals in self.d.summary["net_sales_outlet"].items():
            for month, label in (("2026-09", "Sep-2026"), ("2026-10", "Oct-2026"), ("2026-11", "Nov-2026")):
                mine = sum(r["net_sales"] for r in self.d.sales_rows(month=month, outlet=outlet))
                self.assertAlmostEqual(mine, vals[label], delta=1.0, msg=f"{outlet} {label}")

    def test_net_sales_by_channel(self):
        for channel, vals in self.d.summary["net_sales_channel"].items():
            mine = sum(r["net_sales"] for r in self.d.sales_rows(channel=channel))
            self.assertAlmostEqual(mine, vals["total"], delta=1.0, msg=channel)

    def test_grand_total_matches_sheet(self):
        # the number printed in the pack's Summary tab
        self.assertAlmostEqual(sum(r["net_sales"] for r in self.d.daily_sales), 45542119, delta=1.0)

    def test_purchases_by_location(self):
        for loc, vals in self.d.summary["purchases_by_location"].items():
            mine = sum(i["total"] for i in self.d.purchase_invoices if i["bill_to"] == loc)
            self.assertAlmostEqual(mine, vals["total"], delta=1.0, msg=loc)
            self.assertEqual(sum(1 for i in self.d.purchase_invoices if i["bill_to"] == loc), vals["invoices"], msg=loc)

    def test_open_balances(self):
        ob = self.d.summary["open_balances"]
        self.assertAlmostEqual(sum(v["outstanding"] for v in self.d.vendor_payables),
                               ob["Vendor payables outstanding"], delta=1.0)
        self.assertAlmostEqual(sum(c["balance"] for c in self.d.catering), ob["Catering receivable"], delta=0.01)
        self.assertAlmostEqual(sum(p["expected"] for p in self.d.payouts if p["received"] is None),
                               ob["Aggregator payouts not yet received"], delta=0.01)
        self.assertAlmostEqual(-sum(p["difference"] for p in self.d.payouts
                                    if p["difference"] is not None and p["difference"] < -1),
                               ob["Aggregator short receipts"], delta=0.01)
        self.assertAlmostEqual(self.d.bank[-1]["balance"], ob["Bank closing balance"], delta=0.01)


class TestAggregatorTieOut(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.d = get_data()

    def test_statement_net_order_value_equals_pos_sales(self):
        """The statements cover orders to 29 Nov; for those days the two sheets agree to the paisa."""
        for agg in AGGREGATORS:
            payouts = [p for p in self.d.payouts if p["aggregator"] == agg]
            cut = max(p["period_to"] for p in payouts)
            pos = sum(r["net_sales"] for r in self.d.sales_rows(channel=agg) if r["date"] <= cut)
            stmt = sum(p["net_order_value"] for p in payouts)
            self.assertAlmostEqual(pos, stmt, delta=0.01, msg=agg)

    def test_commission_gst_penalties_agree(self):
        for agg in AGGREGATORS:
            payouts = [p for p in self.d.payouts if p["aggregator"] == agg]
            cut = max(p["period_to"] for p in payouts)
            rows = [r for r in self.d.sales_rows(channel=agg) if r["date"] <= cut]
            self.assertAlmostEqual(sum(r["agg_commission"] for r in rows), sum(p["commission"] for p in payouts), delta=0.01)
            self.assertAlmostEqual(sum(r["agg_gst"] for r in rows), sum(p["gst_commission"] for p in payouts), delta=0.01)
            self.assertAlmostEqual(sum(r["penalties"] for r in rows), sum(p["penalties"] for p in payouts), delta=0.01)

    def test_expected_payout_formula(self):
        for p in self.d.payouts:
            calc = p["net_order_value"] - p["commission"] - p["gst_commission"] - p["penalties"] - p["ads"] - p["tds"]
            self.assertAlmostEqual(calc, p["expected"], delta=0.02, msg=p["settlement_id"])

    def test_zomato_october_receipts(self):
        # figure quoted in the demo: Zomato money that hit the bank in October
        received = sum(p["received"] or 0 for p in self.d.payouts
                       if p["aggregator"] == "Zomato" and p["payout_month"] == "2026-10")
        self.assertAlmostEqual(received, 2300066.65, delta=0.01)


class TestPayables(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.d = get_data()

    def test_per_vendor_outstanding_matches_payables_tab(self):
        mine = {}
        for i in self.d.purchase_invoices:
            mine[i["vendor_id"]] = mine.get(i["vendor_id"], 0) + i["balance"]
        for v in self.d.vendor_payables:
            self.assertAlmostEqual(mine.get(v["vendor_id"], 0), v["outstanding"], delta=1.0, msg=v["vendor_id"])

    def test_overdue_buckets_match_payables_tab(self):
        totals = {"Overdue 1-30 days": 0.0, "Overdue 31-60 days": 0.0, "Overdue 61-90 days": 0.0, "Overdue 90+ days": 0.0,
                  "Not yet due": 0.0}
        for i in self.d.purchase_invoices:
            if i["balance"] > 0:
                totals[metrics._overdue_bucket(i["due_date"], AS_OF)] += i["balance"]
        self.assertAlmostEqual(totals["Not yet due"], sum(v["not_due"] for v in self.d.vendor_payables), delta=1.0)
        self.assertAlmostEqual(totals["Overdue 1-30 days"], sum(v["od_1_30"] for v in self.d.vendor_payables), delta=1.0)
        self.assertAlmostEqual(totals["Overdue 31-60 days"], sum(v["od_31_60"] for v in self.d.vendor_payables), delta=1.0)
        self.assertAlmostEqual(totals["Overdue 61-90 days"], sum(v["od_61_90"] for v in self.d.vendor_payables), delta=1.0)


class TestInvoiceArithmetic(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.d = get_data()

    def test_gst_and_balance(self):
        for i in self.d.purchase_invoices:
            self.assertAlmostEqual(i["taxable"] * i["gst_rate"], i["cgst"] + i["sgst"] + i["igst"], delta=1.0,
                                   msg=i["invoice_no"])
            self.assertAlmostEqual(i["total"] - i["paid"], i["balance"], delta=1.0, msg=i["invoice_no"])

    def test_bank_balance_is_consistent(self):
        opening = self.d.bank_accounts[0]["opening_balance"]
        run = opening
        for b in self.d.bank:
            run += b["deposit"] - b["withdrawal"]
            self.assertAlmostEqual(run, b["balance"], delta=0.02)

    def test_every_invoice_date_parsed(self):
        self.assertEqual(len([i for i in self.d.purchase_invoices if i["invoice_date"] is None]), 0)

    def test_all_payouts_map_to_an_outlet(self):
        for p in self.d.payouts:
            self.assertTrue(self.d.outlet_of_payout(p), p["settlement_id"])


class TestAnswers(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.engine = Engine(get_data())

    def ask(self, q, session=None):
        return self.engine.ask(q, session if session is not None else {})

    def test_zomato_october_answer(self):
        text = self.ask("How much did Zomato pay us in October, and does it match our sales?")["text"]
        self.assertIn("23,00,066.65", text)
        self.assertIn("1,20,126.12", text)
        self.assertIn("Does it match sales?", text)

    def test_vendors_answer(self):
        text = self.ask("Which vendors haven't we paid, and how much do we owe them?")["text"]
        self.assertIn("42,11,215.50", text)
        self.assertIn("18,60,082.70", text)

    def test_best_outlet_answer(self):
        text = self.ask("Which outlet did best last month?")["text"]
        self.assertIn("Koramangala", text.split("\n")[0])
        self.assertIn("24,01,319", text)

    def test_overdue_cash_answer(self):
        text = self.ask("Which vendors are overdue, and what happens to cash if we pay them all this week?")["text"]
        self.assertIn("1,73,04,949.25", text)

    def test_followup_switches_aggregator(self):
        session = {}
        self.ask("How much did Zomato pay us in October, and does it match our sales?", session)
        out = self.ask("and Swiggy?", session)
        self.assertEqual(out["query"]["aggregator"], "Swiggy")
        self.assertIn("Swiggy paid", out["text"])

    def test_followup_switches_month(self):
        session = {}
        self.ask("How much did Zomato pay us in October?", session)
        out = self.ask("what about November?", session)
        self.assertEqual(out["query"]["month"], "2026-11")

    def test_reconcile_reports_no_failures(self):
        ans = metrics.reconcile(get_data(), {})
        self.assertTrue(ans.headline.startswith("Every figure ties"), ans.headline)

    def test_data_quality_counts_formats(self):
        ans = metrics.data_quality(get_data(), {})
        self.assertIn("4 formats", ans.body[0])

    def test_unknown_question_falls_back_to_help(self):
        out = self.ask("tell me a joke")
        self.assertEqual(out["query"]["intent"], "help")

    def test_rupee_formatting_puts_minus_before_symbol(self):
        self.assertEqual(util.inr(-12370), "-\u20b912,370")
        self.assertEqual(util.inr(2300066.65, 2), "\u20b923,00,066.65")


if __name__ == "__main__":
    unittest.main(verbosity=2)
