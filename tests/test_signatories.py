"""Tests for signatory selection rules (app/signatories.py)."""

from __future__ import annotations

from app.models import BankDetails, NocRecord, OfferLetterRecord
from app.signatories import load_signatories, select_signatories


def _bank() -> BankDetails:
    return BankDetails(
        bank_name="Sample Bank Limited",
        branch="Uttara",
        account_name="Test User",
        account_number="0000123456789",
        routing_number="000261234",
    )


def test_primary_signatory_selected_when_valid() -> None:
    sigs = load_signatories()
    rec = OfferLetterRecord(
        ref_no="YASS/HR/2026/0100",
        issue_date="2026-12-05",
        recipient_name="Test User",
        designation="Developer",
        department="Technology",
        joining_date="2026-12-15",
        monthly_salary_bdt=25000,
        employment_type="Full-time",
        bank=_bank(),
        signatory_id="SIG-01",
    )
    sel = select_signatories(rec, sigs)
    assert sel is not None
    assert not sel.is_dual
    assert sel.primary.signatory_id == "SIG-01"
    assert sel.primary.acting_for_line == ""


def test_acting_signatory_fallback_prints_for_principal() -> None:
    sigs = load_signatories()
    # Make SIG-01 expired on 2026-07-01 so SIG-02 acts for SIG-01
    sigs["SIG-01"] = {**sigs["SIG-01"], "valid_to": "2026-05-01"}
    rec = NocRecord(
        ref_no="YASS/HR/2026/0101",
        issue_date="2026-07-01",
        recipient_name="Test User",
        designation="Officer",
        department="Community Services",
        joining_date="2025-01-01",
        employment_type="Full-time",
        bank=_bank(),
        signatory_id="SIG-01",
    )
    sel = select_signatories(rec, sigs)
    assert sel is not None
    assert sel.primary.signatory_id == "SIG-02"
    assert sel.primary.acting_for_line == "for Mohammad Rasel"


def test_high_salary_offer_requires_dual_pair_or_returns_none() -> None:
    sigs = load_signatories()
    high_sal = OfferLetterRecord(
        ref_no="YASS/HR/2026/0102",
        issue_date="2026-12-05",
        recipient_name="Test User",
        designation="Lead",
        department="Technology",
        joining_date="2026-12-15",
        monthly_salary_bdt=65000,
        employment_type="Full-time",
        bank=_bank(),
    )
    # Default signatories.json has no signatory with max_salary_bdt >= 65000
    assert select_signatories(high_sal, sigs) is None

    # Add a director who can approve > 50,000 BDT -> dual signature pair selected
    sigs_with_director = {
        **sigs,
        "SIG-03": {
            "name": "Director Name",
            "title": "Executive Director",
            "signature": "signature_sig02.png",
            "allowed_letter_types": ["offer_letter", "noc", "experience_certificate"],
            "max_salary_bdt": 150000,
            "valid_from": "2026-01-01",
            "valid_to": "2027-12-31",
        },
    }
    sel = select_signatories(high_sal, sigs_with_director)
    assert sel is not None
    assert sel.is_dual
    assert sel.approver is not None
    assert sel.approving_signatory.signatory_id == "SIG-03"
    assert sel.primary.signatory_id != sel.approver.signatory_id


def test_no_valid_signatory_outside_validity_dates() -> None:
    sigs = load_signatories()
    rec = NocRecord(
        ref_no="YASS/HR/2026/0103",
        issue_date="2020-01-01",
        recipient_name="Test User",
        designation="Officer",
        department="Community Services",
        joining_date="2019-01-01",
        employment_type="Full-time",
        bank=_bank(),
    )
    assert select_signatories(rec, sigs) is None
