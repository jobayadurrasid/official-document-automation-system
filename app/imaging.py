"""Image processing for signature cleanup, caching, and seal placement."""

from __future__ import annotations

import hashlib
import io
import logging
from pathlib import Path

import numpy as np
import pymupdf
from PIL import Image, ImageDraw, ImageFilter, ImageFont

from app import settings

logger = logging.getLogger(__name__)
MM_TO_PT = 72.0 / 25.4


def clean_signature(
    source_path: Path,
    cache_dir: Path = settings.SIGNATURE_CACHE_DIR,
    comparison_path: Path | None = settings.OUTPUT_DIR / "signature_cleanup.png",
) -> Path:
    """Clean a scanned signature photo into a cropped, dark blue-black transparent PNG (cached)."""
    cache_dir.mkdir(parents=True, exist_ok=True)
    cached_png = cache_dir / f"{source_path.stem}_clean.png"

    if cached_png.exists() and cached_png.stat().st_mtime >= source_path.stat().st_mtime:
        if comparison_path is not None and not comparison_path.exists():
            save_signature_comparison(source_path, cached_png, comparison_path)
        return cached_png

    gray = Image.open(source_path).convert("L")
    gray_arr = np.asarray(gray, dtype=np.float32)

    bg_img = gray.filter(ImageFilter.MaxFilter(size=25)).filter(ImageFilter.GaussianBlur(radius=15))
    bg_arr = np.asarray(bg_img, dtype=np.float32)

    diff = np.clip(bg_arr - gray_arr, 0.0, 255.0)
    alpha_f = np.clip((diff - 18.0) / (48.0 - 18.0), 0.0, 1.0) * 255.0
    alpha_u8 = alpha_f.astype(np.uint8)
    alpha_u8[alpha_u8 < 25] = 0

    h, w = alpha_u8.shape
    rgba_arr = np.zeros((h, w, 4), dtype=np.uint8)
    rgba_arr[..., 0] = settings.INK_BLUE_BLACK[0]
    rgba_arr[..., 1] = settings.INK_BLUE_BLACK[1]
    rgba_arr[..., 2] = settings.INK_BLUE_BLACK[2]
    rgba_arr[..., 3] = alpha_u8

    cleaned = Image.fromarray(rgba_arr, mode="RGBA")
    bbox = cleaned.getbbox()
    if bbox:
        pad = 4
        crop_box = (
            max(0, bbox[0] - pad),
            max(0, bbox[1] - pad),
            min(w, bbox[2] + pad),
            min(h, bbox[3] + pad),
        )
        cleaned = cleaned.crop(crop_box)

    cleaned.save(cached_png, "PNG")
    if comparison_path is not None:
        save_signature_comparison(source_path, cached_png, comparison_path)
    return cached_png


def save_signature_comparison(before_path: Path, after_path: Path, out_path: Path) -> Path:
    """Create a side-by-side before/after comparison image in output/signature_cleanup.png."""
    before = Image.open(before_path).convert("RGB")
    after_rgba = Image.open(after_path).convert("RGBA")

    panel_w = max(before.width, after_rgba.width, 420)
    panel_h = max(before.height, after_rgba.height, 220)
    header_h = 36
    gap = 20

    canvas = Image.new("RGB", (panel_w * 2 + gap * 3, panel_h + header_h + gap * 2), (245, 247, 250))
    draw = ImageDraw.Draw(canvas)
    font = ImageFont.load_default()

    lx = gap
    ly = gap + header_h
    draw.text((lx, gap + 8), f"BEFORE ({before_path.name})", fill=(30, 41, 59), font=font)
    before_fit = before.copy()
    before_fit.thumbnail((panel_w, panel_h))
    canvas.paste(before_fit, (lx + (panel_w - before_fit.width) // 2, ly + (panel_h - before_fit.height) // 2))

    rx = gap * 2 + panel_w
    draw.text((rx, gap + 8), f"AFTER ({after_path.name} - transparent PNG)", fill=(20, 61, 122), font=font)
    draw.rectangle((rx, ly, rx + panel_w, ly + panel_h), fill=(255, 255, 255), outline=(203, 213, 225), width=2)
    after_fit = after_rgba.copy()
    after_fit.thumbnail((panel_w - 16, panel_h - 16))
    ax = rx + (panel_w - after_fit.width) // 2
    ay = ly + (panel_h - after_fit.height) // 2
    canvas.paste(after_fit, (ax, ay), mask=after_fit)

    out_path.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(out_path, "PNG")
    return out_path


def prepare_signature_image(
    sig_filename: str,
    assets_dir: Path = settings.SAMPLE_DATA_DIR,
) -> Path:
    """Resolve and (if scanned JPG) clean/cache a signature image."""
    src = assets_dir / sig_filename
    if src.suffix.lower() in (".jpg", ".jpeg"):
        return clean_signature(src)
    return src


def deterministic_seal_angle(ref_no: str) -> float:
    """Compute a reproducible angle in [SEAL_ANGLE_MIN_DEG, SEAL_ANGLE_MAX_DEG] from ref_no."""
    digest = hashlib.sha256(ref_no.encode("utf-8")).digest()
    ratio = int.from_bytes(digest[:8], "big") / float(2**64 - 1)
    angle = settings.SEAL_ANGLE_MIN_DEG + ratio * (
        settings.SEAL_ANGLE_MAX_DEG - settings.SEAL_ANGLE_MIN_DEG
    )
    return round(angle, 2)


def render_rotated_seal_png(
    seal_path: Path = settings.SEAL_PATH,
    angle_deg: float = 0.0,
    opacity: float = settings.SEAL_OPACITY,
) -> bytes:
    """Load seal.png, apply opacity and rotation, and return PNG bytes."""
    img = Image.open(seal_path).convert("RGBA")
    r, g, b, a = img.split()
    a = a.point(lambda p: int(p * opacity))
    img = Image.merge("RGBA", (r, g, b, a))
    rotated = img.rotate(angle_deg, expand=True, resample=Image.Resampling.BICUBIC)
    buf = io.BytesIO()
    rotated.save(buf, "PNG")
    return buf.getvalue()


def place_seal_with_collision_check(
    pdf_bytes: bytes,
    ref_no: str,
    approving_name: str,
    seal_path: Path = settings.SEAL_PATH,
) -> tuple[bytes, list[str]]:
    """Place seal.png overlapping the approving signature, avoiding printed text collisions."""
    if not seal_path.exists():
        return pdf_bytes, []

    angle = deterministic_seal_angle(ref_no)
    seal_png = render_rotated_seal_png(seal_path, angle_deg=angle, opacity=settings.SEAL_OPACITY)
    seal_pt = settings.SEAL_SIZE_MM * MM_TO_PT
    logs: list[str] = []

    with pymupdf.open(stream=pdf_bytes, filetype="pdf") as doc:
        target_page = doc[-1]
        name_rects = []
        for page in reversed(doc):
            hits = page.search_for(approving_name)
            if hits:
                target_page = page
                name_rects = hits
                break

        page_rect = target_page.rect
        if name_rects:
            anchor = name_rects[-1]
            base_x = anchor.x0 + settings.SEAL_OFFSET_X_MM * MM_TO_PT
            base_y = anchor.y0 + settings.SEAL_OFFSET_Y_MM * MM_TO_PT - seal_pt * 0.55
        else:
            base_x = page_rect.width - seal_pt - 35 * MM_TO_PT
            base_y = page_rect.height - seal_pt - 45 * MM_TO_PT

        word_rects = [pymupdf.Rect(w[:4]) for w in target_page.get_text("words")]

        chosen_rect = pymupdf.Rect(base_x, base_y, base_x + seal_pt, base_y + seal_pt)
        best_rect = chosen_rect
        min_overlap = float("inf")

        for idx, (dx_mm, dy_mm) in enumerate(settings.SEAL_COLLISION_SHIFTS_MM):
            cx = max(10.0, min(page_rect.width - seal_pt - 10.0, base_x + dx_mm * MM_TO_PT))
            cy = max(10.0, min(page_rect.height - seal_pt - 10.0, base_y + dy_mm * MM_TO_PT))
            cand = pymupdf.Rect(cx, cy, cx + seal_pt, cy + seal_pt)

            overlap_area = sum(
                (cand & wr).get_area() for wr in word_rects if cand.intersects(wr)
            )
            if overlap_area == 0.0:
                chosen_rect = cand
                if idx > 0:
                    msg = (
                        f"{ref_no}: seal collided with text at default position; "
                        f"shifted by ({dx_mm:+.1f}mm, {dy_mm:+.1f}mm)"
                    )
                    logger.info(msg)
                    logs.append(msg)
                break
            if overlap_area < min_overlap:
                min_overlap = overlap_area
                best_rect = cand
        else:
            chosen_rect = best_rect
            msg = f"{ref_no}: seal placed at minimum-overlap position (area={min_overlap:.1f}pt^2)"
            logger.info(msg)
            logs.append(msg)

        target_page.insert_image(chosen_rect, stream=seal_png, overlay=True)
        return doc.tobytes(), logs
