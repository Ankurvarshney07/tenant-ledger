# AI Usage

## Tools Used
- Antigravity coding assistant (Claude Sonnet / Gemini models)

## Key Prompts
1. "Read `tenant-ledger-challenge.html`, brainstorm a scalable architecture, and implement the backend."
2. "Audit the implementation against all challenge constraints, fix bugs, and make it scalable."

## What Was Corrected / Refined
- **True partial-success bulk ingest**: Initial draft used `list[TransactionIn]` in `BulkIngestRequest`, which caused FastAPI/Pydantic to reject the whole batch with 422 on a single bad row. Changed to `list[dict]` with per-row `TransactionIn.model_validate()` + SQLite `SAVEPOINT` so valid rows succeed while bad rows return per-row errors.
- **Zero-float financial arithmetic**: Replaced `CAST(amount AS REAL)` aggregations with exact `Decimal` summation and materialized `balance_snapshots` + `monthly_summaries` caches with automatic invalidation on backdated entries.
- **Firm bootstrap flow**: `POST /v1/firms` originally returned no API key, making `POST /v1/firms/{id}/api-keys` unreachable via HTTP. Updated firm creation to atomically issue a bootstrap `ADMIN` key.
- **Python 3.8 + zero-ORM compatibility**: Removed unused SQLAlchemy dependency when targeting built-in `sqlite3` WAL mode and added `from __future__ import annotations`.
- **Concurrency & docs compliance**: Added `IntegrityError` race handling + multi-threaded tests and trimmed `README.md` (<=5 lines) and `NOTES.md` (<=10 lines) to match challenge rules.

## What Was Rejected
- Storing reversal amounts with unsigned values requiring read-time branching (kept signed storage so `SUM` and snapshots stay uniform).
- Introducing a heavy ORM or external broker for a 1-hour service when raw parameterized SQL + snapshots keeps latency and complexity low.
