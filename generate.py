"""CLI entrypoint for Official Document Automation System (ODAS)."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from dotenv import load_dotenv

from app import settings
from app.db import insert_register_entry
from app.imaging import clean_signature
from app.ingest import ingest_sources
from app.models import ReviewQueueItem
from app.services import generate_signed_letter
from app.signatories import load_signatories, select_signatories
from app.validation import ValidationEngine


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Official Document Automation System (ODAS) CLI",
    )
    parser.add_argument(
        "--input",
        nargs="+",
        required=True,
        help="Input file(s) or directory (.json, .csv, .eml)",
    )
    parser.add_argument(
        "--out",
        default="output",
        help="Output directory (default: output)",
    )
    parser.add_argument(
        "--workers",
        type=int,
        default=4,
        help="Number of parallel workers (default: 4)",
    )
    return parser.parse_args(argv)


def _resolve_input_path(raw: str) -> Path:
    p = Path(raw)
    if p.exists():
        return p
    fallback = Path("sample_data") / p
    if fallback.exists():
        return fallback
    raise FileNotFoundError(f"Input path not found: {raw}")


def main(argv: list[str] | None = None) -> int:
    load_dotenv()
    args = parse_args(argv)
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)

    sig_scan = Path("sample_data/signature_scan.jpg")
    if sig_scan.exists():
        clean_signature(
            sig_scan,
            cache_dir=out_dir / ".cache",
            comparison_path=out_dir / "signature_cleanup.png",
        )

    resolved_inputs = [_resolve_input_path(item) for item in args.input]

    result = ingest_sources(
        resolved_inputs,
        review_queue_path=out_dir / "review_queue.json",
    )

    engine = ValidationEngine.from_banks_file(Path("sample_data/banks.json"))
    valid_records, errors = engine.validate_batch(
        result.records,
        errors_csv_path=out_dir / "errors.csv",
    )

    signatories = load_signatories(settings.SIGNATORIES_PATH)
    review_items = list(result.review_queue)
    generated = 0

    for rec in valid_records:
        selection = select_signatories(rec, signatories)
        if selection is None:
            review_items.append(
                ReviewQueueItem(
                    source_file=rec.source or rec.ref_no,
                    reason=f"No valid signatory or dual-signature pair available for {rec.ref_no}",
                    raw_text=rec.model_dump_json(),
                )
            )
            continue

        pdf_bytes, pages, token, sha256 = generate_signed_letter(
            rec, signatory_selection=selection
        )
        file_name = f"{rec.ref_no.replace('/', '_')}.pdf"
        out_pdf = out_dir / file_name
        out_pdf.write_bytes(pdf_bytes)

        sig_names = selection.primary.name
        if selection.approver is not None:
            sig_names = f"{sig_names}, {selection.approver.name}"
        insert_register_entry(
            ref_no=rec.ref_no,
            recipient=rec.recipient_name,
            letter_type=rec.letter_type,
            language=rec.language,
            signatories=sig_names,
            file_name=file_name,
            sha256=sha256,
            token=token,
            db_path=out_dir / "register.db",
        )
        generated += 1
        print(f"  - Generated {out_pdf} ({pages} page(s))")

    (out_dir / "review_queue.json").write_text(
        json.dumps([item.model_dump() for item in review_items], indent=2, ensure_ascii=False),
        encoding="utf-8",
    )

    print(f"Ingested records : {len(result.records)}")
    print(f"Valid records    : {len(valid_records)}")
    print(f"Validation errors: {len(errors)} (see {out_dir / 'errors.csv'})")
    print(f"Sent to review   : {len(review_items)}")
    print(f"Generated PDFs   : {generated}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
