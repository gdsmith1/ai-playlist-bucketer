import argparse
import os
import time
from datetime import datetime

from dotenv import load_dotenv

from .checkpoint import choose_buckets, confirm_spend, copy_hint, suggest_buckets, write_recommended, write_selected
from .dashboard import analyze, song_dicts, write_dashboard
from .demo import build_demo
from .formatting import coverage_stats, format_for_jev, format_run_stats
from .jev import FALLBACK_BUCKET, JevClient
from .lastfm import LASTFM_CACHE_PATH, LastfmClient
from .pipeline import assign_to_buckets, group_rows, load_rows, matching_buckets, write_buckets

JEV_CACHE_PATH = "jev_cache.json"


def parse_args(argv=None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Sort playlist songs into buckets using jev + Last.fm tags, scored once per album.")
    parser.add_argument("csv_path", nargs="?", help="Path to the playlist CSV (not needed with --demo)")
    parser.add_argument("--limit", type=int, help="Only process the first N data rows (default: all; ignored with --sample)")
    parser.add_argument("--sample", type=int, help="Process N randomly chosen rows (original order kept) instead of the first --limit")
    parser.add_argument("--seed", type=int, default=7, help="Random seed for --sample")
    parser.add_argument("--threshold", type=float, default=0.8, help="Minimum score for an album to be included in a bucket")
    parser.add_argument("--dry-run", action="store_true", help="Skip jev scoring; only fetch metadata and print what would be sent")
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


def main(argv=None) -> None:
    load_dotenv()
    args = parse_args(argv)
    check_run_dir(args.run_dir)  # fail before any Last.fm work

    if args.demo:
        print(f"dashboard: {build_demo(make_run_dir(args.run_dir, '-demo'))}")
        return
    if not args.csv_path:
        raise SystemExit("csv_path is required unless --demo is given")

    lastfm = LastfmClient(cache_path=args.lastfm_cache, refresh=args.refresh_lastfm)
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
    if not args.dry_run:
        buckets = choose_buckets(suggested, args.select, args.buckets, run_dir)
        print(f"selected buckets: {write_selected(run_dir, buckets)}")
        jev = JevClient(buckets, cache_path=args.jev_cache, refresh=args.refresh_jev)
        confirm_spend(jev, texts, len(buckets), args.yes)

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
