"""Pydantic models for letter records, email extraction, and review queue items."""

from __future__ import annotations

from typing import Annotated, Any, Literal, Union
from pydantic import BaseModel, Field, TypeAdapter


class BankDetails(BaseModel):
    """Employee salary bank account details."""

    bank_name: str = ""
    branch: str = ""
    account_name: str = ""
    account_number: str = ""
    routing_number: str = ""


class BaseLetterRecord(BaseModel):
    """Shared fields across all official letter types."""

    ref_no: str = ""
    letter_type: str
    issue_date: str = ""
    recipient_name: str = ""
    designation: str = ""
    department: str = ""
    joining_date: str = ""
    employment_type: str = ""
    language: Literal["en", "bn"] = "en"
    bank: BankDetails = Field(default_factory=BankDetails)
    signatory_id: str | None = None
    source: str = ""


class ExperienceCertificateRecord(BaseLetterRecord):
    """Schema for experience_certificate letters."""

    letter_type: Literal["experience_certificate"] = "experience_certificate"
    end_date: str = ""


class OfferLetterRecord(BaseLetterRecord):
    """Schema for offer_letter letters."""

    letter_type: Literal["offer_letter"] = "offer_letter"
    monthly_salary_bdt: int | float | str | None = None


class NocRecord(BaseLetterRecord):
    """Schema for noc (No Objection Certificate) letters."""

    letter_type: Literal["noc"] = "noc"


LetterRecord = Annotated[
    Union[ExperienceCertificateRecord, OfferLetterRecord, NocRecord],
    Field(discriminator="letter_type"),
]

LETTER_RECORD_ADAPTER = TypeAdapter(LetterRecord)


class ExtractedField(BaseModel):
    """Single field extracted from a free-text email with confidence and span."""

    value: Any = None
    confidence: float = Field(default=0.0, ge=0.0, le=1.0)
    source_text: str = ""


class ReviewQueueItem(BaseModel):
    """Record routed to manual review due to missing or low-confidence fields."""

    source_file: str
    reason: str
    missing_fields: list[str] = Field(default_factory=list)
    low_confidence_fields: list[str] = Field(default_factory=list)
    extracted_fields: dict[str, ExtractedField] = Field(default_factory=dict)
    raw_text: str = ""


class IngestionResult(BaseModel):
    """Combined output of ingesting JSON, CSV, and .eml request sources."""

    records: list[LetterRecord] = Field(default_factory=list)
    review_queue: list[ReviewQueueItem] = Field(default_factory=list)


class ValidationErrorItem(BaseModel):
    """Single validation rule violation for errors.csv."""

    ref_no: str
    field: str
    rule: str
    problem: str
