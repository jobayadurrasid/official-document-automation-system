"""Parallel, idempotent, crash-resumable batch letter generation pipeline."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import tempfile
import time
from concurrent.futures import ProcessPoolExecutor, as_completed
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pymupdf
from pypdf import PdfReader, PdfWriter

from app import settings
from app.db import get_latest_by_ref, init_db, insert_register_entry
from app.imaging import clean_signature, place_seal_with_collision_check
from app.models import LetterRecord, ReviewQueueItem
from app.security import (
    compute_verification_token,
    embed_qr_and_metadata,
    load_pades_signer,
    sign_pdf_pades,
)
from app.services import (
    _count_pdf_pages,
    build_context,
    convert_to_pdf,
    detect_body_area,
    render_document,
)
from app.signatories import SignatorySelection, load_signatories, select_signatories

BD_TZ = timezone(timedelta(hours=6))


@dataclass(frozen=True)
class BatchTask:
    """Single validated, signatory-resolved letter task."""

    record: LetterRecord
    record_hash: str
    version: int
    file_name: str
    selection: SignatorySelection


@dataclass
class BatchSummary:
    """Final counts and timing for a batch run."""

    generated: int = 0
    skipped: int = 0
    sent_to_review: int = 0
    failed: int = 0
    duration_seconds: float = 0.0


def compute_record_hash(record: LetterRecord) -> str:
    """Canonical SHA-256 hash of record data (excluding source path) for idempotency."""
    data = record.model_dump(exclude={"source"})
    canonical = json.dumps(data, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def versioned_filename(ref_no: str, version: int) -> str:
    """Return 'YASS_HR_2026_0147.pdf' for v1, or 'YASS_HR_2026_0147_v2.pdf' for v2+."""
    base = ref_no.replace("/", "_")
    return f"{base}.pdf" if version <= 1 else f"{base}_v{version}.pdf"


def _log_json(log_path: Path, event: str, **fields: Any) -> None:
    entry = {
        "timestamp": datetime.now(BD_TZ).isoformat(timespec="seconds"),
        "event": event,
        **fields,
    }
    log_path.parent.mkdir(parents=True, exist_ok=True)
    with log_path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")


def _process_chunk(
    tasks: list[BatchTask],
    out_dir_str: str,
    margins_mm: dict[str, float] | None,
    bottom_mm: float,
) -> list[dict[str, Any]]:
    """Worker function: batch-convert .docx -> .pdf via one soffice call, then seal/sign."""
    out_dir = Path(out_dir_str)
    soffice = shutil.which("soffice") or shutil.which("libreoffice")
    if not soffice:
        raise RuntimeError("LibreOffice (soffice) is required to convert .docx to PDF")

    results: list[dict[str, Any]] = []
    with tempfile.TemporaryDirectory() as tmp:
        tmp_dir = Path(tmp)
        docx_paths: list[Path] = []
        contexts: list[dict[str, Any]] = []

        for idx, task in enumerate(tasks):
            docx_p = tmp_dir / f"doc_{idx}.docx"
            ctx = build_context(
                task.record,
                is_multipage=False,
                signatory_selection=task.selection,
            )
            render_document(
                task.record,
                ctx,
                out_docx_path=docx_p,
                margins_mm=margins_mm,
                signatory_selection=task.selection,
            )
            docx_paths.append(docx_p)
            contexts.append(ctx)

        profile_dir = tmp_dir / f"lo_prof_{os.getpid()}"
        subprocess.run(
            [
                soffice,
                f"-env:UserInstallation=file://{profile_dir}",
                "--headless",
                "--convert-to",
                "pdf",
                "--outdir",
                str(tmp_dir),
                *[str(p) for p in docx_paths],
            ],
            check=True,
            capture_output=True,
        )

        # Load PAdES signer and letterhead bytes once per worker chunk
        pades_signer = load_pades_signer(settings.CERT_PATH) if settings.CERT_PATH.exists() else None
        lh_first_bytes = settings.LETTERHEAD_FIRST.read_bytes() if settings.LETTERHEAD_FIRST.exists() else None
        lh_next_bytes = settings.LETTERHEAD_NEXT.read_bytes() if settings.LETTERHEAD_NEXT.exists() else None

        for idx, task in enumerate(tasks):
            t0 = time.perf_counter()
            try:
                pdf_p = docx_paths[idx].with_suffix(".pdf")
                pdf_bytes = pdf_p.read_bytes()
                page_count = _count_pdf_pages(pdf_bytes)

                if page_count > 1:
                    ctx_multi = build_context(
                        task.record,
                        is_multipage=True,
                        signatory_selection=task.selection,
                    )
                    render_document(
                        task.record,
                        ctx_multi,
                        out_docx_path=docx_paths[idx],
                        margins_mm=margins_mm,
                        signatory_selection=task.selection,
                    )
                    multi_pdf_p = convert_to_pdf(docx_paths[idx])
                    assert multi_pdf_p is not None
                    pdf_bytes = multi_pdf_p.read_bytes()
                    page_count = _count_pdf_pages(pdf_bytes)

                if lh_first_bytes is not None and lh_next_bytes is not None:
                    import io
                    content_reader = PdfReader(io.BytesIO(pdf_bytes))
                    writer = PdfWriter()
                    for p_idx, content_page in enumerate(content_reader.pages):
                        lh_bytes = lh_first_bytes if p_idx == 0 else lh_next_bytes
                        lh_reader = PdfReader(io.BytesIO(lh_bytes))
                        dest_page = writer.add_page(lh_reader.pages[0])
                        dest_page.merge_page(content_page)
                    lh_buf = io.BytesIO()
                    writer.write(lh_buf)
                    pdf_bytes = lh_buf.getvalue()

                if settings.SEAL_PATH.exists():
                    approving_name = task.selection.approving_signatory.name
                    pdf_bytes, seal_logs = place_seal_with_collision_check(
                        pdf_bytes, task.record.ref_no, approving_name, settings.SEAL_PATH
                    )
                else:
                    seal_logs = []

                content_hash = hashlib.sha256(pdf_bytes).hexdigest()
                token = compute_verification_token(task.record.ref_no, content_hash)
                pdf_bytes = embed_qr_and_metadata(
                    pdf_bytes,
                    task.record,
                    token,
                    bottom_margin_mm=bottom_mm,
                )
                if pades_signer is not None:
                    pdf_bytes = sign_pdf_pades(pdf_bytes, signer=pades_signer)

                final_sha = hashlib.sha256(pdf_bytes).hexdigest()

                # Atomic write so a crash never leaves a corrupt/partial PDF
                final_path = out_dir / task.file_name
                tmp_out = out_dir / f".tmp_{os.getpid()}_{task.file_name}"
                tmp_out.write_bytes(pdf_bytes)
                tmp_out.replace(final_path)

                sig_names = task.selection.primary.name
                if task.selection.approver is not None:
                    sig_names = f"{sig_names}, {task.selection.approver.name}"

                results.append(
                    {
                        "status": "generated",
                        "ref_no": task.record.ref_no,
                        "version": task.version,
                        "record_hash": task.record_hash,
                        "recipient": task.record.recipient_name,
                        "letter_type": task.record.letter_type,
                        "language": task.record.language,
                        "signatories": sig_names,
                        "file_name": task.file_name,
                        "sha256": final_sha,
                        "token": token,
                        "pages": page_count,
                        "seal_logs": seal_logs,
                        "duration_ms": round((time.perf_counter() - t0) * 1000, 1),
                    }
                )
            except Exception as exc:
                results.append(
                    {
                        "status": "failed",
                        "ref_no": task.record.ref_no,
                        "version": task.version,
                        "error": str(exc),
                        "duration_ms": round((time.perf_counter() - t0) * 1000, 1),
                    }
                )
    return results


def run_batch(
    valid_records: list[LetterRecord],
    review_queue: list[ReviewQueueItem],
    *,
    out_dir: Path = settings.OUTPUT_DIR,
    workers: int = 4,
    signatories_path: Path = settings.SIGNATORIES_PATH,
    assets_dir: Path = settings.SAMPLE_DATA_DIR,
) -> BatchSummary:
    """Run idempotent parallel PDF generation with SQLite register and JSON logs."""
    t_start = time.perf_counter()
    out_dir.mkdir(parents=True, exist_ok=True)
    db_path = out_dir / "register.db"
    log_path = out_dir / "generation.log.jsonl"
    init_db(db_path)

    # Pre-cache scanned signature once before spawning workers
    sig_scan = assets_dir / "signature_scan.jpg"
    if sig_scan.exists():
        clean_signature(
            sig_scan,
            cache_dir=out_dir / ".cache",
            comparison_path=out_dir / "signature_cleanup.png",
        )

    signatories = load_signatories(signatories_path)
    review_items = list(review_queue)
    summary = BatchSummary()

    tasks: list[BatchTask] = []
    for rec in valid_records:
        rec_hash = compute_record_hash(rec)
        existing = get_latest_by_ref(rec.ref_no, db_path=db_path)

        if existing is not None:
            existing_file = out_dir / existing["file_name"]
            if existing["record_hash"] == rec_hash and existing_file.exists():
                summary.skipped += 1
                _log_json(log_path, "letter_skipped", ref_no=rec.ref_no, version=existing["version"])
                continue
            version = int(existing["version"]) + 1 if existing["record_hash"] != rec_hash else int(existing["version"])
        else:
            version = 1

        selection = select_signatories(rec, signatories, assets_dir=assets_dir)
        if selection is None:
            review_items.append(
                ReviewQueueItem(
                    source_file=rec.source or rec.ref_no,
                    reason=f"No valid signatory or dual-signature pair available for {rec.ref_no}",
                    raw_text=rec.model_dump_json(),
                )
            )
            _log_json(log_path, "letter_review", ref_no=rec.ref_no, reason="no_valid_signatory")
            continue

        tasks.append(
            BatchTask(
                record=rec,
                record_hash=rec_hash,
                version=version,
                file_name=versioned_filename(rec.ref_no, version),
                selection=selection,
            )
        )

    summary.sent_to_review = len(review_items)
    (out_dir / "review_queue.json").write_text(
        json.dumps([item.model_dump() for item in review_items], indent=2, ensure_ascii=False),
        encoding="utf-8",
    )

    if not tasks:
        summary.duration_seconds = round(time.perf_counter() - t_start, 2)
        return summary

    # Detect letterhead bounds once
    margins_mm: dict[str, float] | None = None
    bottom_mm = 26.0
    if settings.LETTERHEAD_FIRST.exists() and settings.LETTERHEAD_NEXT.exists():
        b1 = detect_body_area(settings.LETTERHEAD_FIRST, safety_margin_mm=settings.LETTERHEAD_SAFETY_MARGIN_MM)
        b2 = detect_body_area(settings.LETTERHEAD_NEXT, safety_margin_mm=settings.LETTERHEAD_SAFETY_MARGIN_MM)
        margins_mm = {
            "margin_top_mm": max(b1.top_margin_mm, b2.top_margin_mm),
            "margin_bottom_mm": max(b1.bottom_margin_mm, b2.bottom_margin_mm),
            "margin_left_mm": settings.DEFAULT_MARGIN_LEFT_MM,
            "margin_right_mm": settings.DEFAULT_MARGIN_RIGHT_MM,
        }
        bottom_mm = b1.bottom_margin_mm

    # Split tasks into chunks of 25 so workers stream results steadily
    effective_workers = max(1, min(workers, len(tasks)))
    chunk_size = max(1, min(25, (len(tasks) + effective_workers - 1) // effective_workers))
    chunks = [tasks[i : i + chunk_size] for i in range(0, len(tasks), chunk_size)]

    def _record_results(chunk_res: list[dict[str, Any]]) -> None:
        for res in chunk_res:
            if res["status"] == "generated":
                insert_register_entry(
                    ref_no=res["ref_no"],
                    version=res["version"],
                    record_hash=res["record_hash"],
                    recipient=res["recipient"],
                    letter_type=res["letter_type"],
                    language=res["language"],
                    signatories=res["signatories"],
                    file_name=res["file_name"],
                    sha256=res["sha256"],
                    token=res["token"],
                    db_path=db_path,
                )
                summary.generated += 1
                _log_json(
                    log_path,
                    "letter_generated",
                    ref_no=res["ref_no"],
                    version=res["version"],
                    file_name=res["file_name"],
                    pages=res["pages"],
                    duration_ms=res["duration_ms"],
                    seal_adjustments=res["seal_logs"],
                )
            else:
                summary.failed += 1
                _log_json(
                    log_path,
                    "letter_failed",
                    ref_no=res["ref_no"],
                    version=res["version"],
                    error=res["error"],
                )

    if effective_workers == 1:
        for ch in chunks:
            _record_results(_process_chunk(ch, str(out_dir), margins_mm, bottom_mm))
    else:
        with ProcessPoolExecutor(max_workers=effective_workers) as pool:
            futures = [
                pool.submit(_process_chunk, ch, str(out_dir), margins_mm, bottom_mm)
                for ch in chunks
            ]
            for fut in as_completed(futures):
                _record_results(fut.result())

    summary.duration_seconds = round(time.perf_counter() - t_start, 2)
    _log_json(
        log_path,
        "batch_completed",
        generated=summary.generated,
        skipped=summary.skipped,
        sent_to_review=summary.sent_to_review,
        failed=summary.failed,
        duration_seconds=summary.duration_seconds,
    )
    return summary
