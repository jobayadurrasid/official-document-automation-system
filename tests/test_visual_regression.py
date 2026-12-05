"""Visual regression test comparing a generated letter against golden/ reference."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pymupdf
from PIL import Image

from app.ingest import load_json_records
from app.services import generate_signed_letter
from app.signatories import load_signatories, select_signatories


def test_visual_regression_against_golden() -> None:
    golden_path = Path("golden/YASS_HR_2026_0147_p1.png")
    assert golden_path.exists(), "Missing golden reference image"

    sigs = load_signatories()
    rec = load_json_records(Path("sample_data/letters.json"))[0]
    sel = select_signatories(rec, sigs)
    pdf_bytes, page_count, _, _ = generate_signed_letter(rec, signatory_selection=sel)
    assert page_count == 1

    with pymupdf.open(stream=pdf_bytes, filetype="pdf") as doc:
        pix = doc[0].get_pixmap(dpi=150)
        rendered = Image.frombytes("RGB", [pix.width, pix.height], pix.samples)

    golden = Image.open(golden_path).convert("RGB")
    assert rendered.size == golden.size

    arr_new = np.asarray(rendered, dtype=np.float32)
    arr_ref = np.asarray(golden, dtype=np.float32)
    mean_abs_diff = float(np.mean(np.abs(arr_new - arr_ref)))

    # Allow tiny anti-aliasing / timestamp-QR variance while catching layout regressions
    assert mean_abs_diff < 5.0, f"Visual diff too high: {mean_abs_diff:.2f}"
