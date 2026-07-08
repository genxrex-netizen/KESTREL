"""Phase 7 Education Portal — curated Kiwix ZIM landing pages, three tracks.
All content here is rights=public by design: this IS the BYOD walled garden's
front page, so guest and trusted see the identical catalog (no tier gating
needed beyond the content_index rights column itself).

Curated against what's actually loaded in the Kiwix library today (19 ZIMs,
see /srv/kiwix/library.xml). Items the master plan names but that haven't
been acquired yet (Khan Academy, Wikipedia for Schools, Appropedia, a
Technician license question pool, well/water/power/engine repair video) are
listed under "missing" per track rather than silently substituted — that's
the acquisition queue for the next internet window, not a shortcut.
"""
import sqlite3
from pathlib import Path

CONTENT_INDEX_DB = Path(__file__).parent / "content_index.sqlite"

# (topic, subtopic, display title) tuples — keyed off content_index's Phase 0 tags.
TRACKS = {
    "k12": {
        "label": "K-12",
        "blurb": "General reference and STEM material, grade-band-agnostic (no curated grade-band subset yet).",
        "items": [
            ("wikipedia", "all-maxi", "Wikipedia (full)"),
            ("wikibooks", "all-nopic", "Wikibooks"),
            ("wikiversity", "all-nopic", "Wikiversity"),
            ("phet", "all", "PhET Interactive Simulations"),
            ("gutenberg", "agriculture", "Project Gutenberg — Agriculture"),
            ("gutenberg", "technology", "Project Gutenberg — Technology"),
        ],
        "missing": ["Khan Academy", "Wikipedia for Schools", "Project Gutenberg kids' shelf (grade-band curated subset)"],
    },
    "trades": {
        "label": "Adult Practical Trades",
        "blurb": "Repair, self-sufficiency, and first-aid/medical reference.",
        "items": [
            ("ifixit", "all", "iFixit repair guides"),
            ("stackexchange", "diy", "Home Improvement Q&A"),
            ("stackexchange", "homebrew", "Homebrewing Q&A"),
            ("stackexchange", "gardening", "Gardening & Landscaping Q&A"),
            ("stackexchange", "outdoors", "The Great Outdoors Q&A"),
            ("knots", "zimgit-guide", "A Library of Knots"),
            ("wikem", "all-maxi", "WikEM (emergency medicine)"),
            ("mdwiki", "all-maxi", "MDWiki Medical Encyclopedia"),
            ("wikipedia", "medicine-nopic", "WikiMed Medical Encyclopedia"),
            ("medlineplus", "all", "MedlinePlus"),
        ],
        "missing": ["Appropedia", "well/water/power/engine repair videos"],
    },
    "hamstem": {
        "label": "HAM STEM Incubator",
        "blurb": "Zero-to-license path and amateur-radio-adjacent STEM.",
        "items": [
            ("stackexchange", "hamradio", "Amateur Radio Q&A"),
            ("stackexchange", "electronics", "Electronics Q&A"),
            ("phet", "all", "PhET Interactive Simulations"),
        ],
        "missing": [
            "Technician license question pool (ZIM/PDF)",
            "band plan explorer",
            "Sky Scan star tool — paused, hardware-gated (see Phase 5)",
        ],
        "tools": [
            {"title": "Morse Code Trainer", "href": "edu/morse",
             "blurb": "Practice sending (keyer) and copying (audio) Morse in the browser — no hardware needed."},
            {"title": "Hear Yourself on the Waterfall", "href": "edu/waterfall",
             "blurb": "Live audio spectrogram from the box's mic — see what a signal waterfall actually looks like."},
        ],
    },
}


def _row_for(topic, subtopic):
    conn = sqlite3.connect(CONTENT_INDEX_DB)
    try:
        row = conn.execute(
            "SELECT id, path, summary FROM content_index "
            "WHERE type='zim' AND topic=? AND subtopic=? AND rights='public'",
            (topic, subtopic),
        ).fetchone()
    finally:
        conn.close()
    return row


def track(name):
    """One track's curated items, joined live against content_index (so a ZIM
    that gets removed/re-tagged silently drops out rather than dead-linking)."""
    spec = TRACKS.get(name)
    if not spec:
        return None
    items = []
    for topic, subtopic, title in spec["items"]:
        row = _row_for(topic, subtopic)
        if not row:
            continue
        id_, path, summary = row
        items.append({
            "id": id_,
            "title": title,
            "summary": summary,
            "href": f"/content/{Path(path).stem}",
        })
    return {"label": spec["label"], "blurb": spec["blurb"], "items": items,
            "missing": spec["missing"], "tools": spec.get("tools", [])}


def all_tracks():
    return {name: track(name) for name in TRACKS}
