#!/usr/bin/env python3
"""Smoke-test a running deployment (or the local server).

    python3 tools/smoke.py                                  # http://localhost:8000
    python3 tools/smoke.py https://namma-oota-finance-assistant.vercel.app

Asks the three demo questions plus the reconcile command and checks the figures
that must appear in each answer. Exits non-zero on the first failure, so it can
gate a demo or a deploy.
"""
from __future__ import annotations

import json
import sys
import urllib.request

EXPECT = [
    ("How much did Zomato pay us in October, and does it match our sales?",
     ["23,00,066.65", "1,20,126.12", "Does it match sales?"]),
    ("Which vendors haven't we paid, and how much do we owe them?",
     ["42,11,215.50", "18,60,082.70"]),
    ("Which outlet did best last month?",
     ["Koramangala", "24,01,319"]),
    ("Reconcile everything",
     ["Every figure ties"]),
]


def ask(base: str, message: str, ctx: dict | None = None) -> dict:
    body = json.dumps({"message": message, "ctx": ctx or {}}).encode()
    req = urllib.request.Request(base.rstrip("/") + "/api/ask", data=body,
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=45) as r:
        return json.load(r)


def main(argv: list[str]) -> int:
    base = argv[1] if len(argv) > 1 else "http://localhost:8000"
    print(f"smoke-testing {base}")
    failures = 0
    ctx: dict = {}
    first_ctx: dict = {}
    for i, (question, needles) in enumerate(EXPECT):
        try:
            out = ask(base, question, ctx)
        except Exception as exc:
            print(f"  FAIL {question!r}: {exc}")
            failures += 1
            continue
        ctx = out.get("ctx") or {}
        if i == 0:
            first_ctx = ctx
        text = out.get("text", "")
        missing = [n for n in needles if n not in text]
        if missing:
            print(f"  FAIL {question!r}: missing {missing}")
            failures += 1
        else:
            print(f"  ok   {question[:60]}")

    # a follow-up must switch the slot, not restart the conversation
    try:
        out = ask(base, "and Swiggy?", first_ctx)
        ok = "Swiggy paid" in out.get("text", "")
        print(f"  {'ok  ' if ok else 'FAIL'} follow-up 'and Swiggy?'")
        failures += 0 if ok else 1
    except Exception as exc:
        print(f"  FAIL follow-up: {exc}")
        failures += 1

    print("all good" if not failures else f"{failures} failure(s)")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
