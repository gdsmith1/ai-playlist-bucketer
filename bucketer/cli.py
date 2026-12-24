import argparse
import math
import os
import time
from collections.abc import Callable
from datetime import datetime

from dotenv import load_dotenv

from .checkpoint import (
    CAPS,
    check_caps,
    choose_buckets,
    confirm_spend,
    copy_hint,
    format_plan,
    suggest_buckets,
    write_recommended,
    write_run_json,
    write_selected,
)
from .dashboard import analyze, song_dicts, write_dashboard
from .demo import build_demo
from .estimates import LASTFM_MAX_TAGS_PER_RUN, pending_texts, predict_lastfm_calls, predict_plan
from .formatting import coverage_stats, format_for_jev, format_run_stats
from .jev import FALLBACK_BUCKET, JevClient, cached_checker
from .lastfm import LASTFM_CACHE_PATH, LastfmClient
from .pipeline import assign_to_buckets, group_rows, load_rows, matching_buckets, write_buckets
from .summary import RunFacts, exit_reason, write_summary

JEV_CACHE_PATH = "jev_cache.json"
PLAN_PATH = "plan.json"


def parse_args(argv=None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Sort playlist songs into buckets using jev + Last.fm tags, scored once per album.")
    parser.add_argument("csv_path", nargs="?", help="Path to the playlist CSV (not needed with --demo)")
    parser.add_argument("--limit", type=int, help="Only process the first N data rows (default: all; ignored with --sample)")
    parser.add_argument("--sample", type=int, help="Process N randomly chosen rows (original order kept) instead of the first --limit")
    parser.add_argument("--seed", type=int, default=7, help="Random seed for --sample")
    parser.add_argument("--threshold", type=float, default=0.8, help="Minimum score for an album to be included in a bucket")
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Skip jev scoring; only fetch metadata and print what would be sent. With --select and/or --buckets: plan mode, "
        "which reads the caches only (no network, no API keys) and writes the predicted spend to plan.json",
    )
    parser.add_argument(
        "--yes", action="store_true", help="Proceed with the jev calls without asking for confirmation (needed when there is no terminal)"
    )
    parser.add_argument("--no-dashboard", action="store_true", help="Skip writing the genre dashboard (dashboard.html in the run folder)")
    parser.add_argument(
        "--similar",
        action="store_true",
        help="Fetch up to 30 similar artists per artist for the dashboard (one extra Last.fm call per uncached artist)",
    )
    parser.add_argument(
        "--select",
        help="Recommended buckets to score with, skipping the checklist: 'all', 'none' or a comma-separated list of bucket names",
    )
    parser.add_argument(
        "--buckets",
        help='Custom bucket file ({name: {"description": ...}}), path relative to the repo root; added to --select, skips the file prompt',
    )
    parser.add_argument(
        "--refresh-lastfm", action="store_true", help="Ignore the existing Last.fm cache and overwrite it with fresh lookups"
    )
    parser.add_argument(
        "--refresh-jev", action="store_true", help="Ignore the existing jev score cache and overwrite it (spends jev tokens on a real run)"
    )
    parser.add_argument(
        "--demo", action="store_true", help="Build the dashboard from synthetic data and exit: no CSV, Last.fm or jev, for fast UI work"
    )
    parser.add_argument("--jev-cache", default=JEV_CACHE_PATH, help="Path to the jev score cache JSON")
    parser.add_argument(
        "--lastfm-cache", metavar="PATH", default=LASTFM_CACHE_PATH, help="Path to the Last.fm cache JSON (missing folders are created)"
    )
    parser.add_argument(
        "--run-dir",
        metavar="PATH",
        help="Write the run output to this folder instead of runs/<timestamp> (created if missing; must be empty if it exists)",
    )
    caps = "Exit before any request if the prediction is over this (default: no cap; --yes never bypasses it)"
    parser.add_argument("--max-lastfm-calls", type=cap(int), metavar="N", help=f"Most Last.fm calls. {caps}")
    parser.add_argument("--max-jev-calls", type=cap(int), metavar="N", help=f"Most jev calls. {caps}")
    parser.add_argument("--max-cost", type=cap(float), metavar="USD", help=f"Most predicted jev cost in US dollars. {caps}")
    parser.add_argument("--max-minutes", type=cap(float), metavar="M", help=f"Most predicted minutes of Last.fm and jev calls. {caps}")
    return parser.parse_args(argv)


def cap(kind: type) -> Callable[[str], float]:
    """argparse type for a cap: a non-negative number (NaN would compare as never over, so it is refused)."""

    def parse(text: str) -> float:
        value = kind(text)
        if math.isnan(value) or value < 0:
            raise argparse.ArgumentTypeError(f"must be a non-negative number, got {text}")
        return value

    parse.__name__ = kind.__name__  # argparse names the type in its "invalid int value" message
    return parse


def cap_limits(args: argparse.Namespace) -> dict[str, float | None]:
    return {flag: getattr(args, flag[2:].replace("-", "_")) for flag in CAPS}


def check_run_dir(path: str | None) -> None:
    """--run-dir must not exist yet or be an empty folder, so a run never mixes its files with another's."""
    if path is not None and os.path.exists(path) and (not os.path.isdir(path) or os.listdir(path)):
        raise SystemExit(f"--run-dir {path} already exists and is not an empty folder")


def make_run_dir(path: str | None, suffix: str = "") -> str:
    """Create and return the run folder: `path` (already checked by check_run_dir) if given, else runs/<timestamp><suffix>."""
    if path is None:
        path = os.path.join("runs", datetime.now().strftime("%Y%m%d-%H%M%S") + suffix)
    os.makedirs(path, exist_ok=True)
    return path


def predict_lastfm(lastfm: LastfmClient, similar: bool, dashboard: bool) -> int:
    """Last.fm calls a real fetch would still make, from what an offline client found missing in the cache."""
    missing = {kind: len(keys) for kind, keys in lastfm.missing.items()}
    tags = 0
    if dashboard:  # tags are looked up for the dashboard only; an unfetched album's tags are unknown, so assume the most
        tags = LASTFM_MAX_TAGS_PER_RUN if missing["album"] or missing["artist"] else missing["tag"]
    return predict_lastfm_calls(
        albums=missing["album"],
        artists=missing["artist"],
        tags=tags,
        similar_artists=missing["similar"] + (missing["artist"] if similar else 0),
        covers=missing["cover"],
    )


def predict_fetch(args: argparse.Namespace, groups: list, lines: list[str]) -> int:
    """Last.fm calls pass 1 is about to make, predicted the way plan mode does it: an offline client (cache only, no
    requests, no writes) runs the same lookups, including the dashboard's tags, and records what it couldn't answer."""
    offline = LastfmClient(cache_path=args.lastfm_cache, refresh=args.refresh_lastfm, offline=True)
    pairs = [(g, offline.fetch(g.artist, g.album, similar=args.similar)) for g in groups]
    if not args.no_dashboard:
        for row in analyze(pairs, songs=song_dicts(lines, groups))["tags"]:  # the tags write_dashboard looks up
            offline.tag_info(row["tag"])
    return predict_lastfm(offline, args.similar, not args.no_dashboard)


def main(argv=None) -> None:
    load_dotenv()
    args = parse_args(argv)
    check_run_dir(args.run_dir)  # fail before any Last.fm work

    if args.demo:
        print(f"dashboard: {build_demo(make_run_dir(args.run_dir, '-demo'))}")
        return
    if not args.csv_path:
        raise SystemExit("csv_path is required unless --demo is given")

    # Plan mode predicts the spend from the caches alone: no network, no API keys, no prompts.
    plan_mode = args.dry_run and (args.select is not None or args.buckets is not None)
    lastfm = LastfmClient(cache_path=args.lastfm_cache, refresh=args.refresh_lastfm, offline=plan_mode)
    header, lines = load_rows(args.csv_path, args.limit, args.sample, args.seed)
    groups = group_rows(lines)
    limits = cap_limits(args)
    mode = "plan" if plan_mode else "dry run" if args.dry_run else "real run"
    facts = RunFacts(mode=mode, songs=len(lines), albums=len(groups), lastfm_stats=lastfm.stats, threshold=args.threshold)

    # Last.fm caps are checked against a prediction before the first Last.fm request. Plan mode sends no requests and
    # checks every cap against its own plan at the end. Without these caps there is no prediction pass.
    predicted_lastfm = 0
    facts.lastfm_predicted = plan_mode or limits["--max-lastfm-calls"] is not None or limits["--max-minutes"] is not None
    if not plan_mode and facts.lastfm_predicted:
        predicted_lastfm = predict_fetch(args, groups, lines)
        facts.plan = predict_plan(len(groups), [], {}, lastfm_calls=predicted_lastfm)
        print(f"Last.fm: {predicted_lastfm} call(s) predicted, about {facts.plan['predicted_minutes']:.1f} min")
        check_caps(facts.plan, limits, "Nothing was sent to Last.fm or jev.")

    run_dir = make_run_dir(args.run_dir)
    started = time.monotonic()
    # summary.md is written however the run ends; an early exit is reported in it, then re-raised.
    try:
        run(args, run_dir, lastfm, header, lines, groups, limits, predicted_lastfm, facts)
    except BaseException as exc:
        facts.stopped = exit_reason(exc)
        raise
    finally:
        facts.elapsed = time.monotonic() - started
        print(f"summary: {write_summary(run_dir, facts)}")

    print()
    print(f"run folder: {run_dir}")
    print(f"songs processed: {facts.songs}  albums scored: {facts.albums}")
    print(format_run_stats(facts.coverage, lastfm.stats, facts.elapsed))
    for key, count in (facts.bucket_songs or {}).items():
        if count:
            print(f"  {key}: {count}")
    if facts.jev_usage:
        print(f"jev calls: {facts.jev_usage['call_count']}")
        print(f"jev input_tokens: {facts.jev_usage['input_tokens']}")
        print(f"jev output_tokens: {facts.jev_usage['output_tokens']}")


def run(args, run_dir, lastfm, header, lines, groups, limits, predicted_lastfm, facts: RunFacts) -> None:
    """Everything after the run folder exists: both passes and the output files. Records what it learns in `facts`."""
    plan_mode = facts.mode == "plan"

    # Pass 1: fetch Last.fm for every album.
    enrichments = []
    for i, group in enumerate(groups, start=1):
        print(f"[{i}/{len(groups)}] {group.artist} - {group.album} ({len(group.rows)} songs)")
        enrichment = lastfm.fetch(group.artist, group.album, similar=args.similar)
        lastfm.flush()
        enrichments.append(enrichment)
    texts = [format_for_jev(g.artist, g.album, g.release_date, e) for g, e in zip(groups, enrichments)]
    facts.coverage = coverage_stats(enrichments)
    facts.untagged = [(g.artist, g.album) for g, e in zip(groups, enrichments) if not (e.album_tags or e.artist_tags)]

    dashboard_path = None
    if not args.no_dashboard:
        dashboard_path = write_dashboard(run_dir, list(zip(groups, enrichments)), lastfm.tag_info, songs=song_dicts(lines, groups))
        lastfm.flush()

    suggested = suggest_buckets(analyze(list(zip(groups, enrichments)))["clusters"])
    recommended_path = write_recommended(run_dir, suggested)
    facts.recommended = len(suggested)
    if dashboard_path:
        print(f"dashboard: {dashboard_path}")
    print(f"recommended buckets: {recommended_path}")
    print(copy_hint(run_dir))

    buckets: dict = {}
    jev = None
    if plan_mode:
        select = "none" if args.select is None else args.select
        # Only an explicit --select none without --buckets may choose nothing: the Last.fm-only prediction made before
        # any buckets exist. Anything else that resolves to no buckets (e.g. --select all with no suggestions) exits.
        before_buckets = select.strip().lower() == "none" and args.buckets is None
        buckets = facts.buckets = choose_buckets(suggested, select, args.buckets, run_dir, allow_empty=before_buckets)
        if buckets:
            print(f"selected buckets: {write_selected(run_dir, buckets)}")
        # Albums missing from the Last.fm cache have no final jev text yet: each counts as a pending call.
        fetched = [lastfm.is_cached(g.artist, g.album) for g in groups]
        known = [text for text, ok in zip(texts, fetched) if ok]
        pending = pending_texts(known, cached_checker(buckets, args.jev_cache, args.refresh_jev)) if buckets else []
        lastfm_calls = predict_lastfm(lastfm, args.similar, not args.no_dashboard)
        plan = facts.plan = predict_plan(len(groups), pending, buckets, unfetched=fetched.count(False), lastfm_calls=lastfm_calls)
        print(f"plan: {write_run_json(run_dir, PLAN_PATH, plan)}")
        print(f"jev: {plan['pending']} call(s) for {plan['albums']} album(s), Last.fm: {plan['lastfm_calls']} call(s); {format_plan(plan)}")
        check_caps(plan, limits, "Plan mode sends nothing.")
    elif not args.dry_run:
        buckets = facts.buckets = choose_buckets(suggested, args.select, args.buckets, run_dir)
        print(f"selected buckets: {write_selected(run_dir, buckets)}")
        jev = JevClient(buckets, cache_path=args.jev_cache, refresh=args.refresh_jev)
        facts.jev_usage = jev.usage
        pending = pending_texts(texts, jev.is_cached)
        # The whole run's prediction, as plan mode makes it: the Last.fm calls predicted above (0 without a Last.fm cap) plus jev.
        plan = facts.plan = predict_plan(len(texts), pending, buckets, lastfm_calls=predicted_lastfm)
        check_caps(plan, limits, "Nothing was sent to the model.")
        confirm_spend(plan, pending, len(buckets), args.yes)

    # Pass 2: score with jev.
    destinations: dict[int, list[str]] = {}  # song index -> bucket keys
    album_results = []
    for i, (group, text) in enumerate(zip(groups, texts), start=1):
        if args.dry_run:
            print(f"{group.artist} - {group.album}\n  jev input: " + text.replace("\n", "\n             "))
            continue
        print(f"[{i}/{len(groups)}] jev: {group.artist} - {group.album}" + (" (cached)" if jev.is_cached(text) else ""))
        scores = jev.score(text, group.key)
        matched = matching_buckets(scores, args.threshold)
        album_results.append({"scores": dict(scores), "matched": [k for k in matched if k != FALLBACK_BUCKET]})
        for index in group.rows:
            destinations[index] = matched

    if jev and not args.no_dashboard:
        jev_result = {"threshold": args.threshold, "buckets": buckets, "albums": album_results}
        write_dashboard(run_dir, list(zip(groups, enrichments)), lastfm.tag_info, jev_result=jev_result, songs=song_dicts(lines, groups))

    bucket_lines = assign_to_buckets(lines, destinations, buckets)
    write_buckets(run_dir, header, bucket_lines)
    if jev:
        facts.bucket_songs = {key: len(matched_lines) for key, matched_lines in bucket_lines.items()}
