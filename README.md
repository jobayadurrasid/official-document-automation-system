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

---

## Project Structure

```text
official-document-automation-system/
├── app/
│   ├── __init__.py
│   ├── main.py              # FastAPI app and endpoints (/health)
│   ├── models.py            # Request & letter models (Pydantic)
│   ├── services.py          # Template context, rendering, PDF generation & signing
│   ├── utils.py             # Helper functions (formatting, normalization, file names)
│   └── db.py                # SQLite storage
├── templates/               # Bilingual letter templates
├── sample_data/             # Sample JSON/CSV inputs, assets & test certificate
├── requests/                # Incoming .eml request files
├── golden/                  # Reference images for visual regression tests
├── output/                  # Generated PDFs, logs, errors.csv & register
├── tests/                   # Automated tests
├── .gitignore
├── README.md
└── requirements.txt
```

---

## Usage

### Run the FastAPI Server

```powershell
uvicorn app.main:app --reload
```

Then open `http://127.0.0.1:8000/docs` (or `GET /health` -> `{"status": "ok"}`).

---
