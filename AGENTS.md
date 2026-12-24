# AGENTS.md

Notes for agents: what the code can't tell you, and the rules for working here. `README.md` is for people who just want a playlist sorted. Flags, defaults, caps and the constants a user may tweak: `uv run python -m bucketer -h`. Everything else: read the code; modules and workflows document themselves in their docstrings and header comments.

## Where things are
Run everything from the repo root: caches and `runs/` are written to the working folder.
- `bucketer/cli.py`: CLI and run flow. `pipeline.py`: CSV rows, album grouping, bucket CSVs. `checkpoint.py`: bucket choice, caps, spend confirmation.
- `bucketer/lastfm.py`, `jev.py`: the two API clients and their caches; `jev.py` is the only code that spends money. `estimates.py`: every price and rate, with source and date checked.
- `bucketer/dashboard/`: the dashboard. Theme rules in `static/THEMES.md`.
- `bucketer/ci_inputs.py`, `ci_request.py`, `ci_ttl.py`: the Python side of the request workflows (`dry-run-request.yml`, `run-command.yml`, `ttl.yml`, `purge-requests.yml`, reusable `publish.yml` and `deploy-pages.yml`).
- Local and gitignored: `.env`, `spotlistr-exported-playlist.csv`, the caches, `runs/`. `buckets.json` at the root is the user's own bucket file: code never writes it, don't edit it.

## Outside the repo
- **Rulesets** (repo settings): `main: pull requests` (PR, 1 approval, no force-push or deletion; bypass: admins, Dependabot on its own PRs) and `main: required checks` (`lint`, `test (oldest)`, `test (newest)`, `commits`, `audit`, `actions-lock`, `conventional-title`; bypass: admins). Required checks match job names, so renaming a job means updating the ruleset. `branches: admin only` blocks creating, updating and deleting every branch except `request/**` and `dependabot/**/*` (bypass: admins), so the workflow token can only write `request/*` branches and only admins push feature branches. Patterns use fnmatch with `FNM_PATHNAME`: `**` alone matches one segment (`request/a/b` is blocked), hence `dependabot/**/*`. Tags aren't covered, because `release.yml` pushes `v*` tags with the workflow token.
- **Actions settings**: `sha_pinning_required` is on (`gh api repos/gdsmith1/ai-playlist-bucketer/actions/permissions`) and the "Require lockfile" policy is active (`gh api repos/gdsmith1/ai-playlist-bucketer/actions/policies`, rule `require_lockfile`), which blocks any workflow not onboarded in `actions.lock`. Keep both on.
- **Environments**: `lastfm` holds `LASTFM_API_KEY`, `jev` holds only `TYPESAFE_API_KEY` (the real run's lookups are all cached). Both need the owner's approval.
- **Pages**: the site's source is GitHub Actions (`deploy-pages.yml`), serving each live `request/*` branch at `https://gdsmith1.github.io/ai-playlist-bucketer/<branch>/`.
- **Last.fm** read methods return error 33 since 2026-12-01 unless the key's owner has Last.fm Pro.
- **Scheduled workflows** in a public repo are disabled after 60 days without repository activity (Dependabot's weekly PRs should prevent it). Re-enable with `gh workflow enable ttl.yml`.
- **uv** is pinned in every `astral-sh/setup-uv` step's `version:` plus the `required-version` floor in `pyproject.toml`. Dependabot doesn't see these, so bump them by hand, all together.

## Commands
```
uv sync

# tests (offline: Last.fm and the model client are mocked)
uv run python -m unittest discover tests
uv run python -m unittest tests.test_tags                # one module
uv run python -m unittest tests.test_lastfm.LastfmTest.test_error_not_cached   # one test

# safe run: Last.fm only, prints the model input per album, spends nothing
uv run python -m bucketer spotlistr-exported-playlist.csv --sample 300 --seed 7 --dry-run

# plan mode: caches only (no network, no keys), writes the predicted spend to plan.json
uv run python -m bucketer spotlistr-exported-playlist.csv --sample 300 --seed 7 --dry-run --select all

# dashboard UI work: synthetic data, no CSV, network or keys, about a second
uv run python -m bucketer --demo

# lint and format (`uv run ruff format . --exclude .claude` fixes formatting)
uv run ruff check . --exclude .claude
uv run ruff format --check . --exclude .claude

# commit messages (CI checks every commit in a PR)
uv run cz check --rev-range origin/main..HEAD
```

## Rules for working here
- **Never run `python -m bucketer` without `--dry-run` (or `--demo`, `-h`) unless the user explicitly approves.** Real runs spend money: a 300-song sample is about 270 model calls. Never pass `--yes` without the owner's approval.
- `--limit` defaults to every row, so always pass `--dry-run`, `--sample` or `--limit` when testing. Use `--sample 300 --seed 7` to compare against earlier runs.
- The `--refresh-*` flags replace the whole cache file with only that run's albums: back the file up first.
- Changing `format_for_jev` output changes every score cache key, so paid-for scores stop being reused. Do it deliberately and say so. Tag filter changes in `clean_tags` need no Last.fm cache clearing (it's re-applied on read); changing what gets fetched does.
- `other` is reserved for albums that fit no bucket and is never sent to the model.
- Last.fm is throttled to the terms' limit (about 2 requests/s); don't parallelize calls.
- Recommended buckets come from tag co-occurrence because Last.fm's `tag.getSimilar` returns nothing in practice.
- **Say "the model", never jev, in anything a user reads**: the README, `-h`, the dashboard's visible text, the issue form, bot comments, `summary.md` and CLI exit messages (they can reach `summary.md`). Identifiers, data keys, file names and flags like `--max-jev-calls` keep `jev`. One exception, at the owner's request: the README's "Powered by" credit line names jev (and Spotlistr and Last.fm) with links. Keep it.
- Request instructions live in the issue form and the bot comments, not the README, whose request section stays an overview without commands, limits or expiry details.
- The dashboard is desktop-only: don't design, test or fix narrow layouts.
- Tests are offline; add them alongside new behavior.

### Request workflow invariants
The requester controls the issue body, comments and CSV. Keep these when editing:
- Requester text reaches only `ci_inputs.py`, only through `env:` (`ISSUE_BODY`, `COMMENT_BODY`); never `${{ }}` inside a `run:` (`tests/test_ci_request.py`).
- Rejection messages are fixed text and never echo requester text. In `summary.md`, which bot comments quote, playlist, bucket and exit text only appears as inline code spans, never in tables (`summary.py`).
- `UPLOAD_LABEL` in `ci_inputs.py` equals the form's upload label (`tests/test_issue_form.py`).
- Request workflows set `run-name: request #<n> ...` to match `ci_ttl.RUN_TITLE`, which is how TTL finds their waiting runs (tested).
- Secrets only reach the two approval-gated jobs: `LASTFM_API_KEY` the dry-run job, `TYPESAFE_API_KEY` the real-run job, which never gets a Last.fm key (`tests/test_ci_request.py`). No other job gets a secret besides `GITHUB_TOKEN`.
- Never put a Last.fm cache in a branch, artifact or Pages: it lives in the Actions cache only (Last.fm terms).

## Repo conventions
- **Every change goes through a PR** into `main` with 1 approval and the required checks. Dependabot PRs approve and auto-merge themselves.
- **Conventional commits only** (`feat`, `fix`, `chore`, `docs`, `ci`, `style`, `refactor`, `test`, `build`, `perf`, `revert`; `!` or `BREAKING CHANGE:` for breaking changes), in commits and PR titles. Releases are tags cut by `release.yml`: never bump `project.version`, add a changelog or tag by hand.
- **Exact pins.** Direct dependencies use `==`; change one with `uv add <pkg>==<version>` (or `--group dev`/`release`), never a range, then `uv lock --check`. Python is `>=3.11` because typesafe-sdk 0.7.6 dropped 3.10.
- **Workflows are locked down.** `actions.lock` is machine-generated: after changing any `uses:` or adding a workflow, run `gh actions-lock` (extension `github/gh-actions-lock`) and commit the result. New or bumped actions must be at least 7 days old. Reusable workflow calls are local only (`./.github/workflows/*.yml`). Python packages come only from `uv sync --locked`: no `pip install`/`pipx install`, no restoring a cached virtualenv (`enable-cache` stays false).
