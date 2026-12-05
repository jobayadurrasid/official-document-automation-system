"""Core letter rendering, letterhead body-area detection, and PDF conversion services."""

from __future__ import annotations

import hashlib
import io
import os
import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

import pymupdf
from docx.shared import Mm
from docxtpl import DocxTemplate, InlineImage
from pypdf import PdfReader, PdfWriter

from app import settings
from app.imaging import place_seal_with_collision_check
from app.models import LetterRecord
from app.security import (
    compute_verification_token,
    embed_qr_and_metadata,
    sign_pdf_pades,
)
from app.signatories import SignatorySelection
from app.utils import format_letter_date, format_money, mask_account_number

PT_TO_MM = 25.4 / 72.0


@dataclass(frozen=True)
class BodyBounds:
    """Detected safe printable body region (in mm) between header and footer artwork."""

    top_margin_mm: float
    bottom_margin_mm: float
    header_bottom_pt: float
    footer_top_pt: float
    page_height_pt: float


def detect_body_area(
    letterhead_pdf: Path,
    safety_margin_mm: float = settings.LETTERHEAD_SAFETY_MARGIN_MM,
) -> BodyBounds:
    """Detect empty body area between header and footer artwork in a vector letterhead PDF."""
    with pymupdf.open(letterhead_pdf) as doc:
        page = doc[0]
        page_h = float(page.rect.height)
        intervals: list[tuple[float, float]] = []

        for d in page.get_drawings():
            r = d.get("rect")
            if r is not None:
                intervals.append((float(r.y0), float(r.y1)))

        for b in page.get_text("blocks"):
            intervals.append((float(b[1]), float(b[3])))

        for info in page.get_image_info(xrefs=True):
            bbox = info.get("bbox")
            if bbox:
                intervals.append((float(bbox[1]), float(bbox[3])))

    mid = page_h * 0.5
    header_bottom_pt = max((y1 for _, y1 in intervals if y1 <= mid), default=0.0)
    footer_top_pt = min((y0 for y0, _ in intervals if y0 >= mid), default=page_h)

    top_margin_mm = round(header_bottom_pt * PT_TO_MM + safety_margin_mm, 2)
    bottom_margin_mm = round((page_h - footer_top_pt) * PT_TO_MM + safety_margin_mm, 2)

    return BodyBounds(
        top_margin_mm=top_margin_mm,
        bottom_margin_mm=bottom_margin_mm,
        header_bottom_pt=round(header_bottom_pt, 2),
        footer_top_pt=round(footer_top_pt, 2),
        page_height_pt=round(page_h, 2),
    )


def apply_vector_letterhead(
    content_pdf_bytes: bytes,
    first_letterhead: Path = settings.LETTERHEAD_FIRST,
    next_letterhead: Path = settings.LETTERHEAD_NEXT,
) -> bytes:
    """Overlay rendered content pages onto vector letterhead PDFs (page 1 vs page 2+)."""
    content_reader = PdfReader(io.BytesIO(content_pdf_bytes))
    writer = PdfWriter()

    for idx, content_page in enumerate(content_reader.pages):
        lh_path = first_letterhead if idx == 0 else next_letterhead
        lh_reader = PdfReader(str(lh_path))
        dest_page = writer.add_page(lh_reader.pages[0])
        dest_page.merge_page(content_page)

    out_buf = io.BytesIO()
    writer.write(out_buf)
    return out_buf.getvalue()


def _format_slash_date(iso_date: str) -> str:
    return date.fromisoformat(iso_date.strip()).strftime("%d/%m/%Y")


def build_context(
    record: LetterRecord,
    *,
    is_multipage: bool = False,
    signatory_selection: SignatorySelection | None = None,
    closing_paragraph: str = "",
) -> dict[str, Any]:
    """Build the docxtpl template context from a LetterRecord."""
    lang = record.language
    context: dict[str, Any] = {
        "ref_no": record.ref_no,
        "letter_type": record.letter_type,
        "language": lang,
        "recipient_name": record.recipient_name,
        "designation": record.designation,
        "department": record.department,
        "employment_type": record.employment_type,
        "formatted_issue_date": format_letter_date(record.issue_date, lang),
        "formatted_issue_date_slash": _format_slash_date(record.issue_date),
        "formatted_joining_date": format_letter_date(record.joining_date, lang),
        "bank": record.bank.model_dump(),
        "masked_account_number": mask_account_number(record.bank.account_number),
        "is_multipage": is_multipage,
        "is_dual_signature": bool(signatory_selection and signatory_selection.is_dual),
        "signatory_1_name": signatory_selection.primary.name if signatory_selection else "Mohammad Rasel",
        "signatory_1_title": (
            signatory_selection.primary.title
            if signatory_selection
            else "Senior Community Services Coordinator"
        ),
        "acting_for_line": signatory_selection.primary.acting_for_line if signatory_selection else "",
        "signatory_2_name": (
            signatory_selection.approver.name
            if signatory_selection and signatory_selection.approver
            else ""
        ),
        "signatory_2_title": (
            signatory_selection.approver.title
            if signatory_selection and signatory_selection.approver
            else ""
        ),
        "closing_paragraph": closing_paragraph,
    }
    if hasattr(record, "end_date") and getattr(record, "end_date"):
        context["formatted_end_date"] = format_letter_date(getattr(record, "end_date"), lang)
    if hasattr(record, "monthly_salary_bdt") and getattr(record, "monthly_salary_bdt") is not None:
        context["formatted_salary"] = format_money(getattr(record, "monthly_salary_bdt"), lang)
    return context


def render_document(
    record: LetterRecord,
    context: dict[str, Any],
    out_docx_path: Path | None = None,
    margins_mm: dict[str, float] | None = None,
    signatory_selection: SignatorySelection | None = None,
) -> Path:
    """Fill the Word template (.docx) and save it. Returns the saved .docx path."""
    template_path = settings.TEMPLATES_DIR / f"{record.letter_type}_{record.language}.docx"
    doc = DocxTemplate(str(template_path))

    render_ctx = dict(context)
    if signatory_selection is not None:
        sig_w = (
            settings.DUAL_SIGNATURE_WIDTH_MM
            if signatory_selection.is_dual
            else settings.SIGNATURE_WIDTH_MM
        )
        render_ctx["sig_image_1"] = InlineImage(
            doc, str(signatory_selection.primary.signature_path), width=Mm(sig_w)
        )
        if signatory_selection.approver is not None:
            render_ctx["sig_image_2"] = InlineImage(
                doc, str(signatory_selection.approver.signature_path), width=Mm(sig_w)
            )
    else:
        render_ctx.setdefault("sig_image_1", "")
        render_ctx.setdefault("sig_image_2", "")

    doc.render(render_ctx)

    if margins_mm:
        section = doc.docx.sections[0]
        if "margin_top_mm" in margins_mm:
            section.top_margin = Mm(margins_mm["margin_top_mm"])
        if "margin_bottom_mm" in margins_mm:
            section.bottom_margin = Mm(margins_mm["margin_bottom_mm"])
        if "margin_left_mm" in margins_mm:
            section.left_margin = Mm(margins_mm["margin_left_mm"])
        if "margin_right_mm" in margins_mm:
            section.right_margin = Mm(margins_mm["margin_right_mm"])

    if out_docx_path is None:
        settings.OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
        safe_ref = record.ref_no.replace("/", "_")
        out_docx_path = settings.OUTPUT_DIR / f"{safe_ref}.docx"
    else:
        out_docx_path.parent.mkdir(parents=True, exist_ok=True)

    doc.save(str(out_docx_path))
    return out_docx_path


def convert_to_pdf(docx_path: Path) -> Path | None:
    """Convert a .docx file to PDF with LibreOffice. Returns the PDF path or None."""
    soffice = shutil.which("soffice") or shutil.which("libreoffice")
    if not soffice:
        return None
    profile_dir = Path(tempfile.gettempdir()) / f"lo_profile_{os.getpid()}"
    subprocess.run(
        [
            soffice,
            f"-env:UserInstallation=file://{profile_dir}",
            "--headless",
            "--convert-to",
            "pdf",
            "--outdir",
            str(docx_path.parent),
            str(docx_path),
        ],
        check=True,
        capture_output=True,
    )
    pdf_path = docx_path.with_suffix(".pdf")
    return pdf_path if pdf_path.exists() else None


def _count_pdf_pages(pdf_bytes: bytes) -> int:
    matches = re.findall(rb"/Type\s*/Page\b", pdf_bytes)
    return max(1, len(matches))


def render_letter_pdf_bytes(
    record: LetterRecord,
    *,
    apply_letterhead: bool = True,
    first_letterhead: Path = settings.LETTERHEAD_FIRST,
    next_letterhead: Path = settings.LETTERHEAD_NEXT,
    signatory_selection: SignatorySelection | None = None,
    apply_seal: bool = True,
    **context_kwargs: Any,
) -> tuple[bytes, int]:
    """Render a LetterRecord via docxtpl + LibreOffice, overlay vector letterhead, and place seal."""
    margins_mm = context_kwargs.pop("margins_mm", None)
    if margins_mm is None and apply_letterhead and first_letterhead.exists() and next_letterhead.exists():
        first_bounds = detect_body_area(first_letterhead, safety_margin_mm=settings.LETTERHEAD_SAFETY_MARGIN_MM)
        next_bounds = detect_body_area(next_letterhead, safety_margin_mm=settings.LETTERHEAD_SAFETY_MARGIN_MM)
        margins_mm = {
            "margin_top_mm": max(first_bounds.top_margin_mm, next_bounds.top_margin_mm),
            "margin_bottom_mm": max(first_bounds.bottom_margin_mm, next_bounds.bottom_margin_mm),
            "margin_left_mm": settings.DEFAULT_MARGIN_LEFT_MM,
            "margin_right_mm": settings.DEFAULT_MARGIN_RIGHT_MM,
        }

    with tempfile.TemporaryDirectory() as tmp:
        tmp_dir = Path(tmp)
        docx_path = tmp_dir / "letter.docx"

        ctx = build_context(record, is_multipage=False, signatory_selection=signatory_selection, **context_kwargs)
        render_document(
            record,
            ctx,
            out_docx_path=docx_path,
            margins_mm=margins_mm,
            signatory_selection=signatory_selection,
        )
        pdf_path = convert_to_pdf(docx_path)
        if pdf_path is None:
            raise RuntimeError("LibreOffice (soffice) is required to convert .docx to PDF")
        pdf_bytes = pdf_path.read_bytes()
        page_count = _count_pdf_pages(pdf_bytes)

        if page_count > 1:
            ctx_multi = build_context(record, is_multipage=True, signatory_selection=signatory_selection, **context_kwargs)
            render_document(
                record,
                ctx_multi,
                out_docx_path=docx_path,
                margins_mm=margins_mm,
                signatory_selection=signatory_selection,
            )
            pdf_path = convert_to_pdf(docx_path)
            assert pdf_path is not None
            pdf_bytes = pdf_path.read_bytes()
            page_count = _count_pdf_pages(pdf_bytes)

        if apply_letterhead and first_letterhead.exists() and next_letterhead.exists():
            pdf_bytes = apply_vector_letterhead(pdf_bytes, first_letterhead, next_letterhead)

        if apply_seal and settings.SEAL_PATH.exists():
            approving_name = (
                signatory_selection.approving_signatory.name
                if signatory_selection is not None
                else ctx["signatory_1_name"]
            )
            pdf_bytes, _ = place_seal_with_collision_check(
                pdf_bytes, record.ref_no, approving_name, settings.SEAL_PATH
            )

        return pdf_bytes, page_count


def generate_signed_letter(
    record: LetterRecord,
    *,
    signatory_selection: SignatorySelection | None = None,
    apply_letterhead: bool = True,
    apply_seal: bool = True,
    apply_pades: bool = True,
    cert_path: Path = settings.CERT_PATH,
    **context_kwargs: Any,
) -> tuple[bytes, int, str, str]:
    """Render, letterhead-merge, seal, embed QR + metadata, and PAdES-sign a letter.

    Returns (signed_pdf_bytes, page_count, token, final_sha256).
    """
    pdf_bytes, page_count = render_letter_pdf_bytes(
        record,
        apply_letterhead=apply_letterhead,
        signatory_selection=signatory_selection,
        apply_seal=apply_seal,
        **context_kwargs,
    )
    content_hash = hashlib.sha256(pdf_bytes).hexdigest()
    token = compute_verification_token(record.ref_no, content_hash)

    bottom_mm = 26.0
    if apply_letterhead and settings.LETTERHEAD_FIRST.exists():
        bottom_mm = detect_body_area(
            settings.LETTERHEAD_FIRST, safety_margin_mm=settings.LETTERHEAD_SAFETY_MARGIN_MM
        ).bottom_margin_mm

    pdf_bytes = embed_qr_and_metadata(
        pdf_bytes,
        record,
        token,
        bottom_margin_mm=bottom_mm,
    )

    if apply_pades and cert_path.exists():
        pdf_bytes = sign_pdf_pades(pdf_bytes, cert_path=cert_path)

    final_sha256 = hashlib.sha256(pdf_bytes).hexdigest()
    return pdf_bytes, page_count, token, final_sha256
