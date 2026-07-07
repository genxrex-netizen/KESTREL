"""Phase 3 AI Librarian — retrieval (Kiwix + content_index) and prompt building. No vector DB."""
import html
import re
import sqlite3
import xml.etree.ElementTree as ET
from pathlib import Path

import requests

KIWIX_URL = "http://127.0.0.1:8888"
LIBRARY_XML = Path("/srv/kiwix/library.xml")
CONTENT_INDEX_DB = Path(__file__).parent / "content_index.sqlite"

RIGHTS_BY_TIER = {
    "private": {"public", "licensed-personal", "restricted"},
    "trusted": {"public", "licensed-personal"},
    "guest":   {"public"},
}

# kiwix-serve (libkiwix 14.2.0, kiwix-tools 3.8.2 — latest release, no upstream fix
# available) throws an unhandled `map::at` exception and 500s any /search request
# that includes this book, whether searched alone or combined with any other book.
# Isolated and reproduced 2026-07-07: every other book in the library (including the
# much smaller wikipedia_en_medicine ZIM) searches cleanly. Keyed by each ZIM's
# stable internal metadata `name` attribute, not its filename (which gets renamed by
# the Phase 0 content-indexer).
KIWIX_SEARCH_EXCLUDE = {"wikipedia_en_all"}

_RESULT_RE = re.compile(
    r'<a href="(?P<href>/content/[^"]+)">\s*(?P<title>.*?)\s*</a>\s*'
    r'(?:<cite>(?P<snippet>.*?)</cite>)?\s*'
    r'<div class="book-title">from (?P<book>[^<]*)</div>',
    re.S,
)


def _strip_tags(s):
    return html.unescape(re.sub(r"<[^>]+>", "", s or "")).strip()


def _searchable_book_stems():
    """Every ZIM's filename stem (kiwix-serve's URL identifier), minus known-broken books."""
    tree = ET.parse(LIBRARY_XML)
    stems = []
    for book in tree.getroot().findall("book"):
        if book.attrib.get("name") in KIWIX_SEARCH_EXCLUDE:
            continue
        stem = Path(book.attrib.get("path", "")).stem
        if stem:
            stems.append(stem)
    return stems


def search_kiwix(query, limit=5):
    """Full-text search across all Kiwix ZIMs except known-broken ones. Degrades to [] on any failure."""
    stems = _searchable_book_stems()
    if not stems or not query:
        return []
    params = [("books.name", s) for s in stems]
    params += [("pattern", query), ("pageLength", limit)]
    try:
        r = requests.get(f"{KIWIX_URL}/search", params=params, timeout=10)
        r.raise_for_status()
    except requests.exceptions.RequestException:
        return []
    results = []
    for m in _RESULT_RE.finditer(r.text):
        results.append({
            "path": m.group("href"),
            "title": _strip_tags(m.group("title")),
            "snippet": _strip_tags(m.group("snippet") or ""),
            "book": html.unescape(m.group("book").strip()),
        })
        if len(results) >= limit:
            break
    return results


_STOPWORDS = {
    "a", "an", "the", "is", "are", "was", "were", "do", "does", "did", "i", "me", "my",
    "you", "your", "it", "its", "of", "to", "in", "on", "at", "for", "and", "or", "how",
    "what", "when", "where", "why", "can", "could", "will", "would", "should", "this",
    "that", "with", "have", "has", "had",
}


def search_content_index(query, tier, limit=5):
    """Phase 0's index — filename/topic/subtopic/summary keyword scoring, no embeddings."""
    if not query:
        return []
    allowed = RIGHTS_BY_TIER[tier]
    terms = [t for t in re.findall(r"[a-z0-9']+", query.lower()) if len(t) > 2 and t not in _STOPWORDS]
    if not terms:
        return []
    conn = sqlite3.connect(CONTENT_INDEX_DB)
    try:
        rows = conn.execute(
            "SELECT id, path, type, topic, subtopic, rights, summary FROM content_index"
        ).fetchall()
    finally:
        conn.close()
    scored = []
    for id_, path, typ, topic, subtopic, rights, summary in rows:
        if rights not in allowed or not summary:
            continue
        hay = " ".join(x or "" for x in (path, topic, subtopic, summary)).lower()
        score = sum(len(re.findall(r"\b" + re.escape(t) + r"\b", hay)) for t in terms)
        if score:
            scored.append((score, id_, path, typ, summary))
    scored.sort(key=lambda r: r[0], reverse=True)
    return [
        {"id": id_, "path": path, "type": typ, "summary": summary}
        for _, id_, path, typ, summary in scored[:limit]
    ]


def get_content_by_id(content_id, tier):
    """Look up a content_index row for tap-through, enforcing the same rights gate as search.
    Returns {"redirect": url} for whole-ZIM entries (opens the book's landing page via the
    /content passthrough) or {"file_path": path} for individual documents. None if not found
    or not permitted for this tier."""
    allowed = RIGHTS_BY_TIER[tier]
    conn = sqlite3.connect(CONTENT_INDEX_DB)
    try:
        row = conn.execute(
            "SELECT path, type, rights FROM content_index WHERE id=?", (content_id,)
        ).fetchone()
    finally:
        conn.close()
    if not row or row[2] not in allowed:
        return None
    path, typ, _ = row
    if typ == "zim":
        return {"redirect": f"/content/{Path(path).stem}"}
    return {"file_path": path}


def build_context(query, tier):
    """Stuffed context + prompt. Degrades to Kiwix-only (or general-knowledge-only) gracefully."""
    idx_hits = search_content_index(query, tier)
    kiwix_hits = search_kiwix(query)

    chunks = []
    sources = []
    for hit in idx_hits:
        label = Path(hit["path"]).name
        chunks.append(f"[SOURCE: {label}]\n{hit['summary']}")
        sources.append({"kind": "file", "id": hit["id"], "label": label})
    for hit in kiwix_hits:
        chunks.append(f"[SOURCE: {hit['book']}]\n{hit['title']}: {hit['snippet']}")
        sources.append({"kind": "kiwix", "path": hit["path"], "label": hit["book"]})

    context = "\n\n".join(chunks) or "(no local sources matched — answer from general knowledge, say so)"

    prompt = f"""You are the GoBox Librarian, an offline assistant. Answer using the sources below when they're relevant, and cite the source tag in brackets after any claim drawn from it. If nothing here answers the question, say so plainly and answer from general knowledge instead.

{context}

Question: {query}"""
    return prompt, sources
