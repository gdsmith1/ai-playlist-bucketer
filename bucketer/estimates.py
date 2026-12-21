"""Rates used to predict what a run costs and how long it takes, and pure helpers that apply them (no I/O).

typesafe has no pricing API and no token-count endpoint, and Last.fm publishes no per-call timing, so every rate is
hardcoded here with its source and the date it was last checked. Updating a rate is a one-line change in this file.
"""

import json
import math
from collections.abc import Callable, Iterable

from .dashboard.analysis import SHOWN_TAGS
from .formatting import MAX_TEXT_LEN
from .jev import FALLBACK_BUCKET, question_spec
from .lastfm import LASTFM_MIN_INTERVAL

# -- jev (typesafe) -----------------------------------------------------------

# The SDK client is built with model "jev-latest" (JEV_MODEL in bucketer/jev.py, also typesafe-sdk 0.7.6's DEFAULT_MODEL).
# Source: https://docs.typesafe.ai/models (Aliases table: jev-latest -> jev-1.14.0). checked: 2026-12-21
JEV_PRICED_MODEL = "jev-1.14.0"

# US dollars per million input tokens for JEV_PRICED_MODEL. Output tokens are free.
# Source: https://docs.typesafe.ai/models ("Current models": $42 / Btok, $0.042 / Mtok; "You pay per input token.
# Output tokens are free."). checked: 2026-12-21
JEV_USD_PER_MTOK_INPUT = 0.042

# Input tokens per character of `format_for_jev` text (the album `state`, paid once per call).
# Source: none yet. typesafe documents no tokenizer or token-count endpoint (https://docs.typesafe.ai/api/system-one only
# reports `usage.input_tokens` after the call). Conservative start: 0.5, twice the usual ~4 characters per token for
# English text, so predictions err high. Replace with sum(input_tokens) / sum(characters) once jev_cache.json holds
# entries with `input_tokens`. checked: 2026-12-21
JEV_TOKENS_PER_CHAR_TEXT = 0.5

# Input tokens per character of each bucket question (key, instructions and levels; paid once per question per call).
# Source and reasoning as for JEV_TOKENS_PER_CHAR_TEXT. checked: 2026-12-21
JEV_TOKENS_PER_CHAR_QUESTION = 0.5

# Characters assumed for the jev text of an album missing from the Last.fm cache, whose tags aren't known yet.
# Source: MAX_TEXT_LEN in bucketer/formatting.py, the length format_for_jev trims similar artists to, so it errs high.
# checked: 2026-12-21
JEV_CHARS_PER_UNFETCHED_TEXT = MAX_TEXT_LEN

# Wall-clock seconds per jev call (calls are sequential).
# Source: https://docs.typesafe.ai/cookbooks/parallel_questions (one call with 13 questions: 0.24 s) and the consistency
# cookbooks (mean round trip about 0.1 s). Rounded up to 1.0 s for network distance and our ~10-20 questions per call;
# the SDK's own ceiling is JEV_TIMEOUT. checked: 2026-12-21
JEV_SECONDS_PER_CALL = 1.0

# -- Last.fm --------------------------------------------------------------------

# Calls per uncached album: album.getTopTags + album.getInfo (cover), when the first artist/title candidate matches.
# Source: LastfmClient.lookup_album and lookup_cover in bucketer/lastfm.py; API: https://www.last.fm/api. checked: 2026-12-21
LASTFM_CALLS_PER_ALBUM = 2

# Calls per cached album entry without a stored cover (written before covers were cached): album.getInfo.
# Source: LastfmClient.lookup_cover in bucketer/lastfm.py; API: https://www.last.fm/api. checked: 2026-12-21
LASTFM_CALLS_PER_COVER = 1

# Calls per uncached primary artist: artist.getTopTags + artist.getInfo.
# Source: LastfmClient.lookup_artist in bucketer/lastfm.py; API: https://www.last.fm/api. checked: 2026-12-21
LASTFM_CALLS_PER_ARTIST = 2

# Calls per uncached tag shown on the dashboard: tag.getInfo.
# Source: LastfmClient.lookup_tag in bucketer/lastfm.py; API: https://www.last.fm/api. checked: 2026-12-21
LASTFM_CALLS_PER_TAG = 1

# Extra calls per artist without cached similar artists, only with `--similar`: artist.getSimilar.
# Source: LastfmClient.lookup_similar in bucketer/lastfm.py; API: https://www.last.fm/api. checked: 2026-12-21
LASTFM_CALLS_PER_SIMILAR_ARTIST = 1

# Most tags the dashboard looks up per run (one tag.getInfo each): its Top tags chart shows the union of the SHOWN_TAGS
# most common tags and the SHOWN_TAGS most common specific ones. Used when albums are missing from the cache, since
# their tags (and so the chart) are unknown until fetched. Source: analyze in bucketer/dashboard/analysis.py.
# checked: 2026-12-21
LASTFM_MAX_TAGS_PER_RUN = 2 * SHOWN_TAGS

# Seconds per Last.fm call: the client throttle, imported so there is one source of truth.
# Source: https://www.last.fm/api/tos (average at most 2 requests per second over 5 minutes). checked: 2026-12-21
LASTFM_SECONDS_PER_CALL = LASTFM_MIN_INTERVAL


# -- helpers ----------------------------------------------------------------------


def question_chars(key: str, bucket: dict) -> int:
    """Characters jev is sent for one bucket question: its key, instructions and every level."""
    instructions, criteria = question_spec(bucket)
    levels = sum(len(level) if isinstance(level, str) else len(json.dumps(level, ensure_ascii=False)) for level in criteria)
    return len(key) + len(instructions) + levels


def predict_jev_tokens(texts: Iterable[str], buckets: dict) -> int:
    """Predicted input tokens for one jev call per text, each asking every bucket ("other" is never sent)."""
    per_call_questions = sum(question_chars(key, b) for key, b in buckets.items() if key != FALLBACK_BUCKET) * JEV_TOKENS_PER_CHAR_QUESTION
    return math.ceil(sum(len(text) * JEV_TOKENS_PER_CHAR_TEXT + per_call_questions for text in texts))


def jev_cost(input_tokens: int) -> float:
    """US dollars jev bills for `input_tokens`."""
    return input_tokens / 1_000_000 * JEV_USD_PER_MTOK_INPUT


def predict_jev_cost(texts: Iterable[str], buckets: dict) -> float:
    """Predicted US dollars to score `texts` (the pending, uncached `format_for_jev` texts) against `buckets`."""
    return jev_cost(predict_jev_tokens(texts, buckets))


def predict_lastfm_calls(albums: int = 0, artists: int = 0, tags: int = 0, similar_artists: int = 0, covers: int = 0) -> int:
    """Predicted Last.fm calls for the given counts of uncached albums, primary artists, tags, (with `--similar`)
    artists without cached similar artists, and cached albums without a stored cover."""
    return (
        albums * LASTFM_CALLS_PER_ALBUM
        + artists * LASTFM_CALLS_PER_ARTIST
        + tags * LASTFM_CALLS_PER_TAG
        + similar_artists * LASTFM_CALLS_PER_SIMILAR_ARTIST
        + covers * LASTFM_CALLS_PER_COVER
    )


def predict_minutes(jev_calls: int = 0, lastfm_calls: int = 0) -> float:
    """Predicted wall-clock minutes for sequential jev and Last.fm calls."""
    return (jev_calls * JEV_SECONDS_PER_CALL + lastfm_calls * LASTFM_SECONDS_PER_CALL) / 60


def pending_texts(texts: Iterable[str], is_cached: Callable[[str], bool]) -> list[str]:
    """The distinct texts (first-seen order) that need a jev call, i.e. are not in the jev score cache."""
    return [text for text in dict.fromkeys(texts) if not is_cached(text)]


def predict_plan(albums: int, pending: list[str], buckets: dict, unfetched: int = 0, lastfm_calls: int = 0) -> dict:
    """What a run will spend, as written to plan.json and shown before asking to spend.

    `pending` are the uncached jev texts of albums found in the Last.fm cache (see `pending_texts`); `unfetched` albums
    are missing from it, so each is one more jev call with a text of JEV_CHARS_PER_UNFETCHED_TEXT characters.
    `lastfm_calls` are the Last.fm calls still needed. With no bucket questions nothing is sent to jev, so pending and
    cached are 0 and the prediction is Last.fm only. Numbers are not rounded, so caps can compare them exactly."""
    questions = any(key != FALLBACK_BUCKET for key in buckets)
    texts = [*pending, *(["x" * JEV_CHARS_PER_UNFETCHED_TEXT] * unfetched)] if questions else []
    return {
        "albums": albums,
        "pending": len(texts),
        "cached": albums - len(texts) if questions else 0,
        "predicted_cost": predict_jev_cost(texts, buckets),
        "predicted_minutes": predict_minutes(jev_calls=len(texts), lastfm_calls=lastfm_calls),
        "lastfm_calls": lastfm_calls,
    }
