import math
import unittest
from unittest import mock

from bucketer import estimates, lastfm
from bucketer.jev import GENERIC_LEVELS

PUNK = {"description": "Fast punk."}
METAL = {"description": "Heavy.", "levels": ["no", {"summary": "yes", "signals": ["riffs"]}], "not_for": "glam"}


def rates(**overrides):
    """Pin every rate so the tests check the arithmetic, not today's prices."""
    values = {
        "JEV_USD_PER_MTOK_INPUT": 2.0,
        "JEV_TOKENS_PER_CHAR_TEXT": 0.5,
        "JEV_TOKENS_PER_CHAR_QUESTION": 0.25,
        "JEV_SECONDS_PER_CALL": 3.0,
        "LASTFM_SECONDS_PER_CALL": 0.5,
        "LASTFM_CALLS_PER_ALBUM": 2,
        "LASTFM_CALLS_PER_ARTIST": 3,
        "LASTFM_CALLS_PER_TAG": 1,
        "LASTFM_CALLS_PER_SIMILAR_ARTIST": 1,
        **overrides,
    }
    return mock.patch.multiple(estimates, **values)


class RatesTest(unittest.TestCase):
    def test_throttle_rate_comes_from_the_lastfm_client(self):
        self.assertEqual(estimates.LASTFM_SECONDS_PER_CALL, lastfm.LASTFM_MIN_INTERVAL)

    def test_rates_are_positive(self):
        for name in (
            "JEV_USD_PER_MTOK_INPUT",
            "JEV_TOKENS_PER_CHAR_TEXT",
            "JEV_TOKENS_PER_CHAR_QUESTION",
            "JEV_SECONDS_PER_CALL",
            "LASTFM_CALLS_PER_ALBUM",
            "LASTFM_CALLS_PER_ARTIST",
            "LASTFM_CALLS_PER_TAG",
            "LASTFM_CALLS_PER_SIMILAR_ARTIST",
            "LASTFM_SECONDS_PER_CALL",
        ):
            self.assertGreater(getattr(estimates, name), 0, name)
        self.assertTrue(estimates.JEV_PRICED_MODEL.startswith("jev-"))


class QuestionCharsTest(unittest.TestCase):
    def test_generic_levels(self):
        instructions = "Does the album described in `state` fit this genre bucket? Fast punk."
        expected = len("punk") + len(instructions) + sum(len(level) for level in GENERIC_LEVELS)
        self.assertEqual(estimates.question_chars("punk", PUNK), expected)

    def test_custom_levels_and_not_for_count(self):
        bare = estimates.question_chars("metal", {"description": "Heavy.", "levels": ["no"]})
        self.assertGreater(estimates.question_chars("metal", METAL), bare + len(" Not for: glam"))


class JevCostTest(unittest.TestCase):
    def test_text_paid_once_per_call_questions_paid_every_call(self):
        q = estimates.question_chars("punk", PUNK)
        with rates():
            tokens = estimates.predict_jev_tokens(["a" * 100, "b" * 40], {"punk": PUNK})
        self.assertEqual(tokens, math.ceil((100 + 40) * 0.5 + 2 * q * 0.25))

    def test_cost_grows_with_buckets(self):
        with rates():
            one = estimates.predict_jev_cost(["x" * 200], {"punk": PUNK})
            two = estimates.predict_jev_cost(["x" * 200], {"punk": PUNK, "metal": METAL})
        self.assertGreater(two, one)

    def test_cost_is_tokens_times_price(self):
        with rates(JEV_TOKENS_PER_CHAR_QUESTION=0.0):
            cost = estimates.predict_jev_cost(["x" * 2_000_000], {"punk": PUNK})
        self.assertAlmostEqual(cost, 2.0)  # 1M tokens at $2/Mtok

    def test_fallback_bucket_is_free(self):
        with rates():
            without = estimates.predict_jev_tokens(["x" * 10], {"punk": PUNK})
            with_other = estimates.predict_jev_tokens(["x" * 10], {"punk": PUNK, "other": {"description": "Anything else."}})
        self.assertEqual(without, with_other)

    def test_no_pending_texts_cost_nothing(self):
        self.assertEqual(estimates.predict_jev_cost([], {"punk": PUNK}), 0)

    def test_accepts_a_generator(self):
        with rates():
            self.assertEqual(
                estimates.predict_jev_tokens((t for t in ["ab", "cd"]), {}),
                estimates.predict_jev_tokens(["ab", "cd"], {}),
            )

    def test_real_rates_give_a_plausible_price(self):
        # 300 albums of ~400 characters against 15 buckets stays far below the $1 cap.
        buckets = {f"b{i}": {"description": "A genre bucket with a sentence of description."} for i in range(15)}
        cost = estimates.predict_jev_cost(["x" * 400] * 300, buckets)
        self.assertGreater(cost, 0)
        self.assertLess(cost, 1.0)


class LastfmCallsTest(unittest.TestCase):
    def test_sums_each_kind(self):
        with rates():
            self.assertEqual(estimates.predict_lastfm_calls(albums=10, artists=4, tags=7, similar_artists=3), 20 + 12 + 7 + 3)

    def test_nothing_uncached_means_no_calls(self):
        self.assertEqual(estimates.predict_lastfm_calls(), 0)


class MinutesTest(unittest.TestCase):
    def test_sums_jev_and_lastfm_time(self):
        with rates():
            self.assertAlmostEqual(estimates.predict_minutes(jev_calls=20, lastfm_calls=120), (20 * 3.0 + 120 * 0.5) / 60)

    def test_zero(self):
        self.assertEqual(estimates.predict_minutes(), 0)


if __name__ == "__main__":
    unittest.main()
