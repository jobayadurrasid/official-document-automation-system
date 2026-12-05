"""Extensible, data- and class-driven validation rules engine."""

from __future__ import annotations

import csv
import json
import re
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Protocol

from app.models import LetterRecord, ValidationErrorItem

REF_NO_PATTERN = re.compile(r"^YASS/HR/\d{4}/\d{4}$")

COMMON_REQUIRED_FIELDS = (
    "ref_no",
    "letter_type",
    "issue_date",
    "recipient_name",
    "designation",
    "department",
    "joining_date",
    "employment_type",
)

TYPE_REQUIRED_FIELDS: dict[str, tuple[str, ...]] = {
    "experience_certificate": (*COMMON_REQUIRED_FIELDS, "end_date"),
    "offer_letter": (*COMMON_REQUIRED_FIELDS, "monthly_salary_bdt"),
    "noc": COMMON_REQUIRED_FIELDS,
}

BANK_REQUIRED_FIELDS = (
    "bank_name",
    "branch",
    "account_name",
    "account_number",
    "routing_number",
)


def parse_iso_date(value: str) -> date | None:
    """Parse strict YYYY-MM-DD calendar date, returning None if invalid."""
    if not value or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value.strip()):
        return None
    try:
        return date.fromisoformat(value.strip())
    except ValueError:
        return None


def normalize_person_name(name: str) -> str:
    """Normalize name by ignoring case, spaces, dots, and leading 'Md.' prefix."""
    cleaned = name.strip().lower()
    cleaned = re.sub(r"^md\.?\s*", "", cleaned)
    return re.sub(r"[\s.]+", "", cleaned)


@dataclass
class ValidationContext:
    """Shared state passed to rules across a validation batch."""

    banks: dict[str, str]
    seen_refs: set[str] = field(default_factory=set)
    seen_recipient_dates: dict[tuple[str, str], list[date]] = field(default_factory=dict)


class ValidationRule(Protocol):
    """Protocol for pluggable validation rules."""

    name: str

    def check(self, record: LetterRecord, ctx: ValidationContext) -> list[ValidationErrorItem]:
        ...


DEFAULT_RULES: list[ValidationRule] = []


def register_rule(cls: type) -> type:
    """Register a rule class into DEFAULT_RULES without modifying the engine."""
    DEFAULT_RULES.append(cls())
    return cls


@register_rule
class RequiredFieldsRule:
    name = "required_fields"

    def check(self, record: LetterRecord, ctx: ValidationContext) -> list[ValidationErrorItem]:
        errors: list[ValidationErrorItem] = []
        required = TYPE_REQUIRED_FIELDS.get(record.letter_type, COMMON_REQUIRED_FIELDS)
        for field_name in required:
            val = getattr(record, field_name, None)
            if val is None or (isinstance(val, str) and val.strip() == ""):
                errors.append(
                    ValidationErrorItem(
                        ref_no=record.ref_no,
                        field=field_name,
                        rule=self.name,
                        problem=f"Missing required field '{field_name}' for {record.letter_type}",
                    )
                )
        if record.letter_type == "offer_letter":
            sal = getattr(record, "monthly_salary_bdt", None)
            if sal is not None and sal != "":
                try:
                    if float(sal) <= 0:
                        raise ValueError
                except (TypeError, ValueError):
                    errors.append(
                        ValidationErrorItem(
                            ref_no=record.ref_no,
                            field="monthly_salary_bdt",
                            rule=self.name,
                            problem=f"Invalid salary value: {sal!r}",
                        )
                    )
        return errors


@register_rule
class ValidDatesRule:
    name = "valid_dates"

    def check(self, record: LetterRecord, ctx: ValidationContext) -> list[ValidationErrorItem]:
        errors: list[ValidationErrorItem] = []
        date_fields = ["issue_date", "joining_date"]
        if hasattr(record, "end_date"):
            date_fields.append("end_date")
        for field_name in date_fields:
            raw = getattr(record, field_name, "")
            if raw and parse_iso_date(raw) is None:
                errors.append(
                    ValidationErrorItem(
                        ref_no=record.ref_no,
                        field=field_name,
                        rule=self.name,
                        problem=f"Invalid calendar date '{raw}' (expected YYYY-MM-DD)",
                    )
                )
        return errors


@register_rule
class DateOrderRule:
    name = "date_order"

    def check(self, record: LetterRecord, ctx: ValidationContext) -> list[ValidationErrorItem]:
        if not hasattr(record, "end_date"):
            return []
        start = parse_iso_date(record.joining_date)
        end = parse_iso_date(getattr(record, "end_date", ""))
        if start and end and end < start:
            return [
                ValidationErrorItem(
                    ref_no=record.ref_no,
                    field="end_date",
                    rule=self.name,
                    problem=f"end_date ({end.isoformat()}) is before joining_date ({start.isoformat()})",
                )
            ]
        return []


@register_rule
class RefNoFormatRule:
    name = "ref_no_format"

    def check(self, record: LetterRecord, ctx: ValidationContext) -> list[ValidationErrorItem]:
        if record.ref_no and not REF_NO_PATTERN.fullmatch(record.ref_no.strip()):
            return [
                ValidationErrorItem(
                    ref_no=record.ref_no,
                    field="ref_no",
                    rule=self.name,
                    problem=f"ref_no '{record.ref_no}' does not match YASS/HR/YYYY/NNNN",
                )
            ]
        return []


@register_rule
class RefNoUniqueRule:
    name = "ref_no_unique"

    def check(self, record: LetterRecord, ctx: ValidationContext) -> list[ValidationErrorItem]:
        ref = record.ref_no.strip()
        if not ref:
            return []
        if ref in ctx.seen_refs:
            return [
                ValidationErrorItem(
                    ref_no=record.ref_no,
                    field="ref_no",
                    rule=self.name,
                    problem=f"Duplicate ref_no '{ref}'",
                )
            ]
        ctx.seen_refs.add(ref)
        return []


@register_rule
class BankRequiredFieldsRule:
    name = "bank_required_fields"

    def check(self, record: LetterRecord, ctx: ValidationContext) -> list[ValidationErrorItem]:
        errors: list[ValidationErrorItem] = []
        for field_name in BANK_REQUIRED_FIELDS:
            val = getattr(record.bank, field_name, "")
            if not str(val).strip():
                errors.append(
                    ValidationErrorItem(
                        ref_no=record.ref_no,
                        field=f"bank.{field_name}",
                        rule=self.name,
                        problem=f"Missing required bank field '{field_name}'",
                    )
                )
        return errors


@register_rule
class BankAccountNumberRule:
    name = "bank_account_number"

    def check(self, record: LetterRecord, ctx: ValidationContext) -> list[ValidationErrorItem]:
        acct = record.bank.account_number.strip()
        if acct and not re.fullmatch(r"\d{10,17}", acct):
            return [
                ValidationErrorItem(
                    ref_no=record.ref_no,
                    field="bank.account_number",
                    rule=self.name,
                    problem=f"Account number '{acct}' must be 10 to 17 digits",
                )
            ]
        return []


@register_rule
class BankRoutingNumberRule:
    name = "bank_routing_number"

    def check(self, record: LetterRecord, ctx: ValidationContext) -> list[ValidationErrorItem]:
        errors: list[ValidationErrorItem] = []
        routing = record.bank.routing_number.strip()
        bank_name = record.bank.bank_name.strip()

        if routing and not re.fullmatch(r"\d{9}", routing):
            errors.append(
                ValidationErrorItem(
                    ref_no=record.ref_no,
                    field="bank.routing_number",
                    rule=self.name,
                    problem=f"Routing number '{routing}' must be exactly 9 digits",
                )
            )
            return errors

        if bank_name and routing:
            expected_prefix = ctx.banks.get(bank_name)
            if expected_prefix is None:
                errors.append(
                    ValidationErrorItem(
                        ref_no=record.ref_no,
                        field="bank.bank_name",
                        rule=self.name,
                        problem=f"Unknown bank '{bank_name}' not found in banks.json",
                    )
                )
            elif not routing.startswith(expected_prefix):
                errors.append(
                    ValidationErrorItem(
                        ref_no=record.ref_no,
                        field="bank.routing_number",
                        rule=self.name,
                        problem=(
                            f"Routing number '{routing}' prefix does not match "
                            f"'{expected_prefix}' for {bank_name}"
                        ),
                    )
                )
        return errors


@register_rule
class BankAccountNameMatchRule:
    name = "bank_account_name_match"

    def check(self, record: LetterRecord, ctx: ValidationContext) -> list[ValidationErrorItem]:
        acct_name = record.bank.account_name.strip()
        recip_name = record.recipient_name.strip()
        if acct_name and recip_name:
            if normalize_person_name(acct_name) != normalize_person_name(recip_name):
                return [
                    ValidationErrorItem(
                        ref_no=record.ref_no,
                        field="bank.account_name",
                        rule=self.name,
                        problem=(
                            f"account_name '{acct_name}' does not match "
                            f"recipient_name '{recip_name}'"
                        ),
                    )
                ]
        return []


@register_rule
class DuplicateRecipientRule:
    name = "duplicate_recipient_30d"

    def check(self, record: LetterRecord, ctx: ValidationContext) -> list[ValidationErrorItem]:
        issue_dt = parse_iso_date(record.issue_date)
        recip_norm = normalize_person_name(record.recipient_name)
        if not issue_dt or not recip_norm:
            return []

        key = (recip_norm, record.letter_type)
        prev_dates = ctx.seen_recipient_dates.setdefault(key, [])
        for prev in prev_dates:
            if abs((issue_dt - prev).days) <= 30:
                return [
                    ValidationErrorItem(
                        ref_no=record.ref_no,
                        field="recipient_name",
                        rule=self.name,
                        problem=(
                            f"Duplicate {record.letter_type} for '{record.recipient_name}' "
                            f"within 30 days (previous: {prev.isoformat()})"
                        ),
                    )
                ]
        prev_dates.append(issue_dt)
        return []


class ValidationEngine:
    """Runs all registered validation rules against records without short-circuiting."""

    def __init__(
        self,
        banks: dict[str, str] | None = None,
        rules: list[ValidationRule] | None = None,
    ) -> None:
        self.banks = banks or {}
        self.rules = list(rules) if rules is not None else list(DEFAULT_RULES)

    @classmethod
    def from_banks_file(
        cls,
        banks_path: Path = Path("sample_data/banks.json"),
        rules: list[ValidationRule] | None = None,
    ) -> ValidationEngine:
        banks = json.loads(banks_path.read_text(encoding="utf-8"))
        return cls(banks=banks, rules=rules)

    def validate_record(
        self,
        record: LetterRecord,
        ctx: ValidationContext | None = None,
    ) -> list[ValidationErrorItem]:
        context = ctx if ctx is not None else ValidationContext(banks=self.banks)
        errors: list[ValidationErrorItem] = []
        for rule in self.rules:
            errors.extend(rule.check(record, context))
        return errors

    def validate_batch(
        self,
        records: list[LetterRecord],
        errors_csv_path: Path | None = None,
    ) -> tuple[list[LetterRecord], list[ValidationErrorItem]]:
        ctx = ValidationContext(banks=self.banks)
        valid_records: list[LetterRecord] = []
        all_errors: list[ValidationErrorItem] = []

        for record in records:
            rec_errors = self.validate_record(record, ctx)
            if rec_errors:
                all_errors.extend(rec_errors)
            else:
                valid_records.append(record)

        if errors_csv_path is not None:
            write_errors_csv(errors_csv_path, all_errors)

        return valid_records, all_errors


def write_errors_csv(path: Path, errors: list[ValidationErrorItem]) -> None:
    """Write all validation errors to errors.csv."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["ref_no", "field", "rule", "problem"])
        for err in errors:
            writer.writerow([err.ref_no, err.field, err.rule, err.problem])
