"""Tests for HMAC verification tokens and FastAPI endpoints."""

from __future__ import annotations

import os
from pathlib import Path

from fastapi.testclient import TestClient

from app import settings
from app.main import app
from app.security import compute_verification_token, verify_hmac_token

client = TestClient(app)


def test_hmac_token_check_rejects_plain_ref_and_tampered() -> None:
    ref = "YASS/HR/2026/0147"
    content_hash = "a" * 64
    token = compute_verification_token(ref, content_hash)

    assert verify_hmac_token(ref, content_hash, token)
    assert not verify_hmac_token(ref, content_hash, ref)
    assert not verify_hmac_token(ref, content_hash, "forged-token")
    assert not verify_hmac_token(ref, "b" * 64, token)


def test_protected_endpoints_require_api_key() -> None:
    resp = client.post("/letters", json={})
    assert resp.status_code == 401

    resp_b = client.get("/batches/does-not-exist")
    assert resp_b.status_code == 401


def test_verify_forged_token_returns_404() -> None:
    resp = client.get("/verify/forged-token-12345")
    assert resp.status_code == 404


def test_post_letters_returns_422_with_all_validation_problems() -> None:
    api_key = os.getenv("API_KEY", "dev-api-key")
    bad_payload = {
        "ref_no": "BAD",
        "letter_type": "noc",
        "issue_date": "2026-02-30",
        "recipient_name": "Alice",
        "designation": "Analyst",
        "department": "Tech",
        "joining_date": "2025-01-01",
        "employment_type": "Full-time",
        "bank": {
            "bank_name": "Sample Bank Limited",
            "branch": "Uttara",
            "account_name": "Wrong Name",
            "account_number": "123",
            "routing_number": "999000111",
        },
    }
    resp = client.post("/letters", json=bad_payload, headers={"X-API-Key": api_key})
    assert resp.status_code == 422
    rules = {err["rule"] for err in resp.json()["detail"]}
    assert {"ref_no_format", "valid_dates", "bank_account_number", "bank_routing_number", "bank_account_name_match"}.issubset(rules)


def test_post_letters_and_verify_roundtrip(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(settings, "OUTPUT_DIR", tmp_path)
    api_key = os.getenv("API_KEY", "dev-api-key")
    payload = {
        "ref_no": "YASS/HR/2026/7777",
        "letter_type": "noc",
        "issue_date": "2026-12-05",
        "recipient_name": "Nadia Rahman",
        "designation": "Software Engineer",
        "department": "Technology",
        "joining_date": "2025-01-01",
        "employment_type": "Full-time",
        "bank": {
            "bank_name": "Sample Bank Limited",
            "branch": "Uttara Branch, Dhaka",
            "account_name": "Nadia Rahman",
            "account_number": "0000123456789",
            "routing_number": "000261234",
        },
        "signatory_id": "SIG-01",
    }
    resp = client.post("/letters", json=payload, headers={"X-API-Key": api_key})
    assert resp.status_code == 200
    assert resp.headers["content-type"] == "application/pdf"
    assert resp.content.startswith(b"%PDF")

    # Verify the generated token via /verify/{token}
    from app.db import get_latest_by_ref

    row = get_latest_by_ref("YASS/HR/2026/7777", db_path=tmp_path / "register.db")
    assert row is not None
    v_resp = client.get(f"/verify/{row['token']}")
    assert v_resp.status_code == 200
    assert v_resp.json()["ref_no"] == "YASS/HR/2026/7777"


def test_batches_upload_status_and_zip_download(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(settings, "OUTPUT_DIR", tmp_path)
    api_key = os.getenv("API_KEY", "dev-api-key")
    csv_content = (
        "ref_no,letter_type,issue_date,recipient_name,designation,department,"
        "joining_date,end_date,monthly_salary_bdt,employment_type,language,"
        "bank_name,branch,account_name,account_number,routing_number,signatory_id\n"
        "YASS/HR/2026/7788,noc,2026-12-05,Nadia Rahman,Analyst,Tech,"
        "2025-01-01,,,Full-time,en,Sample Bank Limited,Uttara,Nadia Rahman,"
        "0000123456789,000261234,SIG-01\n"
    )
    resp = client.post(
        "/batches",
        files={"file": ("batch.csv", csv_content.encode("utf-8"), "text/csv")},
        headers={"X-API-Key": api_key},
    )
    assert resp.status_code == 200
    job_id = resp.json()["job_id"]

    status_resp = client.get(f"/batches/{job_id}", headers={"X-API-Key": api_key})
    assert status_resp.status_code == 200
    assert status_resp.json()["status"] == "completed"
    assert status_resp.json()["generated"] == 1

    dl_resp = client.get(f"/batches/{job_id}/download", headers={"X-API-Key": api_key})
    assert dl_resp.status_code == 200
    assert dl_resp.headers["content-type"] == "application/zip"
