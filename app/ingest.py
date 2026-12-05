"""Ingest letter records from JSON, CSV, and free-text .eml request files."""

from __future__ import annotations

import csv
import email
from email import policy
from email.utils import parsedate_to_datetime
import json
import logging
import os
import re
from datetime import date
from pathlib import Path
from typing import Any

import httpx

from app.models import (
    BankDetails,
    ExtractedField,
    IngestionResult,
    LETTER_RECORD_ADAPTER,
    LetterRecord,
    ReviewQueueItem,
)
from app.utils import normalize_bangla_digits, parse_flexible_date

logger = logging.getLogger(__name__)

CONFIDENCE_THRESHOLD = 0.8

COMMON_REQUIRED_FIELDS = [
    "ref_no",
    "letter_type",
    "issue_date",
    "recipient_name",
    "designation",
    "department",
    "joining_date",
    "employment_type",
    "bank_name",
    "branch",
    "account_name",
    "account_number",
    "routing_number",
]

TYPE_REQUIRED_FIELDS: dict[str, list[str]] = {
    "experience_certificate": [*COMMON_REQUIRED_FIELDS, "end_date"],
    "offer_letter": [*COMMON_REQUIRED_FIELDS, "monthly_salary_bdt"],
    "noc": [*COMMON_REQUIRED_FIELDS],
}


def _coerce_salary(val: Any) -> int | float | str | None:
    if val is None or val == "":
        return None
    if isinstance(val, (int, float)):
        return val
    s = normalize_bangla_digits(str(val)).replace(",", "").strip()
    if s.isdigit():
        return int(s)
    return str(val).strip()


def load_json_records(path: Path) -> list[LetterRecord]:
    """Load letter records from a JSON array file."""
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, list):
        raise ValueError(f"Expected JSON list in {path}")
    records: list[LetterRecord] = []
    for item in data:
        item = dict(item)
        item.setdefault("source", str(path))
        records.append(LETTER_RECORD_ADAPTER.validate_python(item))
    return records


def load_csv_records(path: Path) -> list[LetterRecord]:
    """Load letter records from a CSV file with flattened bank columns."""
    records: list[LetterRecord] = []
    with path.open("r", encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f)
        for row in reader:
            cleaned = {k: (v.strip() if isinstance(v, str) else "") for k, v in row.items()}
            bank = BankDetails(
                bank_name=cleaned.get("bank_name", ""),
                branch=cleaned.get("branch", ""),
                account_name=cleaned.get("account_name", ""),
                account_number=cleaned.get("account_number", ""),
                routing_number=cleaned.get("routing_number", ""),
            )
            lang = cleaned.get("language") or "en"
            if lang not in ("en", "bn"):
                lang = "en"
            payload: dict[str, Any] = {
                "ref_no": cleaned.get("ref_no", ""),
                "letter_type": cleaned.get("letter_type", "") or "noc",
                "issue_date": cleaned.get("issue_date", ""),
                "recipient_name": cleaned.get("recipient_name", ""),
                "designation": cleaned.get("designation", ""),
                "department": cleaned.get("department", ""),
                "joining_date": cleaned.get("joining_date", ""),
                "employment_type": cleaned.get("employment_type", ""),
                "language": lang,
                "bank": bank,
                "signatory_id": cleaned.get("signatory_id") or None,
                "source": str(path),
            }
            if payload["letter_type"] == "experience_certificate":
                payload["end_date"] = cleaned.get("end_date", "")
            elif payload["letter_type"] == "offer_letter":
                payload["monthly_salary_bdt"] = _coerce_salary(cleaned.get("monthly_salary_bdt"))

            records.append(LETTER_RECORD_ADAPTER.validate_python(payload))
    return records


def _read_eml(path: Path) -> tuple[str, str, date]:
    """Return (subject, body, sent_date) from an .eml file."""
    msg = email.parser.BytesParser(policy=policy.default).parsebytes(path.read_bytes())
    subject = str(msg.get("Subject", "") or "")
    date_hdr = msg.get("Date")
    sent_date = date.today()
    if date_hdr:
        try:
            sent_date = parsedate_to_datetime(date_hdr).date()
        except Exception:
            pass

    body = ""
    if msg.is_multipart():
        for part in msg.walk():
            if part.get_content_type() == "text/plain":
                body = part.get_content()
                break
    else:
        body = msg.get_content()
    return subject, str(body or ""), sent_date


def _parse_llm_fields(raw_json_text: str) -> dict[str, ExtractedField]:
    """Parse JSON string returned by an LLM into ExtractedField objects."""
    # Strip optional markdown code fences if present
    cleaned = raw_json_text.strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", cleaned, flags=re.DOTALL).strip()
    parsed = json.loads(cleaned)
    fields: dict[str, ExtractedField] = {}
    for k, v in parsed.items():
        if isinstance(v, dict) and "value" in v:
            fields[k] = ExtractedField(
                value=v.get("value"),
                confidence=float(v.get("confidence", 0.0)),
                source_text=str(v.get("source_text", "")),
            )
    return fields


def _extract_email_with_llm(
    subject: str,
    body: str,
    sent_date: date,
) -> dict[str, ExtractedField] | None:
    """Try OpenAI, then Gemini, to extract structured letter fields; return None on fallback."""
    prompt = (
        "Extract official letter fields from this email. "
        f"Email sent date: {sent_date.isoformat()}. "
        "Normalize Bangla digits and relative dates (e.g. 'last month', 'গত মাস') to YYYY-MM-DD. "
        "Return ONLY a JSON object where each key is one of: "
        "ref_no, letter_type (experience_certificate|offer_letter|noc), issue_date, "
        "recipient_name, designation, department, joining_date, end_date, monthly_salary_bdt, "
        "employment_type, language (en|bn), bank_name, branch, account_name, account_number, routing_number. "
        'Each value must be an object: {"value": ..., "confidence": 0.0-1.0, "source_text": "exact substring"}.\n\n'
        f"Subject: {subject}\n\nBody:\n{body}"
    )

    if openai_key := os.getenv("OPENAI_API_KEY"):
        openai_model = os.getenv("OPENAI_MODEL", "gpt-4o-mini")
        try:
            resp = httpx.post(
                "https://api.openai.com/v1/chat/completions",
                headers={"Authorization": f"Bearer {openai_key}"},
                json={
                    "model": openai_model,
                    "messages": [{"role": "user", "content": prompt}],
                    "response_format": {"type": "json_object"},
                    "temperature": 0,
                },
                timeout=15.0,
            )
            resp.raise_for_status()
            content = resp.json()["choices"][0]["message"]["content"].strip()
            return _parse_llm_fields(content)
        except Exception as exc:
            logger.warning("OpenAI extraction failed, using fallback: %s", exc)

    if gemini_key := os.getenv("GEMINI_API_KEY"):
        gemini_model = os.getenv("GEMINI_MODEL", "gemini-2.5-flash")
        try:
            resp = httpx.post(
                "https://generativelanguage.googleapis.com/v1beta/models/"
                f"{gemini_model}:generateContent",
                headers={"x-goog-api-key": gemini_key},
                json={
                    "contents": [{"parts": [{"text": prompt}]}],
                    "generationConfig": {"responseMimeType": "application/json"},
                },
                timeout=15.0,
            )
            resp.raise_for_status()
            content = resp.json()["candidates"][0]["content"]["parts"][0]["text"].strip()
            return _parse_llm_fields(content)
        except Exception as exc:
            logger.warning("Gemini extraction failed, using fallback: %s", exc)

    return None


def _match_field(
    patterns: list[str],
    text: str,
    confidence: float = 0.9,
    flags: int = re.IGNORECASE,
) -> ExtractedField | None:
    for pat in patterns:
        m = re.search(pat, text, flags)
        if m:
            val = m.group(1).strip()
            return ExtractedField(value=val, confidence=confidence, source_text=m.group(0).strip())
    return None


def extract_email_rule_based(subject: str, body: str, sent_date: date) -> dict[str, ExtractedField]:
    """Rule-based fallback extractor supporting English, Bangla, and mixed emails."""
    full_text = f"{subject}\n{body}"
    fields: dict[str, ExtractedField] = {}

    # 1. ref_no
    ref = _match_field([r"\b(YASS/HR/\d{4}/\d{4})\b"], full_text, confidence=0.98)
    if ref:
        fields["ref_no"] = ref

    # 2. letter_type
    low = full_text.lower()
    if any(k in low for k in ("experience certificate", "অভিজ্ঞতা সনদ")):
        src = next(k for k in ("experience certificate", "অভিজ্ঞতা সনদ") if k in low)
        fields["letter_type"] = ExtractedField(value="experience_certificate", confidence=0.95, source_text=src)
    elif any(k in low for k in ("offer letter", "নিয়োগপত্র")):
        src = next(k for k in ("offer letter", "নিয়োগপত্র") if k in low)
        fields["letter_type"] = ExtractedField(value="offer_letter", confidence=0.95, source_text=src)
    elif any(k in low for k in ("noc", "এনওসি", "no objection")):
        src = next(k for k in ("noc", "এনওসি", "no objection") if k in low)
        fields["letter_type"] = ExtractedField(value="noc", confidence=0.95, source_text=src)

    # 3. language
    if re.search(r"(language\s*:\s*bn|ভাষা\s*:\s*বাংলা)", full_text, re.IGNORECASE):
        m_lang = re.search(r"(language\s*:\s*bn|ভাষা\s*:\s*বাংলা)", full_text, re.IGNORECASE)
        fields["language"] = ExtractedField(value="bn", confidence=0.98, source_text=m_lang.group(0))
    else:
        fields["language"] = ExtractedField(value="en", confidence=0.9, source_text=subject.strip())

    # 4. issue_date (from email sent date)
    fields["issue_date"] = ExtractedField(
        value=sent_date.isoformat(),
        confidence=0.95,
        source_text=f"Date: {sent_date.isoformat()}",
    )

    # 5. recipient_name (English & Bangla patterns)
    recip = _match_field(
        [
            r"\bfor\s+((?:Md\.\s*)?[A-Z][A-Za-z]+(?:\s+[A-Z][A-Za-z]+)*)(?:\s+as\b|\s*\(|,|\n|\.\s|\.$)",
            r"Offer Letter Request\s*-\s*((?:Md\.\s*)?[A-Z][A-Za-z]+(?:\s+[A-Z][A-Za-z]+)*)",
            r"Experience Certificate\s*-\s*((?:Md\.\s*)?[A-Z][A-Za-z]+(?:\s+[A-Z][A-Za-z]+)*)",
            r"\(([A-Z][A-Za-z.\s]{3,})\)\s*জন্য",
            r"এনওসি\s*\(NOC\)\s*অনুমোদনের\s*অনুরোধ\s*-\s*([^\n]+)",
            r"দয়া করে\s+([^\s]+(?:\s+[^\s]+){0,2})ের\s+জন্য",
        ],
        full_text,
        confidence=0.9,
        flags=0,
    )
    if recip:
        # Clean trailing possessive 's if any
        val = re.sub(r"'s$", "", recip.value).strip()
        fields["recipient_name"] = ExtractedField(
            value=val, confidence=recip.confidence, source_text=recip.source_text
        )

    # 6. designation & department
    desig_dept = re.search(
        r"as\s+(?:a\s+)?(?:part-time|full-time)?\s*([A-Za-z\s]+?)\s+in\s+the\s+([A-Za-z\s]+?)\s+department",
        full_text,
        re.IGNORECASE,
    )
    if desig_dept:
        fields["designation"] = ExtractedField(
            value=desig_dept.group(1).strip(),
            confidence=0.92,
            source_text=desig_dept.group(0).strip(),
        )
        fields["department"] = ExtractedField(
            value=desig_dept.group(2).strip(),
            confidence=0.92,
            source_text=desig_dept.group(0).strip(),
        )
    else:
        m_bn_dd = re.search(
            r"(?:থেকে|পর্যন্ত)\s+([^\s,।]+(?:\s+[^\s,।]+){0,2})\s+বিভাগে\s+(?:ফুল-টাইম|পার্ট-টাইম|Full-time|Part-time)\s+([^\n।]+?)\s+হিসেবে",
            full_text,
        )
        if m_bn_dd:
            fields["department"] = ExtractedField(
                value=m_bn_dd.group(1).strip(),
                confidence=0.88,
                source_text=m_bn_dd.group(0).strip(),
            )
            fields["designation"] = ExtractedField(
                value=m_bn_dd.group(2).strip(),
                confidence=0.88,
                source_text=m_bn_dd.group(0).strip(),
            )

    # 7. employment_type
    emp = _match_field(
        [
            r"\b(Full-time,\s*(?:remote|on-site)|Full-time|Part-time)\b",
            r"(ফুল-টাইম|পার্ট-টাইম)",
        ],
        full_text,
        confidence=0.92,
    )
    if emp:
        val = "Full-time" if emp.value == "ফুল-টাইম" else ("Part-time" if emp.value == "পার্ট-টাইম" else emp.value)
        fields["employment_type"] = ExtractedField(value=val, confidence=emp.confidence, source_text=emp.source_text)

    # 8. joining_date & end_date
    m_from_to = re.search(
        r"from\s+(.+?)\s+(?:till|until|to)\s+(.+?)\s+as\b",
        full_text,
        re.IGNORECASE,
    )
    if m_from_to:
        j_iso = parse_flexible_date(m_from_to.group(1), sent_date)
        e_iso = parse_flexible_date(m_from_to.group(2), sent_date)
        if j_iso:
            fields["joining_date"] = ExtractedField(value=j_iso, confidence=0.92, source_text=m_from_to.group(1).strip())
        if e_iso:
            fields["end_date"] = ExtractedField(value=e_iso, confidence=0.90, source_text=m_from_to.group(2).strip())
    else:
        m_join = re.search(
            r"(?:joining date will be|joined on)\s+([0-9]{1,2}\s+[A-Za-z]+\s+[0-9]{4})",
            full_text,
            re.IGNORECASE,
        )
        if m_join:
            j_iso = parse_flexible_date(m_join.group(1), sent_date)
            if j_iso:
                fields["joining_date"] = ExtractedField(value=j_iso, confidence=0.93, source_text=m_join.group(0).strip())

        m_bn_range = re.search(
            r"তিনি\s+(.+?)\s+থেকে\s+(.+?)\s+পর্যন্ত",
            full_text,
        )
        if m_bn_range:
            j_iso = parse_flexible_date(m_bn_range.group(1), sent_date)
            e_iso = parse_flexible_date(m_bn_range.group(2), sent_date)
            if j_iso:
                fields["joining_date"] = ExtractedField(value=j_iso, confidence=0.90, source_text=m_bn_range.group(1).strip())
            if e_iso:
                fields["end_date"] = ExtractedField(value=e_iso, confidence=0.88, source_text=m_bn_range.group(2).strip())
        else:
            m_bn_since = re.search(r"তিনি\s+(.+?)\s+থেকে\s+", full_text)
            if m_bn_since:
                j_iso = parse_flexible_date(m_bn_since.group(1), sent_date)
                if j_iso:
                    fields["joining_date"] = ExtractedField(value=j_iso, confidence=0.90, source_text=m_bn_since.group(1).strip())

    # 9. monthly_salary_bdt
    m_sal = re.search(r"BDT\s*([\d,]+)", full_text, re.IGNORECASE)
    if m_sal:
        fields["monthly_salary_bdt"] = ExtractedField(
            value=int(m_sal.group(1).replace(",", "")),
            confidence=0.95,
            source_text=m_sal.group(0).strip(),
        )

    # 10. Bank details
    m_bank = re.search(
        r"(?:Salary account details|Bank details|তার বেতন হিসাব|ব্যাংক তথ্য)\s*:\s*([^,\n]+),\s*([^,\n]+(?:,\s*Dhaka)?)",
        full_text,
        re.IGNORECASE,
    )
    if m_bank:
        fields["bank_name"] = ExtractedField(value=m_bank.group(1).strip(), confidence=0.93, source_text=m_bank.group(1).strip())
        fields["branch"] = ExtractedField(value=m_bank.group(2).strip(), confidence=0.90, source_text=m_bank.group(2).strip())

    acct_name = _match_field(
        [r"(?:Account Name|হিসাবের নাম)\s*:\s*([^,\n]+)"],
        full_text,
        confidence=0.94,
    )
    if acct_name:
        fields["account_name"] = acct_name

    acct_num = _match_field(
        [r"(?:Account No|Account Number|হিসাব নম্বর)\s*:\s*([0-9০-৯]+)"],
        full_text,
        confidence=0.95,
    )
    if acct_num:
        fields["account_number"] = ExtractedField(
            value=normalize_bangla_digits(acct_num.value),
            confidence=acct_num.confidence,
            source_text=acct_num.source_text,
        )

    routing_num = _match_field(
        [r"(?:Routing No|Routing Number|রাউটিং নম্বর)\s*:\s*([0-9০-৯]+)"],
        full_text,
        confidence=0.95,
    )
    if routing_num:
        fields["routing_number"] = ExtractedField(
            value=normalize_bangla_digits(routing_num.value),
            confidence=routing_num.confidence,
            source_text=routing_num.source_text,
        )

    return fields


def process_email_file(path: Path) -> tuple[LetterRecord | None, ReviewQueueItem | None]:
    """Parse one .eml file into a LetterRecord or a ReviewQueueItem."""
    subject, body, sent_date = _read_eml(path)

    extracted = _extract_email_with_llm(subject, body, sent_date)
    if extracted is None:
        extracted = extract_email_rule_based(subject, body, sent_date)

    ltype_field = extracted.get("letter_type")
    ltype = str(ltype_field.value) if ltype_field and ltype_field.value else ""
    required = TYPE_REQUIRED_FIELDS.get(ltype, COMMON_REQUIRED_FIELDS)

    missing: list[str] = []
    low_conf: list[str] = []
    for req_field in required:
        ef = extracted.get(req_field)
        if ef is None or ef.value is None or str(ef.value).strip() == "":
            missing.append(req_field)
        elif ef.confidence < CONFIDENCE_THRESHOLD:
            low_conf.append(req_field)

    if not ltype or missing or low_conf:
        reasons = []
        if not ltype:
            reasons.append("missing letter_type")
        if missing:
            reasons.append(f"missing required fields: {', '.join(missing)}")
        if low_conf:
            reasons.append(f"low confidence (<{CONFIDENCE_THRESHOLD}): {', '.join(low_conf)}")
        return None, ReviewQueueItem(
            source_file=str(path),
            reason="; ".join(reasons),
            missing_fields=missing,
            low_confidence_fields=low_conf,
            extracted_fields=extracted,
            raw_text=f"Subject: {subject}\n\n{body}".strip(),
        )

    bank = BankDetails(
        bank_name=str(extracted["bank_name"].value),
        branch=str(extracted["branch"].value),
        account_name=str(extracted["account_name"].value),
        account_number=str(extracted["account_number"].value),
        routing_number=str(extracted["routing_number"].value),
    )
    lang_val = str(extracted.get("language", ExtractedField(value="en")).value)
    payload: dict[str, Any] = {
        "ref_no": str(extracted["ref_no"].value),
        "letter_type": ltype,
        "issue_date": str(extracted["issue_date"].value),
        "recipient_name": str(extracted["recipient_name"].value),
        "designation": str(extracted["designation"].value),
        "department": str(extracted["department"].value),
        "joining_date": str(extracted["joining_date"].value),
        "employment_type": str(extracted["employment_type"].value),
        "language": lang_val if lang_val in ("en", "bn") else "en",
        "bank": bank,
        "source": str(path),
    }
    if ltype == "experience_certificate":
        payload["end_date"] = str(extracted["end_date"].value)
    elif ltype == "offer_letter":
        payload["monthly_salary_bdt"] = _coerce_salary(extracted["monthly_salary_bdt"].value)

    return LETTER_RECORD_ADAPTER.validate_python(payload), None


def ingest_sources(
    inputs: list[Path | str],
    review_queue_path: Path | None = Path("output/review_queue.json"),
) -> IngestionResult:
    """Ingest JSON, CSV, and .eml directories/files into one combined result."""
    records: list[LetterRecord] = []
    review_queue: list[ReviewQueueItem] = []

    for raw_in in inputs:
        p = Path(raw_in)
        if p.is_dir():
            for eml_path in sorted(p.glob("*.eml")):
                rec, rev = process_email_file(eml_path)
                if rec is not None:
                    records.append(rec)
                if rev is not None:
                    review_queue.append(rev)
        elif p.suffix.lower() == ".json":
            records.extend(load_json_records(p))
        elif p.suffix.lower() == ".csv":
            records.extend(load_csv_records(p))
        elif p.suffix.lower() == ".eml":
            rec, rev = process_email_file(p)
            if rec is not None:
                records.append(rec)
            if rev is not None:
                review_queue.append(rev)

    if review_queue_path is not None:
        review_queue_path.parent.mkdir(parents=True, exist_ok=True)
        review_queue_path.write_text(
            json.dumps([item.model_dump() for item in review_queue], indent=2, ensure_ascii=False),
            encoding="utf-8",
        )

    return IngestionResult(records=records, review_queue=review_queue)
