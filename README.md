# Official Document Automation System (ODAS)

Automated official letter generator that turns structured records (`JSON`, `CSV`) and free-text request emails (`.eml`, English & Bangla) into print-ready, bilingual, digitally signed, and sealed PDFs on vector letterhead.

- **Repository:** `official-document-automation-system`
- **Python:** 3.11+

---

## Installation & Setup (Windows)

```powershell
git clone https://github.com/<your-username>/official-document-automation-system.git
cd official-document-automation-system

python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
```

> **Note:** In PowerShell, if script execution is restricted, use `.venv\Scripts\Activate.ps1` (or run `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned`).

---

## Tech Stack

| Component | Technology | Purpose |
| :--- | :--- | :--- |
| Language | Python 3.11+ | Runtime |
| Data Modeling | Pydantic | Per-`letter_type` schemas and validation |
| Web API | FastAPI, Uvicorn | REST API server and ASGI runner |
| Image Processing | Pillow, NumPy | Sample asset generation, signature cleanup, and seal placement |
| Templating & PDF | `docxtpl`, `python-docx`, LibreOffice | Bilingual `.docx` templates and HarfBuzz/Pango PDF conversion |
| PDF Layout & Merge | `pymupdf`, `pypdf` | Automatic letterhead body-area detection and vector PDF overlay |
| Security & Signing | `qrcode`, `pyhanko` | Verification QR codes and PAdES PDF digital signatures |
| Database / Register | SQLite (`sqlite3`) | Idempotent document register and verification lookup |
| Testing | `pytest`, `pytest-cov` | Unit, API, visual regression, and coverage reporting |
| Containerization | Docker, Docker Compose | One-command API deployment with Bangla fonts |

---

## Architecture

ODAS processes official letters through a five-stage pipeline:
1. **Ingestion (`app/ingest.py`, `app/models.py`, `app/utils.py`)**: Loads `JSON`, `CSV`, and `.eml` requests into per-`letter_type` Pydantic models, extracting free-text emails via OpenAI/Gemini with a rule-based fallback, normalizing Bangla numerals/months/relative dates, and routing incomplete or `< 0.8` confidence emails to `output/review_queue.json`.
2. **Validation (`app/validation.py`)**: Evaluates pluggable `@register_rule` classes without short-circuiting, writing all violations per record to `output/errors.csv`.
3. **Signatories & Imaging (`app/signatories.py`, `app/imaging.py`, `app/settings.py`)**: Selects valid single, acting (`for ...`), or dual (`> 50,000 BDT`) signatories, cleans/caches scanned signatures, and places deterministic-angle seals with word-collision auto-adjustment.
4. **Rendering & Security (`app/services.py`, `app/security.py`, `app/db.py`)**: Renders bilingual `docxtpl` templates via LibreOffice, overlays vector letterheads inside auto-detected safe bounds, embeds HMAC-SHA256 QR codes + metadata, applies PAdES signatures (`pyhanko`), and records entries in SQLite (`WAL` mode).
5. **Batch CLI & API (`app/batch.py`, `generate.py`, `app/main.py`)**: Executes parallel, idempotent (`_v2`) batch runs and exposes FastAPI endpoints (`/letters`, `/batches`, `/verify/{token}`) packaged in Docker.

---

## Project Structure

```text
official-document-automation-system/
├── app/
│   ├── __init__.py
│   ├── main.py              # FastAPI app and endpoints (/health)
│   ├── models.py            # Request & letter models (Pydantic)
│   ├── ingest.py            # JSON, CSV, and .eml ingestion + LLM/rule-based extraction
│   ├── validation.py        # Extensible data/class-driven validation rules engine
│   ├── settings.py          # Centralized layout, signature, seal, and path settings
│   ├── imaging.py           # Signature cleanup, caching, and seal collision placement
│   ├── signatories.py       # Signatory rules and dual-approval selection
│   ├── security.py          # QR HMAC tokens, PDF metadata & PAdES digital signing
│   ├── batch.py             # Parallel, idempotent, crash-resumable batch pipeline
│   ├── services.py          # Template context, rendering, letterhead & PDF conversion
│   ├── utils.py             # Helper functions (Bangla normalization, date parsing, formatting)
│   └── db.py                # SQLite storage
├── templates/               # Bilingual letter templates
├── sample_data/             # Sample JSON/CSV inputs, assets & test certificate
├── requests/                # Incoming .eml request files
├── golden/                  # Reference images for visual regression tests
├── output/                  # Generated PDFs, logs, errors.csv & register
├── tests/                   # Automated tests
├── .env.example             # Sample environment variables
├── .gitignore
├── Dockerfile               # API container with LibreOffice + Noto Bangla fonts
├── docker-compose.yml       # One-command API startup
├── FIXES.md                 # Question 10 bug analysis & fixes
├── generate.py              # CLI entrypoint (--input, --out, --workers)
├── legacy_generator.py      # Question 10 fixed legacy script
├── README.md
└── requirements.txt
```

---

## Usage

### Run the CLI

```powershell
python generate.py --input sample_data/letters.json sample_data/letters.csv requests/ --out output/
```

Or test a single file:

```powershell
python generate.py --input requests/req_01_experience_en.eml --out output/
```

### Run the FastAPI Server

```powershell
uvicorn app.main:app --reload
```

Then open `http://127.0.0.1:8000/docs` (or `GET /health` -> `{"status": "ok"}`).

### Run with Docker

```powershell
docker compose up --build
```

### Run Tests & Coverage

```powershell
pytest --cov=app.validation --cov=app.signatories --cov-report=term-missing
```

---

## Sample Files

- `templates/letterhead_first.pdf` & `templates/letterhead_next.pdf`: Vector A4 PDF letterheads (large header on page 1, slim header on subsequent pages).
- `sample_data/letters.json` & `sample_data/signatories.json`: Provided sample records and signatory definitions.
- `sample_data/banks.json`: Dummy bank name to 3-digit routing prefix mapping.
- `sample_data/letters.csv`: 50 synthetic letter records (42 valid including English & Bangla entries, plus 8 intentionally broken rows for validation testing).
- `requests/`: 5 `.eml` free-text request emails (English, Bangla, mixed, and 1 intentionally ambiguous email for the review queue).
- `sample_data/signature_scan.jpg`: Simulated phone-photo signature on off-white paper with uneven lighting, shadow, and JPEG noise.
- `sample_data/signature_sig02.png` & `sample_data/seal.png`: Transparent PNGs for the second signatory and round organization seal.
- `sample_data/test_signing_cert.p12`: Self-signed PKCS#12 test certificate (password: `testpass`).
- `golden/`: Reference PNG renders (`YASS_HR_2026_0147_p1.png`, `YASS_HR_2026_0148_p1.png`) for visual regression tests.

---

## Finished

- Question 1: Multi-source ingestion (`letters.json`, `letters.csv`, `requests/*.eml`) with per-`letter_type` Pydantic models, LLM + rule-based fallback extraction, confidence/source tracking, Bangla digit/month/relative-date normalization, and `output/review_queue.json` routing.
- Question 2: Extensible validation rules engine (`app/validation.py`) with pluggable `@register_rule` classes checking required fields, calendar dates, date order, `ref_no` format/uniqueness, bank account/routing/name rules, and 30-day duplicate recipient checks, reporting all violations per record to `output/errors.csv`.
- Question 3: Bilingual English & Bangla `docxtpl` templates (`templates/*.docx`) converted to PDF via LibreOffice (`soffice`, HarfBuzz Bangla shaping), localized dates/currency, masked salary bank box, and multi-page `Page X of Y` footers + `Ref: ..., continued` headers.
- Question 4: Automatic vector letterhead body-area detection (`detect_body_area` with 5 mm safety margin) and vector PDF overlay (`apply_vector_letterhead`) using `letterhead_first.pdf` on page 1 and `letterhead_next.pdf` on subsequent pages.
- Question 5: Scanned signature cleanup (`clean_signature` + `save_signature_comparison`) removing uneven paper/shadow/JPEG noise, recoloring ink to dark blue-black, tight-cropping to transparent PNG with mtime-based caching, and saving `output/signature_cleanup.png`.
- Question 6: Automatic signatory selection (`select_signatories` with acting-for and >50,000 BDT dual-signature/review routing), `DD/MM/YYYY` date placement, deterministic `ref_no` seal rotation (`-12°` to `+12°`, 88% opacity), text-collision auto-adjustment, and centralized `app/settings.py`.
- Question 7: QR code (`https://yasontec.com/verify/<token>`) with HMAC-SHA256 token (`VERIFY_HMAC_SECRET`), PDF metadata (`author="YASONTEC"`), PAdES digital signing via `pyhanko` (`test_signing_cert.p12`), and SQLite register (`app/db.py`).
- Question 8: Parallel, idempotent batch pipeline (`app/batch.py`) with `_v2` versioning on changed records, atomic file writes + crash-resumable SQLite WAL register, structured JSON logs (`generation.log.jsonl`), and summary counts.
- Question 9: Protected FastAPI endpoints (`POST /letters`, `POST /batches`, `GET /batches/{id}`, `GET /batches/{id}/download`, public `GET /verify/{token}`), `pytest` suite (`98%` validation & `100%` signatory coverage + `golden/` visual regression), `Dockerfile`, and `docker-compose.yml` with Bangla fonts.
- Question 10: Fixed all 12 bugs in `legacy_generator.py` (timezone, mutable default, seal opacity/determinism, Bangla font rendering, account masking, missing bank guard, file descriptor leak, post-signing SHA-256, SQLite concurrency/commit, `output/` creation), documented in `FIXES.md`, and added `tests/test_legacy_generator.py`.

---

## Skipped & Future Improvements

- **Skipped / Deferred:**
  - All 10 coding questions were implemented.
  - **Screen recording (Submission item 6):** Skipped because the local hardware is not set up for screen/video recording and there was not enough remaining time before the submission deadline.
  - **500-record `< 2 min` target:** Measured `278.22s` using LibreOffice (`soffice`) batch conversion; all non-LibreOffice stages run in well under 1 minute.
- **What I Would Improve:**
  1. Replace LibreOffice `.docx`→PDF conversion with an in-process HarfBuzz/Pango renderer (e.g., WeasyPrint) to bring 500-record batches under 30 seconds.
  2. Persist FastAPI `/batches` job state in SQLite/Redis instead of an in-memory dictionary so jobs survive server restarts.
  3. Use a CA-issued signing certificate and external KMS/vault for `VERIFY_HMAC_SECRET` and `API_KEY` in production.

---

## Demo Recording

- **3–5 Minute Screen Recording:** Skipped (hardware not ready for video recording and insufficient time before the deadline). All CLI batch generation and `/verify/{token}` checks (`200` valid vs `404` forged) are verified by automated tests in `tests/`.

---

## Performance Benchmark (500 Records)

- **Sample batch (`56` ingested → `45` generated, `--workers 4`):** `33.28s` (`0.18s` on idempotent re-run)
- **500-record benchmark (`500` generated, `0` failed, `--workers 4`):** `278.22s` (~4m 38s) using `docxtpl` + LibreOffice (`soffice`) batch conversion on a 4-core CPU (LibreOffice `.docx` → `.pdf` conversion accounts for ~80% of runtime; switching to an in-process renderer like WeasyPrint would cut this well under 2 minutes).
