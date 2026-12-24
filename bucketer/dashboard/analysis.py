"""Pure analysis for the genre dashboard: tag clusters, outliers and one record per album. No jev involved."""

import re

from ..models import Enrichment, Group
from ..names import clean_album, is_unknown_album, primary_artist
from .decades import decade_stats
from .jevresults import jev_record, summarize
from .noise import noise_audit
from .quality import quality_stats
from .similar import similar_to_outliers

# Wide umbrella tags: shown in Top tags (dimmed) but never suggested as buckets, never used for clustering or outlier fit. Edit freely.
UMBRELLA_TAGS = frozenset({"rock", "pop", "alternative", "alternative rock", "indie", "metal", "electronic", "instrumental", "folk"})
HEAT_TAGS = 24  # tags in the overlap matrix
TOP_TAGS = 150  # tags considered as bucket candidates
SHOWN_TAGS = 40  # bars in the Top tags chart
MIN_TAG_ALBUMS = 3  # a tag on fewer albums is too thin to seed or join a bucket (small playlists: see _limits)
MIN_WEIGHT = 0.15  # a tag only counts for an album above this share of its top tag
JOIN_SIMILARITY = 0.25  # Jaccard needed for a tag to join an existing cluster instead of seeding its own
MAX_CLUSTERS = 30  # ceiling for big playlists
MIN_CLUSTER_ALBUMS = 8  # smaller clusters are not suggested (ceiling; small playlists scale it down)
MIN_CLUSTER_SONGS = 20
MIN_SUGGESTED = 3  # a run always suggests at least this many buckets, if the tags allow
ALBUMS_PER_CLUSTER = 6  # the cluster cap is albums / this
OUTLIER_FIT = 0.3  # an album is an outlier when less than this share of its tag weight lands in its best cluster
BORDERLINE_GAP = 0.1  # an album is borderline when its top two cluster fits differ by at most this
SMALL_BUCKET_SONGS = 10
EXAMPLES_PER_CLUSTER = 6
COVERS_PER_CLUSTER = 5
LABEL_TAGS = 3  # tags in a card title
SIMILAR_PER_CLUSTER = 5
UNCOUNTED_WEIGHT = 0.5  # weight for a tag that came without a count


def _limits(albums: int, songs: int) -> dict[str, int]:
    """Thresholds that scale with playlist size: the module constants are the ceilings for large playlists."""
    return {
        "tag_albums": 3 if albums >= 100 else 2,
        "cluster_albums": max(2, min(MIN_CLUSTER_ALBUMS, round(albums * 0.04))),
        "cluster_songs": max(3, min(MIN_CLUSTER_SONGS, round(songs * 0.04))),
        "max_clusters": max(MIN_SUGGESTED, min(MAX_CLUSTERS, round(albums / ALBUMS_PER_CLUSTER))),
    }


def _weighted_tags(enrichment: Enrichment) -> dict[str, tuple[float, str]]:
    """Tag name -> (weight 0-1, source), best of album-level and artist-level, weak tags dropped."""
    found: dict[str, tuple[float, str]] = {}
    for source, tags in (("album", enrichment.album_tags), ("artist", enrichment.artist_tags)):
        for tag in tags or []:
            w = min((tag.get("count") or 0) / 100 or UNCOUNTED_WEIGHT, 1.0)
            if tag["name"] not in found or w > found[tag["name"]][0]:
                found[tag["name"]] = (w, source)
    return {name: pair for name, pair in found.items() if pair[0] >= MIN_WEIGHT}


def album_tags(enrichment: Enrichment) -> dict[str, float]:
    """Tag name -> weight (0-1) for one album, best of album-level and artist-level, weak tags dropped."""
    return {name: w for name, (w, _) in _weighted_tags(enrichment).items()}


def release_year(release_date: str) -> int | None:
    """First plausible four-digit year in a release date, or None for blank, malformed or placeholder dates."""
    match = re.search(r"(?<!\d)(\d{4})(?!\d)", release_date or "")
    return int(match.group(1)) if match and 1900 <= int(match.group(1)) <= 2100 else None


def _jaccard(a: set[int], b: set[int]) -> float:
    return len(a & b) / len(a | b) if a | b else 0.0


def cohesion(tags: list[str], members: dict[str, set[int]]) -> float | None:
    """Mean pairwise Jaccard overlap between the albums carrying each tag of a cluster; None for a single-tag cluster."""
    pairs = [(a, b) for i, a in enumerate(tags) for b in tags[i + 1 :]]
    return round(sum(_jaccard(members[a], members[b]) for a, b in pairs) / len(pairs), 3) if pairs else None


def similar_artists(albums: list[dict], own_artists: set[str]) -> list[str]:
    """Artists Last.fm calls similar to a cluster's albums, most often suggested first, leaving out artists already in the playlist."""
    counts: dict[str, int] = {}
    for a in albums:
        for name in a["similar"]:
            if name not in own_artists:
                counts[name] = counts.get(name, 0) + 1
    return sorted(counts, key=lambda n: (-counts[n], n))[:SIMILAR_PER_CLUSTER]


def outlier_reason(tags: dict[str, float], specific_total: float, fits: list[tuple[float, str]]) -> str:
    """Why an album is an outlier, given its tags, its non-umbrella tag weight and its (fit, bucket seed) per bucket."""
    if not tags:
        return "untagged"
    if specific_total == 0:
        return "only umbrella tags"
    touched = sorted((f for f in fits if f[0] > 0), reverse=True)
    if not touched:
        return "no tag in a recommended bucket"
    if len(touched) >= 3:
        return f"tags spread across {len(touched)} buckets"
    return f"best bucket is {touched[0][1]} at {round(touched[0][0] * 100)}%"


def merge_by_artist(outliers: list[dict]) -> list[dict]:
    """One row per artist: the best-fitting album supplies fit, reason and nearest bucket; songs and album titles are combined."""
    merged: dict[str, dict] = {}
    for o in outliers:
        m = merged.get(o["artist"])
        if m is None:
            merged[o["artist"]] = {**o, "albums": list(o["albums"])}
            continue
        best = o if o["fit"] > m["fit"] else m
        merged[o["artist"]] = {
            **best,
            "albums": m["albums"] + o["albums"],
            "songs": m["songs"] + o["songs"],
            "cover": m["cover"] or o["cover"],
            "tags": list(dict.fromkeys(m["tags"] + o["tags"]))[:6],
        }
    for m in merged.values():
        m["album"] = ", ".join(m["albums"])
    return list(merged.values())


def coverage_of(records: list[dict], clusters: list[dict]) -> dict:
    """Songs and albums in no bucket, one bucket or several (an album is in a bucket when its fit reaches OUTLIER_FIT), plus per-bucket sizes."""
    groups = {"none": [], "one": [], "several": []}
    for r in records:
        groups["none" if not r["buckets"] else "one" if len(r["buckets"]) == 1 else "several"].append(r)
    size = lambda rs: {"albums": len(rs), "songs": sum(r["songs"] for r in rs)}
    buckets = [
        {
            "seed": c["seed"],
            "albums": sum(c["seed"] in r["buckets"] for r in records),
            "songs": sum(r["songs"] for r in records if c["seed"] in r["buckets"]),
        }
        for c in clusters
    ]
    for b in buckets:
        b["small"] = b["songs"] < SMALL_BUCKET_SONGS
    return {
        "threshold": OUTLIER_FIT,
        "none": size(groups["none"]),
        "one": size(groups["one"]),
        "several": size(groups["several"]),
        "buckets": buckets,
        "bucket_song_sum": sum(b["songs"] for b in buckets),
        "borderline": size([r for r in records if r["borderline"]]),
    }


def lastfm_names(albums: list[dict], songs: list[dict] | None) -> dict[str, dict[str, str]]:
    """Display name -> the name Last.fm is asked for (primary artist, cleaned album), only where they differ; an unknown album maps to "" (no page).
    The dashboard builds its Last.fm catalogue links from these; names missing here are linked as shown."""
    artists = [a["artist"] for a in albums] + [s["artist"] for s in songs or []]
    names: dict[str, dict[str, str]] = {"artist": {}, "album": {}}
    for artist in artists:
        lookup = primary_artist(artist)
        if lookup != artist:
            names["artist"][artist] = lookup
    for a in albums:
        album = "" if is_unknown_album(a["album"]) else clean_album(a["album"])
        if album != a["album"]:
            names["album"][a["album"]] = album
    return names


def song_rows_of(songs: list[dict] | None, albums: list[dict]) -> tuple[list[dict], bool]:
    """Compact per-song rows (index, title, song artist, album index); without `songs`, one row per album and a flag saying so."""
    if songs is None:
        return [{"i": i, "t": a["album"], "ar": a["artist"], "g": i} for i, a in enumerate(albums)], True
    return [{"i": s["index"], "t": s["title"], "ar": s["artist"], "g": s["group"]} for s in songs], False


def analyze(pairs: list[tuple[Group, Enrichment]], jev_result: dict | None = None, songs: list[dict] | None = None) -> dict:
    albums = []
    for group, enrichment in pairs:
        weighted = _weighted_tags(enrichment)
        albums.append(
            {
                "artist": group.artist,
                "album": group.album,
                "songs": len(group.rows),
                "tags": {n: w for n, (w, _) in weighted.items()},
                "sources": {n: s for n, (_, s) in weighted.items()},
                "similar": list(enrichment.similar_artists),
                "similar_full": list(enrichment.similar_full),
                "cover": enrichment.cover or "",
                "year": release_year(group.release_date),
                "has_album_tags": bool(enrichment.album_tags),
                "has_artist_tags": bool(enrichment.artist_tags),
            }
        )

    members: dict[str, set[int]] = {}  # tag -> indexes of albums carrying it
    for i, a in enumerate(albums):
        for tag in a["tags"]:
            members.setdefault(tag, set()).add(i)
    songs_of = lambda idx: sum(albums[i]["songs"] for i in idx)
    ranked = sorted(members, key=lambda t: (-songs_of(members[t]), -len(members[t]), t))
    limits = _limits(len(albums), sum(a["songs"] for a in albums))
    top = [t for t in ranked if t not in UMBRELLA_TAGS and len(members[t]) >= limits["tag_albums"]][:TOP_TAGS]  # bucket candidates
    if not top:  # tiny or very sparse playlist: take whatever specific tags exist rather than suggest nothing
        top = [t for t in ranked if t not in UMBRELLA_TAGS][:TOP_TAGS]
    keep = set(top[:SHOWN_TAGS]) | set(ranked[:SHOWN_TAGS])
    shown = [t for t in ranked if t in keep]  # Top tags chart also keeps umbrella tags

    tag_stats = [{"tag": t, "albums": len(members[t]), "songs": songs_of(members[t]), "umbrella": t in UMBRELLA_TAGS} for t in shown]
    heat_tags = top[:HEAT_TAGS]
    heat = [[round(_jaccard(members[x], members[y]), 3) for y in heat_tags] for x in heat_tags]

    # Greedy clustering: walk tags by popularity; join the most similar existing seed or become a new one.
    clusters: list[dict] = []
    for tag in top:
        best, best_sim = None, 0.0
        for c in clusters:
            sim = _jaccard(members[tag], members[c["seed"]])
            if sim > best_sim:
                best, best_sim = c, sim
        if best is not None and best_sim >= JOIN_SIMILARITY:
            best["tags"].append(tag)
        elif len(clusters) < limits["max_clusters"] * 2:  # seed extra: small ones are dropped below
            clusters.append({"seed": tag, "tags": [tag]})

    for c in clusters:
        tagset = set(c["tags"])
        affinity = {i: sum(w for t, w in a["tags"].items() if t in tagset) for i, a in enumerate(albums)}
        mine = {i for i, v in affinity.items() if v > 0}
        c["albums"], c["songs"] = len(mine), songs_of(mine)
        ordered = sorted(mine, key=lambda i: (-affinity[i], -albums[i]["songs"]))
        c["examples"] = [
            {"artist": albums[i]["artist"], "album": albums[i]["album"], "songs": albums[i]["songs"]}
            for i in ordered[:EXAMPLES_PER_CLUSTER]
        ]
        c["label_tags"] = sorted(c["tags"], key=lambda t: (-songs_of(members[t]), t))[:LABEL_TAGS]
        c["cohesion"] = cohesion(c["tags"], members)
        c["similar"] = similar_artists([albums[i] for i in ordered], {a["artist"] for a in albums})
        c["covers"] = [
            {"url": albums[i]["cover"], "title": f"{albums[i]['artist']} - {albums[i]['album']}"} for i in ordered if albums[i]["cover"]
        ][:COVERS_PER_CLUSTER]
    clusters.sort(key=lambda c: (-c["songs"], -c["albums"]))
    kept = [c for c in clusters if c["albums"] >= limits["cluster_albums"] and c["songs"] >= limits["cluster_songs"]]
    if len(kept) < MIN_SUGGESTED:  # never leave the run without buckets: top up with the biggest remaining clusters
        kept += [c for c in clusters if c not in kept][: MIN_SUGGESTED - len(kept)]
        kept.sort(key=lambda c: (-c["songs"], -c["albums"]))
    clusters = kept[: limits["max_clusters"]]

    outliers = []
    records = []
    for a in albums:
        specific = {t: w for t, w in a["tags"].items() if t not in UMBRELLA_TAGS}
        total = sum(specific.values())
        fits = [(sum(w for t, w in specific.items() if t in c["tags"]) / total if total else 0.0, c["seed"]) for c in clusters]
        fit, nearest = max(fits, default=(0.0, None))
        ranked_fits = sorted(fits, key=lambda f: -f[0])
        records.append(
            {
                "artist": a["artist"],
                "album": a["album"],
                "songs": a["songs"],
                "cover": a["cover"],
                "release_year": a["year"],
                "tags": [
                    {"name": t, "weight": round(w, 3), "source": a["sources"][t]}
                    for t, w in sorted(a["tags"].items(), key=lambda kv: -kv[1])
                ],
                "similar": a["similar"],
                "cluster_fits": {seed: round(share, 3) for share, seed in fits},
                "best_cluster": ranked_fits[0][1] if ranked_fits and ranked_fits[0][0] > 0 else None,
                "second_best_cluster": ranked_fits[1][1] if len(ranked_fits) > 1 and ranked_fits[1][0] > 0 else None,
                "has_album_tags": a["has_album_tags"],
                "has_artist_tags": a["has_artist_tags"],
                "buckets": [seed for share, seed in fits if share >= OUTLIER_FIT],
                "borderline": len(ranked_fits) > 1 and ranked_fits[1][0] > 0 and ranked_fits[0][0] - ranked_fits[1][0] <= BORDERLINE_GAP,
            }
        )
        if total == 0 or fit < OUTLIER_FIT:
            outliers.append(
                {
                    "artist": a["artist"],
                    "album": a["album"],
                    "albums": [a["album"]],
                    "songs": a["songs"],
                    "reason": outlier_reason(a["tags"], total, fits),
                    "cover": a["cover"],
                    "fit": round(fit, 2),
                    "nearest": nearest if fit > 0 else None,
                    "tags": sorted(specific or a["tags"], key=lambda t: -a["tags"][t])[:6],
                    "similar": a["similar"],
                }
            )
    if jev_result is not None:
        for record, entry in zip(records, jev_result["albums"], strict=True):
            record["jev"] = jev_record(entry)
    outliers = merge_by_artist(outliers)
    outliers.sort(key=lambda o: (o["fit"], -o["songs"]))

    total_songs = sum(a["songs"] for a in albums)
    coverage = coverage_of(records, clusters)
    extra = {"jev": summarize(records, jev_result, [c["seed"] for c in clusters])} if jev_result is not None else {}
    song_rows, per_album = song_rows_of(songs, albums)
    return {
        **extra,
        "song_rows": song_rows,
        "song_rows_per_album": per_album,
        "lastfm_names": lastfm_names(albums, songs),
        "albums": len(albums),
        "songs": total_songs,
        "tags": tag_stats,
        "heat_tags": heat_tags,
        "heat": heat,
        "clusters": clusters,
        "outliers": outliers,
        "outlier_fit": OUTLIER_FIT,
        "outlier_songs": sum(o["songs"] for o in outliers),
        "album_records": records,
        "coverage": coverage,
        "similar_network": similar_to_outliers(albums, records, outliers),
        "quality": quality_stats(records),
        "noise": noise_audit(records),
        "decades": decade_stats(records, [c["seed"] for c in clusters]),
    }
