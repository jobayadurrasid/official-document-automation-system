"""Signatory loading and automatic single/dual-approval selection rules."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

from app import settings
from app.imaging import prepare_signature_image
from app.models import LetterRecord


@dataclass(frozen=True)
class SignatoryInfo:
    """Resolved signatory metadata and signature image path."""

    signatory_id: str
    name: str
    title: str
    signature_path: Path
    acting_for_line: str = ""


@dataclass(frozen=True)
class SignatorySelection:
    """Selected single or dual signatories for a letter."""

    primary: SignatoryInfo
    approver: SignatoryInfo | None = None

    @property
    def is_dual(self) -> bool:
        return self.approver is not None

    @property
    def approving_signatory(self) -> SignatoryInfo:
        return self.approver if self.approver is not None else self.primary


def load_signatories(path: Path = settings.SIGNATORIES_PATH) -> dict[str, dict[str, Any]]:
    """Load authorized signatories from signatories.json."""
    return json.loads(path.read_text(encoding="utf-8"))


def _is_signatory_valid(
    sig: dict[str, Any],
    letter_type: str,
    issue_dt: date,
    salary_bdt: float | None = None,
    check_salary: bool = True,
) -> bool:
    if letter_type not in sig.get("allowed_letter_types", []):
        return False
    valid_from = date.fromisoformat(sig["valid_from"])
    valid_to = date.fromisoformat(sig["valid_to"])
    if not (valid_from <= issue_dt <= valid_to):
        return False
    if check_salary and letter_type == "offer_letter" and salary_bdt is not None:
        if salary_bdt > float(sig.get("max_salary_bdt", 0)):
            return False
    return True


def select_signatories(
    record: LetterRecord,
    signatories: dict[str, dict[str, Any]],
    assets_dir: Path = settings.SAMPLE_DATA_DIR,
) -> SignatorySelection | None:
    """Select single or dual (Prepared by + Approved by) signatories, or None if no valid option."""
    issue_dt = date.fromisoformat(record.issue_date.strip())
    raw_salary = getattr(record, "monthly_salary_bdt", None)
    salary_bdt = float(raw_salary) if raw_salary is not None else None

    needs_dual = (
        record.letter_type == "offer_letter"
        and salary_bdt is not None
        and salary_bdt > settings.DUAL_SIGNATURE_SALARY_THRESHOLD_BDT
    )

    if needs_dual:
        approver_id = next(
            (
                sid
                for sid, s in signatories.items()
                if _is_signatory_valid(s, record.letter_type, issue_dt, salary_bdt, check_salary=True)
            ),
            None,
        )
        preparer_id = next(
            (
                sid
                for sid, s in signatories.items()
                if sid != approver_id
                and _is_signatory_valid(s, record.letter_type, issue_dt, salary_bdt, check_salary=False)
            ),
            None,
        )
        if not approver_id or not preparer_id:
            return None

        prep = signatories[preparer_id]
        appr = signatories[approver_id]
        return SignatorySelection(
            primary=SignatoryInfo(
                signatory_id=preparer_id,
                name=prep["name"],
                title=prep["title"],
                signature_path=prepare_signature_image(prep["signature"], assets_dir),
            ),
            approver=SignatoryInfo(
                signatory_id=approver_id,
                name=appr["name"],
                title=appr["title"],
                signature_path=prepare_signature_image(appr["signature"], assets_dir),
            ),
        )

    candidates: list[str] = []
    if record.signatory_id and record.signatory_id in signatories:
        candidates.append(record.signatory_id)
    for sid, s in signatories.items():
        if sid not in candidates and not s.get("acting_for"):
            candidates.append(sid)
    for sid, s in signatories.items():
        if sid not in candidates and s.get("acting_for"):
            candidates.append(sid)

    for sid in candidates:
        s = signatories[sid]
        if _is_signatory_valid(s, record.letter_type, issue_dt, salary_bdt, check_salary=True):
            acting_line = ""
            if acting_id := s.get("acting_for"):
                principal = signatories.get(acting_id, {})
                if principal_name := principal.get("name"):
                    acting_line = f"for {principal_name}"
            return SignatorySelection(
                primary=SignatoryInfo(
                    signatory_id=sid,
                    name=s["name"],
                    title=s["title"],
                    signature_path=prepare_signature_image(s["signature"], assets_dir),
                    acting_for_line=acting_line,
                )
            )
    return None
