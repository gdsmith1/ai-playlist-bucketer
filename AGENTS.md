# AGENTS.md

Operational notes for agents. User-facing setup and usage live in `README.md`; read the code for the rest.

## Where things are
All paths are relative to the repo root, which is also where commands must be run (caches and `runs/` use the working directory).

| Thing | Location | Notes |
|---|---|---|
| CLI entry point | `bucketer/__main__.py` | run as `python -m bucketer`; the CLI lives in `bucketer/cli.py` |
| Row loading, grouping, bucket output | `bucketer/pipeline.py` | `split_lines` is the one header and row check (Spotlistr header via `is_spotlistr_header`), shared by `load_rows` and `ci_inputs` |
| Request input for the Actions workflows | `bucketer/ci_inputs.py` | `python -m bucketer.ci_inputs request --csv PATH --message PATH`; requester text reaches it **only via env vars** (`ISSUE_BODY`), never interpolated into a `run:` line; finds the one upload under `### Playlist CSV` (`UPLOAD_LABEL`, must match the issue form), downloads only `https://github.com/user-attachments/files/<id>/<name>` (no auth, 5 MB cap, timeouts), validates the CSV; writes `accepted=true\|false` to `$GITHUB_OUTPUT` and the CSV or a fixed rejection message (never echoes body text); never shells out or evaluates input |
| Run flow | `bucketer/cli.py` | pass 1: fetch Last.fm for every album, write the dashboard; real runs then choose buckets (`checkpoint.py`), confirm the spend, and pass 2 scores with jev; then write CSVs. `JevClient` is built after selection and never in dry runs. Plan mode (`--dry-run` plus `--select`/`--buckets`) uses an offline Last.fm client (cache only, misses recorded in `missing`), resolves the buckets without prompts and writes `plan.json` via `estimates.predict_plan`; real runs show the same prediction in `confirm_spend` |
| Bucket selection and spend check | `bucketer/checkpoint.py` | `suggest_buckets` turns dashboard clusters into buckets, `write_recommended`, `choose_buckets` (`--select`/`--buckets` or the questionary checklist plus custom-file prompt), `load_custom`, `confirm_spend` (`--yes` skips; no terminal without it exits) |
| jev client, question building, `FALLBACK_BUCKET` | `bucketer/jev.py` | uses the official `typesafe-sdk`; the only code that spends tokens; owns `jev_cache.json` |
| Cost and duration rates | `bucketer/estimates.py` | the only place a price, rate or per-call duration is hardcoded, each with its source URL and `checked:` date; pure helpers `predict_jev_cost`, `predict_lastfm_calls`, `predict_minutes`; the Last.fm rate is imported from `LASTFM_MIN_INTERVAL` |
| Last.fm client, `Throttle` | `bucketer/lastfm.py` | `requests` + urllib3 `Retry` for transport errors; owns `lastfm_cache.json`; error codes in `KEY_REJECTED_ERRORS` (10 invalid key, 26 suspended, 33 Pro required, which every read method returns since 2026-12-01 unless the key owner has Last.fm Pro) flush the cache and raise `SystemExit` on the first response instead of counting as per-album errors |
| Genre dashboard | `bucketer/dashboard/` | written on every run unless `--no-dashboard`, and rewritten after pass 2 on real runs: with `jev_result` it gains a "Selected buckets" tab (`static/sections/selected.js`, pure computation in `jevresults.py`: per-bucket counts, other, overlap, jev-vs-tag-fit agreement for recommended buckets, borderline scores within 0.25 below the threshold) and a per-album `jev` record shown as bars in the all-albums drill-down; without it the output is unchanged; `analysis.py` (pure `analyze`: clusters with label tags/cohesion/similar artists, outliers merged by artist with specific reasons, `album_records` per album, `lastfm_names`: shown artist/album name -> the name Last.fm was asked for, used by `lfmUrl` in `app.js` to link every artist and album name to its `last.fm/music/...` catalogue page as the Last.fm API terms require), `quality.py` / `noise.py` / `decades.py` / `similar.py` (data-quality counts, tag noise audit with a small dashboard-only `NOISE_TAGS` list of uncertain tags; definite noise is dropped by `clean_tags` in `tags.py`, decade histograms, similar-artist neighbours of outliers), `render.py` (`render`, `write_dashboard`), `songs.py` (`song_dicts`: per-song dicts the CLI passes as `songs=` to `write_dashboard`/`analyze`; without it the Full playlist tab shows one row per album), `static/` (three tabs recommended/selected/playlist via `tabs.js`, URL hash; Aero/Monokai theme toggle in `sections/theme.js`, theme registry `THEMES` in `render.py`; JS-level theme differences only in `static/themes.js` via `tv()`; rules in `static/THEMES.md`; Monokai css frozen by a hash test; theme-only markup tagged `data-theme-only`; `page.html`, `style.css`, `app.js` helpers, one `sections/*.js` per page section, concatenated at render time; photo assets in `static/img/` (credits in `CREDITS.md`) are referenced once each as `url(img/<file>)` in `style.css` and inlined as base64 by `inline_assets` in `render.py`, so the report stays one file) -> `runs/<ts>/dashboard.html`; no jev |
| Tag cleaning / name cleaning / jev text | `bucketer/tags.py`, `names.py`, `formatting.py` | `format_for_jev` is in `formatting.py` |
| JSON cache / data shapes | `bucketer/cache.py`, `models.py` | |
| Last.fm cache | `lastfm_cache.json` | sections `album` (`artist\|clean album`; entries also carry `cover`, `""` = none, fetched lazily for older entries) `artist` (primary artist; `extras.similar_full` = up to 30 `{name, match}`, fetched lazily only with `--similar`, `[]` = none found) and `tag` (`tag.getInfo` summary), lowercase keys; `null` = genuinely not found, errors are never cached |
| jev score cache | `jev_cache.json` | key = sha256 of bucket fingerprint + `\n` + the exact `format_for_jev` text; value `{label, scores, confidence, fingerprint, input_tokens}` (`input_tokens` = what that call cost per `response.usage`, `null` if unreported; entries written before it was added lack it and still hit). Legacy entries (key = sha256(text), no fingerprint) are lazily copied under the new key when their score keys equal the current bucket keys, never deleted |
| Run output | `runs/<timestamp>/<bucket>.csv` | one folder per run, including dry runs (empty); plan mode adds `plan.json` (`{albums, pending, cached, predicted_cost, predicted_minutes, lastfm_calls}`) |
| Buckets | `runs/<ts>/recommended_buckets.json`, `runs/<ts>/selected_buckets.json`, `buckets.json` | recommended = all suggestions, written every run incl. dry runs; selected = what was scored, each with `source` (`recommended`/`custom`); `buckets.json` at the repo root is the suggested home for a user-owned custom file (`{key: {"description"}}`, loaded via the prompt or `--buckets`), never written by code, do not edit |
| Playlist input | `spotlistr-exported-playlist.csv` | local, gitignored |
| Secrets | `.env` | `LASTFM_API_KEY`, `TYPESAFE_API_KEY` |
| CI | `.github/workflows/` | `ci.yml` on PRs and pushes to `main`: `poetry check --lock`, `ruff check`, `ruff format --check`, the offline unittest suite as `test (oldest)`/`test (newest)` (3.11 and 3.15; keep those job names, the ruleset requires them), `cz check` on every PR commit, `pip-audit` on the locked environment, and `gh actions-lock` verify; `pr-title.yml` checks the PR title is conventional; `release.yml` cuts tag-only releases on `main`; `dependabot-automerge.yml` approves Dependabot PRs and enables auto-merge; `publish.yml` and `deploy-pages.yml` are reusable (`workflow_call`) jobs for the request workflows: publish commits an uploaded run folder to `request/<n>` (dry run, orphan) or `request/<n>-run<k>` (real run, forked from the dry-run commit, plus `jev_cache.json`), with the run folder at the branch root and never a Last.fm cache (`contents: write`, concurrency `publish`); deploy puts every live `request/*` branch in a folder of the same name and redeploys the whole Pages site (`contents: read`, `pages: write`, `id-token: write`, concurrency `pages`); see their header comments for the caller contract. Every `uses:` is an exact tag locked in `actions.lock`; no secrets |
| Branch rules | GitHub rulesets (repo settings, not in git) | `main: pull requests` (PR required, 1 approval, no force-push or deletion; bypass: admins always, Dependabot on its own PRs) and `main: required checks` (`lint`, `test (oldest)`, `test (newest)`, `commits`, `audit`, `actions-lock`, `conventional-title`; bypass: admins). Nothing else can push to `main`, including workflows. Renaming a required job means updating the ruleset. `branches: admin only` covers every other branch except `request/**` and `dependabot/**/*`: it blocks creating, updating and deleting them, and only admins bypass it. So the workflow token can write only `request/<n>` branches, and only admins can push feature branches. Patterns use fnmatch with `FNM_PATHNAME`, so `**` alone matches one path segment (`request/a/b` is blocked) and Dependabot's `dependabot/<ecosystem>/<name>` needs `**/*`. Tags are not covered, because `release.yml` pushes `v*` tags with the same token |
| Actions lockfile | `.github/workflows/actions.lock` | machine-generated, never edit by hand: after changing any `uses:` run `gh actions-lock` (extension `github/gh-actions-lock`) and commit the result |
| Releases | `[tool.semantic_release]` in `pyproject.toml`, `release.yml` | tag-only: on every push to `main`, python-semantic-release reads conventional commits since the last `vX.Y.Z` tag and, if they warrant it, tags that commit and creates a GitHub release with generated notes. No release commit, no changelog file; `project.version` is a `0.0.0` placeholder, the git tag is the version |

`*.json`, `*.csv`, `runs/`, `.env` are gitignored, so none of the above data files show up in `git status`.

## Commands
Run from the repo root.
```
poetry install

# tests (offline: Last.fm session and jev SDK client are mocked)
poetry run python -m unittest discover tests
poetry run python -m unittest tests.test_tags                # one module
poetry run python -m unittest tests.test_lastfm.LastfmTest.test_error_not_cached   # one test

# safe run: Last.fm only, prints the jev input per album, no jev calls
poetry run python -m bucketer spotlistr-exported-playlist.csv --sample 300 --seed 7 --dry-run

# lint and format check (ruff is a dev dependency; `poetry run ruff format . --exclude .claude` fixes formatting)
poetry run ruff check . --exclude .claude
poetry run ruff format --check . --exclude .claude

# commit messages (CI checks every commit in a PR)
poetry run cz check --rev-range origin/main..HEAD

# real run (spends jev tokens, needs explicit user approval)
poetry run python -m bucketer spotlistr-exported-playlist.csv --sample 300 --seed 7
```
Other flags: `--demo` (synthetic dashboard, no CSV/Last.fm/jev), `--limit N` (first N rows; **default is all rows**, so always pass `--dry-run`, `--sample` or `--limit` when testing), `--threshold X` (default 0.8), `--select all|none|a,b,c` and `--buckets PATH` (one of them is needed for real runs without a TTY), `--no-dashboard`, `--similar` (one extra Last.fm call per uncached artist for the dashboard's similar-artists section; never needed for tests), `--yes` (skips the confirmation; never pass it without owner approval), `--jev-cache PATH`, `--lastfm-cache PATH`, `--run-dir PATH` (instead of `runs/<timestamp>`, also with `--demo`; must be empty if it exists), `--refresh-lastfm`, `--refresh-jev` (see README or `-h`). The `--refresh-*` flags replace the whole cache file with only the albums from that run, so back the file up first.

## Rules for working here
- **Mobile is not supported.** The dashboard is desktop-only: do not design, test or fix phone/narrow-viewport layouts (the existing narrow-width media queries are best-effort leftovers).
- For dashboard UI work use `poetry run python -m bucketer --demo`: it writes `runs/<ts>-demo/dashboard.html` from synthetic data with no CSV, Last.fm or jev (about a second, no network).
- **Dependencies are pinned exactly.** Every direct dependency in `pyproject.toml` (including `[dependency-groups]` and `build-system`) uses `==`; everything else is pinned with hashes in `poetry.lock`. Change a pin with `poetry add <pkg>==<version>` (or `--group dev`/`release`), never a range, then run `poetry run pip-audit --strict --skip-editable`. Dependabot opens weekly PRs for pip and Actions, only for releases at least 7 days old (`cooldown`; security updates skip it). Python is `>=3.11` because typesafe-sdk 0.7.6 dropped 3.10.
- **Every change goes through a PR** into `main`: 1 approval and all required checks (see Branch rules); Dependabot PRs approve and auto-merge themselves once checks pass.
- **Conventional commits only** (`feat:`, `fix:`, `chore:`, `docs:`, `ci:`, `style:`, `refactor:`, `test:`, `build:`, `perf:`, `revert:`; `!` or a `BREAKING CHANGE:` footer for breaking changes). CI rejects PRs with any other commit message or PR title, and semantic-release derives the version from them (`feat` → minor, `fix`/`perf` → patch while on 0.x). Releases are tags only: never bump `project.version`, add a changelog file, or create tags by hand.
- **Never run `python -m bucketer` without `--dry-run` unless the user explicitly approves.** Real runs spend jev tokens (a 300-song sample is about 270 calls). Dry runs only call Last.fm, and cached entries make them nearly free.
- Changing `format_for_jev` output changes every jev cache key, so previously paid-for scores stop being reused. Do it deliberately and say so.
- Tag filtering in `clean_tags` is re-applied when reading the Last.fm cache, so filter changes need no cache clearing. Changing what gets *fetched* does.
- `other` is a built-in fallback bucket (`FALLBACK_BUCKET` in `bucketer/jev.py`), never sent to jev; a suggested bucket named `other` is renamed `other_genre`.
- `--sample N --seed S` picks the same rows every time for a given playlist; use seed 7 to compare against earlier runs.
- Tests: `poetry run python -m unittest discover tests` (offline). Add tests alongside new behavior.
- Last.fm is throttled to about 2 requests/s (`LASTFM_MIN_INTERVAL` in `bucketer/lastfm.py`); don't parallelize calls.
