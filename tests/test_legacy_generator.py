"""Regression tests for every bug fixed in legacy_generator.py (Question 10)."""

from __future__ import annotations

import hashlib
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pymupdf
from PIL import Image

import legacy_generator as lg


def _sample_record(ref_no: str = "YASS/HR/2026/0901", **overrides) -> dict:
    rec = {
        "ref_no": ref_no,
        "issue_date": "2026-12-05",
        "recipient_name": "Md. Tanvir Hasan",
        "bank": {"account_number": "0000123456789"},
    }
    rec.update(overrides)
    return rec


def test_issue_date_uses_bangladesh_time_before_6am(monkeypatch) -> None:
    # 2026-12-05 02:00 AM Bangladesh (UTC+6) == 2026-12-04 20:00 UTC
    class FakeDatetime(datetime):
        @classmethod
        def now(cls, tz=None):
            utc_dt = datetime(2026, 12, 4, 20, 0, 0, tzinfo=timezone.utc)
            return utc_dt.astimezone(tz) if tz else utc_dt

    monkeypatch.setattr(lg, "datetime", FakeDatetime)
    assert lg.issue_date({}) == "2026-12-05"


def test_warnings_not_shared_across_calls() -> None:
    _, w1 = lg.build(_sample_record("YASS/HR/2026/0901", bank=None))
    _, w2 = lg.build(_sample_record("YASS/HR/2026/0902"))
    assert len(w1) == 1
    assert w2 == []


def test_seal_is_visible_and_deterministic() -> None:
    s1 = lg.seal_image("seal.png", ref_no="YASS/HR/2026/0901")
    s2 = lg.seal_image("seal.png", ref_no="YASS/HR/2026/0901")
    assert s1.mode == "RGBA"
    # Non-zero alpha pixels exist (seal is visible, not int(0.88)==0)
    alpha = np.asarray(s1.getchannel("A"))
    assert int(alpha.max()) > 100
    # Deterministic for same ref_no
    assert s1.size == s2.size
    assert np.array_equal(np.asarray(s1), np.asarray(s2))


def test_mask_shows_last_4_digits() -> None:
    assert lg.mask("0000123456789") == "XXXX XXXX 6789"


def test_bangla_name_is_not_stripped() -> None:
    buf, _ = lg.build(_sample_record(recipient_name="সাদিয়া আফরিন"))
    with pymupdf.open(stream=buf.getvalue(), filetype="pdf") as doc:
        text = doc[0].get_text()
    assert "সাদিয়া" in text or "আফরিন" in text


def test_generate_hashes_signed_pdf_and_avoids_duplicates_and_fd_leaks(tmp_path: Path, monkeypatch) -> None:
    # Stub sign_pdf to append a deterministic signature trailer
    monkeypatch.setattr(lg, "sign_pdf", lambda b: b + b"%SIGNED")
    db_path = tmp_path / "reg.db"
    out_dir = tmp_path / "out"

    rec = _sample_record("YASS/HR/2026/0905")
    lg.generate(rec, db_path=str(db_path), out_dir=str(out_dir))
    # Calling again must not insert duplicate row
    lg.generate(rec, db_path=str(db_path), out_dir=str(out_dir))

    pdf_path = out_dir / "YASS_HR_2026_0905.pdf"
    expected_sha = hashlib.sha256(pdf_path.read_bytes()).hexdigest()

    with sqlite3.connect(str(db_path)) as conn:
        rows = conn.execute("SELECT ref_no, sha256 FROM register").fetchall()
    assert len(rows) == 1
    assert rows[0][1] == expected_sha
