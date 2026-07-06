#!/usr/bin/env python3
"""
Phase 0 — Content Normalization & Rights Tagging (dry run).

Walks content roots, validates each filename against the naming convention
    <type>_<topic>_<subtopic>_<year>_<lang>_<rights>.<ext>
and builds content_index.sqlite. Never renames or moves files. Anything that
doesn't match the convention is indexed with rights=restricted and written to
the exception log for manual correction (fail-safe: no silent leaks).

--overrides accepts a CSV (path,type,topic,subtopic,year,lang,rights,note) for
files that are intentionally left unrenamed (e.g. Jellyfin episodes, whose
on-disk names Jellyfin itself depends on for metadata matching). An override
supplies tagging fields without changing naming_compliant, which still
reflects the literal filename.
"""
import argparse
import csv
import hashlib
import os
import re
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent

RIGHTS_VALUES = ("public", "licensed-personal", "restricted")

NAME_RE = re.compile(
    r"^(?P<type>[a-z0-9]+)"
    r"_(?P<topic>[a-z0-9]+(?:-[a-z0-9]+)*)"
    r"_(?P<subtopic>[a-z0-9]+(?:-[a-z0-9]+)*)"
    r"_(?P<year>\d{4})"
    r"_(?P<lang>[a-z]{2})"
    r"_(?P<rights>public|licensed-personal|restricted)"
    r"\.(?P<ext>[a-z0-9]+)$"
)

DEFAULT_ROOTS = {
    "/srv/jellyfin/movies": "video",
    "/srv/jellyfin/tv": "video",
    "/srv/jellyfin/kids": "video",
    "/srv/jellyfin/music": "audio",
    "/srv/jellyfin/audiobooks": "audiobook",
    "/srv/jellyfin/photos": "photo",
    "/srv/calibre/library": "epub",
    "/srv/kiwix/zims": "zim",
}

EXCLUDE_NAMES = {"metadata.db"}

SCHEMA = """
CREATE TABLE IF NOT EXISTS content_index (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    path TEXT NOT NULL UNIQUE,
    type TEXT,
    topic TEXT,
    subtopic TEXT,
    year TEXT,
    lang TEXT,
    rights TEXT NOT NULL,
    size INTEGER NOT NULL,
    checksum TEXT,
    summary TEXT,
    naming_compliant INTEGER NOT NULL,
    tag_source TEXT NOT NULL,
    indexed_at TEXT NOT NULL
);
"""


def sha256_of(path: Path, chunk_size: int = 1024 * 1024) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(chunk_size), b""):
            h.update(chunk)
    return h.hexdigest()


def classify(path: Path, overrides: dict):
    """Return (fields_dict, compliant, tag_source) for one file."""
    m = NAME_RE.match(path.name)
    if m:
        return m.groupdict(), True, "filename"

    override = overrides.get(str(path))
    if override:
        fields = {
            "type": override.get("type") or None,
            "topic": override.get("topic") or None,
            "subtopic": override.get("subtopic") or None,
            "year": override.get("year") or None,
            "lang": override.get("lang") or None,
            "rights": override.get("rights") or "restricted",
        }
        return fields, False, "override"

    return {
        "type": None,
        "topic": None,
        "subtopic": None,
        "year": None,
        "lang": None,
        "rights": "restricted",
    }, False, "fail_safe_default"


def load_overrides(path):
    if not path:
        return {}
    overrides = {}
    with open(path, newline="") as f:
        for row in csv.DictReader(f):
            overrides[row["path"]] = row
    return overrides


def iter_files(roots):
    for root in roots:
        root_path = Path(root)
        if not root_path.is_dir():
            print(f"warn: root not found, skipping: {root}", file=sys.stderr)
            continue
        for dirpath, dirnames, filenames in os.walk(root_path):
            dirnames[:] = [d for d in dirnames if not d.startswith(".")]
            for fname in filenames:
                if fname.startswith(".") or fname in EXCLUDE_NAMES:
                    continue
                yield Path(dirpath) / fname


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--roots", nargs="*", default=list(DEFAULT_ROOTS.keys()),
                     help="Directories to scan (default: Jellyfin/Calibre/Kiwix content dirs)")
    ap.add_argument("--db", default=str(SCRIPT_DIR / "content_index.sqlite"),
                     help="Path to content_index.sqlite (created/updated)")
    ap.add_argument("--exception-log", default=str(SCRIPT_DIR / "content-rename-exceptions.csv"),
                     help="CSV of files that don't match the naming convention")
    ap.add_argument("--no-checksum", action="store_true",
                     help="Skip sha256 checksums (faster, for a quick first pass)")
    ap.add_argument("--overrides", default=None,
                     help="CSV (path,type,topic,subtopic,year,lang,rights,note) for "
                          "files intentionally left unrenamed")
    args = ap.parse_args()

    overrides = load_overrides(args.overrides)

    conn = sqlite3.connect(args.db)
    conn.execute(SCHEMA)
    conn.commit()

    now = datetime.now(timezone.utc).isoformat()
    total = compliant = noncompliant = 0
    exceptions = []

    for path in iter_files(args.roots):
        fields, is_compliant, tag_source = classify(path, overrides)
        try:
            size = path.stat().st_size
        except OSError as e:
            print(f"warn: could not stat {path}: {e}", file=sys.stderr)
            continue

        checksum = None if args.no_checksum else sha256_of(path)

        conn.execute(
            """INSERT INTO content_index
               (path, type, topic, subtopic, year, lang, rights, size, checksum,
                summary, naming_compliant, tag_source, indexed_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, ?, ?, ?)
               ON CONFLICT(path) DO UPDATE SET
                 type=excluded.type, topic=excluded.topic, subtopic=excluded.subtopic,
                 year=excluded.year, lang=excluded.lang, rights=excluded.rights,
                 size=excluded.size, checksum=excluded.checksum,
                 naming_compliant=excluded.naming_compliant, tag_source=excluded.tag_source,
                 indexed_at=excluded.indexed_at
            """,
            (
                str(path), fields["type"], fields["topic"], fields["subtopic"],
                fields["year"], fields["lang"], fields["rights"], size, checksum,
                int(is_compliant), tag_source, now,
            ),
        )

        total += 1
        if is_compliant:
            compliant += 1
        else:
            noncompliant += 1
            if tag_source == "fail_safe_default":
                suggested_type = None
                for root, t in DEFAULT_ROOTS.items():
                    if str(path).startswith(root):
                        suggested_type = t
                        break
                exceptions.append({
                    "path": str(path),
                    "suggested_type": suggested_type or "",
                    "reason": "filename does not match <type>_<topic>_<subtopic>_<year>_<lang>_<rights>.<ext>",
                    "assigned_rights": "restricted",
                })

    conn.commit()
    conn.close()

    with open(args.exception_log, "w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=["path", "suggested_type", "reason", "assigned_rights"])
        writer.writeheader()
        writer.writerows(exceptions)

    print(f"Scanned:       {total}")
    print(f"Compliant:     {compliant}")
    print(f"Non-compliant: {noncompliant}  ({len(exceptions)} unreviewed, see {args.exception_log})")
    print(f"Index:         {args.db}")


if __name__ == "__main__":
    main()
