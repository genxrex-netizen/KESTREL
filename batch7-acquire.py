#!/usr/bin/env python3
"""
Unattended Batch 7 acquisition — GoBox-Redesign-Master.md Phase 0.5.5, Batch 7.

Downloads all three CD3WD sets, the Survivor Library mirror, and the
FEMA/Army manuals collection from their archive.org source items into
~/ebook-sideload-incoming/batch7/<label>/, using archive.org's metadata API
for file listings and resumable curl -C - for transfer. Safe to re-run:
already-complete files are skipped by size, verified by md5 once downloaded.

~220GB / 25000+ files across 5 items. NOT meant to run inside a Claude
session — this is a multi-hour-to-overnight job. Launch it detached:

    nohup python3 ~/mesh-hub/batch7-acquire.py > ~/mesh-hub/batch7-acquire.out 2>&1 &
    disown

or as a transient systemd unit that survives logout:

    systemd-run --unit=batch7-acquire --uid=ko4kks --gid=ko4kks \
        python3 /home/ko4kks/mesh-hub/batch7-acquire.py

Check progress any time:
    tail -f ~/ebook-sideload-incoming/batch7/acquire.log

CD3WD sets are ISO disk images — they still need loop-mounting + extraction
before Phase 0 indexing. Survivor Library and FEMA/Army are already
extracted PDFs, ready for the ebook-sideload-incoming ingestion pipeline.
"""
import argparse
import hashlib
import json
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

DEST_ROOT = Path.home() / "ebook-sideload-incoming" / "batch7"
STATE_FILE = DEST_ROOT / "acquire-state.json"
LOG_FILE = DEST_ROOT / "acquire.log"

ITEMS = {
    "cd3wd-core": "2012_cdw3d_dvd_set",
    "cd3wd-high-school": "2015_cdw3d_high_school_dvd_set",
    "cd3wd-misc": "2015_cdw3d_misc_dvd_set",
    "survivor-library": "survival.library",
    "fema-army": "military-field-manuals-and-guides",
}

METADATA_URL = "https://archive.org/metadata/{id}"
DOWNLOAD_URL = "https://archive.org/download/{id}/{file}"

SKIP_SUFFIXES = (
    "_meta.xml", "_files.xml", "_archive.torrent", "_meta.sqlite",
    "__ia_thumb.jpg", "_reviews.xml",
)


def log(msg):
    line = f"{datetime.now(timezone.utc).isoformat()} {msg}"
    print(line, flush=True)
    LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
    with open(LOG_FILE, "a") as f:
        f.write(line + "\n")


def load_state():
    if STATE_FILE.exists():
        return json.loads(STATE_FILE.read_text())
    return {}


def save_state(state):
    STATE_FILE.write_text(json.dumps(state, indent=2))


def fetch_file_list(item_id):
    with urllib.request.urlopen(METADATA_URL.format(id=item_id), timeout=60) as r:
        meta = json.load(r)
    files = []
    for f in meta.get("files", []):
        name = f["name"]
        if name.endswith(SKIP_SUFFIXES):
            continue
        files.append({
            "name": name,
            "size": int(f.get("size", 0) or 0),
            "md5": f.get("md5"),
        })
    return files


def size_matches(path, expected_size):
    return path.exists() and (not expected_size or path.stat().st_size == expected_size)


def md5_matches(path, expected_md5):
    if not expected_md5:
        return True
    h = hashlib.md5()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest() == expected_md5


def download_file(item_id, fmeta, dest_dir, retries=3):
    dest = dest_dir / fmeta["name"]
    dest.parent.mkdir(parents=True, exist_ok=True)
    if size_matches(dest, fmeta["size"]):
        return "skipped"
    url = DOWNLOAD_URL.format(id=item_id, file=urllib.parse.quote(fmeta["name"]))
    for attempt in range(1, retries + 1):
        try:
            result = subprocess.run(
                ["curl", "-fL", "--retry", "3", "--retry-delay", "10",
                 "-C", "-", "-o", str(dest), url],
                capture_output=True, text=True, timeout=6 * 3600,
            )
            if result.returncode != 0:
                log(f"  curl rc={result.returncode} on {fmeta['name']} "
                    f"(attempt {attempt}): {result.stderr.strip()[-300:]}")
            elif size_matches(dest, fmeta["size"]) and md5_matches(dest, fmeta.get("md5")):
                return "downloaded"
            else:
                log(f"  verify FAILED on {fmeta['name']} (attempt {attempt})")
        except subprocess.TimeoutExpired:
            log(f"  timeout on {fmeta['name']} (attempt {attempt})")
        time.sleep(5)
    return "failed"


def run(only=None):
    DEST_ROOT.mkdir(parents=True, exist_ok=True)
    state = load_state()
    targets = {k: v for k, v in ITEMS.items() if not only or k in only}

    for label, item_id in targets.items():
        log(f"=== {label} ({item_id}) ===")
        dest_dir = DEST_ROOT / label
        try:
            files = fetch_file_list(item_id)
        except (urllib.error.URLError, json.JSONDecodeError) as e:
            log(f"  metadata fetch failed for {item_id}: {e}")
            continue
        total_gb = sum(f["size"] for f in files) / 1e9
        log(f"  {len(files)} files, {total_gb:.1f} GB")
        item_state = state.setdefault(label, {})
        for fmeta in files:
            if item_state.get(fmeta["name"]) == "downloaded":
                continue
            result = download_file(item_id, fmeta, dest_dir)
            item_state[fmeta["name"]] = result
            save_state(state)
            if result == "downloaded":
                log(f"  OK   {fmeta['name']} ({fmeta['size'] / 1e6:.1f} MB)")
            elif result == "failed":
                log(f"  FAIL {fmeta['name']}")
        log(f"=== {label} done ===")

    log("=== Batch 7 acquisition complete ===")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="Batch 7 unattended acquisition (CD3WD/Survivor Library/FEMA-Army)")
    ap.add_argument("--only", nargs="*", choices=list(ITEMS.keys()),
                     help="restrict to specific item labels (default: all 5)")
    args = ap.parse_args()
    try:
        run(only=args.only)
    except KeyboardInterrupt:
        log("interrupted — safe to resume by re-running")
        sys.exit(1)
