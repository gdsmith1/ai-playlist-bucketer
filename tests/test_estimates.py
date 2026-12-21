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
        "LASTFM_CALLS_PER_COVER": 1,
        "JEV_CHARS_PER_UNFETCHED_TEXT": 600,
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
            "LASTFM_CALLS_PER_COVER",
            "LASTFM_MAX_TAGS_PER_RUN",
            "LASTFM_SECONDS_PER_CALL",
            "JEV_CHARS_PER_UNFETCHED_TEXT",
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
            self.assertEqual(estimates.predict_lastfm_calls(albums=10, artists=4, tags=7, similar_artists=3, covers=2), 20 + 12 + 7 + 3 + 2)

    def test_nothing_uncached_means_no_calls(self):
        self.assertEqual(estimates.predict_lastfm_calls(), 0)


class MinutesTest(unittest.TestCase):
    def test_sums_jev_and_lastfm_time(self):
        with rates():
            self.assertAlmostEqual(estimates.predict_minutes(jev_calls=20, lastfm_calls=120), (20 * 3.0 + 120 * 0.5) / 60)

    def test_zero(self):
        self.assertEqual(estimates.predict_minutes(), 0)


class PlanTest(unittest.TestCase):
    def test_pending_texts_are_distinct_and_uncached_in_order(self):
        self.assertEqual(estimates.pending_texts(["b", "a", "b", "c"], lambda t: t == "c"), ["b", "a"])

    def test_cached_and_pending_albums(self):
        with rates():
            plan = estimates.predict_plan(5, ["x" * 100, "y" * 50], {"punk": PUNK}, lastfm_calls=0)
            expected_cost = estimates.predict_jev_cost(["x" * 100, "y" * 50], {"punk": PUNK})
        self.assertEqual(
            plan,
            {"albums": 5, "pending": 2, "cached": 3, "predicted_cost": expected_cost, "predicted_minutes": 2 * 3.0 / 60, "lastfm_calls": 0},
        )

    def test_unfetched_albums_are_pending_at_the_longest_text(self):
        with rates(JEV_CHARS_PER_UNFETCHED_TEXT=300):
            plan = estimates.predict_plan(3, ["x" * 100], {"punk": PUNK}, unfetched=2, lastfm_calls=8)
            expected_cost = estimates.predict_jev_cost(["x" * 100, "u" * 300, "u" * 300], {"punk": PUNK})
        self.assertEqual((plan["pending"], plan["cached"], plan["lastfm_calls"]), (3, 0, 8))
        self.assertAlmostEqual(plan["predicted_cost"], expected_cost)
        self.assertAlmostEqual(plan["predicted_minutes"], (3 * 3.0 + 8 * 0.5) / 60)

    def test_cost_grows_with_bucket_count_and_description_length(self):
        long_punk = {"description": PUNK["description"] + " Short songs, shouted vocals, DIY production." * 3}
        with rates():
            one = estimates.predict_plan(2, ["x" * 200], {"punk": PUNK})["predicted_cost"]
            two = estimates.predict_plan(2, ["x" * 200], {"punk": PUNK, "metal": METAL})["predicted_cost"]
            longer = estimates.predict_plan(2, ["x" * 200], {"punk": long_punk})["predicted_cost"]
        self.assertGreater(two, one)
        self.assertGreater(longer, one)

    def test_no_buckets_predicts_lastfm_only(self):
        for buckets in ({}, {"other": {"description": "x"}}):
            with self.subTest(buckets=buckets), rates():
                plan = estimates.predict_plan(4, [], buckets, unfetched=4, lastfm_calls=20)
            self.assertEqual(
                plan,
                {"albums": 4, "pending": 0, "cached": 0, "predicted_cost": 0.0, "predicted_minutes": 20 * 0.5 / 60, "lastfm_calls": 20},
            )

    def test_plan_is_json_serializable(self):
        import json

        plan = estimates.predict_plan(2, ["x"], {"punk": PUNK}, unfetched=1, lastfm_calls=3)
        self.assertEqual(json.loads(json.dumps(plan)), plan)


if __name__ == "__main__":
    unittest.main()
