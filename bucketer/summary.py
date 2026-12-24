"""summary.md: a short markdown report of one run, also meant to be posted as an issue comment and a workflow step summary.

`render_summary` is pure (no I/O); `write_summary` writes its output into the run folder. Every piece of text that comes from
the playlist, a bucket file or an exit message goes through `code`, which makes it an inline code span: GitHub renders it
literally, with no @mentions, #references, links, html, emoji or math. Such text never goes into a table, where a `|` would
still split the cell.
"""

import os
import re
from dataclasses import dataclass, field

from .estimates import jev_cost
from .jev import FALLBACK_BUCKET

SUMMARY_PATH = "summary.md"
TITLES = {"dry run": "Dry run", "plan": "Plan", "real run": "Real run"}
MAX_LISTED = 10  # names listed before "and N more"
MAX_NAME_LEN = 80  # characters kept of one name
MAX_REASON_LEN = 300  # characters kept of an exit message


@dataclass
class RunFacts:
    """What `render_summary` reports, filled in by the CLI as the run goes; fields stay at their defaults if the run stops first."""

    mode: str  # a TITLES key
    songs: int
    albums: int
    coverage: dict | None = None  # formatting.coverage_stats, once every album is fetched
    untagged: list[tuple[str, str]] = field(default_factory=list)  # (artist, album) with no Last.fm tags at all
    lastfm_stats: dict = field(default_factory=dict)  # LastfmClient.stats: calls, cache_hits, errors
    elapsed: float = 0.0  # seconds
    recommended: int | None = None  # number of suggested buckets
    buckets: dict = field(default_factory=dict)  # selected buckets
    plan: dict | None = None  # estimates.predict_plan
    lastfm_predicted: bool = True  # False when plan["lastfm_calls"] is 0 only because no Last.fm prediction was made
    threshold: float | None = None
    bucket_songs: dict[str, int] | None = None  # songs per bucket including FALLBACK_BUCKET, after a completed real run
    jev_usage: dict | None = None  # JevClient.usage: call_count, input_tokens, output_tokens
    stopped: str | None = None  # why the run ended early


def code(text: object, limit: int = MAX_NAME_LEN) -> str:
    """`text` as one inline code span: whitespace collapsed to single spaces, invisible and control characters dropped, cut to
    `limit` characters. The fence is one backtick longer than any run inside, and padded with spaces when the text starts or
    ends with a backtick (CommonMark strips one space from each side)."""
    text = "".join(ch for ch in " ".join(str(text).split()) if ch.isprintable())
    if len(text) > limit:
        text = text[: limit - 1] + "…"
    if not text:
        return "(blank)"
    fence = "`" * (max(map(len, re.findall("`+", text)), default=0) + 1)
    pad = " " if text[0] == "`" or text[-1] == "`" else ""
    return f"{fence}{pad}{text}{pad}{fence}"


def listed(names: list[str]) -> str:
    """Names as code spans joined with commas, at most MAX_LISTED of them."""
    shown = ", ".join(code(name) for name in names[:MAX_LISTED])
    return shown + (f" and {len(names) - MAX_LISTED} more" if len(names) > MAX_LISTED else "")


def cost(usd: float) -> str:
    return f"${usd:.4f}"


def elapsed(seconds: float) -> str:
    return f"{seconds:.0f} seconds" if seconds < 120 else f"{seconds / 60:.0f} minutes"


def table(header: list[str], rows: list[list[str]]) -> list[str]:
    """A markdown table with the first column left-aligned and the rest right-aligned. Numbers and fixed labels only."""
    lines = ["| " + " | ".join(header) + " |", "|---" + "|---:" * (len(header) - 1) + "|"]
    return lines + ["| " + " | ".join(row) + " |" for row in rows]


def prediction_rows(facts: RunFacts) -> list[list[str]]:
    """Predicted (and, unless plan mode, actual) model (jev) calls, tokens and cost, Last.fm calls and minutes."""
    plan, actual = facts.plan, facts.mode != "plan"
    usage = facts.jev_usage or {"call_count": 0, "input_tokens": 0}
    rows = []
    if facts.buckets:
        rows.append(["Model calls", f"{plan['pending']} ({plan['cached']} cached)"] + ([str(usage["call_count"])] if actual else []))
        if actual:
            rows.append(["Model input tokens", "", str(usage["input_tokens"])])
        spent = jev_cost(usage["input_tokens"])
        rows.append(["Model cost", cost(plan["predicted_cost"])] + ([cost(spent)] if actual else []))
    predicted_calls = str(plan["lastfm_calls"]) if facts.lastfm_predicted else "not predicted"
    rows.append(["Last.fm calls", predicted_calls] + ([str(facts.lastfm_stats.get("calls", 0))] if actual else []))
    minutes = f"{plan['predicted_minutes']:.1f}" + ("" if facts.lastfm_predicted else " (model only)")
    rows.append(["Minutes", minutes] + ([f"{facts.elapsed / 60:.1f}"] if actual else []))
    return rows


def render_summary(facts: RunFacts) -> str:
    """The markdown for summary.md. Pure: everything it shows comes from `facts`."""
    lines = [f"## {TITLES[facts.mode]}: {facts.songs} songs, {facts.albums} albums", ""]
    if facts.stopped:
        lines += [f"**Stopped early:** {code(facts.stopped, MAX_REASON_LEN)}", ""]
    if facts.coverage:
        c = facts.coverage
        lines.append(
            f"- Last.fm tags found for {c['any']} of {c['albums']} albums (album tags for {c['album']}, artist tags for "
            f"{c['artist']}, none for {c['none']})"
        )
    s = facts.lastfm_stats
    lines.append(f"- Last.fm: {s.get('calls', 0)} calls, {s.get('cache_hits', 0)} answered from the cache, {s.get('errors', 0)} failed")
    lines.append(f"- Took {elapsed(facts.elapsed)}")
    if facts.recommended is not None:
        lines.append(f"- Recommended buckets: {facts.recommended} (in `recommended_buckets.json`)")
    if facts.buckets:
        lines.append(f"- Selected buckets ({len(facts.buckets)}): {listed(list(facts.buckets))}")

    if facts.plan:
        header = ["", "Predicted"] + ([] if facts.mode == "plan" else ["Actual"])
        lines += ["", "### Prediction", "", *table(header, prediction_rows(facts))]

    if facts.bucket_songs is not None:
        lines += ["", "### Songs per bucket", ""]
        if facts.threshold is not None:
            lines += [
                f"A song is in every bucket its album scored at least {facts.threshold:g} for, and in `{FALLBACK_BUCKET}` if it fits none.",
                "",
            ]
        named = [(key, n) for key, n in facts.bucket_songs.items() if key != FALLBACK_BUCKET]
        lines += [f"- {code(key)}: {n}" for key, n in named]
        lines.append(f"- `{FALLBACK_BUCKET}`: {facts.bucket_songs.get(FALLBACK_BUCKET, 0)}")

    if facts.untagged:
        lines += ["", f"### Albums with no Last.fm tags ({len(facts.untagged)})", ""]
        lines += [f"- {code(f'{artist} - {album}', 2 * MAX_NAME_LEN)}" for artist, album in facts.untagged[:MAX_LISTED]]
        if len(facts.untagged) > MAX_LISTED:
            lines.append(f"- and {len(facts.untagged) - MAX_LISTED} more")
    return "\n".join(lines) + "\n"


def exit_reason(exc: BaseException) -> str:
    """Why the run stopped, from the exception that stopped it (an unexpected error's message is left out)."""
    if isinstance(exc, SystemExit):
        return exc.code if isinstance(exc.code, str) else f"exit code {exc.code}"
    if isinstance(exc, KeyboardInterrupt):
        return "Interrupted."
    return f"Unexpected error ({type(exc).__name__})."


def write_summary(run_dir: str, facts: RunFacts) -> str:
    path = os.path.join(run_dir, SUMMARY_PATH)
    with open(path, "w", encoding="utf-8") as f:
        f.write(render_summary(facts))
    return path
