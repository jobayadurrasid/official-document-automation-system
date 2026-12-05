# legacy_generator.py
import hashlib, os, random, sqlite3
from datetime import datetime, timedelta, timezone
from io import BytesIO
from pathlib import Path
from PIL import Image
from pypdf import PdfReader, PdfWriter
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.lib.utils import ImageReader
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas

from app.security import sign_pdf_pades as sign_pdf

BD_TZ = timezone(timedelta(hours=6))
DB_PATH = "register.db"
BANGLA_FONT_PATH = "/usr/share/fonts/truetype/noto/NotoSansBengali-Regular.ttf"


def _get_db(db_path=DB_PATH):
    conn = sqlite3.connect(db_path, timeout=30.0)
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute(
        "CREATE TABLE IF NOT EXISTS register (ref_no TEXT UNIQUE, file_name TEXT, sha256 TEXT)"
    )
    return conn


def _resolve_asset(filename):
    if Path(filename).exists():
        return filename
    for folder in ("templates", "sample_data"):
        cand = Path(folder) / filename
        if cand.exists():
            return str(cand)
    return filename


def issue_date(record):
    return record.get("issue_date") or datetime.now(BD_TZ).date().isoformat()


def mask(acct):
    return "XXXX XXXX " + acct[-4:]


def seal_image(path, opacity=0.88, ref_no=""):
    with Image.open(_resolve_asset(path)) as src:
        img = src.convert("RGBA")
    r, g, b, a = img.split()
    a = a.point(lambda p: int(p * opacity))
    img = Image.merge("RGBA", (r, g, b, a))
    seed = int.from_bytes(hashlib.sha256(ref_no.encode("utf-8")).digest()[:8], "big")
    angle = random.Random(seed).uniform(-12, 12)
    return img.rotate(angle, expand=True)


def build(record, warnings=None):
    if warnings is None:
        warnings = []
    if not record.get("bank"):
        warnings.append(f"{record['ref_no']}: no bank block")
    buf = BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    name_text = record["recipient_name"]
    if any(ord(ch) > 127 for ch in name_text) and Path(BANGLA_FONT_PATH).exists():
        if "NotoSansBengali" not in pdfmetrics.getRegisteredFontNames():
            pdfmetrics.registerFont(TTFont("NotoSansBengali", BANGLA_FONT_PATH))
        c.setFont("NotoSansBengali", 11)
    else:
        c.setFont("Helvetica", 11)
    c.drawString(25 * mm, 230 * mm, name_text)
    acct_no = (record.get("bank") or {}).get("account_number", "")
    c.drawString(25 * mm, 120 * mm, "Account: " + mask(acct_no))
    c.drawString(120 * mm, 55 * mm, issue_date(record))
    c.drawImage(
        ImageReader(seal_image("seal.png", ref_no=record["ref_no"])),
        140 * mm,
        45 * mm,
        width=35 * mm,
        height=35 * mm,
        mask="auto",
    )
    c.save()
    buf.seek(0)
    return buf, warnings


def generate(record, db_path=DB_PATH, out_dir="output"):
    content, warnings = build(record)
    with open(_resolve_asset("letterhead_first.pdf"), "rb") as lh_f:
        letterhead = PdfReader(lh_f).pages[0]
        page = PdfReader(content).pages[0]
        out = PdfWriter()
        dest = out.add_page(letterhead)
        dest.merge_page(page)
        pdf_bytes = BytesIO()
        out.write(pdf_bytes)
    signed = sign_pdf(pdf_bytes.getvalue())
    sha = hashlib.sha256(signed).hexdigest()
    os.makedirs(out_dir, exist_ok=True)
    name = record["ref_no"].replace("/", "_") + ".pdf"
    with open(f"{out_dir}/{name}", "wb") as f:
        f.write(signed)
    with _get_db(db_path) as db:
        db.execute(
            "INSERT OR IGNORE INTO register VALUES (?, ?, ?)",
            (record["ref_no"], name, sha),
        )
        db.commit()
    for w in warnings:
        print(w)
