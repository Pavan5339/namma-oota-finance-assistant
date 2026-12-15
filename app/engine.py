"""Glue: question in, rendered answer out, with the thread kept for follow-ups."""
from __future__ import annotations

from . import metrics, nlu, util
from .data import Data, get_data


def _render_table(table) -> str:
    headers, rows = table
    return util.aligned_table(rows, headers)


def to_text(ans: metrics.Answer) -> str:
    parts = [ans.headline]
    if ans.body:
        parts.append("")
        parts.extend(ans.body)
    if ans.table:
        parts.append("")
        parts.append("```")
        parts.append(_render_table(ans.table))
        parts.append("```")
    if ans.notes:
        parts.append("")
        parts.extend(f"· {n}" for n in ans.notes)
    if ans.sources:
        parts.append("")
        parts.append("How I got this:")
        parts.extend(f"  - {s}" for s in ans.sources)
    return "\n".join(parts).strip()


def to_struct(ans: metrics.Answer) -> dict:
    return {
        "headline": ans.headline,
        "body": ans.body,
        "table": None if not ans.table else {"headers": ans.table[0], "rows": ans.table[1]},
        "notes": ans.notes,
        "sources": ans.sources,
        "suggestions": ans.suggestions,
    }


class Engine:
    def __init__(self, data: Data | None = None):
        self.data = data or get_data()
        self.sessions: dict[str, dict] = {}

    def session(self, sid: str) -> dict:
        return self.sessions.setdefault(sid, {})

    def ask(self, text: str, session: dict | None = None) -> dict:
        session = session if session is not None else {}
        text = (text or "").strip()
        if not text:
            ans = metrics.help_answer(self.data, {})
            return {"answer": to_struct(ans), "text": to_text(ans), "query": {"intent": "help"}}

        q = nlu.llm_parse(text, self.data) or nlu.parse(text, self.data, session.get("ctx"))

        if q.get("intent") == "explain":
            last = session.get("last")
            if last:
                why = last.get("why") or ""
                notes = last.get("notes") or []
                headline = "Why the numbers look like that:"
                body = [why] if why else []
                body.extend(f"· {n}" for n in notes)
                struct = {"headline": headline, "body": body, "table": None, "notes": [], "sources": last.get("sources", []), "suggestions": []}
                return {"answer": struct, "text": to_text(metrics.Answer(**{**struct, "body": body})),
                        "query": q}

        ans = metrics.compute(self.data, q)
        session["ctx"] = {k: v for k, v in q.items() if k not in ("raw",)}
        session["last"] = {"why": ans.why, "notes": ans.notes, "sources": ans.sources}
        out = {"answer": to_struct(ans), "text": to_text(ans), "query": {k: v for k, v in q.items() if k != "raw"}}
        return out

    # convenience for tests and the CLI
    def text(self, question: str) -> str:
        return self.ask(question, {})["text"]


_ENGINE: Engine | None = None


def get_engine() -> Engine:
    global _ENGINE
    if _ENGINE is None:
        _ENGINE = Engine()
    return _ENGINE
