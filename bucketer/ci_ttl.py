"""Request expiry for the daily TTL workflow (.github/workflows/ttl.yml); pure decisions, the workflow does the API calls.

A request (an open `bucket-request` issue) with no activity (`updated_at`) for TTL is closed, and its runs still waiting
for approval are cancelled. The branches (`request/<n>`, `request/<n>-run<k>`) and the Actions cache
(`lastfm-request-<n>`) of a request closed at least TTL ago are deleted.

The workflow writes what `gh api --jq` returns to files (one JSON object or one string per line) and reads back one item
per line from stdout. Run titles may contain requester text, so they are only ever parsed here, never in a `run:` line;
everything printed is an integer or a name rebuilt from one. Malformed input raises (ValueError or TypeError), so the job fails instead of
deleting the wrong thing.

    python -m bucketer.ci_ttl inactive OPEN_ISSUES          -> issue numbers to close
    python -m bucketer.ci_ttl waiting-runs RUNS NUMBERS     -> "<run id> <issue number>" to cancel
    python -m bucketer.ci_ttl numbers REFS CACHE_KEYS       -> issue numbers that still have branches or caches
    python -m bucketer.ci_ttl cleanup REFS CACHE_KEYS ISSUES -> "branch request/<n>[-run<k>]" or "cache lastfm-request-<n>"
    python -m bucketer.ci_ttl purge REFS CACHE_KEYS         -> the same lines for every request branch and cache, whatever its age
                                                               (purge-requests.yml, the admin's instant cleanup)

`--now` (ISO 8601 with a timezone) replaces the current time, for manual checks.
"""

import argparse
import json
import re
import sys
from collections.abc import Iterable
from datetime import UTC, datetime, timedelta

TTL = timedelta(days=7)
NUMBER = r"[1-9][0-9]{0,8}"
# The names publish.yml creates (deploy-pages.yml serves the same set); other request/* branches are left alone.
BRANCH = re.compile(rf"refs/heads/(request/({NUMBER})(?:-run[1-9][0-9]{{0,2}})?)")
CACHE_KEY = re.compile(rf"lastfm-request-({NUMBER})")
# The request workflows set `run-name: request #<n> ...`, the only way to tell from the runs API which request a run
# belongs to. Only runs of issue events count, so a run title can't name another request unless one of those workflows
# drops its run-name (then the title is the issue title).
RUN_TITLE = re.compile(rf"request #({NUMBER})(?![0-9])")
REQUEST_EVENTS = frozenset({"issues", "issue_comment"})


def parse_time(value: str) -> datetime:
    """A GitHub timestamp (`2026-12-14T09:30:00Z`); naive times are refused."""
    if not isinstance(value, str):
        raise TypeError(f"not a timestamp: {value!r}")
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        raise ValueError(f"timestamp without a timezone: {value!r}")
    return parsed


def expired(timestamp: str, now: datetime) -> bool:
    """True when at least TTL has passed since the timestamp."""
    return now - parse_time(timestamp) >= TTL


def positive_int(value) -> int:
    if type(value) is not int or value < 1:
        raise ValueError(f"not a positive integer: {value!r}")
    return value


def inactive(issues: Iterable[dict], now: datetime) -> list[int]:
    """Open requests to close: `{number, updated_at, pull_request}` objects whose last update is at least TTL old."""
    found = set()
    for issue in issues:
        number = positive_int(issue["number"])
        if issue.get("pull_request"):
            continue
        if expired(issue["updated_at"], now):
            found.add(number)
    return sorted(found)


def waiting_runs(runs: Iterable[dict], numbers: Iterable[int]) -> list[tuple[int, int]]:
    """(run id, issue number) for `{id, event, display_title}` runs that belong to one of the given requests."""
    wanted = set(numbers)
    found = []
    for run in runs:
        run_id = positive_int(run["id"])
        title = run.get("display_title")
        if run.get("event") not in REQUEST_EVENTS or not isinstance(title, str):
            continue
        match = RUN_TITLE.match(title)
        if match and int(match.group(1)) in wanted:
            found.append((run_id, int(match.group(1))))
    return sorted(found)


def branch_names(refs: Iterable[str]) -> dict[str, int]:
    """Request branch name -> issue number, for full refs (`refs/heads/request/12-run1`) of request branches."""
    found = {}
    for ref in refs:
        match = BRANCH.fullmatch(ref)
        if match:
            found[match.group(1)] = int(match.group(2))
    return found


def cache_keys(keys: Iterable[str]) -> dict[str, int]:
    """Cache key -> issue number, for `lastfm-request-<n>` keys only."""
    found = {}
    for key in keys:
        match = CACHE_KEY.fullmatch(key)
        if match:
            found[key] = int(match.group(1))
    return found


def request_numbers(refs: Iterable[str], keys: Iterable[str]) -> list[int]:
    """Issue numbers that still have a request branch or a Last.fm cache."""
    return sorted(set(branch_names(refs).values()) | set(cache_keys(keys).values()))


def closed_long_ago(issues: Iterable[dict], now: datetime) -> set[int]:
    """Numbers of `{number, state, closed_at}` issues closed at least TTL ago. Reopened issues are open, so kept."""
    found = set()
    for issue in issues:
        number = positive_int(issue["number"])
        if issue.get("state") == "closed" and issue.get("closed_at") and expired(issue["closed_at"], now):
            found.add(number)
    return found


def cleanup(refs: Iterable[str], keys: Iterable[str], issues: Iterable[dict], now: datetime) -> tuple[list[str], list[str]]:
    """(branches, cache keys) to delete: those of requests closed at least TTL ago. Unknown issues are kept."""
    done = closed_long_ago(issues, now)
    branches = sorted(name for name, number in branch_names(refs).items() if number in done)
    caches = sorted(key for key, number in cache_keys(keys).items() if number in done)
    return branches, caches


def purge(refs: Iterable[str], keys: Iterable[str]) -> tuple[list[str], list[str]]:
    """(branches, cache keys) of every request, regardless of age or state. Names that aren't request names are left alone."""
    return sorted(branch_names(refs)), sorted(cache_keys(keys))


def read_lines(path: str) -> list[str]:
    with open(path, encoding="utf-8") as handle:
        return [line.rstrip("\n") for line in handle if line.strip()]


def read_objects(path: str) -> list[dict]:
    objects = [json.loads(line) for line in read_lines(path)]
    for item in objects:
        if not isinstance(item, dict):
            raise TypeError(f"{path}: expected one JSON object per line")
    return objects


def read_numbers(path: str) -> list[int]:
    return [positive_int(int(line)) for line in read_lines(path)]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m bucketer.ci_ttl", description=__doc__.split("\n\n")[0])
    parser.add_argument("--now", type=parse_time, default=None, help="current time (ISO 8601 with a timezone)")
    commands = parser.add_subparsers(dest="command", required=True)
    command = commands.add_parser("inactive", help="open requests with no activity for 7 days")
    command.add_argument("issues", help="JSON lines: {number, updated_at, pull_request}")
    command = commands.add_parser("waiting-runs", help="waiting runs of the given requests")
    command.add_argument("runs", help="JSON lines: {id, event, display_title}")
    command.add_argument("numbers", help="issue numbers, one per line")
    command = commands.add_parser("numbers", help="requests that still have branches or caches")
    command.add_argument("refs", help="full refs, one per line")
    command.add_argument("caches", help="cache keys, one per line")
    command = commands.add_parser("cleanup", help="branches and caches of requests closed 7 days ago")
    command.add_argument("refs", help="full refs, one per line")
    command.add_argument("caches", help="cache keys, one per line")
    command.add_argument("issues", help="JSON lines: {number, state, closed_at}")
    command = commands.add_parser("purge", help="every request branch and cache, whatever its age")
    command.add_argument("refs", help="full refs, one per line")
    command.add_argument("caches", help="cache keys, one per line")
    args = parser.parse_args(argv)
    now = args.now or datetime.now(UTC)

    if args.command == "inactive":
        lines = [str(n) for n in inactive(read_objects(args.issues), now)]
    elif args.command == "waiting-runs":
        lines = [f"{run} {n}" for run, n in waiting_runs(read_objects(args.runs), read_numbers(args.numbers))]
    elif args.command == "numbers":
        lines = [str(n) for n in request_numbers(read_lines(args.refs), read_lines(args.caches))]
    elif args.command == "purge":
        branches, caches = purge(read_lines(args.refs), read_lines(args.caches))
        lines = [f"branch {b}" for b in branches] + [f"cache {c}" for c in caches]
    else:
        branches, caches = cleanup(read_lines(args.refs), read_lines(args.caches), read_objects(args.issues), now)
        lines = [f"branch {b}" for b in branches] + [f"cache {c}" for c in caches]
    for line in lines:
        print(line)
    return 0


if __name__ == "__main__":
    sys.exit(main())
