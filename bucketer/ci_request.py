"""Decisions and bot comments of the dry-run request workflow (.github/workflows/dry-run-request.yml), stdlib only.

Nothing here reads requester text: `check` reads the key-less prediction (`plan.json`, numbers only) and the list of
request branches, and `comment` reads files the CLI wrote into the run folder. The only requester-influenced text that
reaches a comment is `summary.md` (already escaped by `bucketer.summary`) and `recommended_buckets.json` (JSON, put in a
fenced block longer than any backtick run inside it, so it renders literally).

`check --plan PATH --refs PATH --message PATH` decides whether a validated request may wait for the owner's approval:
it's refused over MAX_LASTFM_CALLS predicted Last.fm calls, over MAX_MINUTES predicted minutes, or when MAX_DASHBOARDS
dry-run dashboards (`refs/heads/request/<n>` lines in --refs, one ref per line as `gh api .../matching-refs --jq` prints
them) are already live. Appends `accepted=true|false` to $GITHUB_OUTPUT and writes the comment to --message: the
prediction and that it waits for the owner, or the fixed reason. Exits 0 either way.

`comment --run-dir DIR --issue N --site-url URL --output PATH` writes the comment posted after the dry run is published:
the dashboard URL, the recommended buckets as a json block, the Run command syntax and `summary.md`.
"""

import argparse
import json
import os
import re

# Caps of a dry run. The workflow passes the same numbers to the CLI as --max-lastfm-calls and
# --max-minutes; tests/test_ci_request.py checks that they match.
MAX_LASTFM_CALLS = 8000
MAX_MINUTES = 240
MAX_DASHBOARDS = 10

DRY_RUN_REF = re.compile(r"refs/heads/request/[1-9][0-9]*")  # request/<n>; request/<n>-run<k> are real runs
SITE_URL = re.compile(r"https://[A-Za-z0-9.-]+(?:/[A-Za-z0-9._-]+)*/?")
RECOMMENDED_PATH = "recommended_buckets.json"
SUMMARY_PATH = "summary.md"
MAX_COMMENT = 65000  # GitHub refuses comments over 65,536 characters

AGAIN = "Please open a new request"
TOO_MANY_CALLS = (
    "This playlist would need about {calls:,} Last.fm calls, over the limit of {limit:,} per request, so this request "
    f"has been closed. {AGAIN} with a shorter playlist."
)
TOO_LONG = (
    "A dry run of this playlist would take about {minutes:.0f} minutes, over the limit of {limit} minutes, so this "
    f"request has been closed. {AGAIN} with a shorter playlist."
)
TOO_MANY_DASHBOARDS = (
    "{limit} dashboards are already online, the most there can be at once, so this request has been closed. "
    f"{AGAIN} in a few days, once older ones have expired."
)
WAITING = (
    "The playlist passed the check: {albums:,} albums. The dry run needs about {calls:,} Last.fm calls and should take "
    "{duration}.\n\n"
    "It's now **waiting for the owner's approval**. When it's done you'll get another comment here with a link to your "
    "genre dashboard and the recommended buckets."
)

# GitHub renders a newline inside a comment paragraph as a line break, so each paragraph is one line (continued with a trailing backslash).
RUN_COMMANDS = """### Next: choose buckets with a Run command

Reply with one of these as a new comment (the `/run` line first):

| Comment | Buckets scored |
|---|---|
| `/run recommended` | every recommended bucket |
| `/run recommended a,b` | the listed recommended buckets (comma-separated names from above) |
| `/run` plus custom buckets | your own buckets |
| `/run recommended a,b` plus custom buckets | both |

Custom buckets are one attached `.json` file or one ```` ```json ```` block shaped like `{"bucket_name": {"description": "..."}}`. \
Options such as the threshold can't be set. Each Run command is planned and then waits for the owner's approval; \
see the README section "Requesting a run" for the limits."""


def write_output(name: str, value: str) -> None:
    """Append `name=value` to $GITHUB_OUTPUT (no-op outside Actions). Shared by the stdlib-only and the networked CI helpers."""
    path = os.environ.get("GITHUB_OUTPUT")
    if path:
        with open(path, "a") as f:
            f.write(f"{name}={value}\n")


def live_dashboards(refs: list[str]) -> int:
    """How many dry-run dashboards are live: `refs/heads/request/<n>` refs (real-run branches don't count)."""
    return sum(1 for ref in refs if DRY_RUN_REF.fullmatch(ref.strip()))


def decide(plan: dict, dashboards: int) -> tuple[bool, str]:
    """(accepted, comment) for a request whose key-less prediction is `plan` (see estimates.predict_plan)."""
    calls, minutes = int(plan["lastfm_calls"]), float(plan["predicted_minutes"])
    if dashboards >= MAX_DASHBOARDS:
        return False, TOO_MANY_DASHBOARDS.format(limit=MAX_DASHBOARDS)
    if calls > MAX_LASTFM_CALLS:
        return False, TOO_MANY_CALLS.format(calls=calls, limit=MAX_LASTFM_CALLS)
    if minutes > MAX_MINUTES:
        return False, TOO_LONG.format(minutes=minutes, limit=MAX_MINUTES)
    return True, WAITING.format(albums=int(plan["albums"]), calls=calls, duration=duration(minutes))


def duration(minutes: float) -> str:
    return "less than a minute" if minutes < 1 else f"about {minutes:.0f} minute{'' if round(minutes) == 1 else 's'}"


def fenced(text: str, info: str = "") -> str:
    """`text` as a fenced code block whose fence is longer than any backtick run inside, so it can't be closed early."""
    fence = "`" * max(3, max(map(len, re.findall("`+", text)), default=0) + 1)
    return f"{fence}{info}\n{text.rstrip()}\n{fence}"


def dashboard_url(site_url: str, issue: int) -> str:
    if not SITE_URL.fullmatch(site_url):
        raise SystemExit(f"--site-url is not a plain https URL: {site_url!r}")
    return f"{site_url.rstrip('/')}/request/{issue}/dashboard.html"


def render_comment(issue: int, site_url: str, recommended: str, summary: str) -> str:
    """The comment after a published dry run. `recommended` is the raw recommended_buckets.json text, `summary` summary.md."""
    url = dashboard_url(site_url, issue)
    head = f"The dry run is done. Your genre dashboard: {url}\n\n### Recommended buckets\n\n"
    tail = f"\n\n{RUN_COMMANDS}\n\n{summary.rstrip()}\n"
    block = fenced(recommended, "json")
    if len(head) + len(block) + len(tail) > MAX_COMMENT:
        block = f"Too many to list here: see {url.removesuffix('dashboard.html')}{RECOMMENDED_PATH}"
    return head + block + tail


def check_command(args: argparse.Namespace) -> None:
    with open(args.plan) as f:
        plan = json.load(f)
    with open(args.refs) as f:
        dashboards = live_dashboards(f.read().splitlines())
    accepted, message = decide(plan, dashboards)
    with open(args.message, "w") as f:
        f.write(message + "\n")
    write_output("accepted", "true" if accepted else "false")
    print(f"{'accepted' if accepted else 'rejected'}: {plan['lastfm_calls']} Last.fm calls, {dashboards} live dashboards")


def comment_command(args: argparse.Namespace) -> None:
    with open(os.path.join(args.run_dir, RECOMMENDED_PATH), encoding="utf-8") as f:
        recommended = f.read()
    with open(os.path.join(args.run_dir, SUMMARY_PATH), encoding="utf-8") as f:
        summary = f.read()
    with open(args.output, "w", encoding="utf-8") as f:
        f.write(render_comment(args.issue, args.site_url, recommended, summary))


def issue_number(text: str) -> int:
    if not re.fullmatch(r"[1-9][0-9]{0,8}", text):
        raise argparse.ArgumentTypeError(f"not an issue number: {text!r}")
    return int(text)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="python -m bucketer.ci_request", description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    check = commands.add_parser("check", help="accept or refuse a validated request from its key-less prediction")
    check.add_argument("--plan", required=True, help="plan.json from the key-less prediction (--dry-run --select none)")
    check.add_argument("--refs", required=True, help="request branch refs, one per line")
    check.add_argument("--message", required=True, help="where to write the comment (Markdown)")
    check.set_defaults(handler=check_command)
    comment = commands.add_parser("comment", help="the comment after a published dry run")
    comment.add_argument("--run-dir", required=True, help="the dry run's run folder")
    comment.add_argument("--issue", required=True, type=issue_number, help="request issue number")
    comment.add_argument("--site-url", required=True, help="the Pages site's base URL (deploy-pages.yml output page-url)")
    comment.add_argument("--output", required=True, help="where to write the comment (Markdown)")
    comment.set_defaults(handler=comment_command)
    args = parser.parse_args(argv)
    args.handler(args)


if __name__ == "__main__":
    main()
