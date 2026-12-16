# Namma Oota Kitchens - ask-the-data finance assistant

A chat assistant over the restaurant chain's Sep-Nov 2026 finance pack. You ask a
question in plain English, it answers with the number, the workings, and where the
number came from. Every figure is computed from the sheets at the moment you ask;
nothing is a pre-written report.

**Live demo:** https://namma-oota-finance-assistant.vercel.app
**Repo:** https://github.com/Pavan5339/namma-oota-finance-assistant

Ask it:

- "How much did Zomato pay us in October, and does it match our sales?"
- "Which vendors haven't we paid, and how much do we owe them?"
- "Which outlet did best last month?"
- "Compare Zomato payouts to sales for each outlet in October. Which gap is biggest?"
- "Which vendors are overdue, and what happens to cash if we pay them all this week?"
- "Did all the cash reach the bank?"
- then follow up with "and Swiggy?", "what about November?", "why?"

It also answers "reconcile everything" (the tie-out against the pack's own Summary
tab) and "what is wrong with the data" (the eight data problems listed below).

---

## How it answers

```
question
  └─ language layer   app/nlu.py     question -> {intent, filters, period}
      └─ metric layer app/metrics.py pure functions over the cleaned tables -> numbers
          └─ renderer app/engine.py  headline, table, caveats, provenance
```

The important design choice: **the model is not in the number path.** The language
layer only decides *which* question shape to run (sales by outlet, payout bridge,
payables list, cash impact...). The arithmetic happens in Python over the raw rows,
so the assistant cannot invent or round a figure. A model is optional at all
(`KARBON_LLM=gemini|openai` turns on LLM parsing, whose output is validated against
the same schema and dropped if it does not fit); the deployed demo runs the rules
parser with no key and no network, which also means it never fails on a bad API day.

Follow-ups work by carrying the last question shape in the conversation context:
"and Swiggy?" swaps one slot, "what about November?" swaps the period, "why?"
returns the explanation behind the last answer.

## The thing worth understanding before reading the numbers

Aggregator money has **two clocks**, and conflating them is how these reports
usually go wrong:

- the **sales clock**: what was sold in a month (POS, `Daily sales`)
- the **settlement clock**: what actually landed in the bank (statements, `Aggregator payouts`), which is weekly and lags by 1-2 weeks

So "how much did Zomato pay us in October" (₹23,00,066.65 into the bank) and
"October Zomato sales" (₹28,83,611 net) are two different questions with two
different answers, and neither is wrong. The assistant always says which clock a
number is on, and bridges between them:

```
October Zomato sales (net)            28,83,611.00
  − commission                        -5,76,722.20
  − GST on commission                 -1,03,810.01
  − penalties                           -10,900.00
  − TDS 194-O (0.1%)                    -2,883.63
  = what October's orders are worth   21,89,295.16
October settlements received          23,00,066.65   (mostly late-September orders)
  of which expected                   24,20,192.77
  missing                              1,20,126.12   (2 never received + 1 short)
```

## How the numbers are checked

The pack ships its own `Summary` tab, so the assistant is tested against the
customer's own figures rather than against itself. `make report` prints the tie-out;
`make test` asserts it (25 tests, no dependencies).

| Check | Result |
| --- | --- |
| Net sales, 8 outlets × 3 months vs Summary | max difference **₹0.00** |
| Net sales by channel vs Summary | 5/5 exact |
| Purchases by location vs Summary | 10/10 exact (counts too) |
| Vendor payables outstanding vs Summary | ₹42,11,215.50 exact |
| Catering receivable vs Summary | ₹14,20,172.60 exact |
| Aggregator payouts not received vs Summary | ₹11,18,173.11 exact |
| Aggregator short receipts vs Summary | ₹15,710 exact |
| Bank closing balance vs Summary | ₹1,91,65,031.95 exact |
| Swiggy / Zomato statement net order value vs POS net sales for the settled periods | **₹0.00** difference on both |
| Commission, GST on commission and penalties, POS vs statements | exact on both aggregators |
| 150 purchase bills: taxable × rate = CGST+SGST+IGST, and total − paid = balance | 0 exceptions |
| Bank balance runs from opening + every line | drift ₹0.00 |
| Per-vendor outstanding vs the Vendor payables tab | 50/50 exact |

Beyond the ties, the assistant checks itself in the answers: the payout bridge is
recomputed from both sheets, and the whole-period statement total is compared with
POS sales for the same days (the two agree to the paisa, which is what proves the
monthly gap is timing and not missing money).

## The messy data, and what was done about it

The pack says up front that it is untidy. This is the full list found, all handled
in `app/data.py` at load time, so the raw CSVs stay untouched and auditable:

| Problem | Handling |
| --- | --- |
| Purchase invoice dates arrive in **4 formats** (`01-Sep-2026`, `01-09-2026`, `01/09/26`, `01 Sep 2026`) | one parser tries every known format; 150/150 parse, none guessed |
| **40 vendor spellings** differ from the vendor master (ALL CAPS, "Private Limited" vs "Pvt Ltd", truncated names) | join on `Vendor ID`, which every bill carries; the bill spelling is kept for display |
| Cash-UPI variance spells three outlets differently (`Indira Nagar`, `Kormangala`, `Malleswaram`) | normalised to the master names, otherwise Koramangala would show two sets of numbers |
| Petty cash mixes outlet codes (`BLR01`...) and names in one column | mapped by code and by name |
| Bank narrations cut names short, and record cash **two ways** (`CASH DEP KORAMANGALA - BLR01`, `CASH DEPOSIT BY ASHA`) | outlet code first, then cashier through the Outlets tab; any cashier who works at two outlets stays explicitly unattributed |
| 18 aggregator settlements have no receipt, 7 arrived short | separated in the bridge (not received vs short received), not netted away |
| Missing GSTINs (9 vendors, 26 bills), 57 petty cash entries with no bill, 11 with no payee | reported by the "what is wrong with the data" answer |
| Statements cover order periods only to 29 Nov | 30 November sales are called out as outside every settlement |

## What was added on top of the brief

- **Provenance on every answer**: the source tab, the filters, the rows used, the formula, and any tie-out, behind a "How I got this" tap.
- **The two-clock bridge** for aggregator money, which answers the actual question behind "does it match our sales".
- **Money-to-chase vs money-that-differs**: per-outlet payout gaps ranked, so the biggest leak is named (Whitefield ₹64,964.27 in October).
- **Cash-to-bank reconciliation**: POS cash vs petty cash vs deposits, attributed by outlet, with the residual called out instead of hidden.
- **A cash-impact answer**: "if we pay every overdue vendor this week" shows the bank balance before and after (₹1,91,65,031.95 → ₹1,73,04,949.25) plus what is still coming in.
- **Self-audit answers**: "reconcile everything" and "what is wrong with the data".
- **Follow-ups that remember** the thread, and graceful "I don't know that one" instead of a confident wrong number.

## Run it

No dependencies, Python 3.9+:

```bash
make run          # http://localhost:8000
make test         # 25 reconciliation tests
make report       # tie-out table against the Summary tab
python3 tools/smoke.py https://namma-oota-finance-assistant.vercel.app   # check a deployment
```

Deployed on Vercel at https://namma-oota-finance-assistant.vercel.app through `api/index.py`,
which wraps the same WSGI app (`app/server.py`); `vercel.json` bundles the data and the UI
with the function.
Because the client sends its conversation context back with each message, the
serverless version keeps follow-ups without server-side state.

**Telegram is wired and live**: [@nammaootaanalyst_bot](https://t.me/nammaootaanalyst_bot)
answers the same questions in a chat, through the same engine. Locally, set
`TELEGRAM_BOT_TOKEN` and run `python3 -m app.server --telegram-poll`; on a host,
either set the env var and point `setWebhook` at `/telegram`, or (when you cannot
set env vars) point it at `/telegram/<bot token>`, which the handler also accepts.
No code change is needed to move the same engine onto WhatsApp/Slack later; the
engine returns text, the adapter only delivers it.

## AI tools

The application was written with an AI coding agent (Claude, via a coding harness)
driving the build: data profiling, the loaders, the metric layer, the tests and the
UI. What was not delegated to a model is the arithmetic: every number in an answer
is computed by the Python functions in `app/metrics.py` and asserted against the
pack's Summary tab in `tests/test_reconcile.py`. The assistant itself also runs
without a model in the answer path, for the same reason.

## Assumptions

- "Last month" means the last month in the pack, November 2026 (the pack closes 30 Nov).
- Vendor overdue buckets are measured against 30 Nov 2026, the pack's closing date.
- The payout bridge applies the statements' own TDS rate (0.1% of net order value); ads and promotions appear only on statements, so the POS-derived bridge excludes them and says so.
- Cash "not banked" uses 29-30 November as the in-transit tail; the statement ends on 30 November.
- Net sales is taken as the pack defines it: gross − discounts − loyalty redeemed.
- Money is INR with Indian digit grouping, shown with paise when the sheet has paise.

## What I would do next

- Voice notes (Whisper) and a call channel: the brief mentions them, the engine is text-in/text-out so an audio adapter is the only new piece.
- WhatsApp Cloud API as the primary channel for restaurant managers; Telegram is the stand-in here.
- Move the loader to DuckDB/Postgres and the pack to a nightly sync, so answers are against live ledgers rather than an export.
- Cache metric results per day and add auth per outlet manager, so a manager sees their outlet only.
- A "why did this change" answer that diffs two periods for a metric instead of reporting both.
