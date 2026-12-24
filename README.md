# jev-playlist-bucketer

Sorts a playlist CSV into genre buckets. Each **album** is described to `jev` once, using Last.fm crowd tags (album + artist level) and similar artists; every song on that album inherits the album's buckets.

## Requirements

1. **API keys** in a `.env` file in the project root:
   ```
   TYPESAFE_API_KEY=your-jev-key      # not needed with --dry-run
   LASTFM_API_KEY=your-lastfm-key     # a PAT from last.fm, required
   ```
   Since 2026-12-01 Last.fm only answers the read methods used here (tags, album and artist info, similar artists) when the key's owner has an active [Last.fm Pro](https://www.last.fm/pro) subscription. Without it every uncached lookup returns error 33, and the run stops at the first one with Last.fm's message (as it does for an invalid or suspended key, errors 10 and 26). Albums already in `lastfm_cache.json` keep working.
2. **Song list CSV** — a [Spotlistr](https://www.spotlistr.com/) export. Rows are `Artist(s) Name , Track Name , Album Name , Release Date , Length , ISRC` (fields separated by ` , `).
3. **Buckets** — before running your playlist against Jev, the list will be checked against data from Last.fm to suggest genre-scoped buckets for you.  You can choose any or all of them.  If you want to use your own buckets (which Jev is much more powerful at, you can write your own custom file to define them.  After reading the recommended ones, you can use `cp runs/<timestamp>/recommended_buckets.json buckets.json` to copy them into your own `buckets.json`, and edit them as you see fit, or you can create a new bucket list however you want.  *You cannot name a bucket `other`, it will collide with the fallback bucket for albums that don't fit in the others.*


## Install

Requires Python 3.11+ and [uv](https://docs.astral.sh/uv/).

```
uv sync
```

## Usage

```
uv run python -m bucketer path/to/playlist.csv
```

Run it from the project root: the caches and `runs/` are all resolved relative to the working directory.

With no `--limit` or `--sample` it processes **every row**, and each uncached album is one paid `jev` call. Try `--dry-run` or `--sample` first.

Options:
- `--limit N` — only process the first N rows (default: all rows; ignored with `--sample`)
- `--sample N` / `--seed S` — process N randomly chosen rows, original order kept (default seed 7; the same seed picks the same rows)
- `--threshold X` — minimum score (0-2) for an album to land in a bucket (default 0.8)
- `--dry-run` — skip `jev`; still fetches/caches Last.fm tags and prints the text that would be sent per album, and writes `dashboard.html` (see Output)
- `--dry-run` with `--select` and/or `--buckets` — plan mode: reads the Last.fm and jev caches only (no network, no API keys, no prompts) and writes `plan.json` with the albums, pending and cached jev calls, predicted cost (USD), predicted minutes and the Last.fm calls still needed (albums missing from the Last.fm cache count as both). The dashboard, bucket files and `summary.md` are written as usual, from cached data. `--select none` without `--buckets` predicts the Last.fm side of a dry run before any buckets exist. A real run shows the same prediction before asking to spend
- `--demo` — build `dashboard.html` from synthetic data and exit: no CSV, Last.fm or jev (the CSV argument is not needed). Meant for fast dashboard UI work; includes the Selected buckets tab
- `--yes` — proceed with the jev calls without the confirmation prompt (needed when there is no terminal)
- `--max-lastfm-calls N`, `--max-jev-calls N`, `--max-cost USD`, `--max-minutes M` — caps on the predicted Last.fm calls, jev calls, jev cost and duration (Last.fm plus jev). `--max-lastfm-calls` and `--max-minutes` are checked against a cache-only Last.fm prediction before the first Last.fm request; on a real run `--max-jev-calls`, `--max-cost` and `--max-minutes` (now Last.fm plus jev) are checked again before the first jev request; plan mode checks its plan. Over a cap the run exits with an error naming the cap, the prediction and the limit, before sending the requests the cap guards (a prediction equal to the limit passes). Without `--max-lastfm-calls` or `--max-minutes` a real run makes no Last.fm prediction, so its predicted duration is jev only. `--yes` never bypasses a cap; default: no cap
- `--select all|none|a,b,c` — score with these recommended buckets instead of showing the checklist (`none` = no recommended buckets)
- `--buckets PATH` — custom bucket file (path relative to the repo root), added to `--select`; skips the file prompt. Without a terminal, `--select` or `--buckets` is required
- `--jev-cache PATH` — `jev` score cache file (default `jev_cache.json`)
- `--lastfm-cache PATH` — Last.fm cache file (default `lastfm_cache.json`; missing folders are created)
- `--run-dir PATH` — write the run output to this folder instead of `runs/<timestamp>` (also with `--demo`); it is created if missing and must be empty if it already exists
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

`runs/<timestamp>/<bucket>.csv` per bucket (same header and row format as the input; a song can appear in several buckets, and `other.csv` holds songs that matched none), plus `dashboard.html` (unless `--no-dashboard`) (a self-contained page with a Monokai / Frutiger Aero theme toggle in the header, Monokai by default and remembered per browser, and three tabs, kept in the URL hash: **Recommended buckets** (#recommended, below), **Selected buckets** (#selected, filled in after the jev step: songs per bucket and other, albums by number of buckets matched, score histogram with the threshold line, a what-if-threshold strip, bucket overlap matrix, what fell into other and borderline albums) and **Full playlist** (#playlist, one searchable, filterable, sortable, paginated row per song with its buckets and top score; click a row for the album detail). The Recommended tab has up to 30 collapsible suggested-bucket cards from tag clusters, bucket size and coverage, top tags with Last.fm descriptions, tag overlap heatmap, outlier albums that fit no cluster, a searchable all-albums list, Last.fm data-quality tiles, a tag noise audit, release decades per bucket, and (when similar artists are cached) a "Similar to your outliers" table; click a bucket's Browse button or any album row for drill-down), plus `recommended_buckets.json` (every run) and `selected_buckets.json` on a real run or in plan mode (with each bucket's `source`).

Every run folder (`runs/<timestamp>/`, or `--run-dir`) also gets `summary.md`, a short markdown report: songs and albums, Last.fm coverage and calls, the buckets, the prediction when one was made (next to the actual jev calls, tokens, cost, Last.fm calls and minutes, except in plan mode), songs per bucket after a real run, and albums with no Last.fm tags. It is written even when the run stops early, with the reason (a cap hit before the first Last.fm request stops the run before its folder exists). Plan mode adds `plan.json` (see Options). `--demo` writes only the dashboard. The terminal also prints the Last.fm coverage and `jev` usage at the end.

## Notes

- Wide umbrella tags (rock, pop, alternative, indie, metal, electronic, instrumental, folk, ...) are listed in `UMBRELLA_TAGS` in `bucketer/dashboard/analysis.py`; the dashboard dims them in Top tags and never suggests them as buckets. Edit that set to taste.
- The tag noise audit flags single-album tags and the few uncertain tags (mostly artist names) in `NOISE_TAGS` in `bucketer/dashboard/noise.py`. Definite noise (favourites, ownership, ratings, labels, junk) is dropped earlier by `clean_tags` (`NOISE_TAGS` and patterns in `bucketer/tags.py`), so it never reaches jev or the dashboard; countries and nationalities are kept. Ticked tags can be copied as JSON from the page.
- Album covers on the dashboard come from Last.fm `album.getInfo` (one call per album, stored as `cover` on the `album` cache entry; `""` = Last.fm has none). The page links the Last.fm image URLs, so covers need internet to display; a ♪ placeholder shows when there is none or the image fails to load.
- Tag descriptions on the dashboard come from Last.fm `tag.getInfo` for the top ~40 tags, cached in the `tag` section of `lastfm_cache.json`. `tag.getSimilar` returns nothing in practice, so suggested buckets come from tag co-occurrence in your own playlist.
- Every artist and album name on the dashboard links to its Last.fm catalogue page, as the Last.fm API terms require.
- Last.fm responses are cached in `lastfm_cache.json` (`--lastfm-cache`; ~2 req/s); `jev` scores in `jev_cache.json` (`--jev-cache`), each entry with the input tokens its call used, keyed by the exact state text plus a fingerprint of the bucket questions (keys, descriptions, `not_for`, levels), so editing a bucket re-scores instead of reusing stale scores (old entries stay in the file). Entries from before fingerprints existed are adopted automatically when their bucket keys match the current ones. Delete a file, or use the matching `--refresh-*` flag, to force a refresh.

## Requesting a run

You can have your playlist bucketed without cloning the repo or holding API keys, by opening a request on GitHub. **Everything is public:** the CSV you upload is attached to a public issue, and your dashboards, bucket files and result CSVs are published on this repo's GitHub Pages site and in public `request/*` branches until about a week after the request closes.

1. Export your playlist from [Spotlistr](https://www.spotlistr.com/) as CSV and keep the file unchanged (UTF-8, at most 5 MB, the Spotlistr header and at least one song).
2. Open a [new issue](../../issues/new/choose), choose **Bucket request**, upload the CSV under **Playlist CSV**, tick the consent box and submit. Editing the issue afterwards changes nothing; to use a different playlist, open a new request.
3. A check validates the CSV and predicts the Last.fm calls and duration of a dry run. The owner approves every run; once the dry run is done the bot comments a link to your dashboard (`https://gdsmith1.github.io/jev-playlist-bucketer/request/<n>/dashboard.html`) and the recommended buckets.
4. Reply with a Run command to score the albums with `jev`. The bot comments the predicted cost and duration and the run waits for the owner's approval; when it's done you get a link to the updated dashboard and one CSV per bucket. The request stays open for more runs.

**Run commands.** Only comments by the requester or the owner count, each new comment starts a new plan, and editing a comment does nothing.

| Comment | Buckets scored |
|---|---|
| `/run recommended` | every recommended bucket |
| `/run recommended a,b` | the listed recommended buckets (names from the dashboard, comma-separated) |
| `/run` plus custom buckets | your own buckets |
| `/run recommended a,b` plus custom buckets | both |

- The `/run` line must come first. Custom buckets are either one attached `.json` file (the attachment link alone on its line) or one fenced ```` ```json ```` block, shaped like `{"bucket_name": {"description": "..."}}`. Any other text in the comment gets it rejected.
- Custom bucket names may only use lowercase letters and digits joined by single underscores (`post_rock`); every bucket needs a non-empty description and can't reuse the name of a recommended bucket you selected. A bucket named `other` is renamed `other_genre`.
- Options can't be set: the threshold stays at 0.8, and comments containing flags such as `--threshold` are rejected.

**Limits.**
- A dry run is refused over 8,000 Last.fm calls or 4 hours.
- A real run is refused over $1.00 of predicted `jev` cost or 4 hours, and can't spend more than the plan the owner approved.
- At most 3 real runs per requester across their open requests (listed users, such as the owner, are exempt).
- At most 10 dashboards live at once; new requests and runs are refused until one expires.
- Real runs never call Last.fm: they reuse the dry run's data (kept 7 days without use) and the playlist (kept 30 days), after which you need a new request.

**Expiry.** A request with no activity for 7 days is closed (runs still waiting for approval are cancelled). About 7 days after a request closes, its branches and dashboards are deleted. The owner can remove everything at once with the "Purge requests" workflow (Actions tab, owner only, asks to type `delete all requests`).

## Development

- Clone only `main`: `git clone --single-branch --branch main https://github.com/gdsmith1/jev-playlist-bucketer.git`. The repo also holds public `request/*` branches with other people's run results, which a plain clone would fetch.
- Run the tests with `uv run python -m unittest discover tests`; lint with `uv run ruff check . --exclude .claude` and `uv run ruff format --check . --exclude .claude` (ruff is a dev dependency installed by `uv sync`; `uv run ruff format . --exclude .claude` fixes formatting).
- For dashboard work, `uv run python -m bucketer --demo` writes `runs/<timestamp>-demo/dashboard.html` from synthetic data in about a second. See `bucketer/dashboard/static/THEMES.md` for how the two themes are kept apart. The dashboard is desktop-only.
- `main` is protected: every change goes through a pull request with one approval and passing checks (lint and format, tests on the oldest and newest supported Python, commit messages, `pip-audit`, and the Actions lockfile). Commits and PR titles must follow [Conventional Commits](https://www.conventionalcommits.org/).
- Releases are tags only. On every push to `main`, python-semantic-release reads the conventional commits since the last tag and, when they call for one, tags that commit `vX.Y.Z` and creates a GitHub release with generated notes (`feat` bumps the minor version and `fix`/`perf` the patch while on 0.x). It never commits, so `version` in `pyproject.toml` is a placeholder and there is no changelog file: see [Releases](../../releases).
- Dependencies are pinned exactly in `pyproject.toml` and hashed in `uv.lock`. Dependabot proposes weekly updates for Python packages and GitHub Actions once a release is at least 7 days old (security fixes right away), and those PRs merge themselves when checks pass.
- Supply chain: every workflow uses the GitHub Actions lockfile `.github/workflows/actions.lock`, which locks each action to a commit SHA, and the repo setting that requires SHA-pinned actions (`sha_pinning_required`) is on, together with a policy that refuses workflows missing from the lockfile. After changing any `uses:` line or adding a workflow, run `gh actions-lock` ([`github/gh-actions-lock`](https://github.com/github/gh-actions-lock)) and commit the result. Reusable workflow calls are local only (`./.github/workflows/*.yml`). Python packages are installed in CI only from the hash-locked `uv.lock` via `uv sync --locked`; uv itself comes from the `astral-sh/setup-uv` action (an exact uv version).
