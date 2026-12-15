# Data

`raw/` holds the 13 tabs of the assignment sheet exactly as exported, one CSV per
tab, converted cell for cell from:

Restaurant chain dummy data Sep-Nov 2026 (view-only Google Sheet shared with the assignment).

Nothing here has been cleaned in the files themselves. Every fix (date formats,
vendor spellings, outlet misspellings, cashier-to-outlet mapping) happens in
`app/data.py` at load time, so the raw export stays auditable and a reviewer can
diff our numbers against the original sheet.
