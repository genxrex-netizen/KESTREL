#!/usr/bin/env python3
"""
Generate content-indexer.py's --overrides CSV for Batch 7 (CD3WD, Survivor
Library, FEMA/Army). None of these filenames match the naming convention
(<type>_<topic>_<subtopic>_<year>_<lang>_<rights>.<ext>) and there are tens
of thousands of them, so hand-editing per-file is not an option — this walks
the three source trees and derives topic/subtopic from directory structure.

All three sets are freely-licensed / public-domain mirrors (archive.org),
same rights tier as the Kiwix ZIMs: rights=public.

Only indexes the real readable documents, not archive.org's OCR/scan
derivative junk (jp2 zips, hocr/chocr, scandata.xml, page_numbers.json, etc.)
or Survivor Library's category index.html pages.
"""
import csv
import re
from pathlib import Path

BASE = Path.home() / "ebook-sideload-incoming" / "batch7"
OUT = Path(__file__).resolve().parent / "batch7-overrides.csv"

FIELDS = ["path", "type", "topic", "subtopic", "year", "lang", "rights", "note"]


def slugify(name):
    name = re.sub(r"[^a-zA-Z0-9]+", "-", name).strip("-").lower()
    return name or "misc"


def cd3wd_rows():
    root = BASE / "cd3wd-extracted"
    for set_dir in sorted(root.iterdir()):
        if not set_dir.is_dir():
            continue
        topic = f"cd3wd-{slugify(set_dir.name.replace('cd3wd-', ''))}"
        for iso_dir in sorted(set_dir.iterdir()):
            if not iso_dir.is_dir():
                continue
            # iso_dir.name e.g. "1001_cd3wd" (core, no descriptive suffix) or
            # "CD3WD_1149_HS_SCIENCE" (high-school/misc, descriptive suffix).
            m = re.match(r"^(?:CD3WD_)?\d+_?(.*)$", iso_dir.name)
            suffix = m.group(1) if m and m.group(1) else iso_dir.name
            subtopic = slugify(suffix) if suffix else "core"
            for pdf in iso_dir.rglob("*.pdf"):
                yield {
                    "path": str(pdf), "type": "pdf", "topic": topic,
                    "subtopic": subtopic, "year": "", "lang": "en",
                    "rights": "public", "note": "batch7-cd3wd",
                }


def survivor_library_rows():
    root = BASE / "survivor-library" / "SurvivalLibrary" / "library"
    for category_dir in sorted(root.iterdir()):
        if not category_dir.is_dir():
            continue
        subtopic = slugify(category_dir.name)
        for pdf in category_dir.rglob("*.pdf"):
            yield {
                "path": str(pdf), "type": "pdf", "topic": "survivor-library",
                "subtopic": subtopic, "year": "", "lang": "en",
                "rights": "public", "note": "batch7-survivor-library",
            }


def fema_army_rows():
    root = BASE / "fema-army"
    for doc in root.iterdir():
        if not doc.is_file() or doc.suffix.lower() not in (".pdf", ".epub"):
            continue
        yield {
            "path": str(doc), "type": doc.suffix.lower().lstrip("."),
            "topic": "fema-army", "subtopic": "field-manual", "year": "",
            "lang": "en", "rights": "public", "note": "batch7-fema-army",
        }


def main():
    rows = list(cd3wd_rows()) + list(survivor_library_rows()) + list(fema_army_rows())
    with OUT.open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=FIELDS)
        writer.writeheader()
        writer.writerows(rows)
    by_topic = {}
    for r in rows:
        by_topic[r["topic"]] = by_topic.get(r["topic"], 0) + 1
    print(f"Wrote {len(rows)} rows to {OUT}")
    for topic, n in sorted(by_topic.items()):
        print(f"  {topic}: {n}")


if __name__ == "__main__":
    main()
