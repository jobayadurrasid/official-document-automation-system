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
├── generate.py              # CLI entrypoint (--input, --out, --workers)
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

---

## Performance Benchmark (500 Records)

- **Sample batch (`56` ingested → `45` generated, `--workers 4`):** `33.28s` (`0.18s` on idempotent re-run)
- **500-record benchmark (`500` generated, `0` failed, `--workers 4`):** `278.22s` (~4m 38s) using `docxtpl` + LibreOffice (`soffice`) batch conversion on a 4-core CPU (LibreOffice `.docx` → `.pdf` conversion accounts for ~80% of runtime; switching to an in-process renderer like WeasyPrint would cut this well under 2 minutes).
