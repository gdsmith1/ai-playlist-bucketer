"""Rates used to predict what a run costs and how long it takes, and pure helpers that apply them (no I/O).

typesafe has no pricing API and no token-count endpoint, and Last.fm publishes no per-call timing, so every rate is
hardcoded here with its source and the date it was last checked. Updating a rate is a one-line change in this file.
"""

import json
import math
from collections.abc import Iterable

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
# reports `usage.input_tokens` after the call) and no cached entry records tokens yet (#17 adds `input_tokens`).
# Conservative start: 0.5, twice the usual ~4 characters per token for English text, so predictions err high.
# Replace with sum(input_tokens) / sum(characters) from real cache entries once they exist. checked: 2026-12-21
JEV_TOKENS_PER_CHAR_TEXT = 0.5

# Input tokens per character of each bucket question (key, instructions and levels; paid once per question per call).
# Source and reasoning as for JEV_TOKENS_PER_CHAR_TEXT. checked: 2026-12-21
JEV_TOKENS_PER_CHAR_QUESTION = 0.5

# Wall-clock seconds per jev call (calls are sequential).
# Source: https://docs.typesafe.ai/cookbooks/parallel_questions (one call with 13 questions: 0.24 s) and the consistency
# cookbooks (mean round trip about 0.1 s). Rounded up to 1.0 s for network distance and our ~10-20 questions per call;
# the SDK's own ceiling is JEV_TIMEOUT. checked: 2026-12-21
JEV_SECONDS_PER_CALL = 1.0

# -- Last.fm --------------------------------------------------------------------

# Calls per uncached album: album.getTopTags + album.getInfo (cover), when the first artist/title candidate matches.
# Source: LastfmClient.lookup_album and lookup_cover in bucketer/lastfm.py; API: https://www.last.fm/api. checked: 2026-12-21
LASTFM_CALLS_PER_ALBUM = 2

# Calls per uncached primary artist: artist.getTopTags + artist.getInfo.
# Source: LastfmClient.lookup_artist in bucketer/lastfm.py; API: https://www.last.fm/api. checked: 2026-12-21
LASTFM_CALLS_PER_ARTIST = 2

# Calls per uncached tag shown on the dashboard: tag.getInfo.
# Source: LastfmClient.lookup_tag in bucketer/lastfm.py; API: https://www.last.fm/api. checked: 2026-12-21
LASTFM_CALLS_PER_TAG = 1

# Extra calls per artist without cached similar artists, only with `--similar`: artist.getSimilar.
# Source: LastfmClient.lookup_similar in bucketer/lastfm.py; API: https://www.last.fm/api. checked: 2026-12-21
LASTFM_CALLS_PER_SIMILAR_ARTIST = 1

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
    total = 0.0
    for text in texts:
        total += len(text) * JEV_TOKENS_PER_CHAR_TEXT + per_call_questions
    return math.ceil(total)


def predict_jev_cost(texts: Iterable[str], buckets: dict) -> float:
    """Predicted US dollars to score `texts` (the pending, uncached `format_for_jev` texts) against `buckets`."""
    return predict_jev_tokens(texts, buckets) / 1_000_000 * JEV_USD_PER_MTOK_INPUT


def predict_lastfm_calls(albums: int = 0, artists: int = 0, tags: int = 0, similar_artists: int = 0) -> int:
    """Predicted Last.fm calls for the given counts of uncached albums, primary artists, tags and (with `--similar`)
    artists without cached similar artists."""
    return (
        albums * LASTFM_CALLS_PER_ALBUM
        + artists * LASTFM_CALLS_PER_ARTIST
        + tags * LASTFM_CALLS_PER_TAG
        + similar_artists * LASTFM_CALLS_PER_SIMILAR_ARTIST
    )


def predict_minutes(jev_calls: int = 0, lastfm_calls: int = 0) -> float:
    """Predicted wall-clock minutes for sequential jev and Last.fm calls."""
    return (jev_calls * JEV_SECONDS_PER_CALL + lastfm_calls * LASTFM_SECONDS_PER_CALL) / 60
