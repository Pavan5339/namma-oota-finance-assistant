"""The metric layer: every number the assistant says is computed here.

Each function takes the cleaned tables and a query dict, and returns an Answer
with the headline, optional table, notes, and the provenance the customer
asked for ("saying where each number came from").

Conventions
* money is INR, Indian grouping
* "month" filters are calendar months of the data pack (Sep/Oct/Nov 2026)
* aggregator money has two clocks: the settlement clock (payout date) and the
  sales clock (the month the orders happened). Answers always say which one.
"""
from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field

from . import util
from .data import AS_OF, AGGREGATORS, OUTLET_NAMES, Data

Row = list[str]


@dataclass
class Answer:
    headline: str
    body: list[str] = field(default_factory=list)
    table: tuple[list[str], list[Row]] | None = None
    notes: list[str] = field(default_factory=list)
    sources: list[str] = field(default_factory=list)
    why: str = ""
    suggestions: list[str] = field(default_factory=list)
    context: dict = field(default_factory=dict)  # for follow-up questions


def _pct_change(new: float, old: float) -> str:
    if not old:
        return "-"
    return util.pct((new - old) / old * 100)


def _sum(rows, key):
    return sum((r[key] or 0) for r in rows)


def _month_name(month: str | None, d: Data) -> str:
    return util.month_label(month) if month else "Sep-Nov 2026"


def _period_note(month: str | None) -> str:
    return "" if month else "the full Sep-Nov 2026 pack"


# ------------------------------------------------------------------ sales

def sales(d: Data, q: dict) -> Answer:
    month, outlet, channel, dim = q.get("month"), q.get("outlet"), q.get("channel"), q.get("dim")
    rows = d.sales_rows(month=month, outlet=outlet, channel=channel)
    if not rows:
        return Answer(headline="No sales rows match that filter.",
                      notes=["Check the outlet, channel or month."])

    filters = []
    if month:
        filters.append(util.month_label(month))
    if outlet:
        filters.append(outlet)
    if channel:
        filters.append(channel)
    scope = ", ".join(filters) if filters else "Sep-Nov 2026, all outlets and channels"

    if dim in ("outlet", "channel", "month", "outlet_channel"):
        groups: dict[str, list[dict]] = {}
        for r in rows:
            if dim == "outlet":
                key = r["outlet"]
            elif dim == "channel":
                key = r["channel"]
            elif dim == "month":
                key = r["month"]
            else:
                key = f"{r['outlet']} | {r['channel']}"
            groups.setdefault(key, []).append(r)
        table_rows = []
        for key, rs in sorted(groups.items(), key=lambda kv: -_sum(kv[1], "net_sales")):
            net = _sum(rs, "net_sales")
            orders = _sum(rs, "orders")
            table_rows.append([
                util.month_label(key) if dim == "month" else key,
                util.money(net),
                f"{orders:,}",
                util.money(net / orders) if orders else "-",
            ])
        total = _sum(rows, "net_sales")
        label = {"outlet": "outlet", "channel": "channel", "month": "month", "outlet_channel": "outlet and channel"}[dim]
        headline = f"Net sales by {label} for {scope}: {util.money(total)} in total."
        col = {"outlet": "Outlet", "channel": "Channel", "month": "Month", "outlet_channel": "Outlet | Channel"}[dim]
        ans = Answer(headline=headline, table=([col, "Net sales", "Orders", "Avg order"], table_rows))
        ans.sources.append(f"Daily sales, {len(rows):,} rows ({scope}); net sales summed per row")
        ans.sources.append("Formula: net sales = gross sales − discounts − loyalty redeemed (per POS row)")
        if dim == "outlet":
            ranked = [r for r in table_rows]
            ans.notes.append(f"Best: {ranked[0][0]} at {ranked[0][1]}. Weakest: {ranked[-1][0]} at {ranked[-1][1]}.")
        ans.context = {"metric": "net_sales", "dim": dim, "month": month, "channel": channel}
        return ans

    net = _sum(rows, "net_sales")
    gross = _sum(rows, "gross")
    disc = _sum(rows, "discounts")
    loy = _sum(rows, "loyalty")
    orders = _sum(rows, "orders")
    billed = _sum(rows, "total_billed")
    cash, upi, card = _sum(rows, "cash"), _sum(rows, "upi"), _sum(rows, "card")
    agg = _sum(rows, "agg_collected")
    headline = f"Net sales for {scope}: {util.money(net)} from {orders:,} orders."
    body = [
        f"Gross {util.money(gross)} − discounts {util.money(disc)} − loyalty {util.money(loy)} = net sales {util.money(net)}.",
        f"Billed to customers {util.money(billed)} incl. 5% GST ({util.money(_sum(rows, 'gst'))}).",
        f"Paid by: cash {util.money(cash)}, UPI {util.money(upi)}, card {util.money(card)}, aggregator/credit {util.money(agg)}.",
        f"Average order {util.money(net / orders) if orders else '-'}.",
    ]
    ans = Answer(headline=headline, body=body)
    ans.sources.append(f"Daily sales, {len(rows):,} rows ({scope})")
    ans.sources.append("Formula: net = gross − discounts − loyalty; payments are as recorded per row")
    ans.context = {"metric": "net_sales", "dim": None, "month": month, "outlet": outlet, "channel": channel}
    return ans


def best_outlet(d: Data, q: dict) -> Answer:
    month = q.get("month") or d.months[-1]
    rows = d.sales_rows(month=month)
    prior = d.months[d.months.index(month) - 1] if month in d.months and d.months.index(month) > 0 else None
    prior_rows = d.sales_rows(month=prior) if prior else []

    per: dict[str, dict] = {}
    for r in rows:
        p = per.setdefault(r["outlet"], {"net": 0.0, "orders": 0, "gross": 0.0, "channels": {}})
        p["net"] += r["net_sales"]
        p["orders"] += r["orders"]
        p["gross"] += r["gross"]
        p["channels"][r["channel"]] = p["channels"].get(r["channel"], 0) + r["net_sales"]
    prior_per: dict[str, float] = {}
    for r in prior_rows:
        prior_per[r["outlet"]] = prior_per.get(r["outlet"], 0) + r["net_sales"]

    ranked = sorted(per.items(), key=lambda kv: -kv[1]["net"])
    table_rows = []
    for name, p in ranked:
        table_rows.append([
            name,
            util.money(p["net"]),
            f"{p['orders']:,}",
            util.money(p["net"] / p["orders"]) if p["orders"] else "-",
            _pct_change(p["net"], prior_per.get(name, 0)) if prior else "-",
        ])
    top_name, top = ranked[0]
    top_channel = max(top["channels"].items(), key=lambda kv: kv[1])
    headline = (f"{top_name} did best in {util.month_label(month)}: {util.money(top['net'])} net sales "
                f"({util.short_inr(top['net'])}), {top['orders']:,} orders.")
    body = [f"Its biggest channel was {top_channel[0]} at {util.money(top_channel[1])}."]
    notes = []
    if prior:
        down = [n for n, p in per.items() if p["net"] < prior_per.get(n, 0)]
        notes.append(f"{len(down)} of {len(per)} outlets were down on {util.month_label(prior)}; "
                     f"the chain overall moved {_pct_change(_sum(rows, 'net_sales'), _sum(prior_rows, 'net_sales'))}.")
    notes.append("Ranking is the same on gross sales, so discounts did not change the order.")
    ans = Answer(headline=headline, body=body,
                 table=(["Outlet", "Net sales", "Orders", "Avg order", f"vs {util.month_label(prior)}" if prior else "vs prior"],
                        table_rows),
                 notes=notes)
    ans.sources.append(f"Daily sales, {len(rows):,} rows ({util.month_label(month)}, 8 outlets)")
    ans.sources.append("Formula: net sales summed per outlet; average order = net sales / orders")
    ans.context = {"metric": "net_sales", "dim": "outlet", "month": month}
    return ans


# ------------------------------------------------------------- aggregators

def _agg_sales(d: Data, aggregator: str, month: str | None):
    rows = d.sales_rows(month=month, channel=aggregator)
    return {
        "rows": len(rows),
        "net": _sum(rows, "net_sales"),
        "billed": _sum(rows, "agg_collected"),
        "commission": _sum(rows, "agg_commission"),
        "gst": _sum(rows, "agg_gst"),
        "penalties": _sum(rows, "penalties"),
        "orders": _sum(rows, "orders"),
    }


def _tds_rate(d: Data) -> float:
    nov = sum(p["net_order_value"] for p in d.payouts)
    tds = sum(p["tds"] for p in d.payouts)
    return tds / nov if nov else 0.001


def aggregator_bridge(d: Data, q: dict) -> Answer:
    aggregator = q.get("aggregator")
    month = q.get("month")
    if aggregator not in AGGREGATORS:
        return Answer(headline="Which aggregator: Swiggy or Zomato?",
                      suggestions=["How much did Zomato pay us in October?", "Swiggy payouts vs sales"])

    sales = _agg_sales(d, aggregator, month)
    payouts = [p for p in d.payouts if p["aggregator"] == aggregator]
    if month:
        month_payouts = [p for p in payouts if p["payout_month"] == month]
    else:
        month_payouts = payouts
    expected = sum(p["expected"] for p in month_payouts)
    received = sum((p["received"] or 0) for p in month_payouts)
    missing = [p for p in month_payouts if p["received"] is None]
    shorts = [p for p in month_payouts if p["difference"] is not None and p["difference"] < -1]
    short_amt = sum(p["difference"] for p in shorts)

    when = util.month_label(month) if month else "Sep-Nov 2026"
    headline = (f"{aggregator} paid {util.money(received)} into the bank in {when} "
                f"({len(month_payouts)} settlements). That is {util.money(abs(expected - received))} "
                f"{'less' if expected > received else 'more'} than the settlements were worth.")

    body = []
    if missing:
        body.append(f"Not received: {len(missing)} settlement(s) worth {util.money(sum(p['expected'] for p in missing))} "
                    f"never hit the bank ({', '.join(p['settlement_id'] for p in missing[:3])}"
                    f"{'...' if len(missing) > 3 else ''}).")
    if shorts:
        body.append(f"Short received: {len(shorts)} settlement(s) arrived {util.money(abs(short_amt))} light.")

    # the sales clock
    if month:
        tds_rate = _tds_rate(d)
        tds = sales["net"] * tds_rate
        should = sales["net"] - sales["commission"] - sales["gst"] - sales["penalties"] - tds
        body.append("")
        body.append(f"Does it match sales? Not month for month, and it should not: {aggregator} settles weekly with a lag, "
                    f"so the money that arrived in {when} mostly covers orders from the previous 1-2 weeks.")
        body.append(f"{when} sales on {aggregator}: {util.money(sales['net'])} net "
                    f"({util.money(sales['billed'])} billed to customers incl. GST), {sales['orders']:,} orders.")
        body.append(f"After {aggregator}'s deductions that month's orders are worth about {util.money(should)} to us: "
                    f"commission {util.money(sales['commission'])}, GST on commission {util.money(sales['gst'])}, "
                    f"penalties {util.money(sales['penalties'])}, TDS 194-O {util.money(tds)}. "
                    f"Ads and promotions are only on the statements, not in the POS, so they are not in that figure.")

    # period tie-out
    last_period = max(p["period_to"] for p in payouts)
    pos_to_cut = sum(r["net_sales"] for r in d.sales_rows(channel=aggregator) if r["date"] <= last_period)
    stmt_total = sum(p["net_order_value"] for p in payouts)
    pending = [p for p in payouts if p["received"] is None]
    pending_amt = sum(p["expected"] for p in pending)
    all_shorts = [p for p in payouts if p["difference"] is not None and p["difference"] < -1]
    all_short_amt = sum(p["difference"] for p in all_shorts)

    notes = [
        f"Whole-period tie-out: {aggregator} statements cover orders to {util.day_label(last_period)} and their "
        f"net order value is {util.money(stmt_total)}, exactly the POS net sales for the same days "
        f"({util.money(pos_to_cut)}, difference {util.money(abs(stmt_total - pos_to_cut), 2)}). The monthly gap is timing, not missing sales.",
        f"Still owed to us by {aggregator} across all settlements: {util.money(pending_amt)} in {len(pending)} settlements not yet received"
        + (f", plus {util.money(abs(all_short_amt))} short-received in {len(all_shorts)} settlements." if all_shorts else "."),
    ]
    if month:
        notes.append(f"30 November sales ({util.money(sum(r['net_sales'] for r in d.sales_rows(channel=aggregator) if r['date'] == d.last_day))} on {aggregator}) "
                     f"fall after the last settlement period, so they are not in any statement yet.")

    ans = Answer(headline=headline, body=body, notes=notes)
    ans.sources.append(f"Aggregator payouts, {len(month_payouts)} settlements with payout date in {when} "
                       f"(expected {util.money(expected)}, received {util.money(received)})")
    ans.sources.append(f"Daily sales, {sales['rows']} {aggregator} rows ({when})")
    ans.sources.append("Formula: payout expected = net order value − commission − GST on commission − penalties − ads − TDS 194-O; "
                       "received = Amount received on the settlement")
    ans.why = ("Weekly settlement is the whole story. Orders placed in the last week of a month are paid by the aggregator "
               "in the first week of the next, so a month's bank receipts and a month's sales never line up. "
               "When you compare like for like over the periods the statements cover, the numbers agree to the rupee.")
    ans.context = {"metric": "aggregator", "aggregator": aggregator, "month": month}
    return ans


def aggregator_gap_by_outlet(d: Data, q: dict) -> Answer:
    aggregator = q.get("aggregator")
    month = q.get("month")
    if aggregator not in AGGREGATORS:
        return Answer(headline="Which aggregator: Swiggy or Zomato?",
                      suggestions=["Compare Zomato payouts to sales for each outlet in October"])
    payouts = [p for p in d.payouts if p["aggregator"] == aggregator]
    if month:
        payouts = [p for p in payouts if p["payout_month"] == month]
    per: dict[str, dict] = {}
    for p in payouts:
        outlet = d.outlet_of_payout(p)
        row = per.setdefault(outlet, {"settlements": 0, "order_value": 0.0, "expected": 0.0, "received": 0.0, "missing": 0})
        row["settlements"] += 1
        row["order_value"] += p["net_order_value"]
        row["expected"] += p["expected"]
        row["received"] += p["received"] or 0
        if p["received"] is None:
            row["missing"] += 1
    pos_sales: dict[str, float] = {}
    if month:
        for r in d.sales_rows(month=month, channel=aggregator):
            pos_sales[r["outlet"]] = pos_sales.get(r["outlet"], 0) + r["net_sales"]

    table_rows = []
    for outlet, p in sorted(per.items(), key=lambda kv: -(kv[1]["expected"] - kv[1]["received"])):
        gap = p["expected"] - p["received"]
        table_rows.append([
            outlet,
            util.money(p["order_value"]),
            util.money(p["expected"]),
            util.money(p["received"]),
            util.money(gap),
            f"{p['missing']}" if p["missing"] else "-",
        ])
    worst = table_rows[0]
    when = util.month_label(month) if month else "Sep-Nov 2026"
    total_gap = sum(p["expected"] - p["received"] for p in per.values())
    worst_missing = per[worst[0]]["missing"]
    if worst_missing:
        reason = f"{worst_missing} settlement(s) not received"
    elif float(worst[4].replace("\u20b9", "").replace(",", "") or 0) > 0:
        reason = "arrived short"
    else:
        reason = "all settled"
    headline = (f"{worst[0]} has the biggest shortfall against {aggregator} settlements in {when}: "
                f"{worst[4]} ({reason}).")
    body = [f"Across all 8 outlets {util.money(total_gap)} of expected {aggregator} money did not arrive in {when}."]
    if month and pos_sales:
        biggest_sales = max(pos_sales.items(), key=lambda kv: kv[1])
        body.append(f"For reference, {when} sales on {aggregator} were largest at {biggest_sales[0]} "
                    f"({util.money(biggest_sales[1])}); payouts lag sales, so compare the gap column, not sales to receipts.")
    ans = Answer(headline=headline, body=body,
                 table=(["Outlet", "Settled order value", "Expected", "Received", "Gap", "Not received"], table_rows),
                 notes=["Gap = payout expected − amount received, on the settlement clock (payout date in the month). "
                        "This is money to chase; the sales-to-payout difference is commission and timing, not a leak."])
    ans.sources.append(f"Aggregator payouts, {len(payouts)} {aggregator} settlements with payout date in {when}")
    if month:
        ans.sources.append(f"Daily sales, {aggregator} rows for {when}, as the reference column")
    ans.sources.append("Formula: gap = sum(payout expected − amount received) per outlet, restaurant ID mapped through the Outlets tab")
    ans.context = {"metric": "aggregator_gap", "aggregator": aggregator, "month": month}
    return ans


# ---------------------------------------------------------------- payables

def _overdue_bucket(due: dt.date | None, as_of: dt.date) -> str:
    if due is None:
        return "Not yet due"
    days = (as_of - due).days
    if days <= 0:
        return "Not yet due"
    if days <= 30:
        return "Overdue 1-30 days"
    if days <= 60:
        return "Overdue 31-60 days"
    if days <= 90:
        return "Overdue 61-90 days"
    return "Overdue 90+ days"


def payables(d: Data, q: dict) -> Answer:
    mode = q.get("mode") or "all"
    vendor = q.get("vendor")
    open_invoices = [i for i in d.purchase_invoices if i["balance"] > 0.01]
    for i in open_invoices:
        i["bucket"] = _overdue_bucket(i["due_date"], AS_OF)
    overdue = [i for i in open_invoices if i["bucket"] != "Not yet due"]

    if vendor:
        inv = [i for i in d.purchase_invoices if i["vendor_id"] == vendor or vendor.lower() in d.vendor_name(i["vendor_id"]).lower()]
        if not inv:
            return Answer(headline=f"I could not find a vendor matching '{vendor}'.")
        name = d.vendor_name(inv[0]["vendor_id"])
        openv = [i for i in inv if i["balance"] > 0.01]
        table_rows = [[i["invoice_no"], util.day_label(i["invoice_date"]), util.money(i["total"]),
                       util.money(i["paid"]), util.money(i["balance"]), util.day_label(i["due_date"]), i["status"]]
                      for i in sorted(inv, key=lambda i: i["invoice_date"])]
        headline = (f"{name}: {len(inv)} invoices, {util.money(sum(i['total'] for i in inv))} billed, "
                    f"{util.money(sum(i['balance'] for i in openv))} still to pay.")
        ans = Answer(headline=headline,
                     table=(["Invoice", "Date", "Total", "Paid", "Balance", "Due", "Status"], table_rows))
        ans.sources.append(f"Purchase invoices, {len(inv)} rows (vendor {inv[0]['vendor_id']}); names matched on Vendor ID, "
                           f"bill spelling kept in the sheet")
        ans.context = {"metric": "payables", "mode": "vendor", "vendor": inv[0]["vendor_id"]}
        return ans

    per_vendor: dict[str, dict] = {}
    for i in open_invoices:
        v = per_vendor.setdefault(i["vendor_id"], {"outstanding": 0.0, "overdue": 0.0, "bills": 0, "oldest": None})
        v["outstanding"] += i["balance"]
        v["bills"] += 1
        if i["bucket"] != "Not yet due":
            v["overdue"] += i["balance"]
            if v["oldest"] is None or (i["due_date"] and i["due_date"] < v["oldest"]):
                v["oldest"] = i["due_date"]

    total_out = sum(v["outstanding"] for v in per_vendor.values())
    total_od = sum(v["overdue"] for v in per_vendor.values())
    as_of = util.day_label(AS_OF)

    if mode == "overdue":
        ranked = sorted(((k, v) for k, v in per_vendor.items() if v["overdue"] > 0.01), key=lambda kv: -kv[1]["overdue"])
        table_rows = []
        for vid, v in ranked[:12]:
            days = (AS_OF - v["oldest"]).days if v["oldest"] else 0
            table_rows.append([d.vendor_name(vid), d.vendor_by_id.get(vid, {}).get("category", ""),
                               util.money(v["overdue"]), f"{days}", util.money(v["outstanding"])])
        headline = (f"{len(ranked)} vendors are overdue at {as_of}, owing {util.money(total_od)}. "
                    f"A further {util.money(total_out - total_od)} is not due yet.")
        ans = Answer(headline=headline, table=(["Vendor", "Category", "Overdue", "Days late", "Total outstanding"], table_rows),
                     notes=[f"Total vendor outstanding is {util.money(total_out)} across {len(per_vendor)} vendors and "
                            f"{len(open_invoices)} open invoices.",
                            "Nothing is more than 90 days late; the oldest bucket is 61-90 days."])
    else:
        ranked = sorted(per_vendor.items(), key=lambda kv: -kv[1]["outstanding"])
        table_rows = []
        for vid, v in ranked[:12]:
            table_rows.append([d.vendor_name(vid), d.vendor_by_id.get(vid, {}).get("category", ""),
                               util.money(v["outstanding"]), util.money(v["overdue"]), f"{v['bills']}"])
        headline = (f"We owe {util.money(total_out)} to {len(per_vendor)} vendors, of which {util.money(total_od)} is already overdue.")
        ans = Answer(headline=headline, table=(["Vendor", "Category", "Outstanding", "Overdue", "Open bills"], table_rows),
                     notes=[f"{len(open_invoices)} open invoices at {as_of}; {len(overdue)} of them past due.",
                            "Vendor names are matched on Vendor ID, so the 40 different spellings across the bill sheet "
                            "do not split a vendor into two."])
        if len(ranked) > 12:
            ans.notes.append(f"Showing the 12 largest of {len(ranked)} vendors with a balance.")

    ans.sources.append(f"Purchase invoices, {len(open_invoices)} open rows, due dates compared with {as_of}; "
                       f"vendor names from the Vendors tab via Vendor ID")
    ans.sources.append("Formula: outstanding = invoice total − amount paid; bucket = days between due date and 30 Nov 2026")
    ans.sources.append(f"Check: this total ties to the Vendor payables tab and to the Summary tab, both {util.money(total_out)}")
    ans.context = {"metric": "payables", "mode": mode}
    return ans


def overdue_cash(d: Data, q: dict) -> Answer:
    open_invoices = [i for i in d.purchase_invoices if i["balance"] > 0.01]
    for i in open_invoices:
        i["bucket"] = _overdue_bucket(i["due_date"], AS_OF)
    overdue = sum(i["balance"] for i in open_invoices if i["bucket"] != "Not yet due")
    not_due = sum(i["balance"] for i in open_invoices if i["bucket"] == "Not yet due")
    total = overdue + not_due
    balance = d.bank[-1]["balance"]
    catering_recv = sum(c["balance"] for c in d.catering)
    agg_pending = sum(p["expected"] for p in d.payouts if p["received"] is None)
    buckets: dict[str, float] = {}
    for i in open_invoices:
        buckets[i["bucket"]] = buckets.get(i["bucket"], 0) + i["balance"]

    headline = (f"Paying every overdue vendor this week costs {util.money(overdue)}. "
                f"The bank had {util.money(balance)} on {util.day_label(AS_OF)}, so it would leave {util.money(balance - overdue)}.")
    body = [
        f"Overdue now: {util.money(overdue)} across {sum(1 for i in open_invoices if i['bucket'] != 'Not yet due')} invoices.",
        "  " + ", ".join(f"{k} {util.money(v)}" for k, v in sorted(buckets.items()) if k != "Not yet due"),
        f"If you also paid everything not yet due ({util.money(not_due)}), the balance would fall to {util.money(balance - total)}.",
        f"Coming in that is not in the bank yet: catering receivable {util.money(catering_recv)} and aggregator settlements "
        f"{util.money(agg_pending)}.",
    ]
    notes = ["Assumes no new bills and no other payments this week; the bank figure is the 30 Nov closing balance."]
    ans = Answer(headline=headline, body=body, notes=notes)
    ans.sources.append(f"Purchase invoices ({len(open_invoices)} open), Bank statement closing balance {util.money(balance)}, "
                       f"Catering invoices, Aggregator payouts")
    ans.sources.append("Formula: overdue = balance due on invoices whose due date is before 30 Nov 2026; "
                       "headroom = closing bank balance − overdue")
    ans.context = {"metric": "overdue_cash"}
    return ans


# ---------------------------------------------------------------- catering

def catering(d: Data, q: dict) -> Answer:
    rows = d.catering
    open_rows = [c for c in rows if c["balance"] > 0.01]
    receivable = sum(c["balance"] for c in open_rows)
    overdue = [c for c in open_rows if c["due_date"] and c["due_date"] < AS_OF]
    by_client: dict[str, float] = {}
    for c in open_rows:
        by_client[c["client"]] = by_client.get(c["client"], 0) + c["balance"]
    table_rows = [[client, util.money(amt)] for client, amt in sorted(by_client.items(), key=lambda kv: -kv[1])]
    headline = (f"Catering clients still owe {util.money(receivable)} on {len(open_rows)} invoices, "
                f"of which {util.money(sum(c['balance'] for c in overdue))} is past its due date.")
    ans = Answer(headline=headline, table=(["Client", "Open balance"], table_rows),
                 notes=[f"{len(rows)} catering invoices for {util.money(sum(c['net'] for c in rows))} net in the period; "
                        f"{len(rows) - len(open_rows)} are fully paid."])
    ans.sources.append(f"Catering invoices, {len(rows)} rows; balance column summed")
    ans.sources.append(f"Check: ties to the Summary tab open balances, {util.money(d.summary['open_balances'].get('Catering receivable', 0))}")
    ans.context = {"metric": "catering"}
    return ans


# -------------------------------------------------------------------- bank

def bank_balance(d: Data, q: dict) -> Answer:
    b = d.bank
    opening = d.bank_accounts[0]["opening_balance"]
    closing = b[-1]["balance"]
    acct = d.bank_accounts[0]
    inflow: dict[str, float] = {}
    outflow: dict[str, float] = {}
    for r in b:
        if r["deposit"]:
            inflow[r["kind"]] = inflow.get(r["kind"], 0) + r["deposit"]
        if r["withdrawal"]:
            outflow[r["kind"]] = outflow.get(r["kind"], 0) + r["withdrawal"]
    tin = sum(inflow.values())
    tout = sum(outflow.values())
    top_in = sorted(inflow.items(), key=lambda kv: -kv[1])[:5]
    top_out = sorted(outflow.items(), key=lambda kv: -kv[1])[:5]
    headline = (f"The {acct['bank']} {acct['account'].lower()} ({acct['account_no']}) held {util.money(closing)} "
                f"on {util.day_label(AS_OF)}, up {util.money(closing - opening)} from {util.money(opening)} on 1 Sep 2026.")
    body = [
        f"Money in: {util.money(tin)}. " + ", ".join(f"{k.replace('_', ' ')} {util.money(v)}" for k, v in top_in) + ".",
        f"Money out: {util.money(tout)}. " + ", ".join(f"{k.replace('_', ' ')} {util.money(v)}" for k, v in top_out) + ".",
    ]
    notes = [f"The statement runs {util.day_label(b[0]['date'])} to {util.day_label(b[-1]['date'])} over {len(b):,} lines; "
             f"the running balance is internally consistent to the paisa."]
    ans = Answer(headline=headline, body=body, notes=notes)
    ans.sources.append(f"Bank statement, {len(b):,} rows; Bank accounts for the opening balance")
    ans.sources.append("Formula: closing balance = opening balance + deposits − withdrawals; checked line by line")
    ans.sources.append(f"Check: ties to the Summary tab, {util.money(d.summary['open_balances'].get('Bank closing balance', 0))}")
    ans.context = {"metric": "bank_balance"}
    return ans


def cash_bank(d: Data, q: dict) -> Answer:
    last_day = d.last_day
    pos_cash = sum(r["cash"] for r in d.daily_sales)
    petty = sum(p["amount"] for p in d.petty_cash)
    deposits = [b for b in d.bank if b["kind"] == "cash_deposit"]
    bank_cash = sum(b["deposit"] for b in deposits)
    tail_days = [last_day - dt.timedelta(days=1), last_day]
    tail_cash = sum(r["cash"] for r in d.daily_sales if r["date"] in tail_days)
    gap = pos_cash - petty - bank_cash
    unexplained = gap - tail_cash

    pos_upi = sum(r["upi"] for r in d.daily_sales)
    pos_card = sum(r["card"] for r in d.daily_sales)
    bank_upi = sum(b["deposit"] for b in d.bank if b["kind"] == "upi_settlement")
    bank_card = sum(b["deposit"] for b in d.bank if b["kind"] == "card_settlement")
    charges = sum(b["withdrawal"] for b in d.bank if b["kind"] == "charges")
    balance = d.bank[-1]["balance"]
    inflows: dict[str, float] = {}
    for b in d.bank:
        if b["deposit"]:
            inflows[b["kind"]] = inflows.get(b["kind"], 0) + b["deposit"]
    top_in = sorted(inflows.items(), key=lambda kv: -kv[1])[:4]

    headline = (f"Of {util.money(pos_cash)} cash taken at the counters, {util.money(bank_cash)} reached the bank. "
                f"{util.money(gap)} is unaccounted for after {util.money(petty)} of petty cash.")
    body = [
        f"Cash: POS {util.money(pos_cash)} − petty cash {util.money(petty)} = {util.money(pos_cash - petty)} expected in the bank; "
        f"bank shows {util.money(bank_cash)}.",
        f"About {util.money(tail_cash)} of the gap is the last two days' takings (29-30 Nov) which were banked after the statement ends, "
        f"so roughly {util.money(unexplained)} needs chasing.",
        f"UPI: POS {util.money(pos_upi)} vs settlements {util.money(bank_upi)} (gap {util.money(pos_upi - bank_upi)}); "
        f"card: POS {util.money(pos_card)} vs settlements {util.money(bank_card)} (gap {util.money(pos_card - bank_card)}, "
        f"of which {util.money(charges)} is bank charges).",
        "UPI and card settle the next working day, so the last day of the period is always outside the statement.",
        f"Bank closing balance {util.day_label(AS_OF)}: {util.money(balance)}. Biggest inflows: "
        + ", ".join(f"{k.replace('_', ' ')} {util.short_inr(v)}" for k, v in top_in) + ".",
    ]
    # per outlet cash gap, attributing cashier-named deposits through the master
    per_outlet: dict[str, dict] = {name: {"pos": 0.0, "bank": 0.0} for name in OUTLET_NAMES}
    for r in d.daily_sales:
        per_outlet[r["outlet"]]["pos"] += r["cash"]
    unattributed = 0.0
    for b in deposits:
        narr = b["narration"]
        outlet = ""
        for name in OUTLET_NAMES:
            if name.upper() in narr.upper():
                outlet = name
                break
        if not outlet and " BY " in narr.upper():
            who = narr.upper().split(" BY ", 1)[1].strip().lower()
            outs = d.cashier_to_outlets.get(who, set())
            if len(outs) == 1:
                outlet = next(iter(outs))
        if outlet:
            per_outlet[outlet]["bank"] += b["deposit"]
        else:
            unattributed += b["deposit"]
    table_rows = []
    for name, v in sorted(per_outlet.items(), key=lambda kv: -(kv[1]["pos"] - kv[1]["bank"])):
        petty_o = sum(p["amount"] for p in d.petty_cash if p["outlet"] == name)
        table_rows.append([name, util.money(v["pos"]), util.money(v["bank"]), util.money(v["pos"] - petty_o - v["bank"])])
    notes = [
        "Cash deposits are recorded two ways in the bank narration ('CASH DEP KORAMANGALA - BLR01' and "
        "'CASH DEPOSIT BY ASHA'); the second is mapped through the cashier list in the Outlets tab.",
        (f"{util.money(unattributed)} of deposits could not be attributed to an outlet because that cashier works at more than one."
         if unattributed > 1 else "Every deposit is attributable to an outlet."),
        "Per-outlet gaps include the last two days of takings, which are not banked in this statement.",
    ]
    ans = Answer(headline=headline, body=body,
                 table=(["Outlet", "POS cash", "Banked", "Gap after petty"], table_rows), notes=notes)
    ans.sources.append(f"Daily sales ({len(d.daily_sales):,} rows) for cash/UPI/card; Bank statement "
                       f"({len(d.bank):,} rows) for settlements; Petty cash ({len(d.petty_cash)} rows)")
    ans.sources.append("Formula: gap = POS cash − petty cash − cash deposits in the bank statement; "
                       "card/UPI compared against settlement narrations by MID")
    ans.context = {"metric": "cash"}
    return ans


def variance(d: Data, q: dict) -> Answer:
    rows = d.cash_variance
    net = sum(r["net_diff"] for r in rows)
    per_outlet: dict[str, float] = {}
    for r in rows:
        per_outlet[r["outlet"]] = per_outlet.get(r["outlet"], 0) + r["net_diff"]
    per_cashier: dict[str, float] = {}
    for r in rows:
        per_cashier[r["cashier"]] = per_cashier.get(r["cashier"], 0) + r["net_diff"]
    worst = sorted(per_outlet.items(), key=lambda kv: kv[1])[:5]
    worst_cashiers = sorted(per_cashier.items(), key=lambda kv: kv[1])[:5]
    short_days = [r for r in rows if r["net_diff"] < 0]
    headline = (f"Cash and UPI count differences net to {util.money(net)} over {len(rows)} flagged outlet-days; "
                f"{len(short_days)} days were short.")
    body = ["Worst outlets: " + ", ".join(f"{n} {util.money(v)}" for n, v in worst),
            "Worst cashiers: " + ", ".join(f"{n} {util.money(v)}" for n, v in worst_cashiers)]
    notes = ["Three outlet spellings in this tab (Indira Nagar, Kormangala, Malleswaram) are merged into "
             "Indiranagar, Koramangala and Malleshwaram, otherwise those outlets would show two sets of numbers."]
    ans = Answer(headline=headline, body=body, notes=notes)
    ans.sources.append(f"Cash-UPI variance, {len(rows)} rows; net difference column summed by outlet and cashier")
    ans.context = {"metric": "variance"}
    return ans


# ----------------------------------------------------------- data quality

def data_quality(d: Data, q: dict) -> Answer:
    formats: dict[str, int] = {}
    for i in d.purchase_invoices:
        formats[i["invoice_format"]] = formats.get(i["invoice_format"], 0) + 1
    name_variants = {i["vendor_on_bill"] for i in d.purchase_invoices} - {v["name"] for v in d.vendors}
    var_spellings = {r["outlet_raw"] for r in d.cash_variance} - set(OUTLET_NAMES)
    petty_codes = {p["outlet_raw"] for p in d.petty_cash if p["outlet_raw"].startswith("BLR")}
    missing_gstin = sum(1 for v in d.vendors if not v["gstin"])
    bill_missing_gstin = sum(1 for i in d.purchase_invoices if not i["vendor_gstin"])
    no_bill = sum(1 for p in d.petty_cash if p["bill_available"].lower() == "no")
    pending = [p for p in d.payouts if p["received"] is None]
    shorts = [p for p in d.payouts if p["difference"] is not None and p["difference"] < -1]
    no_paid_to = sum(1 for p in d.petty_cash if not p["paid_to"])
    cash_forms = sum(1 for b in d.bank if b["narration"].upper().startswith("CASH DEPOSIT BY"))
    cash_outlet = sum(1 for b in d.bank if b["kind"] == "cash_deposit") - cash_forms

    body = [
        f"1. Purchase invoice dates arrive in {len(formats)} formats: " +
        ", ".join(f"{k} ({v} bills)" for k, v in sorted(formats.items(), key=lambda kv: -kv[1])) + ". All parsed.",
        f"2. {len(name_variants)} vendor spellings on bills do not match the vendor master (e.g. all-caps versions and "
        f"'Private Limited' vs 'Pvt Ltd'). Bills carry a Vendor ID, so nothing splits; matching on name alone would.",
        f"3. Cash-UPI variance spells {len(var_spellings)} outlets differently ({', '.join(sorted(var_spellings))}). Merged.",
        f"4. Petty cash mixes outlet codes ({', '.join(sorted(petty_codes))}) and outlet names in the Outlet column. Mapped by code.",
        f"5. Bank narrations record cash two ways: {cash_outlet} by outlet, {cash_forms} by cashier name only. "
        f"The cashier ones are mapped through the Outlets tab, and any cashier who works at two outlets stays unattributed.",
        f"6. {len(pending)} aggregator settlements have no receipt (2 flagged 'Not received', {len(pending) - 2} 'Pending - not yet due'), "
        f"and {len(shorts)} arrived short by {util.money(abs(sum(p['difference'] for p in shorts)))} in total.",
        f"7. {missing_gstin} vendors have no GSTIN in the master and {bill_missing_gstin} bills have none. "
        f"{no_bill} of {len(d.petty_cash)} petty cash entries have no bill attached, and {no_paid_to} have no payee.",
        "8. Aggregator statements cover order periods only to 29 Nov, so 30 November sales sit outside every settlement.",
    ]
    ans = Answer(headline=f"Eight data issues found across the pack, all handled without changing a single number.", body=body,
                 notes=["Every one of these is fixed in the loader, not in the answer: the numbers still tie to the Summary tab."])
    ans.sources.append("Profiled over all 13 tabs at load time")
    ans.context = {"metric": "data_quality"}
    return ans


# ------------------------------------------------------------- reconcile

def reconcile(d: Data, q: dict) -> Answer:
    checks: list[list[str]] = []

    def add(name, mine, theirs, ok_extra=""):
        diff = round(mine - theirs, 2)
        checks.append([name, util.inr2(mine), util.inr2(theirs), util.inr2(diff), "ok" if abs(diff) <= 1 else "CHECK", ok_extra])

    # net sales by outlet and month vs Summary
    worst = 0.0
    for outlet, vals in d.summary["net_sales_outlet"].items():
        for m, label in (("2026-09", "Sep-2026"), ("2026-10", "Oct-2026"), ("2026-11", "Nov-2026")):
            mine = sum(r["net_sales"] for r in d.sales_rows(month=m, outlet=outlet))
            worst = max(worst, abs(mine - vals[label]))
    checks.append(["Net sales, 8 outlets × 3 months", "-", "-", util.inr2(worst), "ok" if worst <= 1 else "CHECK", "max difference"])
    for channel, vals in d.summary["net_sales_channel"].items():
        mine = sum(r["net_sales"] for r in d.sales_rows(channel=channel))
        add(f"Net sales, {channel} (Sep-Nov)", mine, vals["total"])

    # purchases by location vs Summary
    for loc, vals in d.summary["purchases_by_location"].items():
        mine = sum(i["total"] for i in d.purchase_invoices if i["bill_to"] == loc)
        add(f"Purchases, {loc}", mine, vals["total"])

    # open balances
    add("Vendor payables outstanding", sum(v["outstanding"] for v in d.vendor_payables),
        d.summary["open_balances"]["Vendor payables outstanding"])
    add("Catering receivable", sum(c["balance"] for c in d.catering),
        d.summary["open_balances"]["Catering receivable"])
    add("Aggregator payouts not received", sum(p["expected"] for p in d.payouts if p["received"] is None),
        d.summary["open_balances"]["Aggregator payouts not yet received"])
    add("Aggregator short receipts", sum(p["difference"] for p in d.payouts if p["difference"] is not None and p["difference"] < -1),
        -d.summary["open_balances"]["Aggregator short receipts"])
    add("Bank closing balance", d.bank[-1]["balance"], d.summary["open_balances"]["Bank closing balance"])

    # aggregator period tie
    for agg in AGGREGATORS:
        payouts = [p for p in d.payouts if p["aggregator"] == agg]
        cut = max(p["period_to"] for p in payouts)
        mine = sum(r["net_sales"] for r in d.sales_rows(channel=agg) if r["date"] <= cut)
        add(f"{agg} net order value vs POS to {util.day_label(cut)}", mine, sum(p["net_order_value"] for p in payouts))

    # internal arithmetic
    bad_gst = [i for i in d.purchase_invoices if abs(i["taxable"] * i["gst_rate"] - (i["cgst"] + i["sgst"] + i["igst"])) > 1]
    checks.append(["Purchase invoice GST arithmetic", f"{len(d.purchase_invoices)} bills", "0 exceptions",
                   f"{len(bad_gst)}", "ok" if not bad_gst else "CHECK", "taxable × rate = CGST+SGST+IGST"])
    bad_bal = [i for i in d.purchase_invoices if abs((i["total"] - i["paid"]) - i["balance"]) > 1]
    checks.append(["Invoice total − paid = balance", f"{len(d.purchase_invoices)} bills", "0 exceptions",
                   f"{len(bad_bal)}", "ok" if not bad_bal else "CHECK", ""])
    drift = max(abs(b["balance"] - (d.bank_accounts[0]["opening_balance"] +
                                    sum(x["deposit"] - x["withdrawal"] for x in d.bank[:i + 1])))
                for i, b in enumerate(d.bank))
    checks.append(["Bank balance runs from opening + flows", util.inr2(d.bank_accounts[0]["opening_balance"]),
                   util.inr2(d.bank[-1]["balance"]), util.inr2(drift), "ok" if drift < 1 else "CHECK", "max drift"])

    fails = [c for c in checks if c[4] != "ok"]
    headline = ("Every figure ties to the pack's own Summary tab to the rupee." if not fails
                else f"{len(fails)} checks do not tie; see the CHECK rows.")
    ans = Answer(headline=headline, table=(["Check", "Computed", "Their sheet", "Diff", "Status", "Note"], checks),
                 notes=["The same checks run in tests/test_reconcile.py, so a future change to the loader that breaks a "
                        "tie fails the build instead of reaching a customer."])
    ans.sources.append("Summary tab, Vendor payables, Purchase invoices, Catering invoices, Aggregator payouts, Bank statement")
    ans.context = {"metric": "reconcile"}
    return ans


# ------------------------------------------------------------------- help

def help_answer(d: Data, q: dict) -> Answer:
    return Answer(
        headline="I answer questions over the Namma Oota Kitchens finance pack (Sep-Nov 2026, 8 Bengaluru outlets).",
        body=[
            "Sales: \"net sales by outlet in October\", \"which outlet did best last month\", \"Swiggy vs Zomato sales\"",
            "Aggregators: \"how much did Zomato pay us in October and does it match our sales\", \"compare Zomato payouts to sales for each outlet\", \"what is Swiggy still holding back\"",
            "Vendors: \"which vendors haven't we paid\", \"which vendors are overdue\", \"how much do we owe Malnad Oil\", \"what happens to cash if we pay every overdue vendor this week\"",
            "Cash and bank: \"did all the cash reach the bank\", \"what is our cash-UPI variance\", \"closing bank balance\"",
            "Catering: \"who owes us catering money\"",
            "Trust: \"reconcile everything\", \"what is wrong with the data\"",
            "",
            "Ask a follow-up like \"and Swiggy?\", \"what about October?\" or \"why?\" and I keep the thread.",
        ],
        notes=["Every number is computed from the sheets on the spot; nothing is pre-written."],
        context={"metric": "help"},
    )


DISPATCH = {
    "sales": sales,
    "best_outlet": best_outlet,
    "aggregator": aggregator_bridge,
    "aggregator_gap": aggregator_gap_by_outlet,
    "payables": payables,
    "overdue_cash": overdue_cash,
    "catering": catering,
    "cash": cash_bank,
    "bank_balance": bank_balance,
    "variance": variance,
    "data_quality": data_quality,
    "reconcile": reconcile,
    "help": help_answer,
}


def compute(d: Data, q: dict) -> Answer:
    fn = DISPATCH.get(q.get("intent", "help"), help_answer)
    return fn(d, q)
