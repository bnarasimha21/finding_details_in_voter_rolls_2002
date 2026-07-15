#!/usr/bin/env python3
"""
find_voters.py - Search the Karnataka 2002 electoral rolls (ceo.karnataka.gov.in)
for one or more voters by name, across every "Part" of an Assembly Constituency.

Why this exists: the CEO site lets you download a PDF per Part, but you have to
know the Part number. There can be ~200 Parts per constituency and the PDFs are
scanned images in Kannada (no text layer). This tool downloads all Parts, OCRs
them in Kannada, and finds your target names for you.

Key facts it relies on:
  * The 2002 roll is served from DIRECT, CAPTCHA-FREE URLs:
      https://ceo.karnataka.gov.in/uploads/<DISTRICT>/<AC FOLDER>/<PDFNAME>.pdf
    e.g.  .../uploads/BANGALORE RURAL/AC 97/A0970057.pdf
  * PDFs are image-only -> we OCR with tesseract + the Kannada (`kan`) model.
  * Names are matched on their CONSONANT SKELETON (vowel marks stripped) so small
    OCR errors in the vowel signs don't cause misses.

WORKFLOW (this is the important part for resuming on another machine):
  1. OCR is expensive but is CACHED to ./ocr/<accode>_<part>.txt. Do it once.
  2. Searching cached OCR for new names is instant. Use --search-only to add
     more names later without re-OCRing anything.

USAGE
  # Full run: download + OCR + search (first time for a constituency)
  python3 find_voters.py --ac A097 --names names.txt

  # Later, search MORE names against the already-OCR'd cache (fast, no re-OCR)
  python3 find_voters.py --ac A097 --names more_names.txt --search-only

  # Pick a constituency by name instead of code
  python3 find_voters.py --district "BANGALORE RURAL" --ac "Doddaballapur" --names names.txt

names.txt format (one target per line; label optional, UTF-8 Kannada):
  Father: ಬಿ ಬದ್ರಿನಾಥ್
  Mother: ಬಿ ಸುಜಯ
  ಸೌಮ್ಯ                      # a bare name with no label is fine too

See README.md for prerequisites and the full story.
"""
import argparse, json, os, re, subprocess, sys, tempfile, time
import urllib.request, urllib.error, urllib.parse
from concurrent.futures import ThreadPoolExecutor, ProcessPoolExecutor, as_completed

HERE = os.path.dirname(os.path.abspath(__file__))
BASE_URL = "https://ceo.karnataka.gov.in/uploads"
MASTER = os.path.join(HERE, "ac_master.json")

# ---------- Kannada normalization: strip combining marks + whitespace ----------
_MARKS = set(range(0x0C82, 0x0C84)) | {0x0CBC} | set(range(0x0CBE, 0x0CCD + 1)) \
         | {0x0CD5, 0x0CD6, 0x0CE2, 0x0CE3, 0x200C, 0x200D}
def skeleton(s: str) -> str:
    return "".join(ch for ch in s if ord(ch) not in _MARKS and not ch.isspace())

# ---------- constituency lookup + URL construction (ported from the site JS) ----
def load_master():
    with open(MASTER, encoding="utf-8") as f:
        return json.load(f)

def find_ac(master, district, ac):
    ac_l = (ac or "").strip().lower()
    dist_l = (district or "").strip().lower()
    for row in master:
        if dist_l and row["district"].lower() != dist_l:
            continue
        if ac_l in (row["ac_code"].lower(), row["ac_name"].lower()):
            return row
    # fallback: match ac_code ignoring case / ac_name substring
    for row in master:
        if ac_l and (ac_l == row["ac_code"].lower() or ac_l in row["ac_name"].lower()):
            return row
    return None

def ac_folder(ac_code, district):
    normalized = ac_code[1:].lstrip("0") or "0"
    folder = ac_code[0] + "C " + normalized          # "A097" -> "AC 97"
    if district == "GULBARGA" and folder in ("AC 7", "AC 8", "AC 9"):
        folder = "AC 0" + folder.split()[1]           # special mapping
    return folder

def pdf_name(ac_code, part):
    serial = f"{part:03d}"
    return f"{ac_code}0{serial}.pdf" if part < 1000 else f"{ac_code}{serial}.pdf"

def pdf_url(district, ac_code, part):
    folder = ac_folder(ac_code, district)
    name = pdf_name(ac_code, part)
    raw = f"{BASE_URL}/{district}/{folder}/{name}"
    return urllib.parse.quote(raw, safe=":/")

# ---------- tesseract / kannada setup (admin-free, local models dir) ------------
def ensure_kannada():
    """Return env with a working kan+eng tessdata, downloading models locally if needed."""
    env = dict(os.environ)
    try:
        langs = subprocess.run(["tesseract", "--list-langs"], capture_output=True,
                               text=True, env=env).stdout
        if "kan" in langs and "eng" in langs:
            return env
    except FileNotFoundError:
        sys.exit("ERROR: tesseract not found. Install it (see README): brew install tesseract poppler")
    # download into ./models and point TESSDATA_PREFIX there
    models = os.path.join(HERE, "models")
    os.makedirs(models, exist_ok=True)
    base = "https://github.com/tesseract-ocr/tessdata_best/raw/main"
    for lang in ("eng", "kan"):
        dst = os.path.join(models, f"{lang}.traineddata")
        if not os.path.exists(dst) or os.path.getsize(dst) < 100000:
            print(f"  downloading {lang}.traineddata ...", flush=True)
            urllib.request.urlretrieve(f"{base}/{lang}.traineddata", dst)
    env["TESSDATA_PREFIX"] = models
    return env

# ---------- download / ocr ------------------------------------------------------
def download_part(args):
    district, ac_code, part, pdf_dir = args
    dst = os.path.join(pdf_dir, pdf_name(ac_code, part))
    if os.path.exists(dst) and os.path.getsize(dst) > 2000:
        return (part, "cached")
    # The CEO server drops connections (RemoteDisconnected) under concurrency,
    # so retry transient/connection errors with exponential backoff. A real 404
    # (part number doesn't exist) is returned immediately without retrying.
    last = "err:Unknown"
    for attempt in range(5):
        try:
            req = urllib.request.Request(pdf_url(district, ac_code, part),
                                         headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=120) as r:
                data = r.read()
            if data[:4] != b"%PDF":
                return (part, "notpdf")
            with open(dst, "wb") as f:
                f.write(data)
            return (part, "ok")
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return (part, "http404")
            last = f"http{e.code}"
        except Exception as e:
            last = f"err:{type(e).__name__}"
        time.sleep(1.5 * (2 ** attempt) + 0.3 * part % 1)  # backoff + jitter
    return (part, last)

def page_count(pdf):
    try:
        out = subprocess.run(["pdfinfo", pdf], capture_output=True, text=True, timeout=60).stdout
        m = re.search(r"Pages:\s+(\d+)", out)
        return int(m.group(1)) if m else 0
    except Exception:
        return 0

_ENV = None  # set in worker via initializer
def _init_worker(env):
    global _ENV
    _ENV = env

def ocr_one_page(args):
    pdf, page, dpi = args
    with tempfile.TemporaryDirectory() as td:
        pref = os.path.join(td, "p")
        try:
            subprocess.run(["pdftoppm", "-png", "-r", str(dpi), "-f", str(page),
                            "-l", str(page), "-singlefile", pdf, pref],
                           capture_output=True, timeout=240, env=_ENV)
            png = pref + ".png"
            if not os.path.exists(png):
                return (page, "")
            res = subprocess.run(["tesseract", png, "stdout", "-l", "kan+eng"],
                                 capture_output=True, text=True, timeout=240, env=_ENV)
            return (page, res.stdout)
        except Exception:
            return (page, "")

def ocr_part(pdf, ocr_txt, dpi, workers, env):
    """OCR every page of one part into a cached text file. Skips if cache exists."""
    if os.path.exists(ocr_txt) and os.path.getsize(ocr_txt) > 50:
        return "cached"
    n = page_count(pdf)
    if n == 0:
        return "nopages"
    tasks = [(pdf, pg, dpi) for pg in range(1, n + 1)]
    pages = {}
    with ProcessPoolExecutor(max_workers=workers, initializer=_init_worker,
                             initargs=(env,)) as ex:
        for pg, txt in ex.map(ocr_one_page, tasks):
            pages[pg] = txt
    with open(ocr_txt, "w", encoding="utf-8") as f:
        for pg in sorted(pages):
            f.write(f"\n----- PAGE {pg} -----\n{pages[pg]}")
    return "ok"

# ---------- search --------------------------------------------------------------
def load_targets(path):
    targets = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            if ":" in line:
                label, name = line.split(":", 1)
                label, name = label.strip(), name.strip()
            else:
                label, name = "", line
            sk = skeleton(name)
            if sk:
                targets.append({"label": label, "name": name, "skeleton": sk})
    return targets

def search_cache(ocr_dir, ac_code, targets):
    hits = []
    for fn in sorted(os.listdir(ocr_dir)):
        if not fn.startswith(ac_code + "_") or not fn.endswith(".txt"):
            continue
        part = int(re.search(r"_(\d+)\.txt$", fn).group(1))
        page = None
        for line in open(os.path.join(ocr_dir, fn), encoding="utf-8"):
            m = re.match(r"----- PAGE (\d+) -----", line)
            if m:
                page = int(m.group(1)); continue
            n = skeleton(line)
            for t in targets:
                if t["skeleton"] and t["skeleton"] in n:
                    hits.append({"label": t["label"], "target": t["name"],
                                 "part": part, "page": page, "line": line.strip()})
    return hits

# ---------- main ----------------------------------------------------------------
def main():
    ap = argparse.ArgumentParser(description="Find voters in Karnataka 2002 rolls.")
    ap.add_argument("--district", default="", help='e.g. "BANGALORE RURAL" (optional if --ac is a code)')
    ap.add_argument("--ac", required=True, help='AC code like A097 or name like "Doddaballapur"')
    ap.add_argument("--names", required=True, help="path to names file (UTF-8 Kannada)")
    ap.add_argument("--parts", default="", help='part range e.g. "1-194" or "57" (default: all)')
    ap.add_argument("--dpi", type=int, default=300, help="render DPI (default 300)")
    ap.add_argument("--workers", type=int, default=max(2, (os.cpu_count() or 4) - 2))
    ap.add_argument("--dl-workers", type=int, default=3, help="parallel PDF downloads (default 3; the CEO server drops connections above ~4)")
    ap.add_argument("--search-only", action="store_true", help="skip download+OCR, search existing cache")
    ap.add_argument("--out", default="", help="output dir (default ./work_<accode>)")
    args = ap.parse_args()

    master = load_master()
    row = find_ac(master, args.district, args.ac)
    if not row:
        sys.exit(f"Constituency not found for district={args.district!r} ac={args.ac!r}")
    ac_code, district, total = row["ac_code"], row["district"], row["total_parts"]
    print(f"AC {ac_code} {row['ac_name']} ({district}), {total} parts")

    out = args.out or os.path.join(HERE, f"work_{ac_code}")
    pdf_dir = os.path.join(out, "pdfs"); ocr_dir = os.path.join(out, "ocr")
    os.makedirs(pdf_dir, exist_ok=True); os.makedirs(ocr_dir, exist_ok=True)

    if args.parts:
        if "-" in args.parts:
            a, b = args.parts.split("-"); parts = range(int(a), int(b) + 1)
        else:
            parts = [int(args.parts)]
    else:
        parts = range(1, total + 1)

    targets = load_targets(args.names)
    print("Targets:", [(t["label"], t["name"], t["skeleton"]) for t in targets])

    if not args.search_only:
        env = ensure_kannada()
        # Interleave download + OCR per part. This starts producing searchable
        # OCR immediately (so incremental --search-only finds hits early), and
        # keeps the CEO server to ~1 in-flight request at a time, which avoids
        # the 503 / RemoteDisconnected throttling seen with parallel downloads.
        # Both stages are cached per part, so it is safe to stop and resume.
        print("=== download + OCR (interleaved, cached, resumable) ===")
        parts_list = list(parts)
        for i, p in enumerate(parts_list, 1):
            pdf = os.path.join(pdf_dir, pdf_name(ac_code, p))
            if not (os.path.exists(pdf) and os.path.getsize(pdf) > 2000):
                _, status = download_part((district, ac_code, p, pdf_dir))
                if status not in ("ok", "cached"):
                    print(f"  part {p:03d}: dl {status}   ({i}/{len(parts_list)})", flush=True)
                    continue
            txt = os.path.join(ocr_dir, f"{ac_code}_{p:03d}.txt")
            st = ocr_part(pdf, txt, args.dpi, args.workers, env)
            print(f"  part {p:03d}: ocr {st}   ({i}/{len(parts_list)})", flush=True)

    print("=== searching ===")
    hits = search_cache(ocr_dir, ac_code, targets)
    hits_path = os.path.join(out, "hits.json")
    json.dump(hits, open(hits_path, "w"), ensure_ascii=False, indent=1)
    if not hits:
        print("No matches. (If OCR isn't done yet, run without --search-only first.)")
    for h in hits:
        tag = f"[{h['label']}] " if h["label"] else ""
        print(f"{tag}{h['target']}  ->  Part {h['part']:03d} page {h['page']}: {h['line']}")
    print(f"\n{len(hits)} hit(s). Full details: {hits_path}")

if __name__ == "__main__":
    main()
