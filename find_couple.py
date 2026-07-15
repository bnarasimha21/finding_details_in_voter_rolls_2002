#!/usr/bin/env python3
"""find_couple.py - find a HOUSEHOLD (two or more people together) in the cache.

Single-name search over the rolls is noisy: a common given name matches many
unrelated voters. When you are really looking for a *household* - a married
couple, parent and child, etc. - the reliable signal is that the members appear
on the SAME page, and are recorded as relatives of one another.

This scans the OCR cache produced by find_voters.py and reports every page where
ALL of your target names co-occur (the household block). It also lists the
standalone hits for the most distinctive target so you can eyeball near-misses.

Run find_voters.py first (to build the OCR cache), then:

    python3 find_couple.py --ac A097 --names names.txt

names.txt uses the same format as find_voters.py (one target per line, optional
"Label:" prefix, UTF-8 Kannada). Put the people you expect to share a household.
"""
import argparse, os, re, sys
import find_voters as fv


def rows_by_page(path):
    page, out = None, {}
    for line in open(path, encoding="utf-8"):
        m = re.match(r"----- PAGE (\d+) -----", line)
        if m:
            page = int(m.group(1)); out.setdefault(page, [])
        elif page is not None and line.strip():
            out[page].append(line.strip())
    return out


def main():
    ap = argparse.ArgumentParser(description="Find a household (co-occurring names) in the OCR cache.")
    ap.add_argument("--district", default="", help='e.g. "BANGALORE RURAL" (optional if --ac is a code)')
    ap.add_argument("--ac", required=True, help='AC code like A097 or a name like "Doddaballapur"')
    ap.add_argument("--names", required=True, help="path to names file (UTF-8 Kannada)")
    ap.add_argument("--out", default="", help="working dir (default ./work_<accode>)")
    args = ap.parse_args()

    row = fv.find_ac(fv.load_master(), args.district, args.ac)
    if not row:
        sys.exit(f"Constituency not found for district={args.district!r} ac={args.ac!r}")
    ac_code = row["ac_code"]
    out = args.out or os.path.join(os.path.dirname(os.path.abspath(__file__)), f"work_{ac_code}")
    ocr_dir = os.path.join(out, "ocr")
    if not os.path.isdir(ocr_dir):
        sys.exit(f"No OCR cache at {ocr_dir}. Run find_voters.py for this AC first.")

    targets = fv.load_targets(args.names)
    if len(targets) < 2:
        sys.exit("Give at least two names in the names file to match a household.")
    # most distinctive target = the one with the longest consonant skeleton
    anchor = max(targets, key=lambda t: len(t["skeleton"]))
    print("Targets:", [(t["label"], t["name"]) for t in targets])

    couples, anchor_rows = [], []
    for fn in sorted(os.listdir(ocr_dir)):
        if not (fn.startswith(ac_code + "_") and fn.endswith(".txt")):
            continue
        part = int(re.search(r"_(\d+)\.txt$", fn).group(1))
        for page, rows in rows_by_page(os.path.join(ocr_dir, fn)).items():
            present = {}
            for t in targets:
                hit = [r for r in rows if t["skeleton"] and t["skeleton"] in fv.skeleton(r)]
                if hit:
                    present[t["name"]] = hit
                if t is anchor:
                    for r in hit:
                        anchor_rows.append((part, page, r))
            if len(present) == len(targets):            # every name on the same page
                couples.append((part, page, present))

    print(f"\npages with ALL names together: {len(couples)}; "
          f"standalone '{anchor['name']}' rows: {len(anchor_rows)}")
    for part, page, present in couples:
        print(f"\n=== CANDIDATE HOUSEHOLD  Part {part:03d}  page {page} ===")
        for name, hits in present.items():
            for r in hits:
                print(f"  [{name}] {r}")
    if anchor_rows and not couples:
        print(f"\n--- standalone '{anchor['name']}' rows (no full household found) ---")
        for part, page, r in anchor_rows:
            print(f"  P{part:03d} pg{page}: {r}")


if __name__ == "__main__":
    main()
