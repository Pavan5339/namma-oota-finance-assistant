"""Zero-dependency HTTP service: web chat, JSON API and a Telegram webhook.

Runs anywhere Python 3.9+ runs:

    python3 -m app.server --port 8000          # local
    vercel deploy                              # api/index.py wraps the same WSGI app

The server holds no conversation state. The web client sends its context back
with every message, so a stateless host (serverless) gives the same follow-up
behaviour as a long-running process. The Telegram webhook keeps a small
per-chat cache in memory, which is the one exception and is documented.
"""
from __future__ import annotations

import json
import os
import sys
import urllib.parse
import urllib.request
from pathlib import Path

from .engine import get_engine

ROOT = Path(__file__).resolve().parents[1]
INDEX = ROOT / "public" / "index.html"

SUGGESTIONS = [
    "How much did Zomato pay us in October, and does it match our sales?",
    "Which vendors haven't we paid, and how much do we owe them?",
    "Which outlet did best last month?",
    "Compare Zomato payouts to sales for each outlet in October. Which gap is biggest?",
    "Which vendors are overdue, and what happens to cash if we pay them all this week?",
    "Did all the cash reach the bank?",
    "Reconcile everything",
    "What is wrong with the data?",
]

_TG_CTX: dict[str, dict] = {}


def _json_response(start_response, payload, status="200 OK"):
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    start_response(status, [("Content-Type", "application/json; charset=utf-8"),
                            ("Content-Length", str(len(body))),
                            ("Access-Control-Allow-Origin", "*")])
    return [body]


def _html_response(start_response, html: str, status="200 OK"):
    body = html.encode("utf-8")
    start_response(status, [("Content-Type", "text/html; charset=utf-8"),
                            ("Content-Length", str(len(body)))])
    return [body]


def _read_body(environ) -> bytes:
    try:
        length = int(environ.get("CONTENT_LENGTH") or 0)
    except ValueError:
        length = 0
    return environ["wsgi.input"].read(length) if length else b""


def ask(message: str, ctx: dict | None) -> dict:
    engine = get_engine()
    session = {"ctx": ctx} if ctx else {}
    out = engine.ask(message, session)
    return {"answer": out["answer"], "ctx": session.get("ctx", {}), "text": out["text"]}


def _telegram_send(token: str, chat_id, text: str) -> None:
    data = urllib.parse.urlencode({"chat_id": chat_id, "text": text[:4000]}).encode()
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    try:
        with urllib.request.urlopen(urllib.request.Request(url, data=data), timeout=10) as r:
            r.read()
    except Exception as exc:  # pragma: no cover - network path
        print("telegram send failed:", exc, file=sys.stderr)


def handle_telegram(update: dict, token: str | None) -> dict:
    msg = update.get("message") or update.get("edited_message") or {}
    text = (msg.get("text") or "").strip()
    chat_id = (msg.get("chat") or {}).get("id")
    if not text or chat_id is None:
        return {"ok": True, "skipped": True}
    key = str(chat_id)
    session = {"ctx": _TG_CTX.get(key, {})}
    out = get_engine().ask(text, session)
    _TG_CTX[key] = session.get("ctx", {})
    if token:
        _telegram_send(token, chat_id, out["text"])
    return {"ok": True, "reply": out["text"]}


def app(environ, start_response):
    path = environ.get("PATH_INFO", "/").rstrip("/") or "/"
    # Hosted runtimes rewrite /api/ask and /health onto this one function and may
    # hand us the rewritten path, so route on the suffix as well as the exact path.
    telegram_token_from_path = None
    if path.endswith("/ask"):
        path = "/api/ask"
    elif path.endswith("/health"):
        path = "/health"
    elif "/telegram" in path:
        # /telegram, or /telegram/<bot token> for hosts where setting an env var
        # is not possible; the token is then part of the secret webhook URL.
        tail = path.split("/telegram", 1)[1].strip("/")
        telegram_token_from_path = tail or None
        path = "/telegram"
    method = environ.get("REQUEST_METHOD", "GET").upper()

    if path == "/" and method == "GET":
        if INDEX.exists():
            return _html_response(start_response, INDEX.read_text(encoding="utf-8"))
        return _json_response(start_response, {"error": "index.html missing"}, "500 Internal Server Error")

    if path == "/health":
        engine = get_engine()
        return _json_response(start_response, {
            "ok": True,
            "sales_rows": len(engine.data.daily_sales),
            "payouts": len(engine.data.payouts),
            "period": [engine.data.first_day.isoformat(), engine.data.last_day.isoformat()],
        })

    if path == "/api/questions" and method == "GET":
        return _json_response(start_response, {"questions": SUGGESTIONS})

    if path == "/api/ask" and method == "POST":
        try:
            payload = json.loads(_read_body(environ) or b"{}")
        except json.JSONDecodeError:
            return _json_response(start_response, {"error": "bad json"}, "400 Bad Request")
        message = (payload.get("message") or "").strip()
        if not message:
            return _json_response(start_response, {"error": "message required"}, "400 Bad Request")
        return _json_response(start_response, ask(message, payload.get("ctx") or {}))

    if path.startswith("/telegram") and method == "POST":
        try:
            update = json.loads(_read_body(environ) or b"{}")
        except json.JSONDecodeError:
            return _json_response(start_response, {"ok": False}, "400 Bad Request")
        token = os.environ.get("TELEGRAM_BOT_TOKEN") or telegram_token_from_path
        secret = os.environ.get("TELEGRAM_WEBHOOK_SECRET")
        if secret:
            got = environ.get("HTTP_X_TELEGRAM_BOT_API_SECRET_TOKEN", "")
            if got != secret:
                return _json_response(start_response, {"ok": False}, "403 Forbidden")
        return _json_response(start_response, handle_telegram(update, token))

    if method == "OPTIONS":
        return _json_response(start_response, {"ok": True})

    return _json_response(start_response, {"error": "not found", "path": path}, "404 Not Found")


def set_webhook(base_url: str, token: str | None = None) -> dict:
    token = token or os.environ.get("TELEGRAM_BOT_TOKEN")
    if not token:
        return {"ok": False, "error": "no TELEGRAM_BOT_TOKEN set"}
    payload = {"url": base_url.rstrip("/") + "/telegram"}
    secret = os.environ.get("TELEGRAM_WEBHOOK_SECRET")
    if secret:
        payload["secret_token"] = secret
    req = urllib.request.Request(f"https://api.telegram.org/bot{token}/setWebhook",
                                 data=json.dumps(payload).encode(),
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=15) as r:
        return json.load(r)


def poll_forever(token: str | None = None) -> None:  # pragma: no cover - local dev helper
    """Long-poll Telegram instead of a webhook, for running the bot on a laptop."""
    import time
    token = token or os.environ.get("TELEGRAM_BOT_TOKEN")
    if not token:
        raise SystemExit("set TELEGRAM_BOT_TOKEN to run the bot")
    offset = None
    print("polling Telegram; Ctrl-C to stop")
    while True:
        params = {"timeout": 30}
        if offset:
            params["offset"] = offset
        url = f"https://api.telegram.org/bot{token}/getUpdates?" + urllib.parse.urlencode(params)
        try:
            with urllib.request.urlopen(url, timeout=40) as r:
                body = json.load(r)
        except Exception as exc:
            print("poll error:", exc, file=sys.stderr)
            time.sleep(3)
            continue
        for update in body.get("result", []):
            offset = update["update_id"] + 1
            handle_telegram(update, token)


def main(argv=None):
    import argparse
    from wsgiref.simple_server import make_server

    parser = argparse.ArgumentParser(description="Namma Oota finance assistant")
    parser.add_argument("--port", type=int, default=int(os.environ.get("PORT", 8000)))
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument("--telegram-poll", action="store_true", help="run the Telegram bot by long polling")
    parser.add_argument("--set-webhook", metavar="BASE_URL", help="point the Telegram bot at this deployment")
    args = parser.parse_args(argv)

    if args.telegram_poll:
        poll_forever()
        return
    if args.set_webhook:
        print(json.dumps(set_webhook(args.set_webhook), indent=2))
        return

    engine = get_engine()
    print(f"loaded {len(engine.data.daily_sales):,} sales rows, {len(engine.data.payouts)} settlements, "
          f"{engine.data.first_day} to {engine.data.last_day}")
    print(f"serving on http://localhost:{args.port}")
    with make_server(args.host, args.port, app) as httpd:
        httpd.serve_forever()


if __name__ == "__main__":
    main()
