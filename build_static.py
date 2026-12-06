#!/usr/bin/env python3
"""
Build the data file for the static (GitHub Pages) version of Gutenberg Shuffle.

Reads Project Gutenberg's catalog (a local pg_catalog.csv(.gz) next to this
script if present, otherwise downloads it once) and writes site/catalog.json.

    python build_static.py

Reuses the parsing code from gutenberg_shuffle.py so both versions show the
same titles, authors and years.
"""

import csv
import datetime
import io
import json
import os

import gutenberg_shuffle as gs

OUT_PATH = os.path.join(gs.HERE, "site", "catalog.json")
FIELDS = ["id", "title", "author", "gutenberg_year", "author_key", "birth_year"]


def main() -> None:
    books = {}
    for rec in csv.DictReader(io.StringIO(gs.download_catalog())):
        if (rec.get("Type") or "").strip() != "Text":
            continue
        title = " ".join((rec.get("Title") or "").split())
        book_id = (rec.get("Text#") or "").strip()
        if not (title and book_id.isdigit()):
            continue
        author, key, birth = gs.tidy_authors(rec.get("Authors"))
        issued = (rec.get("Issued") or "").strip()[:4]
        books[int(book_id)] = [int(book_id), title, author,
                               int(issued) if issued.isdigit() else None, key, birth]

    if not books:
        raise SystemExit("No ebooks found in the catalog; the CSV format may have changed.")

    data = {
        "generated": datetime.date.today().isoformat(),
        "fields": FIELDS,
        "books": [books[k] for k in sorted(books)],
    }
    os.makedirs(os.path.dirname(OUT_PATH), exist_ok=True)
    with open(OUT_PATH, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, separators=(",", ":"))
    size_mb = os.path.getsize(OUT_PATH) / 1_000_000
    print(f"Wrote {len(books):,} ebooks to {OUT_PATH} ({size_mb:.1f} MB)")


if __name__ == "__main__":
    main()
