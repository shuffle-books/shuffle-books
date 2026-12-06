#!/usr/bin/env python3
"""
Gutenberg Shuffle — a tiny local website with one button.
Each click picks a random Project Gutenberg ebook and shows:
  - title
  - author(s) with lifespan, e.g. "Jane Austen (1775–1817)"
  - first published year (looked up on Open Library, cached locally)
  - year the ebook was added to Project Gutenberg
  - a link to download the ebook as EPUB from Project Gutenberg

First run loads Project Gutenberg's official catalog CSV into a local SQLite
database (gutenberg.db). Shuffling is then offline; only the first-published
year needs the internet, and each answer is cached in pubyears.db.

Usage:
    python gutenberg_shuffle.py              # start on http://localhost:8000
    python gutenberg_shuffle.py --port 9000  # different port
    python gutenberg_shuffle.py --refresh    # rebuild the catalog first
    python gutenberg_shuffle.py --no-author  # show titles only (no author/years)

Standard library only. Optional: `pip install truststore` if you see
CERTIFICATE_VERIFY_FAILED errors (antivirus HTTPS scanning / corporate proxy).
"""

import argparse
import csv
import datetime
import gzip
import io
import json
import os
import re
import sqlite3
import sys
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

try:
    # Makes Python trust the same certificates as Windows/macOS, if installed.
    import truststore
    truststore.inject_into_ssl()
except ImportError:
    pass

HERE = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(HERE, "gutenberg.db")
CACHE_PATH = os.path.join(HERE, "pubyears.db")
SCHEMA_VERSION = 3
LOCAL_CATALOGS = [os.path.join(HERE, "pg_catalog.csv.gz"),
                  os.path.join(HERE, "pg_catalog.csv")]
CATALOG_URLS = [
    "https://www.gutenberg.org/cache/epub/feeds/pg_catalog.csv.gz",
    "https://www.gutenberg.org/cache/epub/feeds/pg_catalog.csv",
]
OPENLIBRARY_SEARCH = "https://openlibrary.org/search.json"
USER_AGENT = "GutenbergShuffle/1.1 (personal literary experiment)"
NO_AUTHOR_KEYS = {"anonymous", "various", "unknown"}
SHOW_DETAILS = True
EPUB_URL = "https://www.gutenberg.org/ebooks/{id}.epub3.images"


# ---------------------------------------------------------------- catalog ---

def read_local_catalog():
    """Use a catalog file saved next to this script, if there is one."""
    for path in LOCAL_CATALOGS:
        if os.path.exists(path):
            print(f"Using local catalog file: {path}")
            with open(path, "rb") as f:
                data = f.read()
            if path.endswith(".gz"):
                data = gzip.decompress(data)
            return data.decode("utf-8")
    return None


def download_catalog() -> str:
    """Return the catalog CSV text: local file if present, else download it."""
    local = read_local_catalog()
    if local is not None:
        return local
    last_error = None
    for url in CATALOG_URLS:
        try:
            print(f"Downloading catalog: {url}")
            req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
            with urllib.request.urlopen(req, timeout=120) as resp:
                data = resp.read()
            if url.endswith(".gz"):
                data = gzip.decompress(data)
            return data.decode("utf-8")
        except Exception as exc:  # try the next URL
            last_error = exc
            print(f"  failed: {exc}")

    cert_problem = "CERTIFICATE_VERIFY_FAILED" in str(last_error)
    msg = f"\nCould not download the catalog: {last_error}\n"
    if cert_problem:
        msg += ("\nPython doesn't trust this connection's certificate (common with antivirus\n"
                "HTTPS scanning or a corporate proxy). Fix it either way:\n"
                "  1) pip install truststore    then run this script again, or\n"
                "  2) Download")
    else:
        msg += "\nFix:\n  Download"
    msg += (" the catalog in your browser:\n"
            f"       {CATALOG_URLS[0]}\n"
            f"     save it into this folder ({HERE}), and run this script again.\n")
    sys.exit(msg)


def split_person(raw: str):
    """'Shelley, Mary Wollstonecraft, 1797-1851' -> ('Mary Wollstonecraft Shelley',
    '1797–1851', 1797, 'Shelley')."""
    raw = re.sub(r"\s*\[.*?\]", "", raw)              # drop "[Illustrator]" etc.
    raw = re.sub(r"\s*\(.*?\)", "", raw)              # drop "(Herbert George)" etc.
    parts = [p.strip() for p in raw.split(",") if p.strip()]
    is_date = lambda p: bool(re.search(r"\d|BCE|\bcent", p)) or p.startswith("active")
    names = [p for p in parts if not is_date(p)]
    dates = ", ".join(p for p in parts if is_date(p))

    if len(names) >= 2:
        name, surname = f"{names[1]} {names[0]}", names[0]
    elif names:
        name, surname = names[0], names[0]
    else:
        name, surname = "", ""

    lifespan = re.sub(r"\s*-\s*", "–", dates) if dates else ""
    m = re.match(r"(\d{3,4})\??\s*-", dates)            # "1775-1817", "1850?-"
    birth = int(m.group(1)) if m and "BCE" not in dates.split("-")[0] else None
    return name, lifespan, birth, surname


def tidy_authors(raw: str):
    """Catalog Authors field -> (display text, first author's surname, birth year)."""
    people = [p.strip() for p in (raw or "").split(";") if p.strip()]
    main = [p for p in people if "[" not in p] or people   # untagged = actual authors
    shown, seen, surname, birth = [], set(), "", None
    for p in main:
        name, lifespan, b, sur = split_person(p)
        if not name or name in seen:
            continue
        seen.add(name)
        if not shown:
            surname, birth = sur, b
        shown.append(f"{name} ({lifespan})" if lifespan else name)

    if not shown:
        return "Unknown author", "", None
    if surname.lower() in NO_AUTHOR_KEYS:
        surname = ""
    if len(shown) > 3:
        text = ", ".join(shown[:3]) + " and others"
    elif len(shown) == 1:
        text = shown[0]
    else:
        text = ", ".join(shown[:-1]) + " and " + shown[-1]
    return text, surname, birth


def build_database(csv_text: str) -> int:
    """Load the catalog CSV into SQLite. Returns the number of ebooks."""
    tmp_path = DB_PATH + ".tmp"
    if os.path.exists(tmp_path):
        os.remove(tmp_path)

    conn = sqlite3.connect(tmp_path)
    conn.execute("""CREATE TABLE books (
        id INTEGER PRIMARY KEY,
        title TEXT NOT NULL,
        author TEXT NOT NULL,       -- display text, with lifespans
        author_key TEXT NOT NULL,   -- first author's surname, for lookups
        birth_year INTEGER,         -- first author's birth year, for sanity checks
        gutenberg_year INTEGER      -- year added to Project Gutenberg ("Issued")
    )""")

    rows = []
    for rec in csv.DictReader(io.StringIO(csv_text)):
        # Columns: Text#, Type, Issued, Title, Language, Authors, Subjects, ...
        if (rec.get("Type") or "").strip() != "Text":
            continue  # skip audiobooks, images, datasets, etc.
        title = " ".join((rec.get("Title") or "").split())  # flatten line breaks
        book_id = (rec.get("Text#") or "").strip()
        if not (title and book_id.isdigit()):
            continue
        author, key, birth = tidy_authors(rec.get("Authors"))
        issued = (rec.get("Issued") or "").strip()[:4]
        rows.append((int(book_id), title, author, key, birth,
                     int(issued) if issued.isdigit() else None))

    conn.executemany("INSERT OR IGNORE INTO books VALUES (?, ?, ?, ?, ?, ?)", rows)
    conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
    conn.commit()
    count = conn.execute("SELECT COUNT(*) FROM books").fetchone()[0]
    conn.close()

    if count == 0:
        os.remove(tmp_path)
        sys.exit("Catalog parsed, but no ebooks were found. The CSV format may have changed.")
    os.replace(tmp_path, DB_PATH)
    return count


def database_is_current() -> bool:
    if not os.path.exists(DB_PATH):
        return False
    with sqlite3.connect(DB_PATH) as conn:
        return conn.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION


def ensure_database(refresh: bool) -> None:
    if refresh or not database_is_current():
        count = build_database(download_catalog())
        print(f"Loaded {count:,} ebooks into {DB_PATH}")
    else:
        with sqlite3.connect(DB_PATH) as conn:
            count = conn.execute("SELECT COUNT(*) FROM books").fetchone()[0]
        print(f"Using existing catalog: {count:,} ebooks ({DB_PATH})")
    with sqlite3.connect(CACHE_PATH) as conn:
        conn.execute("CREATE TABLE IF NOT EXISTS pubyears "
                     "(id INTEGER PRIMARY KEY, year INTEGER, checked TEXT)")


def random_book() -> dict:
    with sqlite3.connect(DB_PATH) as conn:
        row = conn.execute("SELECT id, title, author, gutenberg_year FROM books "
                           "ORDER BY RANDOM() LIMIT 1").fetchone()
    book = {"id": row[0], "title": row[1], "epub": EPUB_URL.format(id=row[0])}
    if SHOW_DETAILS:
        book["author"] = row[2]
        book["gutenberg_year"] = row[3]
    return book


# ------------------------------------------------ first-publication lookup ---

def normalise(text: str) -> str:
    return " ".join(re.sub(r"[^\w\s]", " ", text.lower()).split())


def search_title(title: str) -> str:
    """'Frankenstein; Or, The Modern Prometheus' -> 'Frankenstein'."""
    return re.split(r"\s*[;:]\s*|\s+—\s+", title)[0].strip()


def lookup_first_published(book_id: int):
    """Return (year or None, from_cache). Raises on network errors."""
    with sqlite3.connect(CACHE_PATH, timeout=10) as cache:
        hit = cache.execute("SELECT year FROM pubyears WHERE id = ?", (book_id,)).fetchone()
    if hit:
        return hit[0], True

    with sqlite3.connect(DB_PATH) as conn:
        title, key, birth, gut_year = conn.execute(
            "SELECT title, author_key, birth_year, gutenberg_year FROM books WHERE id = ?",
            (book_id,)).fetchone()

    wanted = normalise(search_title(title))
    params = {"title": search_title(title), "fields": "title,first_publish_year", "limit": "10"}
    if key:
        params["author"] = key
    url = OPENLIBRARY_SEARCH + "?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=15) as resp:
        docs = json.load(resp).get("docs", [])

    latest = gut_year or datetime.date.today().year
    years = []
    for d in docs:
        year, found = d.get("first_publish_year"), normalise(d.get("title") or "")
        if not isinstance(year, int) or not found:
            continue
        if not (found == wanted or found.startswith(wanted) or wanted.startswith(found)):
            continue                                  # a different book
        if year > latest or (birth and year < birth + 8):
            continue                                  # impossible for this author/ebook
        years.append(year)
    year = min(years) if years else None

    with sqlite3.connect(CACHE_PATH, timeout=10) as cache:
        cache.execute("INSERT OR REPLACE INTO pubyears VALUES (?, ?, ?)",
                      (book_id, year, datetime.date.today().isoformat()))
    return year, False


# ------------------------------------------------------------------- page ---

PAGE = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Gutenberg Shuffle</title>
<style>
  html, body { height: 100%; margin: 0; }
  body {
    display: flex; flex-direction: column; align-items: center; justify-content: center;
    gap: 2.5rem; padding: 2rem; box-sizing: border-box;
    background: #f6f1e7; color: #2b2520;
    font-family: Georgia, "Iowan Old Style", "Times New Roman", serif;
  }
  #book { min-height: 7em; text-align: center; }
  #title {
    max-width: 40ch; margin: 0 auto;
    font-size: clamp(1.4rem, 4vw, 2.4rem); line-height: 1.3;
  }
  #author {
    margin-top: 0.9rem; font-style: italic; opacity: 0.8;
    font-size: clamp(1rem, 2.4vw, 1.3rem);
  }
  #years {
    margin-top: 0.7rem; opacity: 0.6; letter-spacing: 0.03em;
    font-size: clamp(0.85rem, 1.8vw, 1rem);
  }
  #download { margin-top: 1.2rem; font-size: clamp(0.9rem, 1.9vw, 1.05rem); }
  #download a { color: inherit; text-underline-offset: 0.2em; }
  #download:empty { display: none; }
  button {
    font: inherit; font-size: 1.1rem; letter-spacing: 0.04em;
    padding: 0.8em 2em; border: 1.5px solid #2b2520; border-radius: 999px;
    background: transparent; color: inherit; cursor: pointer;
  }
  button:hover { background: #2b2520; color: #f6f1e7; }
  button:disabled { opacity: 0.5; cursor: wait; }
  @media (prefers-color-scheme: dark) {
    body { background: #1c1916; color: #ece4d6; }
    button { border-color: #ece4d6; }
    button:hover { background: #ece4d6; color: #1c1916; }
  }
</style>
</head>
<body>
  <div id="book">
    <div id="title"></div>
    <div id="author"></div>
    <div id="years"></div>
    <div id="download"></div>
  </div>
  <button id="shuffle">Gutenberg Shuffle</button>
<script>
  const btn = document.getElementById("shuffle");
  const titleEl = document.getElementById("title");
  const authorEl = document.getElementById("author");
  const yearsEl = document.getElementById("years");
  const downloadEl = document.getElementById("download");

  function showDownload(url) {
    downloadEl.textContent = "";
    if (!url) return;
    const a = document.createElement("a");
    a.href = url;
    a.textContent = "Download EPUB";
    a.target = "_blank";
    a.rel = "noopener";
    downloadEl.appendChild(a);
  }
  let current = null;

  function showYears(published, gutenberg) {
    const bits = ["First published " + published];
    if (gutenberg) bits.push("Added to Gutenberg " + gutenberg);
    yearsEl.textContent = bits.join("  ·  ");
  }

  btn.addEventListener("click", async () => {
    btn.disabled = true;
    try {
      const res = await fetch("/random", { cache: "no-store" });
      const book = await res.json();
      current = book.id;
      titleEl.textContent = book.title;
      authorEl.textContent = book.author ? "by " + book.author : "";
      yearsEl.textContent = "";
      showDownload(book.epub);
      if (!("author" in book)) return;          // --no-author mode

      showYears("…", book.gutenberg_year);
      fetch("/published?id=" + book.id, { cache: "no-store" })
        .then(r => r.json())
        .then(p => {
          if (current !== book.id) return;      // user already shuffled again
          showYears(p.error ? "(lookup failed)" : (p.year ?? "unknown"), book.gutenberg_year);
        })
        .catch(() => { if (current === book.id) showYears("(lookup failed)", book.gutenberg_year); });
    } catch (e) {
      titleEl.textContent = "Couldn't reach the shuffle server.";
      authorEl.textContent = yearsEl.textContent = "";
      showDownload(null);
    } finally {
      btn.disabled = false;
    }
  });
</script>
</body>
</html>
"""


class Handler(BaseHTTPRequestHandler):
    def _send(self, status: int, body: bytes, content_type: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, data: dict) -> None:
        self._send(200, json.dumps(data).encode("utf-8"), "application/json; charset=utf-8")

    def do_GET(self):
        url = urllib.parse.urlparse(self.path)
        if url.path == "/":
            self._send(200, PAGE.encode("utf-8"), "text/html; charset=utf-8")
        elif url.path == "/random":
            self._json(random_book())
        elif url.path == "/published":
            book_id = urllib.parse.parse_qs(url.query).get("id", [""])[0]
            if not book_id.isdigit():
                return self._send(400, b"Bad id", "text/plain")
            try:
                year, _ = lookup_first_published(int(book_id))
                self._json({"year": year})
            except Exception as exc:
                print(f"Open Library lookup failed for #{book_id}: {exc}")
                self._json({"year": None, "error": "lookup failed"})
        else:
            self._send(404, b"Not found", "text/plain")

    def log_message(self, *args):
        pass  # keep the terminal quiet


def main() -> None:
    global SHOW_DETAILS
    parser = argparse.ArgumentParser(description="Gutenberg Shuffle")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--refresh", action="store_true",
                        help="rebuild the catalog (re-downloads unless pg_catalog.csv(.gz) is here)")
    parser.add_argument("--no-author", action="store_true",
                        help="show titles only, without author or years")
    args = parser.parse_args()
    SHOW_DETAILS = not args.no_author

    ensure_database(args.refresh)
    server = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    print(f"Gutenberg Shuffle running at http://localhost:{args.port}  (Ctrl+C to stop)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")


if __name__ == "__main__":
    main()
