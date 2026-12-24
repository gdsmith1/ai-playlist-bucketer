"""Decisions and bot comments of the request workflows (dry-run-request.yml, run-command.yml), stdlib only.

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

Run commands (run-command.yml). Each decision appends `accepted=true|false` (plus the values named below) to
$GITHUB_OUTPUT, writes the comment to --message and exits 0 either way; only malformed input from our own tooling fails.
Requester text never reaches them: the comment itself is parsed by `ci_inputs run`, and they read refs, numbers from the
API, our own commit message, plan.json and summary.md.

`run-limits --refs PATH --issues PATH --author ID --bypass PATH --issue N --state STATE --message PATH` (before anything
else): refuses a closed request, one without a dry run yet (no `request/<n>` in --refs), a requester who already has
MAX_REAL_RUNS real runs (`request/<m>-run<k>` branches of their open requests; --issues is JSON lines
`{number, author, pull_request}` with `author` the numeric user id) unless --author is listed in --bypass (see
`parse_bypass`; the workflow passes .github/workflows/run-limit-bypass.txt from the default branch), and MAX_DASHBOARDS
live dashboards (every `request/*` branch, dry or real). Outputs `run-index`, the next free k of `request/<n>-run<k>`.

`run-source --commit PATH --artifacts PATH --run-url URL --message PATH`: finds the dry run's workflow run from the
`Workflow run:` line publish.yml writes into the `request/<n>` commit message (--run-url is
`<server>/<owner>/<repo>/actions/runs/`), and refuses when that run's `playlist` artifact (the checked CSV) has expired
(--artifacts is JSON lines `{id, expired, run}` from the artifacts API, filtered by name). Outputs `run-id`.

`run-plan --run-dir DIR --run-index K --message PATH` (after plan mode): refuses over MAX_COST, over MAX_MINUTES or when
any Last.fm call is predicted (the request's Last.fm cache expired or is incomplete; the real run gets no Last.fm key).
Outputs `pending` and `max-cost`, the plan's jev calls and cost as plain numbers (`repr`, so the real run's caps equal
the approved plan exactly).

`run-preflight --plan PATH --pending N --max-cost USD` (real run, after approval, on a fresh plan-mode prediction):
appends `stopped=` (empty: go), `stopped=lastfm` (a Last.fm call would be needed) or `stopped=plan` (more than approved).

`run-index --refs PATH --issue N`: appends `run-index`, the next free k, recomputed just before publishing.

`run-comment --run-dir DIR --issue N --run-index K --site-url URL --output PATH`: the comment after a published real run
(dashboard URL, a link per bucket CSV, `summary.md`). `stopped-comment --reason lastfm|plan --output PATH`: why an
approved run sent nothing.

Gated jobs that didn't succeed (both workflows; the gated job is `dry-run` in environment `lastfm` or `real-run` in
environment `jev`, see GATES):

`outcome --kind dry-run|run --result RESULT --state open|closed --approvals PATH --jobs PATH --run-url URL --output PATH`
writes the comment to --output only when there is one, and prints the outcome (`declined`, `expired`, `failed` or
`none`). --result is `needs.<gated job>.result`, --state the request's current state, --approvals JSON lines
`{state, environments: [names]}` from `GET .../actions/runs/<id>/approvals` (the review history of the whole run, every
attempt), --jobs JSON lines `{name, created_at, completed_at, steps}` (steps = how many) from this attempt's jobs API.
See `outcome` for the rules. A rejection is documented ("If a job is rejected, the workflow will fail", plus a
`rejected` review in the approvals API); an expired approval is not: the gate is documented to wait at most 30 days and
the run is capped at 35, and nothing says whether an expiry ends as `failure` or `cancelled` or whether the final job
still runs at the 35-day cap. So it is inferred: the gated job never started a step, has no rejected review, and waited
at least EXPIRED_AFTER. Whether a never-approved job reports zero steps is also inferred; a live rejection test
checks it, an expiry can't practically be tested.
"""

import argparse
import json
import math
import os
import re
from datetime import UTC, datetime, timedelta

from .ci_ttl import parse_time, read_lines, read_objects

# Caps of a dry run. The workflow passes the same numbers to the CLI as --max-lastfm-calls and
# --max-minutes; tests/test_ci_request.py checks that they match.
MAX_LASTFM_CALLS = 15000
MAX_MINUTES = 240
MAX_DASHBOARDS = 10

# Every branch publish.yml creates (the names deploy-pages.yml serves and ci_ttl.BRANCH deletes).
REQUEST_REF = re.compile(r"refs/heads/request/([1-9][0-9]{0,8})(?:-run([1-9][0-9]{0,2}))?")

# Caps of a real run. The workflow passes MAX_MINUTES to the CLI as --max-minutes, and the approved plan's numbers as
# --max-jev-calls and --max-cost; tests/test_ci_request.py checks the flags.
MAX_COST = 1.00
MAX_REAL_RUNS = 3
MAX_RUN_INDEX = 999  # publish.yml accepts run indexes of up to three digits
USER_ID = r"[1-9][0-9]{0,14}"
BYPASS_ENTRY = re.compile(rf"({USER_ID})[ \t]+#[ \t]*[A-Za-z0-9](?:-?[A-Za-z0-9]){{0,38}}")
SITE_URL = re.compile(r"https://[A-Za-z0-9.-]+(?:/[A-Za-z0-9._-]+)*/?")
RECOMMENDED_PATH = "recommended_buckets.json"
SUMMARY_PATH = "summary.md"
PLAN_PATH = "plan.json"
MAX_COMMENT = 65000  # GitHub refuses comments over 65,536 characters

SHORTER = "Please open a new request with a shorter playlist."
TOO_MANY_CALLS = (
    "This playlist would need about {calls:,} Last.fm calls, and the limit is {limit:,} per request, so this request "
    f"has been closed. {SHORTER}"
)
TOO_LONG = (
    "The dry run of this playlist would take about {minutes:.0f} minutes, and the limit is {limit} minutes, so this "
    f"request has been closed. {SHORTER}"
)
TOO_MANY_DASHBOARDS = (
    "There are already {limit} dashboards online, the most the site holds at once, so this request has been closed. "
    "Please open a new request in a few days, once some older ones have been deleted."
)
WAITING = (
    "Your playlist passed the check: {albums:,} albums, which need about {calls:,} Last.fm calls. The dry run should "
    "take {duration}.\n\n"
    "It's now waiting for the owner's approval. When it's done, you'll get another comment here with a link to your "
    "dashboard and the recommended buckets."
)

RETRY = "To try again, post a new `/run` comment. Editing this one does nothing."
REQUEST_CLOSED = "This request is closed, so it can't start new runs. Please open a new request."
NO_DRY_RUN = (
    "The dry run for this request isn't finished yet, so there are no recommended buckets to pick from. Wait for the "
    "comment with your dashboard link, then post a new `/run` comment."
)
TOO_MANY_RUNS = (
    "You already have {runs} runs across your open requests, and the limit is {limit}. Close a request you're done with "
    f"to free up its runs (its dashboards stay online for about a week after that). {RETRY}"
)
TOO_MANY_RUN_DASHBOARDS = (
    "There are already {limit} dashboards online, the most the site holds at once, so this run can't be published. "
    "In a few days, once some older ones have been deleted, post a new `/run` comment to try again."
)
PLAYLIST_EXPIRED = (
    "The copy of your playlist kept from the dry run has expired (it's kept for 30 days), so it can't be used for a "
    "run any more. Please open a new request with the same playlist."
)
LASTFM_GONE = (
    "This request's Last.fm data has expired (it's kept for 7 days after it was last used) or is incomplete, and runs "
    "can't fetch it again. Please open a new request with the same playlist to get a fresh dry run."
)
TOO_EXPENSIVE = (
    f"This run would cost about {{cost}}, and the limit is {{limit}} per run. Pick fewer buckets or write shorter descriptions. {RETRY}"
)
TOO_LONG_RUN = (
    "This run would take about {minutes:.0f} minutes, and the limit is {limit} minutes. The time depends on how many "
    "albums the playlist has, not on the buckets, so please open a new request with a shorter playlist."
)
WAITING_RUN = (
    "Run {index} needs about {pending:,} model calls for {albums:,} albums. It should cost about {cost} and take "
    "{duration}.\n\n"
    "It's now waiting for the owner's approval. When it's done, you'll get another comment here with a link to the "
    "dashboard and one CSV per bucket."
)
STOPPED = {
    "lastfm": (
        "The run was approved, but it stopped before anything was sent to the model: this request's Last.fm data has "
        "expired (it's kept for 7 days after it was last used). Please open a new request with the same playlist."
    ),
    "plan": (
        "The run was approved, but it stopped before anything was sent to the model: it would now need more model "
        f"calls, money or time than the plan the owner approved. {RETRY}"
    ),
}

# The environment-gated job of each request workflow, by --kind: (job name, environment).
GATES = {"dry-run": ("dry-run", "lastfm"), "run": ("real-run", "jev")}
RESULTS = ("success", "failure", "cancelled", "skipped")  # what needs.<job>.result can be
# The environment gate lets a job wait 30 days for approval; a day's margin, since the docs don't say what it counts from.
APPROVAL_WAIT = timedelta(days=30)
EXPIRED_AFTER = APPROVAL_WAIT - timedelta(days=1)
RUN_PAGE = re.compile(r"https://[A-Za-z0-9.-]+/[A-Za-z0-9._-]+/[A-Za-z0-9._-]+/actions/runs/[1-9][0-9]{0,19}")
OUTCOMES = {
    "dry-run": {
        "declined": "The owner declined this dry run, so there's no dashboard. You can open a new request to try again.",
        "expired": (
            "The owner didn't approve this dry run within 30 days, so it expired and nothing was run. You can open a new "
            "request to try again."
        ),
        "failed": (
            "The dry run failed, so there's no dashboard yet. See the run for details: {url}\n\n"
            "The owner may re-run it, and if that works you'll get the usual comment here. If not, please open a new request."
        ),
    },
    "run": {
        "declined": f"The owner declined this run, so nothing was sent to the model. {RETRY}",
        "expired": (
            "The owner didn't approve this run within 30 days, so it expired and nothing was sent to the model. The copy "
            "of your playlist from the dry run has expired too, so please open a new request to run again."
        ),
        "failed": (
            "This run failed, so nothing was published. See the run for details: {url}\n\n"
            f"The owner may re-run it, and if that works you'll get the usual comment here. {RETRY}"
        ),
    },
}
BUCKET_CSV = re.compile(r"[a-z0-9]+(?:_[a-z0-9]+)*\.csv")  # <bucket key>.csv, as pipeline.write_buckets names them
RUN_ID = re.compile(r"[1-9][0-9]{0,19}")

# The first line of a Run command; ci_inputs uses the same list in its rejection messages.
COMMAND_LINES = """- `/run recommended` uses every recommended bucket.
- `/run recommended a,b` uses only the recommended buckets you name, separated by commas.
- `/run` on its own uses only your custom buckets."""
# GitHub renders a newline inside a comment paragraph as a line break, so each paragraph is one line (continued with a trailing backslash).
RUN_COMMANDS = f"""### Pick your buckets

Reply with a new comment that starts with one of these lines:

{COMMAND_LINES}

To write custom buckets, put them under the `/run` line as one ```` ```json ```` block, or attach one `.json` file \
instead. For example:

````
/run
```json
{{
  "desert_rock": {{"description": "Heavy, fuzzy rock from the California desert scene."}},
  "dream_pop": {{"description": "Hazy, reverb-heavy pop with soft vocals."}}
}}
```
````

The model reads each description to decide which albums fit, so describe the genre or sound in a sentence. \
Names can only use lowercase letters and digits, with single underscores between words, and can't be the same as a \
recommended bucket you picked. Songs that fit no bucket go into `other`, so a custom bucket named `other` is renamed \
`other_genre`.

Leave anything else out of the comment, or it gets rejected. You can't change any settings, such as the score an \
album needs to get into a bucket (0.8). Only your comments and the owner's count, and editing a comment does nothing.

The bot replies with the predicted cost and time, and the run starts once the owner approves it. A run can cost at most \
${MAX_COST:.2f} and take at most {MAX_MINUTES // 60} hours, and you can have up \
to {MAX_REAL_RUNS} runs across your open requests."""


def write_output(name: str, value: str) -> None:
    """Append `name=value` to $GITHUB_OUTPUT (no-op outside Actions). Shared by the stdlib-only and the networked CI helpers."""
    path = os.environ.get("GITHUB_OUTPUT")
    if path:
        with open(path, "a") as f:
            f.write(f"{name}={value}\n")


def live_dashboards(refs: list[str]) -> int:
    """How many dry-run dashboards are live: `refs/heads/request/<n>` refs (real-run branches don't count)."""
    return sum(1 for _, k in request_branches(refs) if k == 0)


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
    head = f"The dry run is done, and your dashboard is ready: {url}\n\n### Recommended buckets\n\nBased on your albums' Last.fm tags:\n\n"
    tail = f"\n\n{RUN_COMMANDS}\n\n{summary.rstrip()}\n"
    block = fenced(recommended, "json")
    if len(head) + len(block) + len(tail) > MAX_COMMENT:
        block = f"There are too many to list here. They're all in {url.removesuffix('dashboard.html')}{RECOMMENDED_PATH}"
    return head + block + tail


def usd(amount: float) -> str:
    """Dollars for a comment: cents once there are any, else four decimals (a small run costs fractions of a cent)."""
    return f"${amount:.2f}" if amount >= 0.01 else f"${amount:.4f}"


def request_branches(refs: list[str]) -> list[tuple[int, int]]:
    """(issue, run index) of every request branch in `refs`; run index 0 is the dry run `request/<n>`."""
    branches = []
    for ref in refs:
        match = REQUEST_REF.fullmatch(ref.strip())
        if match:
            branches.append((int(match.group(1)), int(match.group(2) or 0)))
    return branches


def next_run_index(refs: list[str], issue: int) -> int:
    """k for the next real run of `issue`: one past the highest `request/<issue>-run<k>`, or 1."""
    return max((k for n, k in request_branches(refs) if n == issue), default=0) + 1


def requester_issues(rows: list[dict], author: int) -> set[int]:
    """Numbers of the open requests (not pull requests) opened by the user with id `author`."""
    numbers = set()
    for row in rows:
        if type(row.get("number")) is not int or type(row.get("author")) is not int:
            raise ValueError(f"malformed issue row: {row!r}")
        if row["author"] == author and not row.get("pull_request"):
            numbers.add(row["number"])
    return numbers


def parse_bypass(text: str) -> set[int]:
    """User ids from the run-limit bypass file: `<id> # <login>` lines; blank lines and `#` lines are ignored."""
    ids = set()
    for number, line in enumerate(text.splitlines(), 1):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        match = BYPASS_ENTRY.fullmatch(line)
        if not match:
            raise ValueError(f"bypass file line {number} is not '<user id> # <login>'")
        ids.add(int(match.group(1)))
    return ids


def decide_limits(refs: list[str], issues: set[int], issue: int, state: str, bypass: bool = False) -> tuple[bool, str, int]:
    """(accepted, comment, run index) for a Run command on `issue`; `issues` are the requester's open requests.

    `bypass` skips only the MAX_REAL_RUNS check; MAX_RUN_INDEX (a branch-name limit) applies to everyone.
    """
    branches = request_branches(refs)
    if state != "open":
        return False, REQUEST_CLOSED, 0
    if (issue, 0) not in branches:
        return False, NO_DRY_RUN, 0
    runs = sum(1 for n, k in branches if k and (n in issues or n == issue))
    if runs >= MAX_REAL_RUNS and not bypass:
        return False, TOO_MANY_RUNS.format(runs=runs, limit=MAX_REAL_RUNS), 0
    if len(branches) >= MAX_DASHBOARDS:
        return False, TOO_MANY_RUN_DASHBOARDS.format(limit=MAX_DASHBOARDS), 0
    index = next_run_index(refs, issue)
    if index > MAX_RUN_INDEX:
        return False, TOO_MANY_RUNS.format(runs=index - 1, limit=MAX_REAL_RUNS), 0
    return True, "", index


def dry_run_id(commit_message: str, run_url: str) -> int:
    """The workflow run id in the `Workflow run: <run_url><id>` line publish.yml writes into every commit message."""
    if not SITE_URL.fullmatch(run_url) or not run_url.endswith("/actions/runs/"):
        raise SystemExit(f"--run-url is not a plain https runs URL: {run_url!r}")
    ids = re.findall(rf"(?m)^Workflow run: {re.escape(run_url)}([0-9]+)\s*$", commit_message)
    if len(ids) != 1 or not RUN_ID.fullmatch(ids[0]):
        raise SystemExit("the dry-run commit message has no single 'Workflow run:' line for this repository")
    return int(ids[0])


def playlist_kept(rows: list[dict], run_id: int) -> bool:
    """True when the `playlist` artifact rows (already filtered by name) hold one of `run_id` that hasn't expired."""
    return any(row.get("run") == run_id and row.get("expired") is False for row in rows)


def decide_plan(plan: dict, index: int, summary: str) -> tuple[bool, str]:
    """(accepted, comment) for a Run command's plan-mode prediction (see estimates.predict_plan)."""
    cost, minutes = float(plan["predicted_cost"]), float(plan["predicted_minutes"])
    if int(plan["lastfm_calls"]) > 0:
        return False, LASTFM_GONE
    if cost > MAX_COST:
        return False, TOO_EXPENSIVE.format(cost=usd(cost), limit=usd(MAX_COST))
    if minutes > MAX_MINUTES:
        return False, TOO_LONG_RUN.format(minutes=minutes, limit=MAX_MINUTES)
    head = WAITING_RUN.format(
        index=index, pending=int(plan["pending"]), albums=int(plan["albums"]), cost=usd(cost), duration=duration(minutes)
    )
    return True, f"{head}\n\n{summary.rstrip()}\n"


def preflight(plan: dict, pending: int, max_cost: float) -> str:
    """'' when a fresh prediction is within the approved plan, else the STOPPED reason."""
    if int(plan["lastfm_calls"]) > 0:
        return "lastfm"
    if int(plan["pending"]) > pending or float(plan["predicted_cost"]) > max_cost or float(plan["predicted_minutes"]) > MAX_MINUTES:
        return "plan"
    return ""


def run_url(site_url: str, issue: int, index: int, name: str) -> str:
    return dashboard_url(site_url, issue).removesuffix(f"{issue}/dashboard.html") + f"{issue}-run{index}/{name}"


def render_run_comment(issue: int, index: int, site_url: str, files: list[str], summary: str) -> str:
    """The comment after a published real run. `files` are the run folder's file names; only bucket CSVs are linked."""
    csvs = sorted(name for name in files if BUCKET_CSV.fullmatch(name))
    head = (
        f"Run {index} is done. The Selected buckets tab of this dashboard shows how your songs were sorted: "
        f"{run_url(site_url, issue, index, 'dashboard.html')}\n\n### Bucket CSVs\n\n"
    )
    links = "\n".join(f"- [{name}]({run_url(site_url, issue, index, name)})" for name in csvs) or "No bucket has any songs."
    tail = (
        "\n\nA song can be in more than one bucket, and songs that fit none are in `other`. To try other buckets, post "
        f"another `/run` comment. You can have up to {MAX_REAL_RUNS} runs across your open requests.\n\n{summary.rstrip()}\n"
    )
    if len(head) + len(links) + len(tail) > MAX_COMMENT:
        links = (
            "There are too many to list here. The Selected buckets tab on the dashboard names them, and each one is at "
            "`<bucket>.csv` next to the dashboard."
        )
    return head + links + tail


def gated_job(jobs: list[dict], name: str) -> dict:
    """The one job called `name` in this attempt's jobs, with its step count and timestamps checked."""
    found = [job for job in jobs if job.get("name") == name]
    if len(found) != 1:
        raise SystemExit(f"expected one job named {name!r} in this attempt, found {len(found)}")
    job = found[0]
    if type(job.get("steps")) is not int or job["steps"] < 0:
        raise ValueError(f"malformed job row: {job!r}")
    parse_time(job.get("created_at"))
    if job.get("completed_at") is not None:
        parse_time(job["completed_at"])
    return job


def outcome(kind: str, result: str, state: str, approvals: list[dict], jobs: list[dict], now: datetime) -> str:
    """Why the gated job of a `kind` workflow didn't succeed: 'declined', 'expired', 'failed', or '' for no comment.

    In order:
    - '' when it succeeded or was skipped (the check refused the request, which already commented), or when the request
      is closed: nobody is waiting (the requester or owner closed it, or ttl.yml expired it with its own comment).
    - The job started a step, so it was approved (or the owner bypassed the gate): 'failed' on `failure` (a step or the
      job timeout); '' on `cancelled`.
    - It never started: 'declined' when the run has a `rejected` review for the job's environment.
    - 'expired' when it waited at least EXPIRED_AFTER (created_at to completed_at, else to `now`), whatever the result:
      the docs don't say whether an expiry fails or cancels the run.
    - Otherwise '' on `cancelled`: ttl.yml cancels the waiting runs of a request it closes (its closing comment says so,
      and the issue may still be open for a moment, so the state can't be relied on), and an owner who cancels by hand
      can say why (rejecting is how to decline with a comment). 'failed' on `failure` (e.g. a broken environment).
    """
    if result not in RESULTS:
        raise ValueError(f"not a job result: {result!r}")
    if result in ("success", "skipped") or state != "open":
        return ""
    name, environment = GATES[kind]
    job = gated_job(jobs, name)
    if job["steps"] > 0:
        return "failed" if result == "failure" else ""
    for review in approvals:
        names = review.get("environments")
        if not isinstance(names, list) or not isinstance(review.get("state"), str):
            raise TypeError(f"malformed approval row: {review!r}")
        if review["state"] == "rejected" and environment in names:
            return "declined"
    end = parse_time(job["completed_at"]) if job.get("completed_at") else now
    if end - parse_time(job["created_at"]) >= EXPIRED_AFTER:
        return "expired"
    return "failed" if result == "failure" else ""


def render_outcome(kind: str, reason: str, run_page: str) -> str:
    if not RUN_PAGE.fullmatch(run_page):
        raise SystemExit(f"--run-url is not a plain https run URL: {run_page!r}")
    return OUTCOMES[kind][reason].format(url=run_page)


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


def decision(accepted: bool, message: str, path: str, **outputs: object) -> None:
    """Write the comment (when there is one) and the outputs: `accepted`, then `outputs` only when accepted."""
    if message:
        with open(path, "w", encoding="utf-8") as f:
            f.write(message.rstrip("\n") + "\n")
    write_output("accepted", "true" if accepted else "false")
    if accepted:
        for name, value in outputs.items():
            write_output(name, str(value))


def run_limits_command(args: argparse.Namespace) -> None:
    refs = read_lines(args.refs)
    issues = requester_issues(read_objects(args.issues), args.author)
    with open(args.bypass, encoding="utf-8") as f:
        bypass = args.author in parse_bypass(f.read())
    accepted, message, index = decide_limits(refs, issues, args.issue, args.state, bypass)
    decision(accepted, message, args.message, **{"run-index": index})
    print(f"{'accepted' if accepted else 'rejected'}: {len(request_branches(refs))} request branches, next run index {index}")


def run_source_command(args: argparse.Namespace) -> None:
    with open(args.commit, encoding="utf-8") as f:
        run_id = dry_run_id(f.read(), args.run_url)
    kept = playlist_kept(read_objects(args.artifacts), run_id)
    decision(kept, "" if kept else PLAYLIST_EXPIRED, args.message, **{"run-id": run_id})
    print(f"dry run {run_id}: playlist {'kept' if kept else 'expired'}")


def run_plan_command(args: argparse.Namespace) -> None:
    with open(os.path.join(args.run_dir, PLAN_PATH)) as f:
        plan = json.load(f)
    with open(os.path.join(args.run_dir, SUMMARY_PATH), encoding="utf-8") as f:
        summary = f.read()
    accepted, message = decide_plan(plan, args.run_index, summary)
    decision(accepted, message, args.message, pending=int(plan["pending"]), **{"max-cost": repr(float(plan["predicted_cost"]))})
    print(
        f"{'accepted' if accepted else 'rejected'}: {plan['pending']} jev calls, ${plan['predicted_cost']:.4f}, {plan['lastfm_calls']} Last.fm calls"
    )


def run_preflight_command(args: argparse.Namespace) -> None:
    with open(args.plan) as f:
        reason = preflight(json.load(f), args.pending, args.max_cost)
    write_output("stopped", reason)
    print(f"stopped: {reason}" if reason else "within the approved plan")


def run_index_command(args: argparse.Namespace) -> None:
    index = next_run_index(read_lines(args.refs), args.issue)
    if index > MAX_RUN_INDEX:
        raise SystemExit(f"run index {index} is over {MAX_RUN_INDEX}")
    write_output("run-index", str(index))
    print(f"run index {index}")


def run_comment_command(args: argparse.Namespace) -> None:
    with open(os.path.join(args.run_dir, SUMMARY_PATH), encoding="utf-8") as f:
        summary = f.read()
    with open(args.output, "w", encoding="utf-8") as f:
        f.write(render_run_comment(args.issue, args.run_index, args.site_url, os.listdir(args.run_dir), summary))


def stopped_comment_command(args: argparse.Namespace) -> None:
    with open(args.output, "w", encoding="utf-8") as f:
        f.write(STOPPED[args.reason] + "\n")


def outcome_command(args: argparse.Namespace) -> None:
    reason = outcome(args.kind, args.result, args.state, read_objects(args.approvals), read_objects(args.jobs), datetime.now(UTC))
    if reason:
        with open(args.output, "w", encoding="utf-8") as f:
            f.write(render_outcome(args.kind, reason, args.run_url) + "\n")
    print(f"{args.kind} {args.result}, request {args.state}: {reason or 'none'}")


def non_negative(kind: type):
    def parse(text: str):
        try:
            value = kind(text)
        except ValueError:
            raise argparse.ArgumentTypeError(f"not a number: {text!r}") from None
        if not math.isfinite(value) or value < 0:
            raise argparse.ArgumentTypeError(f"not a non-negative number: {text!r}")
        return value

    return parse


def run_index(text: str) -> int:
    if not re.fullmatch(r"[1-9][0-9]{0,2}", text):
        raise argparse.ArgumentTypeError(f"not a run index: {text!r}")
    return int(text)


def user_id(text: str) -> int:
    if not re.fullmatch(USER_ID, text):
        raise argparse.ArgumentTypeError(f"not a user id: {text!r}")
    return int(text)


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

    limits = commands.add_parser("run-limits", help="refuse a Run command over the run or dashboard limits")
    limits.add_argument("--refs", required=True, help="request branch refs, one per line")
    limits.add_argument("--issues", required=True, help="open requests as JSON lines {number, author, pull_request}")
    limits.add_argument("--author", required=True, type=user_id, help="numeric user id of the request's author")
    limits.add_argument("--bypass", required=True, help="user ids exempt from MAX_REAL_RUNS, one '<id> # <login>' per line")
    limits.add_argument("--issue", required=True, type=issue_number, help="request issue number")
    limits.add_argument("--state", required=True, help="the request's state (open or closed)")
    limits.add_argument("--message", required=True, help="where to write the comment (Markdown)")
    limits.set_defaults(handler=run_limits_command)
    source = commands.add_parser("run-source", help="find the dry run's workflow run and check its playlist is kept")
    source.add_argument("--commit", required=True, help="the request/<n> commit message")
    source.add_argument("--artifacts", required=True, help="playlist artifacts as JSON lines {id, expired, run}")
    source.add_argument("--run-url", required=True, help="<server>/<owner>/<repo>/actions/runs/")
    source.add_argument("--message", required=True, help="where to write the comment (Markdown)")
    source.set_defaults(handler=run_source_command)
    plan = commands.add_parser("run-plan", help="accept or refuse a Run command from its plan-mode prediction")
    plan.add_argument("--run-dir", required=True, help="the plan-mode run folder (plan.json, summary.md)")
    plan.add_argument("--run-index", required=True, type=run_index, help="k of request/<n>-run<k>")
    plan.add_argument("--message", required=True, help="where to write the comment (Markdown)")
    plan.set_defaults(handler=run_plan_command)
    pre = commands.add_parser("run-preflight", help="check a fresh prediction against the approved plan")
    pre.add_argument("--plan", required=True, help="plan.json of a fresh plan-mode prediction")
    pre.add_argument("--pending", required=True, type=non_negative(int), help="approved jev calls")
    pre.add_argument("--max-cost", required=True, type=non_negative(float), help="approved predicted cost (USD)")
    pre.set_defaults(handler=run_preflight_command)
    index = commands.add_parser("run-index", help="the next free run index of a request")
    index.add_argument("--refs", required=True, help="request branch refs, one per line")
    index.add_argument("--issue", required=True, type=issue_number, help="request issue number")
    index.set_defaults(handler=run_index_command)
    done = commands.add_parser("run-comment", help="the comment after a published real run")
    done.add_argument("--run-dir", required=True, help="the real run's run folder")
    done.add_argument("--issue", required=True, type=issue_number, help="request issue number")
    done.add_argument("--run-index", required=True, type=run_index, help="k of request/<n>-run<k>")
    done.add_argument("--site-url", required=True, help="the Pages site's base URL (deploy-pages.yml output page-url)")
    done.add_argument("--output", required=True, help="where to write the comment (Markdown)")
    done.set_defaults(handler=run_comment_command)
    stopped = commands.add_parser("stopped-comment", help="why an approved run sent nothing")
    stopped.add_argument("--reason", required=True, choices=sorted(STOPPED))
    stopped.add_argument("--output", required=True, help="where to write the comment (Markdown)")
    stopped.set_defaults(handler=stopped_comment_command)
    gate = commands.add_parser("outcome", help="why a gated job didn't succeed: declined, expired or failed")
    gate.add_argument("--kind", required=True, choices=sorted(GATES), help="dry-run-request.yml or run-command.yml")
    gate.add_argument("--result", required=True, choices=RESULTS, help="needs.<gated job>.result")
    gate.add_argument("--state", required=True, choices=["open", "closed"], help="the request's current state")
    gate.add_argument("--approvals", required=True, help="reviews as JSON lines {state, environments}")
    gate.add_argument("--jobs", required=True, help="this attempt's jobs as JSON lines {name, created_at, completed_at, steps}")
    gate.add_argument("--run-url", required=True, help="<server>/<owner>/<repo>/actions/runs/<id>")
    gate.add_argument("--output", required=True, help="where to write the comment (Markdown), only when there is one")
    gate.set_defaults(handler=outcome_command)
    args = parser.parse_args(argv)
    args.handler(args)


if __name__ == "__main__":
    main()
