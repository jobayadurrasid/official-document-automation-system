"""Centralized layout, signature, seal, and path settings."""

from __future__ import annotations

from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
TEMPLATES_DIR = BASE_DIR / "templates"
SAMPLE_DATA_DIR = BASE_DIR / "sample_data"
OUTPUT_DIR = BASE_DIR / "output"
SIGNATURE_CACHE_DIR = OUTPUT_DIR / ".cache"

# Assets & data files
LETTERHEAD_FIRST = TEMPLATES_DIR / "letterhead_first.pdf"
LETTERHEAD_NEXT = TEMPLATES_DIR / "letterhead_next.pdf"
SIGNATORIES_PATH = SAMPLE_DATA_DIR / "signatories.json"
BANKS_PATH = SAMPLE_DATA_DIR / "banks.json"
SEAL_PATH = SAMPLE_DATA_DIR / "seal.png"
CERT_PATH = SAMPLE_DATA_DIR / "test_signing_cert.p12"
REGISTER_DB_PATH = OUTPUT_DIR / "register.db"
VERIFY_BASE_URL = "https://yasontec.com/verify"
QR_SIZE_MM = 22.0

# Page & margin settings (mm)
LETTERHEAD_SAFETY_MARGIN_MM = 5.0
DEFAULT_MARGIN_LEFT_MM = 18.0
DEFAULT_MARGIN_RIGHT_MM = 18.0

# Signature settings (mm) — 4 to 5 cm wide
SIGNATURE_WIDTH_MM = 45.0
DUAL_SIGNATURE_WIDTH_MM = 40.0
INK_BLUE_BLACK = (18, 36, 86)

# Dual-signature threshold
DUAL_SIGNATURE_SALARY_THRESHOLD_BDT = 50000

# Seal settings
SEAL_SIZE_MM = 32.0
SEAL_ANGLE_MIN_DEG = -12.0
SEAL_ANGLE_MAX_DEG = 12.0
SEAL_OPACITY = 0.88  # 85% to 90%
SEAL_OFFSET_X_MM = 22.0
SEAL_OFFSET_Y_MM = -18.0

# Candidate shift offsets (dx_mm, dy_mm) if seal collides with printed text
SEAL_COLLISION_SHIFTS_MM: tuple[tuple[float, float], ...] = (
    (0.0, 0.0),
    (12.0, 0.0),
    (20.0, 0.0),
    (12.0, -8.0),
    (-12.0, -8.0),
    (26.0, -6.0),
    (0.0, -14.0),
)
