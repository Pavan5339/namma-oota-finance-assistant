"""Load the raw sheet exports, clean them, and expose canonical tables.

Everything the assistant answers is computed from these tables. No number in
an answer comes from a model; the model (when one is configured) only picks
which metric to run.

Cleaning rules that matter, all found by profiling the pack:

* purchase_invoices.invoice date arrives in five different formats
  (01-Sep-2026, 01-09-2026, 01/09/26, 01 Sep 2026 ...). All are parsed.
* Vendor names are spelled differently on bills than in the vendor master
  (40 variants, e.g. "Hoysala Meat Suppliers Private Limited" vs
  "Hoysala Meat Suppliers Pvt Ltd"). Bills always carry a Vendor ID, so we
  join on the ID and keep the bill spelling for display.
* Petty cash mixes outlet codes (BLR01) and outlet names in one column.
* Cash-UPI variance carries three misspellings that would otherwise split a
  total in two (Indira Nagar, Kormangala, Malleswaram).
* Bank narrations cut names short and record cash two different ways
  ("CASH DEP KORAMANGALA - BLR01" and "CASH DEPOSIT BY ASHA"), so cash is
  attributed by outlet code first, then by cashier through the outlet master.
"""
from __future__ import annotations

import csv
import datetime as dt
import re
from pathlib import Path

DATA_DIR = Path(__file__).resolve().parents[1] / "data" / "raw"

AS_OF = dt.date(2026, 11, 30)  # the pack's closing date

# ---------------------------------------------------------------- entities

OUTLETS = [
    {"code": "BLR01", "name": "Koramangala", "aliases": ["koramangala", "kormangala", "koramangla", "blr01"]},
    {"code": "BLR02", "name": "Indiranagar", "aliases": ["indiranagar", "indira nagar", "indranagar", "blr02"]},
    {"code": "BLR03", "name": "HSR Layout", "aliases": ["hsr layout", "hsr", "hsrlayout", "blr03"]},
    {"code": "BLR04", "name": "Whitefield", "aliases": ["whitefield", "white field", "blr04"]},
    {"code": "BLR05", "name": "Jayanagar", "aliases": ["jayanagar", "jaya nagar", "blr05"]},
    {"code": "BLR06", "name": "JP Nagar", "aliases": ["jp nagar", "jayanagar 9th", "jpnagar", "blr06"]},
    {"code": "BLR07", "name": "Malleshwaram", "aliases": ["malleshwaram", "malleswaram", "malleshwaram", "blr07"]},
    {"code": "BLR08", "name": "Electronic City", "aliases": ["electronic city", "ecity", "blr08"]},
]
# Non-selling locations that show up in the purchase sheets.
LOCATIONS = OUTLETS + [
    {"code": "CK", "name": "Central Kitchen - Bommasandra", "aliases": ["central kitchen", "central kitchen - bommasandra", "bommasandra", "ck"]},
    {"code": "SC", "name": "Staff Canteen (CK)", "aliases": ["staff canteen", "staff canteen (ck)", "canteen"]},
]
OUTLET_NAMES = [o["name"] for o in OUTLETS]

CHANNELS = ["Dine-in", "Takeaway", "Swiggy", "Zomato", "Catering"]
AGGREGATORS = ["Swiggy", "Zomato"]

_ALIAS_TO_OUTLET = {}
for _o in LOCATIONS:
    _ALIAS_TO_OUTLET[_o["name"].lower()] = _o["name"]
    for _a in _o["aliases"]:
        _ALIAS_TO_OUTLET[_a] = _o["name"]


def normalise_outlet(raw: str) -> str:
    """Map a messy outlet cell (name, misspelling or code) to a canonical name."""
    if raw is None:
        return ""
    key = str(raw).strip().lower()
    if not key:
        return ""
    if key in _ALIAS_TO_OUTLET:
        return _ALIAS_TO_OUTLET[key]
    squashed = re.sub(r"[^a-z]", "", key)
    for alias, name in _ALIAS_TO_OUTLET.items():
        if re.sub(r"[^a-z]", "", alias) == squashed:
            return name
    return str(raw).strip()


# ---------------------------------------------------------------- parsing

DATE_FORMATS = ["%d-%b-%Y", "%d-%m-%Y", "%d/%m/%y", "%d/%m/%Y", "%d %b %Y", "%Y-%m-%d", "%d-%b-%y", "%d %B %Y"]
_DATE_CACHE: dict[str, dt.date | None] = {}


def parse_date(value) -> dt.date | None:
    if isinstance(value, dt.date):
        return value
    raw = "" if value is None else str(value).strip()
    if not raw:
        return None
    if raw in _DATE_CACHE:
        return _DATE_CACHE[raw]
    out = None
    for fmt in DATE_FORMATS:
        try:
            out = dt.datetime.strptime(raw, fmt).date()
            break
        except ValueError:
            continue
    _DATE_CACHE[raw] = out
    return out


def date_format_of(value) -> str:
    """Which of the known formats this cell used (for the data-quality report)."""
    raw = "" if value is None else str(value).strip()
    for fmt in DATE_FORMATS:
        try:
            dt.datetime.strptime(raw, fmt)
            return fmt
        except ValueError:
            continue
    return "unparsed"


def parse_money(value) -> float:
    if value is None:
        return 0.0
    if isinstance(value, (int, float)):
        return float(value)
    raw = str(value).strip().replace(",", "").replace("\u20b9", "").replace(" ", "")
    if raw in ("", "-", "nan", "None"):
        return 0.0
    neg = raw.startswith("(") and raw.endswith(")")
    raw = raw.strip("()")
    try:
        v = float(raw)
    except ValueError:
        return 0.0
    return -v if neg else v


def parse_int(value) -> int:
    return int(round(parse_money(value)))


def month_key(d: dt.date | None) -> str:
    return "" if d is None else f"{d.year:04d}-{d.month:02d}"


def _rows(name: str) -> list[dict]:
    path = DATA_DIR / f"{name}.csv"
    with path.open(newline="", encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


def _blank(v) -> bool:
    return v is None or str(v).strip() in ("", "nan", "None")


# ---------------------------------------------------------------- tables

def load_daily_sales() -> list[dict]:
    out = []
    for r in _rows("daily_sales"):
        d = parse_date(r["Date"])
        out.append({
            "date": d,
            "month": month_key(d),
            "outlet_code": (r["Outlet code"] or "").strip(),
            "outlet": normalise_outlet(r["Outlet"]),
            "channel": (r["Channel"] or "").strip(),
            "orders": parse_int(r["Orders"]),
            "gross": parse_money(r["Gross sales"]),
            "discounts": parse_money(r["Discounts"]),
            "loyalty": parse_money(r["Loyalty redeemed"]),
            "net_sales": parse_money(r["Net sales"]),
            "gst": parse_money(r["GST @5%"]),
            "total_billed": parse_money(r["Total billed"]),
            "cash": parse_money(r["Cash"]),
            "upi": parse_money(r["UPI"]),
            "card": parse_money(r["Card"]),
            "agg_collected": parse_money(r["Collected by aggregator / on credit"]),
            "agg_commission": parse_money(r["Aggregator commission"]),
            "agg_gst": parse_money(r["GST on commission"]),
            "penalties": parse_money(r["Penalties"]),
        })
    return out


def load_catering() -> list[dict]:
    out = []
    for r in _rows("catering_invoices"):
        out.append({
            "invoice_no": r["Invoice no"],
            "invoice_date": parse_date(r["Invoice date"]),
            "event_date": parse_date(r["Event date"]),
            "client": (r["Client"] or "").strip(),
            "outlet": normalise_outlet(r["Billed by outlet"]),
            "pax": parse_int(r["Pax"]),
            "gross": parse_money(r["Gross"]),
            "discount": parse_money(r["Discount"]),
            "net": parse_money(r["Net"]),
            "gst": parse_money(r["GST @5%"]),
            "total": parse_money(r["Invoice total"]),
            "due_date": parse_date(r["Due date"]),
            "received": parse_money(r["Amount received"]),
            "received_on": parse_date(r["Received on"]),
            "balance": parse_money(r["Balance"]),
            "status": (r["Status"] or "").strip(),
        })
    return out


def load_payouts() -> list[dict]:
    out = []
    for r in _rows("aggregator_payouts"):
        pd_ = parse_date(r["Payout date"])
        out.append({
            "settlement_id": r["Settlement ID"],
            "aggregator": (r["Aggregator"] or "").strip(),
            "restaurant_id": str(r["Restaurant ID"]).strip(),
            "period_from": parse_date(r["Period from"]),
            "period_to": parse_date(r["Period to"]),
            "orders": parse_int(r["Orders"]),
            "net_order_value": parse_money(r["Net order value"]),
            "commission": parse_money(r["Commission"]),
            "gst_commission": parse_money(r["GST on commission (18%)"]),
            "penalties": parse_money(r["Penalties"]),
            "ads": parse_money(r["Ads / promotions"]),
            "tds": parse_money(r["TDS 194-O"]),
            "expected": parse_money(r["Payout expected"]),
            "payout_date": pd_,
            "payout_month": month_key(pd_),
            "period_month": month_key(parse_date(r["Period from"])),
            "received": None if _blank(r["Amount received"]) else parse_money(r["Amount received"]),
            "utr": "" if _blank(r["UTR"]) else str(r["UTR"]).strip(),
            "difference": None if _blank(r["Difference"]) else parse_money(r["Difference"]),
            "status": (r["Status"] or "").strip(),
            "remarks": "" if _blank(r["Remarks"]) else str(r["Remarks"]).strip(),
        })
    return out


def load_vendors() -> list[dict]:
    out = []
    for r in _rows("vendors"):
        out.append({
            "id": r["Vendor ID"],
            "name": (r["Vendor name"] or "").strip(),
            "category": (r["Category"] or "").strip(),
            "status": (r["Status"] or "").strip(),
            "gstin": "" if _blank(r["GSTIN"]) else str(r["GSTIN"]).strip(),
            "area": (r["Area"] or "").strip(),
            "credit_days": parse_int(r["Credit days"]),
            "contact": (r["Contact person"] or "").strip(),
        })
    return out


def load_purchase_invoices() -> list[dict]:
    out = []
    for r in _rows("purchase_invoices"):
        inv = parse_date(r["Invoice date"])
        out.append({
            "invoice_no": r["Vendor invoice no"],
            "invoice_date": inv,
            "invoice_month": month_key(inv),
            "invoice_format": date_format_of(r["Invoice date"]),
            "vendor_id": (r["Vendor ID"] or "").strip(),
            "vendor_on_bill": (r["Vendor name (as on bill)"] or "").strip(),
            "vendor_gstin": "" if _blank(r["Vendor GSTIN"]) else str(r["Vendor GSTIN"]).strip(),
            "bill_to": normalise_outlet(r["Bill to"]),
            "category": (r["Category"] or "").strip(),
            "description": (r["Description"] or "").strip(),
            "taxable": parse_money(r["Taxable value"]),
            "gst_rate": parse_money(r["GST rate"]),
            "cgst": parse_money(r["CGST"]),
            "sgst": parse_money(r["SGST"]),
            "igst": parse_money(r["IGST"]),
            "total": parse_money(r["Invoice total"]),
            "due_date": parse_date(r["Due date"]),
            "paid": parse_money(r["Amount paid"]),
            "balance": parse_money(r["Balance due"]),
            "status": (r["Payment status"] or "").strip(),
            "payment_ref": "" if _blank(r["Payment ref"]) else str(r["Payment ref"]).strip(),
        })
    return out


def load_vendor_payables() -> list[dict]:
    path = DATA_DIR / "vendor_payables.csv"
    with path.open(newline="", encoding="utf-8") as fh:
        raw = [r for r in csv.reader(fh)]
    start = next((i for i, r in enumerate(raw) if r and r[0].strip() == "Vendor ID"), None)
    if start is None:
        return []
    header = [c.strip() for c in raw[start]]
    out = []
    for r in raw[start + 1:]:
        r = list(r) + [""] * (len(header) - len(r))
        rec = dict(zip(header, r))
        if (rec.get("Vendor ID") or "").strip() in ("", "Total"):
            continue
        if not str(rec.get("Vendor ID", "")).startswith("V"):
            continue
        out.append({
            "vendor_id": rec["Vendor ID"],
            "vendor_name": (rec["Vendor name"] or "").strip(),
            "category": (rec["Category"] or "").strip(),
            "credit_days": parse_int(rec["Credit days"]),
            "bills": parse_int(rec["No. of bills"]),
            "invoiced": parse_money(rec["Invoiced"]),
            "paid": parse_money(rec["Paid"]),
            "outstanding": parse_money(rec["Outstanding"]),
            "not_due": parse_money(rec["Not yet due"]),
            "od_1_30": parse_money(rec["Overdue 1-30 days"]),
            "od_31_60": parse_money(rec["Overdue 31-60 days"]),
            "od_61_90": parse_money(rec["Overdue 61-90 days"]),
            "od_90p": parse_money(rec["Overdue 90+ days"]),
        })
    return out


def load_petty_cash() -> list[dict]:
    out = []
    for r in _rows("petty_cash"):
        out.append({
            "date": parse_date(r["Date"]),
            "outlet": normalise_outlet(r["Outlet"]),
            "outlet_raw": (r["Outlet"] or "").strip(),
            "item": (r["Item"] or "").strip(),
            "paid_to": "" if _blank(r["Paid to"]) else str(r["Paid to"]).strip(),
            "amount": parse_money(r["Amount"]),
            "bill_available": (r["Bill available"] or "").strip(),
            "cashier": (r["Paid by (cashier)"] or "").strip(),
        })
    return out


def load_cash_variance() -> list[dict]:
    out = []
    for r in _rows("cash_upi_variance"):
        out.append({
            "date": parse_date(r["Date"]),
            "outlet": normalise_outlet(r["Outlet"]),
            "outlet_raw": (r["Outlet"] or "").strip(),
            "cashier": (r["Cashier"] or "").strip(),
            "cash_pos": parse_money(r["Cash as per POS"]),
            "upi_pos": parse_money(r["UPI as per POS"]),
            "cash_counted": parse_money(r["Cash counted at closing"]),
            "upi_app": parse_money(r["UPI as per payment app report"]),
            "cash_diff": parse_money(r["Cash difference"]),
            "upi_diff": parse_money(r["UPI difference"]),
            "net_diff": parse_money(r["Net difference"]),
            "remarks": "" if _blank(r["Cashier remarks"]) else str(r["Cashier remarks"]).strip(),
        })
    return out


def load_outlets_master() -> list[dict]:
    out = []
    for r in _rows("outlets"):
        out.append({
            "code": (r["Outlet code"] or "").strip(),
            "name": (r["Outlet"] or "").strip(),
            "swiggy_id": (r["Swiggy restaurant ID"] or "").strip(),
            "zomato_id": (r["Zomato restaurant ID"] or "").strip(),
            "upi_mid": (r["UPI MID"] or "").strip(),
            "card_mid": (r["Card MID"] or "").strip(),
            "manager": (r["Outlet manager"] or "").strip(),
            "cashiers": [c.strip() for c in (r["Cashiers"] or "").split(",") if c.strip()],
        })
    return out


def load_bank() -> list[dict]:
    out = []
    for r in _rows("bank_statement"):
        d = parse_date(r["Txn date"])
        narr = (r["Narration"] or "").strip()
        out.append({
            "date": d,
            "month": month_key(d),
            "narration": narr,
            "ref": "" if _blank(r["Ref no"]) else str(r["Ref no"]).strip(),
            "withdrawal": parse_money(r["Withdrawal (Dr)"]),
            "deposit": parse_money(r["Deposit (Cr)"]),
            "balance": parse_money(r["Balance"]),
            "kind": classify_narration(narr),
        })
    return out


def classify_narration(narr: str) -> str:
    n = narr.upper()
    if n.startswith("OPENING BALANCE"):
        return "opening"
    if n.startswith("MERCHANT SETTL"):
        return "card_settlement"
    if n.startswith("UPI SETTLEMENT"):
        return "upi_settlement"
    if n.startswith("CASH DEP"):
        return "cash_deposit"
    if "SWIGGY" in n:
        return "swiggy_receipt" if n.startswith("NEFT CR") else "swiggy_payment"
    if "ZOMATO" in n:
        return "zomato_receipt" if n.startswith("NEFT CR") else "zomato_payment"
    if n.startswith("NEFT DR") or n.startswith("IMPS DR") or n.startswith("RTGS DR"):
        return "vendor_payment"
    if n.startswith("SI-RENT"):
        return "rent"
    if n.startswith("BULK SALARY"):
        return "salary"
    if n.startswith("BILLPAY"):
        return "utility"
    if n.startswith("GST"):
        return "gst"
    if n.startswith("CHGS"):
        return "charges"
    if "CAT" in n or "CATERING" in n:
        return "catering_receipt"
    return "other"


def load_bank_accounts() -> list[dict]:
    out = []
    for r in _rows("bank_accounts"):
        out.append({
            "account": (r["Account"] or "").strip(),
            "bank": (r["Bank"] or "").strip(),
            "account_no": (r["Account no"] or "").strip(),
            "ifsc": (r["IFSC"] or "").strip(),
            "opening_balance": parse_money(r["Opening balance 1 Sep 2026"]),
        })
    return out


def load_summary() -> dict:
    """The pack's own Summary tab, parsed into the figures we reconcile against."""
    path = DATA_DIR / "summary.csv"
    with path.open(newline="", encoding="utf-8") as fh:
        rows = [list(r) for r in csv.reader(fh)]
    data = {"net_sales_outlet": {}, "net_sales_channel": {}, "purchases_by_location": {}, "open_balances": {}}
    block = None
    for r in rows:
        cells = [("" if c in (None, "nan") else str(c).strip()) for c in r]
        cells += [""] * (5 - len(cells))
        first = cells[0]
        if first == "Net sales by outlet":
            block = "outlet"; continue
        if first == "Net sales by channel":
            block = "channel"; continue
        if first.startswith("Purchases by location"):
            block = "purchases"; continue
        if first.startswith("Open balances"):
            block = "balances"; continue
        if block == "outlet" and first not in ("Outlet", "", "Total"):
            data["net_sales_outlet"][normalise_outlet(first)] = {
                "Sep-2026": parse_money(cells[1]), "Oct-2026": parse_money(cells[2]), "Nov-2026": parse_money(cells[3]),
                "total": parse_money(cells[4])}
        elif block == "channel" and first not in ("Channel", "", "Total"):
            data["net_sales_channel"][first] = {
                "Sep-2026": parse_money(cells[1]), "Oct-2026": parse_money(cells[2]), "Nov-2026": parse_money(cells[3]),
                "total": parse_money(cells[4])}
        elif block == "purchases" and first not in ("Bill to", "", "Total"):
            data["purchases_by_location"][normalise_outlet(first)] = {
                "invoices": parse_int(cells[1]), "total": parse_money(cells[2]),
                "paid": parse_money(cells[3]), "balance": parse_money(cells[4])}
        elif block == "balances" and first not in ("Item", "", "Amount"):
            data["open_balances"][first] = parse_money(cells[1])
    return data


class Data:
    """All tables plus the lookups every metric needs."""

    def __init__(self):
        self.daily_sales = load_daily_sales()
        self.catering = load_catering()
        self.payouts = load_payouts()
        self.vendors = load_vendors()
        self.purchase_invoices = load_purchase_invoices()
        self.vendor_payables = load_vendor_payables()
        self.petty_cash = load_petty_cash()
        self.cash_variance = load_cash_variance()
        self.outlets = load_outlets_master()
        self.bank = load_bank()
        self.bank_accounts = load_bank_accounts()
        self.summary = load_summary()

        self.vendor_by_id = {v["id"]: v for v in self.vendors}
        self.outlet_by_name = {o["name"]: o for o in self.outlets}
        self.restaurant_to_outlet = {}
        for o in self.outlets:
            if o["swiggy_id"]:
                self.restaurant_to_outlet[o["swiggy_id"]] = o["name"]
            if o["zomato_id"]:
                self.restaurant_to_outlet[o["zomato_id"]] = o["name"]
        self.mid_to_outlet = {}
        for o in self.outlets:
            if o["upi_mid"]:
                self.mid_to_outlet[o["upi_mid"]] = o["name"]
            if o["card_mid"]:
                self.mid_to_outlet[o["card_mid"]] = o["name"]
        # cashier -> outlet, from the outlet master plus where cashiers actually
        # appear in petty cash (the master list is not exhaustive).
        self.cashier_to_outlets: dict[str, set[str]] = {}
        for o in self.outlets:
            for c in o["cashiers"]:
                self.cashier_to_outlets.setdefault(c.lower(), set()).add(o["name"])
        for p in self.petty_cash:
            if p["cashier"] and p["outlet"]:
                self.cashier_to_outlets.setdefault(p["cashier"].lower(), set()).add(p["outlet"])

        self.months = sorted({r["month"] for r in self.daily_sales if r["month"]})
        self.first_day = min(r["date"] for r in self.daily_sales)
        self.last_day = max(r["date"] for r in self.daily_sales)

    # ---- helpers -------------------------------------------------------
    def outlet_of_payout(self, payout: dict) -> str:
        return self.restaurant_to_outlet.get(payout["restaurant_id"], "")

    def vendor_name(self, vendor_id: str) -> str:
        v = self.vendor_by_id.get(vendor_id)
        return v["name"] if v else vendor_id

    def sales_rows(self, month=None, outlet=None, channel=None, upto=None):
        rows = self.daily_sales
        if month:
            rows = [r for r in rows if r["month"] == month]
        if outlet:
            rows = [r for r in rows if r["outlet"] == outlet]
        if channel:
            rows = [r for r in rows if r["channel"] == channel]
        if upto:
            rows = [r for r in rows if r["date"] <= upto]
        return rows


_DATA: Data | None = None


def get_data() -> Data:
    global _DATA
    if _DATA is None:
        _DATA = Data()
    return _DATA
