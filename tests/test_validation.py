"""Tests for the extensible validation rules engine (app/validation.py)."""

from __future__ import annotations

import csv
from pathlib import Path

from app.models import (
    BankDetails,
    ExperienceCertificateRecord,
    NocRecord,
    OfferLetterRecord,
    ValidationErrorItem,
)
from app.validation import ValidationContext, ValidationEngine, normalize_person_name


def _valid_bank(**overrides: str) -> BankDetails:
    data = {
        "bank_name": "Sample Bank Limited",
        "branch": "Uttara Branch, Dhaka",
        "account_name": "Md. Tanvir Hasan",
        "account_number": "0000123456789",
        "routing_number": "000264567",
    }
    data.update(overrides)
    return BankDetails(**data)


def test_valid_record_passes() -> None:
    engine = ValidationEngine.from_banks_file(Path("sample_data/banks.json"))
    rec = ExperienceCertificateRecord(
        ref_no="YASS/HR/2026/0147",
        issue_date="2026-12-05",
        recipient_name="Md. Tanvir Hasan",
        designation="Support Assistant",
        department="Community Services",
        joining_date="2025-03-01",
        end_date="2026-11-30",
        employment_type="Part-time",
        bank=_valid_bank(account_name="Tanvir Hasan"),  # Ignores 'Md.'
    )
    assert engine.validate_record(rec) == []


def test_normalize_person_name_ignores_md_dots_spaces_case() -> None:
    assert normalize_person_name("Md. Tanvir Hasan") == normalize_person_name("tanvirhasan")
    assert normalize_person_name("Md Tanvir  Hasan.") == "tanvirhasan"


def test_multiple_errors_reported_at_once_and_written_to_csv(tmp_path: Path) -> None:
    engine = ValidationEngine.from_banks_file(Path("sample_data/banks.json"))
    broken = ExperienceCertificateRecord(
        ref_no="BAD-REF",
        issue_date="2026-02-30",
        recipient_name="Alice",
        designation="",
        department="Tech",
        joining_date="2026-06-01",
        end_date="2025-01-01",
        employment_type="Full-time",
        bank=_valid_bank(
            account_name="Bob",
            account_number="12345",
            routing_number="999264567",
        ),
    )
    csv_path = tmp_path / "errors.csv"
    valid, errors = engine.validate_batch([broken], errors_csv_path=csv_path)

    assert valid == []
    rules_hit = {e.rule for e in errors}
    assert {
        "required_fields",
        "valid_dates",
        "date_order",
        "ref_no_format",
        "bank_account_number",
        "bank_routing_number",
        "bank_account_name_match",
    }.issubset(rules_hit)

    with csv_path.open("r", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    assert len(rows) == len(errors)
    assert set(rows[0].keys()) == {"ref_no", "field", "rule", "problem"}


def test_duplicate_ref_and_30_day_recipient_rule() -> None:
    engine = ValidationEngine.from_banks_file(Path("sample_data/banks.json"))
    r1 = NocRecord(
        ref_no="YASS/HR/2026/0001",
        issue_date="2026-12-05",
        recipient_name="Nadia Rahman",
        designation="Analyst",
        department="Tech",
        joining_date="2025-01-01",
        employment_type="Full-time",
        bank=_valid_bank(account_name="Nadia Rahman"),
    )
    r2_same_ref = r1.model_copy(update={"recipient_name": "Other User", "bank": _valid_bank(account_name="Other User")})
    r3_dup_30d = r1.model_copy(update={"ref_no": "YASS/HR/2026/0002", "issue_date": "2026-12-20"})

    valid, errors = engine.validate_batch([r1, r2_same_ref, r3_dup_30d])
    assert len(valid) == 1
    assert any(e.rule == "ref_no_unique" for e in errors)
    assert any(e.rule == "duplicate_recipient_30d" for e in errors)


def test_offer_letter_salary_and_unknown_bank_and_routing_digits() -> None:
    engine = ValidationEngine.from_banks_file(Path("sample_data/banks.json"))
    bad_offer = OfferLetterRecord(
        ref_no="YASS/HR/2026/0099",
        issue_date="2026-12-05",
        recipient_name="Farhana Akter",
        designation="QA",
        department="Tech",
        joining_date="2026-12-20",
        monthly_salary_bdt=-500,
        employment_type="Full-time",
        bank=_valid_bank(
            bank_name="Unknown Bank",
            account_name="Farhana Akter",
            routing_number="1234",
        ),
    )
    errors = engine.validate_record(bad_offer)
    assert any(e.field == "monthly_salary_bdt" for e in errors)
    assert any(e.field == "bank.routing_number" for e in errors)

    bad_offer2 = bad_offer.model_copy(
        update={
            "monthly_salary_bdt": 30000,
            "bank": _valid_bank(bank_name="Unknown Bank", account_name="Farhana Akter"),
        }
    )
    errors2 = engine.validate_record(bad_offer2)
    assert any(e.field == "bank.bank_name" for e in errors2)


def test_custom_rule_can_be_added_without_changing_engine() -> None:
    class NoTestDepartmentRule:
        name = "no_test_dept"

        def check(self, record, ctx: ValidationContext):
            if record.department == "TestDept":
                return [
                    ValidationErrorItem(
                        ref_no=record.ref_no,
                        field="department",
                        rule=self.name,
                        problem="TestDept is disallowed",
                    )
                ]
            return []

    engine = ValidationEngine.from_banks_file(Path("sample_data/banks.json"))
    engine.rules.append(NoTestDepartmentRule())
    rec = NocRecord(
        ref_no="YASS/HR/2026/0333",
        issue_date="2026-12-05",
        recipient_name="Amina",
        designation="Dev",
        department="TestDept",
        joining_date="2025-01-01",
        employment_type="Full-time",
        bank=_valid_bank(account_name="Amina"),
    )
    errors = engine.validate_record(rec)
    assert len(errors) == 1 and errors[0].rule == "no_test_dept"
