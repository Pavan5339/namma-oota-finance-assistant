#!/usr/bin/env python3
"""Print the tie-out between the assistant's numbers and the pack's Summary tab.

    python3 tools/reconcile_report.py

This is the same set of checks tests/test_reconcile.py asserts on; the report is
for a human reading a terminal, the tests are for the build.
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import metrics, util  # noqa: E402
from app.data import get_data  # noqa: E402


def main() -> int:
    d = get_data()
    print("Namma Oota Kitchens - reconciliation against the pack's own Summary tab")
    print(f"period {util.day_label(d.first_day)} to {util.day_label(d.last_day)}; "
          f"{len(d.daily_sales):,} sales rows, {len(d.payouts)} settlements, {len(d.purchase_invoices)} purchase bills\n")
    ans = metrics.reconcile(d, {})
    headers, rows = ans.table
    print(util.aligned_table(rows, headers))
    print()
    print(ans.headline)
    for note in ans.notes:
        print(" -", note)
    failures = [r for r in rows if r[4] != "ok"]
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
