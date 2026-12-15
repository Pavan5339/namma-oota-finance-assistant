"""Turn a typed question into a query the metric layer can run.

Two paths, same output:

* rules (default, no key, no network): keyword scoring plus entity matching
  against the pack's own dictionaries, with fuzzy matching for outlet
  misspellings and vendor name variants
* optional LLM (set KARBON_LLM=gemini|openai and the matching API key): the
  model only picks the intent and slots as JSON, which is then validated
  against the same schema; anything it invents is rejected and the rules run
  instead

The model is deliberately kept out of the arithmetic. It chooses a question
shape; the numbers come from metrics.py.
"""
from __future__ import annotations

import json
import os
import re
import urllib.request

from .data import AGGREGATORS, CHANNELS, LOCATIONS, OUTLET_NAMES, Data, normalise_outlet

MONTH_WORDS = {
    "sep": "2026-09", "sept": "2026-09", "september": "2026-09",
    "oct": "2026-10", "october": "2026-10",
    "nov": "2026-11", "november": "2026-11",
}

INTENT_KEYWORDS = {
    "reconcile": ["reconcile", "tie out", "tie-out", "does everything tie", "do the numbers tie", "checks", "match the sheet", "matches the sheet", "summary tab"],
    "data_quality": ["data quality", "messy", "wrong with the data", "issues in the data", "problems in the data", "dirty data", "data issues", "what is wrong"],
    "variance": ["variance", "short at closing", "cashier", "counted", "closing count", "petty"],
    "bank_balance": ["closing balance", "bank balance", "balance in the bank", "money in the bank", "how much cash do we have", "how much money do we have"],
    "cash": ["bank", "deposit", "reach the bank", "settlement", "upi", "card", "cash deposit"],
    "catering": ["catering", "client", "event", "banquet", "corporate order"],
    "overdue_cash": ["cash if we pay", "what happens to cash", "pay them all", "pay every", "runway", "can we pay", "afford", "headroom"],
    "payables": ["vendor", "vendors", "owe", "owed", "payable", "payables", "unpaid", "not paid", "haven't we paid", "havent we paid", "bill", "bills", "supplier", "suppliers"],
    "aggregator_gap": ["gap is biggest", "biggest gap", "which outlet has the biggest", "compare zomato payouts", "compare swiggy payouts", "payouts to sales for each outlet", "payouts vs sales"],
    "aggregator": ["payout", "payouts", "pay us", "paid us", "settlement", "commission", "does it match", "match our sales", "zomato pay", "swiggy pay", "deduction", "deductions", "tds", "penalt"],
    "best_outlet": ["best", "worst", "top", "did best", "ranking", "rank", "which outlet", "strongest", "weakest"],
    "sales": ["sales", "sale", "revenue", "turnover", "orders", "average order", "aov", "discounts", "gst", "how much did we sell", "sell"],
    "help": ["help", "what can you do", "what do you know", "example questions"],
}

STOP_TOKENS = {
    "pvt", "ltd", "limited", "private", "enterprises", "enterprise", "traders", "agencies", "agency", "co",
    "and", "sons", "india", "services", "supplies", "suppliers", "distributors", "works", "products", "stores",
    "industries", "the", "of", "&",
}


def _tokens(text: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", text.lower())


def _score_intents(text: str) -> list[tuple[str, int]]:
    scores: dict[str, int] = {}
    for intent, keys in INTENT_KEYWORDS.items():
        for k in keys:
            if k in text:
                scores[intent] = scores.get(intent, 0) + (2 if " " in k else 1)
    return sorted(scores.items(), key=lambda kv: -kv[1])


def find_months(text: str, d: Data) -> list[str]:
    found = []
    for word, key in MONTH_WORDS.items():
        if re.search(rf"\b{word}\b", text):
            if key not in found:
                found.append(key)
    if "last month" in text or "previous month" in text or "past month" in text:
        found.append(d.months[-1])
    if "this month" in text or "current month" in text:
        found.append(d.months[-1])
    if "month before" in text:
        found.append(d.months[-2])
    if "all three months" in text or "quarter" in text or "period" in text or "sep to nov" in text or "september to november" in text:
        found = []
    return found


def find_outlets(text: str) -> list[str]:
    found = []
    for loc in LOCATIONS:
        for alias in [loc["name"].lower()] + loc["aliases"]:
            if re.search(rf"\b{re.escape(alias)}\b", text):
                if loc["name"] not in found:
                    found.append(loc["name"])
                break
    if "blr01" in text and OUTLET_NAMES[0] not in found:
        found.append(OUTLET_NAMES[0])
    return found


def find_vendor(text: str, d: Data) -> str | None:
    """Fuzzy match a vendor from the master or from a bill spelling."""
    words = set(_tokens(text))
    if not words:
        return None
    best, best_score = None, 0.0
    names: list[tuple[str, str]] = [(v["name"], v["id"]) for v in d.vendors]
    seen = {n for n, _ in names}
    for i in d.purchase_invoices:
        if i["vendor_on_bill"] not in seen:
            names.append((i["vendor_on_bill"], i["vendor_id"]))
            seen.add(i["vendor_on_bill"])
    for name, vid in names:
        toks = [t for t in _tokens(name) if t not in STOP_TOKENS and len(t) > 2]
        if not toks:
            continue
        hits = sum(1 for t in toks if t in words)
        if hits == 0:
            continue
        score = hits / len(toks)
        if score > best_score or (score == best_score and best and len(toks) > len(_tokens(best))):
            best, best_score = name, score
    if best_score >= 0.6:
        for name, vid in names:
            if name == best:
                return vid
    # a single distinctive token ("malnad")
    for name, vid in names:
        toks = [t for t in _tokens(name) if t not in STOP_TOKENS and len(t) > 3]
        if any(t in words for t in toks):
            return vid
    return None


def find_dim(text: str, intent: str) -> str | None:
    by_outlet = any(p in text for p in ["by outlet", "per outlet", "each outlet", "outlet wise", "outlet-wise", "outlets", "outlet"])
    by_channel = any(p in text for p in ["by channel", "per channel", "each channel", "channel wise", "channel-wise", "channels"])
    by_month = any(p in text for p in ["by month", "monthly", "month wise", "month-wise", "trend", "over the period", "each month"])
    if by_outlet and by_channel:
        return "outlet_channel"
    if by_outlet:
        return "outlet"
    if by_channel:
        return "channel"
    if by_month:
        return "month"
    return None


def _is_followup(text: str) -> bool:
    t = text.strip().lower()
    if not t:
        return False
    starts = ("and ", "what about", "how about", "why", "which one", "and?", "ok and", "now ", "then ")
    if any(t.startswith(s) for s in starts):
        return True
    if t in ("why?", "why", "and", "and?", "more", "explain", "how so"):
        return True
    # a bare entity, e.g. "swiggy" or "october"
    return len(t.split()) <= 2 and not any(k in t for k in ["sales", "vendor", "cash", "bank", "payout"])


def parse(text: str, d: Data, ctx: dict | None = None) -> dict:
    raw = text.strip()
    low = raw.lower()
    ctx = ctx or {}

    months = find_months(low, d)
    outlets = find_outlets(low)
    vendors = find_vendor(low, d)
    aggs = [a for a in AGGREGATORS if a.lower() in low]
    channels = [c for c in CHANNELS if c.lower() in low]

    scores = _score_intents(low)
    intent = scores[0][0] if scores else None
    second = scores[1][0] if len(scores) > 1 else None

    # "which vendors are overdue, and what happens to cash if we pay them"
    if "overdue" in low and ("cash" in low or "pay them" in low or "pay all" in low or "pay every" in low):
        intent = "overdue_cash"
    # a vendor named on its own is a vendor detail question
    if vendors and intent in (None, "payables") and not any(k in low for k in ["cash if", "what happens"]):
        intent = "payables"
    # "does it match our sales" with an aggregator is the bridge
    if aggs and intent in ("sales", None) and any(k in low for k in ["match", "pay", "paid", "payout", "settle"]):
        intent = "aggregator"
    if intent == "payables" and "overdue" in low and "cash" not in low:
        pass
    # compare ... for each outlet -> per-outlet aggregator gap
    if aggs and ("each outlet" in low or "per outlet" in low or "by outlet" in low or "outlet wise" in low):
        if any(k in low for k in ["compare", "gap", "payout", "paid", "match"]):
            intent = "aggregator_gap"

    q: dict = {"intent": intent or "help", "raw": raw}

    if intent == "payables":
        q["mode"] = "overdue" if "overdue" in low else ("all" if not vendors else "vendor")
        if vendors:
            q["mode"] = "vendor"
            q["vendor"] = vendors
    if intent == "sales":
        q["dim"] = find_dim(low, intent)
        if len(aggs) >= 2 and not q["dim"]:
            q["dim"] = "channel"
    if aggs:
        q["aggregator"] = aggs[0]
    if intent in ("aggregator", "aggregator_gap") and not aggs:
        q["aggregator"] = ctx.get("aggregator") if ctx else None
    if outlets:
        q["outlet"] = outlets[0]
        q["outlets"] = outlets
    if channels and not aggs:
        q["channel"] = channels[0]
    if months:
        q["month"] = months[0]
    if len(months) > 1:
        q["months"] = months
    if "why" in low.split() or low.strip("? ") == "why":
        q["intent"] = "explain"

    # ---- follow-ups: carry the previous shape and override what changed
    if _is_followup(low) and ctx.get("intent"):
        merged = dict(ctx)
        if intent and intent not in ("help", "explain"):
            merged["intent"] = intent
        for key in ("aggregator", "outlet", "channel", "dim", "mode", "vendor"):
            if key in q and q[key]:
                merged[key] = q[key]
        if months:
            merged["month"] = months[0]
        if "why" in low or low.strip("? ") in ("why", "how so", "explain"):
            merged["intent"] = "explain"
        outletish = any(p in low for p in ["each outlet", "per outlet", "by outlet", "outlet wise", "outlet-wise", "which outlet", "outlets"])
        if merged.get("intent") == "aggregator" and outletish and any(k in low for k in ["gap", "compare", "biggest"]):
            merged["intent"] = "aggregator_gap"
        merged["raw"] = raw
        return merged

    return q


# --------------------------------------------------------------- optional LLM

LLM_PROMPT = """You turn a finance question about a restaurant chain into JSON.
Allowed intents: sales, best_outlet, aggregator, aggregator_gap, payables, overdue_cash, catering, cash, variance, data_quality, reconcile, help.
Allowed keys: intent, month (2026-09|2026-10|2026-11), outlet, channel, aggregator (Swiggy|Zomato), dim (outlet|channel|month|outlet_channel), mode (all|overdue|vendor), vendor (vendor id).
Answer with JSON only. Question: """


def llm_parse(text: str, d: Data) -> dict | None:
    provider = os.environ.get("KARBON_LLM", "").lower()
    if not provider:
        return None
    try:
        if provider == "gemini":
            key = os.environ["GEMINI_API_KEY"]
            url = ("https://generativelanguage.googleapis.com/v1beta/models/gemini-2.0-flash:generateContent?key=" + key)
            payload = {"contents": [{"parts": [{"text": LLM_PROMPT + text}]}]}
            req = urllib.request.Request(url, data=json.dumps(payload).encode(), headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=12) as r:
                body = json.load(r)
            out = body["candidates"][0]["content"]["parts"][0]["text"]
        elif provider == "openai":
            key = os.environ["OPENAI_API_KEY"]
            payload = {"model": os.environ.get("KARBON_LLM_MODEL", "gpt-4o-mini"),
                       "messages": [{"role": "user", "content": LLM_PROMPT + text}],
                       "response_format": {"type": "json_object"}}
            req = urllib.request.Request("https://api.openai.com/v1/chat/completions", data=json.dumps(payload).encode(),
                                         headers={"Content-Type": "application/json", "Authorization": f"Bearer {key}"})
            with urllib.request.urlopen(req, timeout=12) as r:
                body = json.load(r)
            out = body["choices"][0]["message"]["content"]
        else:
            return None
        q = json.loads(re.sub(r"^```(json)?|```$", "", out.strip(), flags=re.M).strip())
    except Exception:
        return None
    # validate: anything outside the schema is dropped, then rules fill the rest
    allowed_intents = set(INTENT_KEYWORDS) | {"overdue_cash", "aggregator_gap", "data_quality", "reconcile", "explain"}
    if q.get("intent") not in allowed_intents:
        return None
    clean = {k: v for k, v in q.items() if k in ("intent", "month", "outlet", "channel", "aggregator", "dim", "mode", "vendor")}
    if clean.get("outlet") and clean["outlet"] not in OUTLET_NAMES:
        clean.pop("outlet")
    if clean.get("aggregator") and clean["aggregator"] not in AGGREGATORS:
        clean.pop("aggregator")
    if clean.get("month") and clean["month"] not in d.months:
        clean.pop("month")
    if clean.get("vendor") and clean["vendor"] not in d.vendor_by_id:
        clean.pop("vendor")
    clean["raw"] = text
    clean["llm"] = True
    return clean
