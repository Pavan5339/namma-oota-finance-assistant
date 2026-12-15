"""Small formatting helpers shared by the metric layer and the chat renderer.

Indian digit grouping is used throughout because the customer is a Bengaluru
restaurant chain; 2300066.65 reads as 23,00,066.65.
"""
from __future__ import annotations

import datetime as dt


def _group(int_part: str) -> str:
    if len(int_part) <= 3:
        return int_part
    head, tail = int_part[:-3], int_part[-3:]
    parts = []
    while len(head) > 2:
        parts.insert(0, head[-2:])
        head = head[:-2]
    if head:
        parts.insert(0, head)
    return ",".join(parts + [tail])


def num(x: float, dec: int = 0) -> str:
    """Indian-grouped number, no currency symbol."""
    if x is None:
        return "-"
    neg = x < 0
    q = f"{abs(x):.{dec}f}"
    if "." in q:
        int_part, frac = q.split(".")
    else:
        int_part, frac = q, ""
    out = _group(int_part)
    if dec:
        out = f"{out}.{frac}"
    return ("-" if neg else "") + out


def inr(x: float, dec: int = 0) -> str:
    """Rupee amount, Indian grouping, minus before the symbol."""
    if x < 0:
        return "-\u20b9" + num(abs(x), dec)
    return "\u20b9" + num(x, dec)


def inr2(x: float) -> str:
    return inr(x, 2)


def money(x: float, dec: int | None = None) -> str:
    """Rupees, with paise only when the amount actually has them.

    The customer reconciles to the paisa, so a figure that has paise must show
    them; a figure that is a whole rupee reads better without.
    """
    if x is None:
        return "-"
    if dec is not None:
        return inr(x, dec)
    if abs(round(x, 2) - round(x)) > 0.004:
        return inr(x, 2)
    return inr(x, 0)


def short_inr(x: float) -> str:
    """Compact form for headlines: 1.92 Cr, 18.6 L, 42,000."""
    a = abs(x)
    sign = "-" if x < 0 else ""
    if a >= 1e7:
        return f"{sign}\u20b9{a / 1e7:.2f} Cr"
    if a >= 1e5:
        return f"{sign}\u20b9{a / 1e5:.2f} L"
    return inr(x)


def pct(x: float, dec: int = 1) -> str:
    return f"{x:.{dec}f}%"


def month_label(key: str) -> str:
    """'2026-09' -> 'Sep 2026'."""
    y, m = key.split("-")
    return dt.date(int(y), int(m), 1).strftime("%b %Y")


def day_label(d: dt.date) -> str:
    return d.strftime("%d %b %Y")


def aligned_table(rows: list[list[str]], headers: list[str]) -> str:
    """Monospace-friendly column table used in chat replies."""
    widths = [len(h) for h in headers]
    for r in rows:
        for i, cell in enumerate(r):
            widths[i] = max(widths[i], len(str(cell)))
    lines = []
    lines.append("  ".join(str(h).ljust(widths[i]) for i, h in enumerate(headers)).rstrip())
    lines.append("  ".join("-" * widths[i] for i in range(len(headers))))
    for r in rows:
        lines.append("  ".join(str(c).ljust(widths[i]) for i, c in enumerate(r)).rstrip())
    return "\n".join(lines)
