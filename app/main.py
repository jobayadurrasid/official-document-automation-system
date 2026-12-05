"""FastAPI application and endpoints for ODAS."""

from __future__ import annotations

import io
import os
import uuid
import zipfile
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from fastapi import (
    BackgroundTasks,
    Depends,
    FastAPI,
    File,
    Header,
    HTTPException,
    Response,
    UploadFile,
    status,
)
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from pydantic import ValidationError

from app import settings
from app.batch import run_batch
from app.db import get_by_token, insert_register_entry
from app.ingest import load_csv_records
from app.models import LETTER_RECORD_ADAPTER
from app.services import generate_signed_letter
from app.signatories import load_signatories, select_signatories
from app.validation import ValidationEngine

load_dotenv()

app = FastAPI(
    title="Official Document Automation System (ODAS)",
    description="Automated official letter generator.",
    version="0.2.0",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# In-memory job tracker for background CSV batches
BATCH_JOBS: dict[str, dict[str, Any]] = {}


def require_api_key(x_api_key: str | None = Header(default=None, alias="X-API-Key")) -> str:
    """Validate X-API-Key header against API_KEY environment variable."""
    expected = os.getenv("API_KEY", "dev-api-key")
    if not x_api_key or x_api_key != expected:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or missing X-API-Key header",
        )
    return x_api_key


@app.get("/health")
def health_check() -> dict[str, str]:
    """Return service health status."""
    return {"status": "ok"}


@app.post("/letters", dependencies=[Depends(require_api_key)])
def create_letter(payload: dict[str, Any]) -> Response:
    """Validate one letter record, generate a signed PDF, and return it."""
    try:
        record = LETTER_RECORD_ADAPTER.validate_python(payload)
    except ValidationError as exc:
        raise HTTPException(status_code=422, detail=exc.errors()) from exc

    engine = ValidationEngine.from_banks_file(settings.BANKS_PATH)
    errors = engine.validate_record(record)
    if errors:
        raise HTTPException(
            status_code=422,
            detail=[err.model_dump() for err in errors],
        )

    signatories = load_signatories(settings.SIGNATORIES_PATH)
    selection = select_signatories(record, signatories)
    if selection is None:
        raise HTTPException(
            status_code=422,
            detail=[
                {
                    "ref_no": record.ref_no,
                    "field": "signatory_id",
                    "rule": "signatory_selection",
                    "problem": "No valid signatory or dual-signature pair available",
                }
            ],
        )

    pdf_bytes, _, token, sha256 = generate_signed_letter(
        record, signatory_selection=selection
    )
    file_name = f"{record.ref_no.replace('/', '_')}.pdf"
    sig_names = selection.primary.name
    if selection.approver is not None:
        sig_names = f"{sig_names}, {selection.approver.name}"

    insert_register_entry(
        ref_no=record.ref_no,
        recipient=record.recipient_name,
        letter_type=record.letter_type,
        language=record.language,
        signatories=sig_names,
        file_name=file_name,
        sha256=sha256,
        token=token,
        db_path=settings.OUTPUT_DIR / "register.db",
    )

    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{file_name}"'},
    )


def _run_csv_batch_job(job_id: str, csv_path: Path, job_dir: Path) -> None:
    job = BATCH_JOBS[job_id]
    job["status"] = "processing"
    try:
        records = load_csv_records(csv_path)
        job["total"] = len(records)

        engine = ValidationEngine.from_banks_file(settings.BANKS_PATH)
        valid_records, errors = engine.validate_batch(
            records,
            errors_csv_path=job_dir / "errors.csv",
        )
        job["errors"] = [e.model_dump() for e in errors]

        summary = run_batch(
            valid_records,
            [],
            out_dir=job_dir,
            workers=2,
        )
        job["generated"] = summary.generated
        job["skipped"] = summary.skipped
        job["sent_to_review"] = summary.sent_to_review
        job["failed"] = summary.failed
        job["duration_seconds"] = summary.duration_seconds
        job["status"] = "completed"
    except Exception as exc:
        job["status"] = "failed"
        job["error"] = str(exc)


@app.post("/batches", dependencies=[Depends(require_api_key)])
async def create_batch(
    background_tasks: BackgroundTasks,
    file: UploadFile = File(...),
) -> dict[str, str]:
    """Upload a CSV file and start background batch letter generation."""
    job_id = uuid.uuid4().hex[:12]
    job_dir = settings.OUTPUT_DIR / "batches" / job_id
    job_dir.mkdir(parents=True, exist_ok=True)
    csv_path = job_dir / (file.filename or "batch.csv")
    csv_path.write_bytes(await file.read())

    BATCH_JOBS[job_id] = {
        "job_id": job_id,
        "status": "queued",
        "total": 0,
        "generated": 0,
        "skipped": 0,
        "sent_to_review": 0,
        "failed": 0,
        "errors": [],
        "job_dir": str(job_dir),
    }
    background_tasks.add_task(_run_csv_batch_job, job_id, csv_path, job_dir)
    return {"job_id": job_id, "status": "queued"}


@app.get("/batches/{job_id}", dependencies=[Depends(require_api_key)])
def get_batch_status(job_id: str) -> dict[str, Any]:
    """Return progress and validation errors for a batch job."""
    job = BATCH_JOBS.get(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Batch job not found")
    return {k: v for k, v in job.items() if k != "job_dir"}


@app.get("/batches/{job_id}/download", dependencies=[Depends(require_api_key)])
def download_batch_zip(job_id: str) -> StreamingResponse:
    """Download all generated PDFs from a completed batch job as a ZIP archive."""
    job = BATCH_JOBS.get(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Batch job not found")
    if job["status"] in ("queued", "processing"):
        raise HTTPException(status_code=409, detail="Batch job still in progress")

    job_dir = Path(job["job_dir"])
    pdfs = sorted(job_dir.glob("*.pdf"))
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for pdf_path in pdfs:
            zf.write(pdf_path, arcname=pdf_path.name)
    buf.seek(0)

    return StreamingResponse(
        buf,
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="batch_{job_id}.zip"'},
    )


@app.get("/verify/{token}")
def verify_letter(token: str) -> dict[str, Any]:
    """Public verification endpoint: returns register entry or 404 for forged/unknown token."""
    if "/" in token:
        raise HTTPException(status_code=404, detail="Invalid or forged verification token")
    entry = get_by_token(token, db_path=settings.OUTPUT_DIR / "register.db")
    if entry is None:
        raise HTTPException(status_code=404, detail="Invalid or forged verification token")
    return entry
