"""Vercel entry point.

Vercel's Python runtime looks for a WSGI callable named `app` in a file under
/api. The same WSGI app serves locally through `python3 -m app.server`.
"""
from __future__ import annotations

import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from app.server import app  # noqa: E402,F401
