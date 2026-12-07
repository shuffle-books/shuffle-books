# Gutenberg Shuffle

A tiny local website with one button. Each click picks a random ebook from
[Project Gutenberg](https://www.gutenberg.org) and shows:

- the title
- the author(s), with lifespan — e.g. *Jane Austen (1775–1817)*
- the year it was first published (looked up on [Open Library](https://openlibrary.org))
- the year it was added to Project Gutenberg
- a **Download EPUB** link

Made for a literary experiment: let chance pick the book.

## Use it online

**<https://shuffle-books.github.io/shuffle-books/>**

The online version is a static page (`site/index.html`) hosted on GitHub Pages.
It loads a pre-built `catalog.json`, picks a random book in your browser and
looks up the first-published year on Open Library, caching answers in your
browser. A GitHub Actions workflow (`.github/workflows/pages.yml`) rebuilds the
catalog with `build_static.py` and redeploys every Monday, and on every push.

## Visit counter

The footer of the online version shows visits by country, for example
`2,418 visits · 🇮🇳 1,102 · 🇺🇸 391 · 🇬🇧 167 · 🇩🇪🇫🇷🇨🇦🇯🇵 +23`. Hovering over
(or tapping) a flag shows the country's name and count.

- Counted by a small Cloudflare Worker (`cloudflare/worker.js`) with a D1
  database (`cloudflare/schema.sql`). Only one row per country is stored: no IP
  addresses, cookies or other visitor details.
- Each browser counts once per day. Every country gets a flag from its first
  visit (`MIN_VISITS` in `site/index.html`); countries beyond the strip are
  included in the "+N" number.
- The page's `COUNTER_URL` (in `site/index.html`) points at the Worker. Leave it
  empty to hide the line.
- Flag images: [flag-icons](https://github.com/lipis/flag-icons) (MIT), added
  during the deploy.

## Run it locally

Needs Python 3.8+ and nothing else (standard library only).

```
python gutenberg_shuffle.py
```

Then open <http://localhost:8000>.

On the first run the script downloads Project Gutenberg's official catalog
(`pg_catalog.csv.gz`) and loads it into a local SQLite database, `gutenberg.db`.
After that, shuffling works offline. Only the first-published year needs the
internet, and each answer is cached in `pubyears.db`.

### Options

| Command | What it does |
|---|---|
| `python gutenberg_shuffle.py --port 9000` | Use a different port |
| `python gutenberg_shuffle.py --refresh` | Rebuild the catalog (picks up new ebooks) |
| `python gutenberg_shuffle.py --no-author` | Show titles only (plus the EPUB link) |

### `CERTIFICATE_VERIFY_FAILED` error?

Common behind antivirus HTTPS scanning or a corporate proxy. Either:

1. `pip install truststore` and run the script again (Python will then trust the
   same certificates as Windows/macOS), or
2. download <https://www.gutenberg.org/cache/epub/feeds/pg_catalog.csv.gz> in your
   browser, save it next to the script, and run it again — a local
   `pg_catalog.csv.gz` or `pg_catalog.csv` is used instead of downloading.

## How it works

- **Random pick:** `SELECT … FROM books ORDER BY RANDOM() LIMIT 1` over every
  text ebook in the catalog (audiobooks and other non-text items are skipped).
- **First published:** Open Library's search API, matched on title and author
  surname. Results with a non-matching title, or a year that's impossible for the
  book (before the author was ~8, or after the ebook was added to Gutenberg), are
  ignored. Expect gaps: obscure titles often show "unknown", and ancient works
  show their first printed edition (e.g. *The Iliad* → 1488).
- **EPUB link:** `https://www.gutenberg.org/ebooks/<id>.epub3.images`.

## Data sources

- Catalog: [Project Gutenberg offline catalogs](https://www.gutenberg.org/ebooks/offline_catalogs.html).
  The app downloads the catalog file once and never scrapes gutenberg.org,
  in line with Project Gutenberg's [robot access policy](https://www.gutenberg.org/policy/robot_access.html).
- Publication years: [Open Library Search API](https://openlibrary.org/dev/docs/api/search).

## License

[MIT](LICENSE). Project Gutenberg ebooks and catalog data are subject to
[Project Gutenberg's own terms](https://www.gutenberg.org/policy/license.html);
Open Library data is provided by the Internet Archive.
