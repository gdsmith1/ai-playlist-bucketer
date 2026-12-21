import argparse
import json
import os
import time
from datetime import datetime

from dotenv import load_dotenv

from .checkpoint import choose_buckets, confirm_spend, copy_hint, format_plan, suggest_buckets, write_recommended, write_selected
from .dashboard import analyze, song_dicts, write_dashboard
from .demo import build_demo
from .estimates import LASTFM_MAX_TAGS_PER_RUN, pending_texts, predict_lastfm_calls, predict_plan
from .formatting import coverage_stats, format_for_jev, format_run_stats
from .jev import FALLBACK_BUCKET, JevClient, cached_checker
from .lastfm import LASTFM_CACHE_PATH, LastfmClient
from .pipeline import assign_to_buckets, group_rows, load_rows, matching_buckets, write_buckets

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
    return parser.parse_args(argv)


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


def write_plan(run_dir: str, plan: dict) -> str:
    path = os.path.join(run_dir, PLAN_PATH)
    with open(path, "w") as f:
        json.dump(plan, f, indent=2)
    return path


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

    run_dir = make_run_dir(args.run_dir)

    groups = group_rows(lines)
    started = time.monotonic()

    # Pass 1: fetch Last.fm for every album.
    enrichments = []
    for i, group in enumerate(groups, start=1):
        print(f"[{i}/{len(groups)}] {group.artist} - {group.album} ({len(group.rows)} songs)")
        enrichment = lastfm.fetch(group.artist, group.album, similar=args.similar)
        lastfm.flush()
        enrichments.append(enrichment)
    texts = [format_for_jev(g.artist, g.album, g.release_date, e) for g, e in zip(groups, enrichments)]

    dashboard_path = None
    if not args.no_dashboard:
        dashboard_path = write_dashboard(run_dir, list(zip(groups, enrichments)), lastfm.tag_info, songs=song_dicts(lines, groups))
        lastfm.flush()

    suggested = suggest_buckets(analyze(list(zip(groups, enrichments)))["clusters"])
    recommended_path = write_recommended(run_dir, suggested)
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
        buckets = choose_buckets(suggested, select, args.buckets, run_dir, allow_empty=before_buckets)
        if buckets:
            print(f"selected buckets: {write_selected(run_dir, buckets)}")
        # Albums missing from the Last.fm cache have no final jev text yet: each counts as a pending call.
        fetched = [lastfm.is_cached(g.artist, g.album) for g in groups]
        known = [text for text, ok in zip(texts, fetched) if ok]
        pending = pending_texts(known, cached_checker(buckets, args.jev_cache, args.refresh_jev)) if buckets else []
        lastfm_calls = predict_lastfm(lastfm, args.similar, not args.no_dashboard)
        plan = predict_plan(len(groups), pending, buckets, unfetched=fetched.count(False), lastfm_calls=lastfm_calls)
        print(f"plan: {write_plan(run_dir, plan)}")
        print(f"jev: {plan['pending']} call(s) for {plan['albums']} album(s), Last.fm: {plan['lastfm_calls']} call(s); {format_plan(plan)}")
    elif not args.dry_run:
        buckets = choose_buckets(suggested, args.select, args.buckets, run_dir)
        print(f"selected buckets: {write_selected(run_dir, buckets)}")
        jev = JevClient(buckets, cache_path=args.jev_cache, refresh=args.refresh_jev)
        pending = pending_texts(texts, jev.is_cached)
        confirm_spend(predict_plan(len(texts), pending, buckets), pending, len(buckets), args.yes)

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

    print()
    print(f"run folder: {run_dir}")
    print(f"songs processed: {len(lines)}  albums scored: {len(groups)}")
    print(format_run_stats(coverage_stats(enrichments), lastfm.stats, time.monotonic() - started))
    for key, matched_lines in bucket_lines.items():
        if matched_lines:
            print(f"  {key}: {len(matched_lines)}")
    if jev:
        print(f"jev calls: {jev.usage['call_count']}")
        print(f"jev input_tokens: {jev.usage['input_tokens']}")
        print(f"jev output_tokens: {jev.usage['output_tokens']}")
