#!/usr/bin/env python3
"""
Phase 0 — AI Summary Pipeline (staged, not yet scheduled).

Fills the content_index.sqlite `summary` column via hailo-ollama, one clean
context sentence per row. Defaults to --dry-run: prints what would be sent to
the LLM without calling it or writing anything. Pass --execute to actually
call the LLM and write summaries.

Text extraction is dispatched by `type`:
  zim   -> fetch the book's main page from the live kiwix-serve instance,
           strip HTML, summarize the article text.
  video -> no transcript available; summarize from topic/subtopic/filename
           metadata only (Jellyfin content, tagged via override, see
           jellyfin-overrides.csv).
  pdf   -> extract text from the first few pages via pdftotext; falls back
           to metadata-only (like video) for scanned/image-only PDFs with no
           text layer, so scan quality never causes a skip.
  epub  -> metadata-only, same as video. Batch7's epub rows are all
           duplicate-format companions to an already-indexed pdf row (see
           batch7-overrides-gen.py), so the real text gets summarized once
           via that pdf row rather than twice.
  other -> skipped for now.
"""
import argparse
import re
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

import requests

SCRIPT_DIR = Path(__file__).resolve().parent

DEFAULT_LLM_URL = "http://127.0.0.1:8000/v1/chat/completions"
DEFAULT_MODEL = "qwen2.5-instruct:1.5b"
DEFAULT_KIWIX_URL = "http://127.0.0.1:8888"

TAG_RE = re.compile(r"<[^>]+>")
WS_RE = re.compile(r"\s+")


def strip_html(html: str) -> str:
    text = TAG_RE.sub(" ", html)
    return WS_RE.sub(" ", text).strip()


def extract_zim_text(row, kiwix_url, timeout):
    slug = Path(row["path"]).stem
    resp = requests.get(f"{kiwix_url}/content/{slug}/", timeout=timeout, allow_redirects=True)
    resp.raise_for_status()
    return strip_html(resp.text)[:3000]


def extract_pdf_text(row, timeout):
    """First 5 pages via pdftotext. Returns '' for scanned/image-only PDFs
    with no text layer rather than raising — caller falls back to metadata."""
    try:
        result = subprocess.run(
            ["pdftotext", "-l", "5", row["path"], "-"],
            capture_output=True, timeout=timeout,
        )
    except (subprocess.TimeoutExpired, OSError):
        return ""
    if result.returncode != 0:
        return ""
    return WS_RE.sub(" ", result.stdout.decode("utf-8", errors="ignore")).strip()[:3000]


def metadata_only_prompt(row, kind):
    topic = row["topic"] or "unknown"
    subtopic = row["subtopic"] or "unknown"
    filename = Path(row["path"]).stem
    filename = filename.replace("_", " ").replace("-", " ")
    return (
        f"Write one sentence (max 30 words) describing the specific subjects "
        f"covered by this {kind}, using only the metadata below. "
        f"Format: \"<source name>: <enumerated specific topics, NOT generic "
        f"categories>.\" Bad: \"Information about medical topics.\" "
        f"Good: \"First-aid and emergency reference: wound care, burns, "
        f"fractures, CPR, poisoning response.\"\n\n"
        f"topic={topic}, subtopic={subtopic}, filename={filename}"
    )


def build_prompt(row, kiwix_url, timeout):
    """Return (prompt, extraction_note) or (None, reason) if not summarizable yet."""
    rtype = row["type"]
    if rtype == "zim":
        try:
            text = extract_zim_text(row, kiwix_url, timeout)
        except requests.RequestException as e:
            return None, f"kiwix fetch failed: {e}"
        if not text:
            return None, "empty article text"
        fname = Path(row["path"]).stem.replace("_", " ").replace("-", " ")
        prompt = (
            "Write one sentence (max 30 words) describing the specific "
            "subjects and topics covered by this reference. "
            "Format: \"<source name>: <enumerated specific topics, NOT "
            "generic categories>.\" Bad: \"Information about medical topics.\" "
            "Good: \"First-aid emergency reference: wound care, burns, "
            f"fractures, CPR steps, poisoning response.\"\n\n"
            f"Source: {fname}\n\nContent excerpt:\n{text}"
        )
        return prompt, "zim article excerpt"

    if rtype == "video":
        return metadata_only_prompt(row, "video"), "metadata only (no transcript)"

    if rtype == "epub":
        return metadata_only_prompt(row, "ebook"), "metadata only (companion pdf row has real text)"

    if rtype == "pdf":
        text = extract_pdf_text(row, timeout)
        if not text:
            return metadata_only_prompt(row, "document"), "metadata only (no text layer / scanned PDF)"
        fname = Path(row["path"]).stem.replace("_", " ").replace("-", " ")
        prompt = (
            "Write one sentence (max 30 words) describing the specific "
            "subjects and topics covered by this reference. "
            "Format: \"<source name>: <enumerated specific topics, NOT "
            "generic categories>.\" Bad: \"Information about medical topics.\" "
            "Good: \"First-aid emergency reference: wound care, burns, "
            f"fractures, CPR steps, poisoning response.\"\n\n"
            f"Source: {fname}\n\nContent excerpt:\n{text}"
        )
        return prompt, "pdf text excerpt"

    return None, f"no extraction method for type={rtype!r} yet"


def call_llm(llm_url, model, prompt, timeout):
    resp = requests.post(
        llm_url,
        json={"model": model, "messages": [{"role": "user", "content": prompt}], "stream": False},
        timeout=timeout,
    )
    resp.raise_for_status()
    data = resp.json()
    return data["choices"][0]["message"]["content"].strip()


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--db", default=str(SCRIPT_DIR / "content_index.sqlite"))
    ap.add_argument("--llm-url", default=DEFAULT_LLM_URL)
    ap.add_argument("--model", default=DEFAULT_MODEL)
    ap.add_argument("--kiwix-url", default=DEFAULT_KIWIX_URL)
    ap.add_argument("--limit", type=int, default=None, help="Process at most N rows")
    ap.add_argument("--timeout", type=float, default=60.0)
    ap.add_argument("--execute", action="store_true",
                     help="Actually call the LLM and write summaries. Without this, dry-run only.")
    ap.add_argument("--max-minutes", type=float, default=240.0,
                     help="Stop cleanly after this many minutes of --execute work (default 240 = "
                          "4h, sized so the nightly 02:00 timer finishes well before morning use "
                          "instead of running for days straight). Rows already committed stay done; "
                          "the next run picks up where this one left off (ORDER BY id, summary IS "
                          "NULL). Pass 0 to disable and run to completion.")
    args = ap.parse_args()

    conn = sqlite3.connect(args.db)
    conn.row_factory = sqlite3.Row

    rows = conn.execute(
        "SELECT * FROM content_index WHERE summary IS NULL ORDER BY id"
    ).fetchall()
    if args.limit:
        rows = rows[: args.limit]

    summarized = skipped = failed = 0
    start = time.monotonic()
    deadline = start + args.max_minutes * 60 if (args.execute and args.max_minutes) else None
    stopped_early = False

    for row in rows:
        if deadline and time.monotonic() > deadline:
            stopped_early = True
            break

        prompt, note = build_prompt(row, args.kiwix_url, args.timeout)
        if prompt is None:
            skipped += 1
            print(f"SKIP  id={row['id']:<4} {row['path']}  ({note})")
            continue

        if not args.execute:
            preview = prompt.replace("\n", " ")[:120]
            print(f"DRY   id={row['id']:<4} {row['path']}  [{note}]  prompt~: {preview}...")
            continue

        try:
            summary = call_llm(args.llm_url, args.model, prompt, args.timeout)
        except (requests.RequestException, KeyError, IndexError) as e:
            failed += 1
            print(f"FAIL  id={row['id']:<4} {row['path']}  ({e})", file=sys.stderr)
            continue

        conn.execute("UPDATE content_index SET summary = ? WHERE id = ?", (summary, row["id"]))
        conn.commit()
        summarized += 1
        print(f"DONE  id={row['id']:<4} {row['path']}  -> {summary}")

    conn.close()

    mode = "EXECUTE" if args.execute else "DRY-RUN"
    remaining = f" ({len(rows) - summarized - skipped - failed} left for next run, time budget hit)" if stopped_early else ""
    print(f"\n[{mode}] rows considered: {len(rows)}  summarized: {summarized}  "
          f"skipped: {skipped}  failed: {failed}{remaining}")


if __name__ == "__main__":
    main()
