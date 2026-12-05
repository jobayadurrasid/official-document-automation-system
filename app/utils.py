"""Helper utilities for Bangla normalization, date parsing, and formatting."""

from __future__ import annotations

import calendar
import re
import unicodedata
from datetime import date, timedelta

BANGLA_DIGITS = str.maketrans("০১২৩৪৫৬৭৮৯", "0123456789")
ASCII_TO_BANGLA_DIGITS = str.maketrans("0123456789", "০১২৩৪৫৬৭৮৯")

BANGLA_MONTHS: dict[str, int] = {
    "জানুয়ারি": 1,
    "ফেব্রুয়ারি": 2,
    "মার্চ": 3,
    "এপ্রিল": 4,
    "মে": 5,
    "জুন": 6,
    "জুলাই": 7,
    "আগস্ট": 8,
    "সেপ্টেম্বর": 9,
    "অক্টোবর": 10,
    "নভেম্বর": 11,
    "ডিসেম্বর": 12,
}

ENGLISH_MONTHS: dict[str, int] = {
    "january": 1, "jan": 1,
    "february": 2, "feb": 2,
    "march": 3, "mar": 3,
    "april": 4, "apr": 4,
    "may": 5,
    "june": 6, "jun": 6,
    "july": 7, "jul": 7,
    "august": 8, "aug": 8,
    "september": 9, "sep": 9, "sept": 9,
    "october": 10, "oct": 10,
    "november": 11, "nov": 11,
    "december": 12, "dec": 12,
}

ALL_MONTHS: dict[str, int] = {**ENGLISH_MONTHS, **BANGLA_MONTHS}


def normalize_bangla_digits(text: str) -> str:
    """Normalize Unicode NFC and convert Bangla numerals (০-৯) to ASCII digits (0-9)."""
    return unicodedata.normalize("NFC", text).translate(BANGLA_DIGITS)


def normalize_bangla_input(text: str) -> str:
    """Normalize Bangla digits and common date/month phrasing for parsing."""
    normalized = normalize_bangla_digits(text)
    for bn_month, month_num in BANGLA_MONTHS.items():
        month_name = calendar.month_name[month_num]
        normalized = normalized.replace(bn_month, month_name)
    return normalized


def _last_day_of_month(year: int, month: int) -> date:
    return date(year, month, calendar.monthrange(year, month)[1])


def resolve_relative_date(phrase: str, reference_date: date) -> date | None:
    """Resolve relative English/Bangla date phrases against an email's sent date."""
    low = phrase.strip().lower()
    if any(tok in low for tok in ("last month", "previous month", "গত মাস", "গতমাস")):
        first_of_this = reference_date.replace(day=1)
        return first_of_this - timedelta(days=1)
    if any(tok in low for tok in ("this month", "current month", "এই মাস", "চলতি মাস")):
        return _last_day_of_month(reference_date.year, reference_date.month)
    if any(tok in low for tok in ("next month", "আগামী মাস", "পরের মাস")):
        year = reference_date.year + (1 if reference_date.month == 12 else 0)
        month = 1 if reference_date.month == 12 else reference_date.month + 1
        return date(year, month, 1)
    if any(tok in low for tok in ("today", "আজ", "আজকে")):
        return reference_date
    if any(tok in low for tok in ("yesterday", "গতকাল")):
        return reference_date - timedelta(days=1)
    return None


def parse_flexible_date(text: str, reference_date: date | None = None) -> str | None:
    """Parse English, Bangla, or relative date expressions into ISO YYYY-MM-DD."""
    if not text or not text.strip():
        return None

    cleaned = normalize_bangla_digits(text.strip())

    # 1. Relative phrases
    if reference_date is not None:
        rel = resolve_relative_date(cleaned, reference_date)
        if rel is not None:
            return rel.isoformat()

    # 2. ISO YYYY-MM-DD
    m_iso = re.search(r"\b(\d{4})-(\d{1,2})-(\d{1,2})\b", cleaned)
    if m_iso:
        y, m, d = int(m_iso.group(1)), int(m_iso.group(2)), int(m_iso.group(3))
        try:
            return date(y, m, d).isoformat()
        except ValueError:
            return None

    # 3. Bangla "YYYY সালের D Month" (e.g., "2024 সালের 1 জুলাই")
    m_bn_year_first = re.search(
        r"(\d{4})\s*সালের\s*(\d{1,2})\s+([^\s,।]+)",
        cleaned,
    )
    if m_bn_year_first:
        y = int(m_bn_year_first.group(1))
        d = int(m_bn_year_first.group(2))
        m_name = m_bn_year_first.group(3).lower()
        m = ALL_MONTHS.get(m_name)
        if m:
            try:
                return date(y, m, d).isoformat()
            except ValueError:
                return None

    # 4. "D Month YYYY" (English or Bangla month name)
    m_dmy = re.search(r"(\d{1,2})\s+([^\s,।]+)\s+(\d{4})", cleaned)
    if m_dmy:
        d = int(m_dmy.group(1))
        m_name = m_dmy.group(2).lower()
        y = int(m_dmy.group(3))
        m = ALL_MONTHS.get(m_name)
        if m:
            try:
                return date(y, m, d).isoformat()
            except ValueError:
                return None

    # 5. "Month D, YYYY"
    m_mdy = re.search(r"([A-Za-z]+)\s+(\d{1,2}),?\s+(\d{4})", cleaned)
    if m_mdy:
        m_name = m_mdy.group(1).lower()
        d = int(m_mdy.group(2))
        y = int(m_mdy.group(3))
        m = ALL_MONTHS.get(m_name)
        if m:
            try:
                return date(y, m, d).isoformat()
            except ValueError:
                return None

    return None


def to_bangla_digits(text: str | int | float) -> str:
    """Convert ASCII digits (0-9) to Bangla numerals (০-৯)."""
    return str(text).translate(ASCII_TO_BANGLA_DIGITS)


def format_letter_date(iso_date: str, language: str = "en") -> str:
    """Format YYYY-MM-DD as '5 December 2026' (en) or '৫ ডিসেম্বর ২০২৬' (bn)."""
    dt = date.fromisoformat(iso_date.strip())
    if language == "bn":
        day_bn = to_bangla_digits(dt.day)
        month_bn = list(BANGLA_MONTHS)[dt.month - 1]
        year_bn = to_bangla_digits(dt.year)
        return f"{day_bn} {month_bn} {year_bn}"
    return f"{dt.day} {calendar.month_name[dt.month]} {dt.year}"


def format_money(amount: int | float | str, language: str = "en") -> str:
    """Format salary as 'BDT 25,000' (en) or '২৫,০০০ টাকা' (bn)."""
    num = int(float(str(amount).replace(",", "").strip()))
    formatted = f"{num:,}"
    if language == "bn":
        return f"{to_bangla_digits(formatted)} টাকা"
    return f"BDT {formatted}"


def mask_account_number(account_number: str) -> str:
    """Mask bank account number keeping only the last 4 digits: 'XXXX XXXX 6789'."""
    digits = account_number.strip()
    last4 = digits[-4:] if len(digits) >= 4 else digits
    return f"XXXX XXXX {last4}"
