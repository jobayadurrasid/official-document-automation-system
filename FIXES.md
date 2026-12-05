# Question 10: Bug Fixes in `legacy_generator.py`

All line numbers below refer to the original `legacy_generator.py` provided in the exam prompt.

---

### 1. Global SQLite connection, missing `commit()`, and non-atomic duplicate check
- **Line(s):** `12` (`DB = sqlite3.connect("register.db")`) and `59–61` (`exists = DB.execute(...)`, `DB.execute("INSERT ...")`)
- **What was wrong:**
  1. A single module-level `sqlite3.connect()` handle was shared across 4 parallel workers without `timeout`, `WAL` mode, or table schema `UNIQUE(ref_no)`.
  2. `SELECT 1` followed by `INSERT` is a TOCTOU race condition under concurrent workers.
  3. `DB.commit()` was never called, so inserts could be lost or rolled back.
- **Why it caused the symptom:** In batch mode with 4 workers, two workers could both pass `SELECT 1` before either inserted, creating duplicate rows in `register.db`.
- **Fix:** Replaced the global `DB` with `_get_db(db_path)` opening a short-lived connection per call (`timeout=30.0`, `PRAGMA journal_mode=WAL;`), added `UNIQUE` on `ref_no`, used `INSERT OR IGNORE`, and called `db.commit()`.

---

### 2. Wrong timezone in `issue_date()` (UTC instead of Bangladesh `UTC+6`)
- **Line(s):** `16` (`datetime.utcnow().date().isoformat()`)
- **What was wrong:** Used UTC time instead of Bangladesh Standard Time (`UTC+6`).
- **Why it caused the symptom:** Between `00:00` and `05:59` AM Bangladesh time, UTC is still `18:00–23:59` of the previous day, so letters generated before 6 AM showed yesterday's date.
- **Fix:** Replaced `datetime.utcnow()` with `datetime.now(timezone(timedelta(hours=6)))`.

---

### 3. Reversed slice in `mask()`
- **Line(s):** `20` (`return "XXXX XXXX " + acct[:-4]`)
- **What was wrong:** Sliced `acct[:-4]` (everything *except* the last 4 digits) instead of `acct[-4:]` (the last 4 digits).
- **Why it caused the symptom:** The bank box displayed the leading digits of the account number instead of the last 4.
- **Fix:** Changed `acct[:-4]` to `acct[-4:]`.

---

### 4. Stripping alpha channel and unclosed image file in `seal_image()`
- **Line(s):** `24` (`img = Image.open(path).convert("RGB")`)
- **What was wrong:** Converted `seal.png` to `RGB` (discarding transparency) and left the `Image` file handle open.
- **Why it caused the symptom:** Lost the transparent background around the round seal and leaked file descriptors.
- **Fix:** Opened `seal.png` with a `with Image.open(...) as src:` context manager and converted to `"RGBA"`.

---

### 5. `putalpha(int(opacity))` made the seal completely invisible
- **Line(s):** `25` (`img.putalpha(int(opacity))`)
- **What was wrong:** `opacity` is `0.88` (a `0.0–1.0` float), while `Image.putalpha()` expects an integer `0–255`. `int(0.88)` evaluates to `0`, setting every pixel's alpha to `0` (100% transparent).
- **Why it caused the symptom:** The seal did not appear on the PDF at all.
- **Fix:** Multiplied the existing alpha channel by `opacity`: `a = a.point(lambda p: int(p * opacity))` so transparent regions stay transparent and seal ink renders at 88% opacity.

---

### 6. Non-deterministic seal rotation angle
- **Line(s):** `26` (`angle = random.uniform(-12, 12) if hash(path) % 2 else random.uniform(-12, 12)`)
- **What was wrong:** Both branches called the global unseeded `random.uniform(-12, 12)`, `hash(path)` is randomized per Python process (`PYTHONHASHSEED`), and `ref_no` was not passed at all.
- **Why it caused the symptom:** Every regeneration of the same letter produced a different seal angle.
- **Fix:** Added `ref_no` parameter to `seal_image()` and seeded `random.Random(seed)` deterministically from `hashlib.sha256(ref_no.encode("utf-8")).digest()`.

---

### 7. Mutable default argument `warnings=[]` in `build()`
- **Line(s):** `30` (`def build(record, warnings=[]):`)
- **What was wrong:** Python evaluates default mutable arguments once at function definition time, so all calls without an explicit `warnings` argument share the same list.
- **Why it caused the symptom:** Any warning appended during letter 1 remained in `warnings` and was printed for letter 2, 3, etc.
- **Fix:** Changed signature to `def build(record, warnings=None):` and initialized `if warnings is None: warnings = []`.

---

### 8. Hidden bug: `build()` crashed when `record["bank"]` was missing
- **Line(s):** `31–32` and `37` (`record["bank"]["account_number"]`)
- **What was wrong:** Line `31–32` logged a warning if `record.get("bank")` was missing, but line `37` immediately indexed `record["bank"]["account_number"]`, raising `KeyError`/`TypeError`.
- **Why it caused the symptom:** Letters without a bank block crashed instead of logging the warning cleanly.
- **Fix:** Safely read `acct_no = (record.get("bank") or {}).get("account_number", "")`.

---

### 9. Bangla names stripped/rendered as empty boxes
- **Line(s):** `35–36` (`c.setFont("Helvetica", 11)` and `record["recipient_name"].encode("ascii", "ignore").decode()`)
- **What was wrong:** `.encode("ascii", "ignore")` stripped all non-ASCII Bangla characters, and `Helvetica` lacks Bangla glyphs (producing empty boxes `□` if not stripped).
- **Why it caused the symptom:** Bangla recipient names disappeared or rendered as tofu/empty boxes.
- **Fix:** Removed `.encode("ascii", "ignore").decode()` and registered `NotoSansBengali-Regular.ttf` via `reportlab.pdfbase.ttfonts.TTFont` when non-ASCII characters are present.

---

### 10. Unclosed letterhead file handle (`Too many open files`) & `pypdf` merge order
- **Line(s):** `47–49` (`letterhead = PdfReader(open("letterhead_first.pdf", "rb")).pages[0]` and `letterhead.merge_page(page)`)
- **What was wrong:** `open("letterhead_first.pdf", "rb")` was never closed, leaking one file descriptor per letter. Also `merge_page` was called on a standalone page before adding to `PdfWriter`.
- **Why it caused the symptom:** After ~250 letters, the process hit the OS open-file limit (`OSError: [Errno 24] Too many open files`).
- **Fix:** Wrapped `open(...)` in a `with` block and added the letterhead page to `PdfWriter` (`dest = out.add_page(letterhead); dest.merge_page(page)`).

---

### 11. SHA-256 computed *before* `sign_pdf()` instead of *after*
- **Line(s):** `54–55` (`sha = hashlib.sha256(pdf_bytes.getvalue()).hexdigest()` before `signed = sign_pdf(...)`)
- **What was wrong:** Stored the SHA-256 of the *unsigned* PDF bytes in `register.db`, while writing the *signed* PDF bytes to disk.
- **Why it caused the symptom:** `/verify` compared the register SHA-256 against the signed PDF on disk and failed for every letter, even untouched ones.
- **Fix:** Moved `sha = hashlib.sha256(signed).hexdigest()` to **after** `signed = sign_pdf(pdf_bytes.getvalue())`.

---

### 12. Hidden bug: missing `output/` directory creation
- **Line(s):** `57` (`with open(f"output/{name}", "wb") as f:`)
- **What was wrong:** Assumed `output/` already existed.
- **Why it caused the symptom:** Crashed with `FileNotFoundError` if `output/` had not been created beforehand.
- **Fix:** Added `os.makedirs(out_dir, exist_ok=True)`.
