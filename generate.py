"""CLI entrypoint for Official Document Automation System (ODAS)."""

from __future__ import annotations

import argparse
from pathlib import Path

from dotenv import load_dotenv

from app.ingest import ingest_sources
from app.services import render_letter_pdf_bytes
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

    print(f"Ingested records : {len(result.records)}")
    print(f"Valid records    : {len(valid_records)}")
    print(f"Validation errors: {len(errors)} (see {out_dir / 'errors.csv'})")
    print(f"Sent to review   : {len(result.review_queue)}")

    generated = 0
    for rec in valid_records:
        pdf_bytes, pages = render_letter_pdf_bytes(rec)
        out_pdf = out_dir / f"{rec.ref_no.replace('/', '_')}.pdf"
        out_pdf.write_bytes(pdf_bytes)
        generated += 1
        print(f"  - Generated {out_pdf} ({pages} page(s))")

    print(f"Generated PDFs   : {generated}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
