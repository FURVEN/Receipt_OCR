# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this repository is

**AI Receipt-to-Voucher Automation** — a service that turns receipt/tax-invoice OCR text into structured fields → account recommendation → amount validation → voucher draft → Excel closing file. Target: a cloud Private Beta for a small set of invited users; also a portfolio project (RPA developer → AI Automation engineer).

**Current state: design-only.** There is no application code yet — only the design package in `docs/` plus `AGENTS.md`. Implementation is ticket-driven and has a fixed order. Before writing any code, read the documents below.

## Document precedence (critical)

When documents conflict, higher wins:

1. `AGENTS.md` — working rules, Do Not Do list, Definition of Done
2. `docs/FINAL_HANDOVER.md` — **the final consolidated spec**: resolved conflicts, final ticket list (Phase 0 `T0–T9`, Phase 1 `B1–B12`), folder structure, tech choices, first Codex prompt (§8)
3. `docs/FINAL_DESIGN_REVIEW.md` — last pre-implementation review; records which proposed expansions were rejected
4. `docs/ROADMAP.md` — phase definitions and local-MVP → beta pivot rationale
5. `docs/IMPLEMENTATION_TICKETS_PHASE1.md` (Phase 1 ticket detail) / `docs/IMPLEMENTATION_TICKETS.md` (Phase 0 ticket detail)
6. `docs/SAMPLE_DATA_SPEC.md` — **single source of truth for sample data and expected values**; copy its JSON verbatim into `samples/sample_ocr_texts.json`
7. `docs/TEST_CASES.md` — Phase 0 test definitions (43 tests, by name)

The v1 docs (`PROJECT_BRIEF.md`, `REQUIREMENTS.md`, `ARCHITECTURE.md`, `DATA_MODEL.md`, `API_SPEC.md`, `FOLDER_STRUCTURE.md`, `TEST_PLAN.md`) are background only — their account rules, folder layout, and "no DB/no login" constraints are superseded.

## Commands (once code exists, per tickets)

```bash
pip install -r requirements.txt
alembic upgrade head              # Phase 1 onward (B1+)
python run.py                     # serve at http://127.0.0.1:8000, no .env/API key required
pytest                            # full suite; must pass with zero network access
pytest tests/test_mock_extractor.py -q          # single file
pytest tests/test_api.py::test_health -q       # single test
python scripts/create_admin.py <email> <pw>    # Phase 1: bootstrap admin
docker build -t receipt-beta .    # Phase 1 deploy (B11)
```

Every ticket has its own `Test command`; run it and pass before moving to the next ticket.

## Architecture (big picture)

**Analysis pipeline** (pure Python, unchanged from Phase 0 through Phase 1):

```
raw OCR text → MockExtractor → AccountRecommender → AmountValidator
             → VoucherGenerator → ExcelExporter
   (orchestrated only by app/services/analyzer.py — routes call analyze(), never the parts)
```

- `app/services/` must never import `fastapi`/`starlette` — services are testable without HTTP.
- `app/models.py` (pipeline Pydantic models) is kept separate from `app/db_models.py` (SQLModel tables: `User`, `AnalysisJob`). Pipeline results are stored as one `result_json` column (a serialized `VoucherAnalysisResult`), not split per stage.
- **MockExtractor (regex/keyword) is the only extractor in Phase 0–1.** Real OCR/LLM is Phase 2, swapped in behind the extractor interface. Do not add LLM client code or stubs now.
- **Phase boundary**: T0–T9 is local-only (no DB/auth/storage). B1 introduces SQLModel + Alembic (SQLite locally, Supabase Postgres in prod), B2 self-managed session auth (bcrypt + signed cookie + invite code — deliberately not Supabase Auth), B4 `StorageBackend` (LocalStorage dev / S3-compatible prod via boto3), B11 Docker + Cloud Run.
- **Jobs run synchronously** in the request (no queue/worker). `AnalysisJob.status` reserves 4 values but Phase 1 only writes `completed`/`failed`.
- UI is Jinja2 server-rendered forms with **zero JavaScript** (sample loading uses `?sample={id}` query params). Single web route scheme — no parallel JSON API layer.

## Non-negotiable invariants

- All amounts are `int` (KRW); extraction failures are `None` + `missing_fields`, never exceptions — the server must survive any input.
- User data isolation: every job query filters by `user_id` (admin excepted); another user's resource returns **404**, not 403.
- Files go through `StorageBackend` only — no public/presigned URLs; downloads are permission-checked app streaming. User filenames never appear in storage keys.
- Never log `raw_text` or extraction output (receipts are PII) — job id and metadata only.
- All file I/O specifies `encoding="utf-8"` (Windows cp949 trap); float comparisons in tests use `pytest.approx`.
- Scope discipline: each ticket has a `Do not do` section; `AGENTS.md` lists global bans (no React/HTMX/CDN, no async queue, no email verification/OAuth/JWT, no Kubernetes/CI/CD, no real OCR/ERP before their phase). Do not implement ahead of the current ticket.

## Environment note

Windows 11 / PowerShell 5.1. The plan documents use `&&` in some test commands — in PowerShell run commands separately or via `cmd /c`.
