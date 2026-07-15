# Finding Details in the 2002 Karnataka Voter Rolls

A tool to locate people by name in the Karnataka **2002** electoral rolls published at
[ceo.karnataka.gov.in/voter_list.html](https://ceo.karnataka.gov.in/voter_list.html),
across every "Part" of an Assembly Constituency, without knowing the Part number.

Useful right now for the **SIR** exercise, where you need to find your 2002 entry to
confirm you were on the roll that year.

---

## The problem it solves

- The CEO site downloads **one PDF per Part**, but you must know the Part number.
- A constituency can have **hundreds of Parts** (some cross 1,000).
- The PDFs are **scanned images in Kannada** — no text layer, so you can't Ctrl-F.

## How it works

1. **No CAPTCHA.** The 2002 roll is served from direct, predictable URLs:
   ```
   https://ceo.karnataka.gov.in/uploads/<DISTRICT>/<AC FOLDER>/<PDFNAME>.pdf
   e.g. https://ceo.karnataka.gov.in/uploads/BANGALORE RURAL/AC 97/A0970057.pdf
   ```
   (`A097` → folder `AC 97`; part 57 → file `A0970057.pdf`.)
2. Downloads each Part PDF for the constituency, **one polite request at a time**
   with retries and backoff (the server throttles parallel downloads).
3. **OCRs each page in Kannada** with `tesseract` (`kan` model) at 300 DPI.
4. Matches names on their **consonant skeleton** (vowel marks stripped) so small
   OCR errors in vowel signs still match. e.g. `ಬದ್ರಿನಾಥ್` → skeleton `ಬದರನಥ`.
5. Download + OCR are **interleaved and cached per Part** (`work_<AC>/ocr/*.txt`),
   so searching starts immediately, the job is safe to stop and resume, and
   searching more names later is instant via `--search-only`.

---

## Prerequisites

- **Python 3.9+**
- **poppler** (`pdftoppm`, `pdfinfo`) and **tesseract**:
  - macOS:   `brew install poppler tesseract`
  - Ubuntu:  `sudo apt-get install -y poppler-utils tesseract-ocr`
- **Kannada OCR model** (`kan`): the script **auto-downloads** `kan`+`eng` into a
  local `./models/` folder if tesseract doesn't already have them — no admin needed.
  (System-wide instead: macOS `brew install tesseract-lang`,
  Ubuntu `sudo apt-get install tesseract-ocr-kan`.)

No Python packages required — standard library only.

---

## Usage

### First run for a constituency (download + OCR + search)
```bash
python3 find_voters.py --ac A097 --names Names.txt
```
This downloads all Parts and OCRs every page. It is **safe to stop and resume** —
completed Parts are cached and skipped on the next run.

### Search MORE names later (instant, no re-OCR)
```bash
python3 find_voters.py --ac A097 --names more_names.txt --search-only
```

### Other options
```bash
# choose constituency by name
python3 find_voters.py --district "BANGALORE RURAL" --ac "Doddaballapur" --names Names.txt

# limit to specific parts (e.g. while testing)
python3 find_voters.py --ac A097 --names Names.txt --parts 50-60

--dpi 300         # render resolution (default 300; lower = faster, less accurate)
--workers N       # parallel OCR workers (default = CPU cores - 2)
--dl-workers N    # parallel downloads (default 3; higher risks server throttling)
--out DIR         # working dir (default ./work_<AC>)
```

### Finding a household (when a name is too common)

A common given name matches many unrelated voters. If you're looking for a
*household* — a married couple, a parent and child — the reliable signal is that
its members appear on the **same page** and are recorded as relatives of each
other. After the OCR cache is built, run:

```bash
python3 find_couple.py --ac A097 --names Names.txt
```

It reports every page where **all** your target names co-occur (the household
block), which collapses a pile of single-name false positives into the one right
answer.

### `Names.txt` format
UTF-8, one target per line. A `Label:` prefix is optional. **Names must be in Kannada**
(that's what the rolls contain). Type them, or copy from a known entry.
```
Father: ಬಿ ಬದ್ರಿನಾಥ್
Mother: ಬಿ ಸುಜಯ
```
> Tip: short names (2–3 consonants) get false positives because the skeleton is
> short. Prefer the longest distinctive name as your anchor, and use
> `find_couple.py` to require the whole household on one page.

### Output
- Matches print to the console and are saved to `work_<AC>/hits.json`
  (each hit: label, target, part, page, and the full OCR'd line).
- Each roll line is: `serial · house# · name · relation · relative-name · sex · age · voterID`.
  Relations: `ತಂದೆ`=father, `ತಾಯಿ`=mother, `ಗಂಡ`=husband; sex `ಗಂ`=male, `ಹೆಂ`=female.

---

## Notes

- This is the **2002** roll (ages are as of 1/1/2002). For current voter details,
  use [electoralsearch.eci.gov.in](https://electoralsearch.eci.gov.in) or the
  present-day rolls — this tool targets the 2002 archive specifically.
- `ac_master.json` (all 224 Karnataka constituencies: district, code, name,
  #parts) is included, so it works for any constituency out of the box.

## Files
```
find_voters.py    the main tool: download + OCR + search (stdlib only)
find_couple.py    household matcher: find co-occurring names on one page
ac_master.json    all 224 Karnataka constituencies (district, code, name, #parts)
Names.txt         your search targets (Kannada)
work_<AC>/        per-constituency downloads + OCR cache (git-ignored)
```

## Privacy
Electoral rolls are public records, but they contain personal data (names, ages,
voter IDs). This repo ships **only the tool** — the downloaded PDFs, the OCR cache
(`work_*/`), and any search output (`results/`, `hits.json`) are git-ignored so
you never accidentally publish someone's roll data. Please use it responsibly.
