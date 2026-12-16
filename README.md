# jev-playlist-bucketer

Sorts a playlist CSV into genre buckets. Each **album** is described to `jev` once, using Last.fm crowd tags (album + artist level) and similar artists; every song on that album inherits the album's buckets.

## Requirements

1. **API keys** in a `.env` file in the project root:
   ```
   TYPESAFE_API_KEY=your-jev-key      # not needed with --dry-run
   LASTFM_API_KEY=your-lastfm-key     # a PAT from last.fm, required
   ```
2. **Buckets** are suggested from your own playlist, in two passes. Pass 1 fetches Last.fm data for every album and writes the dashboard. Pass 2 (real runs only) offers the recommended buckets (tag clusters, all listed in `runs/<timestamp>/recommended_buckets.json`, written on every run) in a terminal checklist with a "Skip recommended buckets (use a custom file only)" entry, then asks for an optional custom bucket file. Before any jev call it prints how many calls are needed (albums not already cached for the chosen buckets), the bucket count and a few sample inputs, and waits for an explicit yes. Each ticked bucket gets a description built from a fixed template ("Albums tagged X, Y, Z, in the vein of A, B, C.") and is saved to `runs/<timestamp>/selected_buckets.json` (a record of what was scored; editing it has no effect on later runs). A custom file is JSON of `{"name": {"description": "..."}}`; the suggested location is `buckets.json` in the repo root (`cp runs/<timestamp>/recommended_buckets.json buckets.json`, then edit the descriptions; other keys are ignored). It is yours: the code never writes it. Names must not be `other` or collide with a ticked recommended bucket. `other` is built in: it collects albums that clear no bucket's threshold, and jev never sees it. Every bucket is asked of jev with three generic levels (does not fit / fits somewhat / strongly fits).
3. **Song list CSV** — a [Spotlistr](https://www.spotlistr.com/) export. Rows are `Artist(s) Name , Track Name , Album Name , Release Date , Length , ISRC` (fields separated by ` , `).

## Install

Requires Python 3.11+ and [Poetry](https://python-poetry.org/).

```
poetry install
```

## Usage

```
poetry run python -m bucketer path/to/playlist.csv
```

Run it from the project root: the caches and `runs/` are all resolved relative to the working directory.

With no `--limit` or `--sample` it processes **every row**, and each uncached album is one paid `jev` call. Try `--dry-run` or `--sample` first.

Options:
- `--limit N` — only process the first N rows (default: all rows; ignored with `--sample`)
- `--sample N` / `--seed S` — process N randomly chosen rows, original order kept (default seed 7; the same seed picks the same rows)
- `--threshold X` — minimum score (0-2) for an album to land in a bucket (default 0.8)
- `--dry-run` — skip `jev`; still fetches/caches Last.fm tags and prints the text that would be sent per album, and writes `dashboard.html` (see Output)
- `--demo` — build `dashboard.html` from synthetic data and exit: no CSV, Last.fm or jev (the CSV argument is not needed). Meant for fast dashboard UI work; includes the Selected buckets tab
- `--yes` — proceed with the jev calls without the confirmation prompt (needed when there is no terminal)
- `--select all|none|a,b,c` — score with these recommended buckets instead of showing the checklist (`none` = no recommended buckets)
- `--buckets PATH` — custom bucket file (path relative to the repo root), added to `--select`; skips the file prompt. Without a terminal, `--select` or `--buckets` is required
- `--jev-cache PATH` — `jev` score cache file (default `jev_cache.json`)
- `--no-dashboard` — skip writing the genre dashboard
- `--similar` — also fetch up to 30 similar artists per artist (one extra Last.fm call per uncached artist, cached afterwards) for the dashboard's "Similar to your outliers" section; without it the section uses whatever is already cached
- `--refresh-lastfm` — ignore the Last.fm cache and overwrite it with fresh lookups
- `--refresh-jev` — ignore the `jev` score cache and overwrite it (spends tokens on a real run)

The two `--refresh-*` flags replace the whole cache file, so it afterwards holds only the albums from that run.

On a real run each album prints a `[i/n] jev: artist - album` line, with `(cached)` when no call is needed, and the run ends with the jev call and token counts.

Rows that don't have the expected fields are skipped with a warning on stderr.

## How it works

Songs are grouped by (primary artist, cleaned album title); songs with no album are grouped per artist. Each group gets one `jev` request: the state below, plus one score question per bucket.

```
Album: Manic Compression by Quicksand (1995)
Album tags (strongest first): post-hardcore, alternative rock, post-grunge
Artist tags (strongest first): hardcore, emo
Similar artists: Rival Schools, Jawbox, Shiner
```

Tags are cleaned (personal/listening-state tags like favourites, owned, seen live, ratings, recommendations, labels, junk and list tags dropped, nationalities kept, spelling variants merged, generic tags like `rock` ranked last); counts, track titles and ids are never sent.

## Output

`runs/<timestamp>/<bucket>.csv` per bucket (same header and row format as the input; a song can appear in several buckets, and `other.csv` holds songs that matched none), plus `dashboard.html` (unless `--no-dashboard`) (a self-contained page with a Monokai / Frutiger Aero theme toggle in the header, Monokai by default and remembered per browser, and three tabs, kept in the URL hash: **Recommended buckets** (#recommended, below), **Selected buckets** (#selected, filled in after the jev step: songs per bucket and other, albums by number of buckets matched, score histogram with the threshold line, a what-if-threshold strip, bucket overlap matrix, what fell into other and borderline albums) and **Full playlist** (#playlist, one searchable, filterable, sortable, paginated row per song with its buckets and top score; click a row for the album detail). The Recommended tab has up to 30 collapsible suggested-bucket cards from tag clusters, bucket size and coverage, top tags with Last.fm descriptions, tag overlap heatmap, outlier albums that fit no cluster, a searchable all-albums list, Last.fm data-quality tiles, a tag noise audit, release decades per bucket, and (when similar artists are cached) a "Similar to your outliers" table; click a bucket's Browse button or any album row for drill-down), plus `recommended_buckets.json` (every run) and `selected_buckets.json` on a real run (with each bucket's `source`), plus a summary of Last.fm coverage and `jev` usage.

## Notes

- Wide umbrella tags (rock, pop, alternative, indie, metal, electronic, instrumental, folk, ...) are listed in `UMBRELLA_TAGS` in `bucketer/dashboard/analysis.py`; the dashboard dims them in Top tags and never suggests them as buckets. Edit that set to taste.
- The tag noise audit flags single-album tags and the few uncertain tags (mostly artist names) in `NOISE_TAGS` in `bucketer/dashboard/noise.py`. Definite noise (favourites, ownership, ratings, labels, junk) is dropped earlier by `clean_tags` (`NOISE_TAGS` and patterns in `bucketer/tags.py`), so it never reaches jev or the dashboard; countries and nationalities are kept. Ticked tags can be copied as JSON from the page.
- Album covers on the dashboard come from Last.fm `album.getInfo` (one call per album, stored as `cover` on the `album` cache entry; `""` = Last.fm has none). The page links the Last.fm image URLs, so covers need internet to display; a ♪ placeholder shows when there is none or the image fails to load.
- Tag descriptions on the dashboard come from Last.fm `tag.getInfo` for the top ~40 tags, cached in the `tag` section of `lastfm_cache.json`. `tag.getSimilar` returns nothing in practice, so suggested buckets come from tag co-occurrence in your own playlist.
- Last.fm responses are cached in `lastfm_cache.json` (~4 req/s); `jev` scores in `jev_cache.json`, keyed by the exact state text plus a fingerprint of the bucket questions (keys, descriptions, `not_for`, levels), so editing a bucket re-scores instead of reusing stale scores (old entries stay in the file). Entries from before fingerprints existed are adopted automatically when their bucket keys match the current ones. Delete a file, or use the matching `--refresh-*` flag, to force a refresh.
## Development

- Run the tests with `poetry run python -m unittest discover tests`; lint with `poetry run ruff check . --exclude .claude` and `poetry run ruff format --check . --exclude .claude` (ruff is a dev dependency installed by `poetry install`; `poetry run ruff format . --exclude .claude` fixes formatting).
- For dashboard work, `poetry run python -m bucketer --demo` writes `runs/<timestamp>-demo/dashboard.html` from synthetic data in about a second. See `bucketer/dashboard/static/THEMES.md` for how the two themes are kept apart. The dashboard is desktop-only.
- `main` is protected: every change goes through a pull request with one approval and passing checks (lint and format, tests on the oldest and newest supported Python, commit messages, `pip-audit`, and the Actions lockfile). Commits and PR titles must follow [Conventional Commits](https://www.conventionalcommits.org/).
- Releases are tags only. On every push to `main`, python-semantic-release reads the conventional commits since the last tag and, when they call for one, tags that commit `vX.Y.Z` and creates a GitHub release with generated notes (`feat` bumps the minor version and `fix`/`perf` the patch while on 0.x). It never commits, so `version` in `pyproject.toml` is a placeholder and there is no changelog file: see [Releases](../../releases).
- Dependencies are pinned exactly in `pyproject.toml` and hashed in `poetry.lock`. Dependabot proposes weekly updates for Python packages and GitHub Actions once a release is at least 7 days old (security fixes right away), and those PRs merge themselves when checks pass.
- GitHub Actions are pinned to exact tags and locked in `.github/workflows/actions.lock`. After changing any `uses:` line, run `gh actions-lock` ([`github/gh-actions-lock`](https://github.com/github/gh-actions-lock)) and commit the result.
