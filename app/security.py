"""Verification QR HMAC tokens, PDF metadata, and PAdES digital signing."""

from __future__ import annotations

import hashlib
import hmac
import io
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pymupdf
import qrcode
from pyhanko.pdf_utils.incremental_writer import IncrementalPdfFileWriter
from pyhanko.sign import fields, signers
from pyhanko.sign.fields import SigSeedSubFilter

from app import settings
from app.models import LetterRecord

BD_TZ = timezone(timedelta(hours=6))
MM_TO_PT = 72.0 / 25.4


def _hmac_secret() -> bytes:
    secret = os.getenv("VERIFY_HMAC_SECRET", "dev-verify-hmac-secret")
    return secret.encode("utf-8")


def compute_verification_token(ref_no: str, content_hash: str) -> str:
    """Compute HMAC-SHA256 token of ref_no and PDF content hash."""
    msg = f"{ref_no}:{content_hash}".encode("utf-8")
    return hmac.new(_hmac_secret(), msg, hashlib.sha256).hexdigest()


def verify_hmac_token(ref_no: str, content_hash: str, token: str) -> bool:
    """Constant-time check that token matches ref_no + content_hash (rejects plain ref_no)."""
    if not token or token == ref_no:
        return False
    expected = compute_verification_token(ref_no, content_hash)
    return hmac.compare_digest(expected, token)


def build_qr_png(url: str) -> bytes:
    """Generate a crisp QR code PNG for a verification URL."""
    qr = qrcode.QRCode(
        version=None,
        error_correction=qrcode.constants.ERROR_CORRECT_M,
        box_size=8,
        border=2,
    )
    qr.add_data(url)
    qr.make(fit=True)
    img = qr.make_image(fill_color="#143D7A", back_color="white")
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def embed_qr_and_metadata(
    pdf_bytes: bytes,
    record: LetterRecord,
    token: str,
    *,
    bottom_margin_mm: float = 26.0,
) -> bytes:
    """Embed verification QR code in the safe body area and set PDF metadata."""
    verify_url = f"{settings.VERIFY_BASE_URL}/{token}"
    qr_png = build_qr_png(verify_url)
    qr_pt = settings.QR_SIZE_MM * MM_TO_PT

    now_dt = datetime.now(BD_TZ)
    pdf_date = now_dt.strftime("D:%Y%m%d%H%M%S+06'00'")

    with pymupdf.open(stream=pdf_bytes, filetype="pdf") as doc:
        page = doc[-1]
        page_rect = page.rect
        # Place QR at bottom-right inside the safe body area (above bottom_margin_mm)
        qx = page_rect.width - settings.DEFAULT_MARGIN_RIGHT_MM * MM_TO_PT - qr_pt
        qy = page_rect.height - bottom_margin_mm * MM_TO_PT - qr_pt - 4.0
        qr_rect = pymupdf.Rect(qx, qy, qx + qr_pt, qy + qr_pt)

        # Avoid overlapping printed words if any
        word_rects = [pymupdf.Rect(w[:4]) for w in page.get_text("words")]
        if any(qr_rect.intersects(wr) for wr in word_rects):
            qr_rect = pymupdf.Rect(
                settings.DEFAULT_MARGIN_LEFT_MM * MM_TO_PT,
                qy,
                settings.DEFAULT_MARGIN_LEFT_MM * MM_TO_PT + qr_pt,
                qy + qr_pt,
            )

        page.insert_image(qr_rect, stream=qr_png, overlay=True)

        title = f"{record.letter_type.replace('_', ' ').title()} - {record.recipient_name}"
        subject = f"Official {record.letter_type.replace('_', ' ')} ({record.ref_no})"
        doc.set_metadata(
            {
                "title": title,
                "author": "YASONTEC",
                "subject": subject,
                "creationDate": pdf_date,
                "modDate": pdf_date,
            }
        )
        return doc.tobytes()


def load_pades_signer(
    cert_path: Path = settings.CERT_PATH,
    cert_password: str | None = None,
) -> signers.SimpleSigner:
    """Load PKCS#12 signer once for reuse across a batch."""
    pw = cert_password if cert_password is not None else os.getenv("SIGNING_CERT_PASSWORD", "testpass")
    return signers.SimpleSigner.load_pkcs12(
        pfx_file=str(cert_path),
        passphrase=pw.encode("utf-8"),
    )


def sign_pdf_pades(
    pdf_bytes: bytes,
    cert_path: Path = settings.CERT_PATH,
    cert_password: str | None = None,
    signer: signers.SimpleSigner | None = None,
) -> bytes:
    """Digitally sign PDF bytes with a PKCS#12 certificate using PAdES."""
    if signer is None:
        signer = load_pades_signer(cert_path=cert_path, cert_password=cert_password)

    in_buf = io.BytesIO(pdf_bytes)
    writer = IncrementalPdfFileWriter(in_buf)
    fields.append_signature_field(
        writer,
        sig_field_spec=fields.SigFieldSpec(sig_field_name="Signature1"),
    )
    meta = signers.PdfSignatureMetadata(
        field_name="Signature1",
        subfilter=SigSeedSubFilter.PADES,
        reason="Official document issued by YASONTEC",
        location="Dhaka, Bangladesh",
    )
    out_buf = io.BytesIO()
    signers.sign_pdf(writer, meta, signer=signer, output=out_buf)
    return out_buf.getvalue()
