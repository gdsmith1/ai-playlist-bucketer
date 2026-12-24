import contextlib
import io
import json
import os
import tempfile
import unittest
from unittest import mock

from bucketer import checkpoint, estimates

CLUSTERS = [
    {
        "seed": "stoner rock",
        "tags": ["stoner rock", "desert rock", "fuzz"],
        "examples": [{"artist": "Kyuss", "album": "Blues", "songs": 3}, {"artist": "Sleep", "album": "Dopesmoker", "songs": 1}],
        "albums": 4,
        "songs": 9,
    },
    {"seed": "Post-Punk!", "tags": ["post-punk"], "examples": [], "albums": 2, "songs": 3},
]


class SuggestTest(unittest.TestCase):
    def test_keys_and_fixed_template_descriptions(self):
        suggested = checkpoint.suggest_buckets(CLUSTERS)
        self.assertEqual(list(suggested), ["stoner_rock", "post_punk"])
        self.assertEqual(
            suggested["stoner_rock"]["description"], "Albums tagged stoner rock, desert rock, fuzz, in the vein of Kyuss, Sleep."
        )
        self.assertEqual(suggested["post_punk"]["description"], "Albums tagged post-punk.")

    def test_keys_never_collide_or_use_the_fallback_name(self):
        clusters = [
            {"seed": "other", "tags": ["other"], "albums": 1, "songs": 1},
            {"seed": "Punk", "tags": ["a"], "albums": 1, "songs": 1},
            {"seed": "punk", "tags": ["b"], "albums": 1, "songs": 1},
        ]
        self.assertEqual(list(checkpoint.suggest_buckets(clusters)), ["other_genre", "punk", "punk_2"])


class ChooseTest(unittest.TestCase):
    def setUp(self):
        self.suggested = checkpoint.suggest_buckets(CLUSTERS)

    def test_select_all_and_list(self):
        self.assertEqual(list(checkpoint.choose_buckets(self.suggested, "all")), ["stoner_rock", "post_punk"])
        chosen = checkpoint.choose_buckets(self.suggested, "post_punk")
        self.assertEqual(chosen, {"post_punk": {"description": "Albums tagged post-punk.", "source": "recommended"}})

    def test_unknown_name_exits(self):
        with self.assertRaisesRegex(SystemExit, "unknown bucket"):
            checkpoint.choose_buckets(self.suggested, "nope")

    def test_no_terminal_and_no_select_exits(self):
        with (
            mock.patch.object(checkpoint, "interactive", return_value=False),
            mock.patch.object(checkpoint, "ask_checkbox") as ask,
            self.assertRaisesRegex(SystemExit, "--select"),
        ):
            checkpoint.choose_buckets(self.suggested, None)
        ask.assert_not_called()

    def test_prompt_choice_is_used(self):
        with (
            mock.patch.object(checkpoint, "interactive", return_value=True),
            mock.patch.object(checkpoint, "ask_checkbox", return_value=["stoner_rock"]) as ask,
            mock.patch.object(checkpoint, "ask_text", return_value=""),
        ):
            chosen = checkpoint.choose_buckets(self.suggested, None)
        self.assertEqual(list(chosen), ["stoner_rock"])
        self.assertIn("4 albums, 9 songs", ask.call_args.args[1][0][0])

    def test_ctrl_c_and_empty_selection_exit(self):
        for answer in (None, []):
            with (
                mock.patch.object(checkpoint, "interactive", return_value=True),
                mock.patch.object(checkpoint, "ask_checkbox", return_value=answer),
                mock.patch.object(checkpoint, "ask_text", return_value=""),
                self.assertRaisesRegex(SystemExit, "Nothing was sent to the model"),
            ):
                checkpoint.choose_buckets(self.suggested, None)

    def test_no_suggestions_exits(self):
        with self.assertRaisesRegex(SystemExit, "No buckets selected"):
            checkpoint.choose_buckets({}, "all")

    def test_allow_empty_returns_nothing_without_asking(self):
        with mock.patch.object(checkpoint, "interactive", return_value=True), mock.patch.object(checkpoint, "ask_text") as ask:
            self.assertEqual(checkpoint.choose_buckets(self.suggested, "none", allow_empty=True), {})
        ask.assert_not_called()

    def test_skip_entry_ignores_ticks_and_uses_custom_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "b.json")
            with open(path, "w") as f:
                json.dump({"mine": {"description": "My bucket", "tags": ["x"]}}, f)
            with (
                mock.patch.object(checkpoint, "interactive", return_value=True),
                mock.patch.object(checkpoint, "ask_checkbox", return_value=["stoner_rock", checkpoint.SKIP_VALUE]) as ask,
                mock.patch.object(checkpoint, "ask_text", return_value=path) as text,
            ):
                chosen = checkpoint.choose_buckets(self.suggested, None)
        self.assertEqual(chosen, {"mine": {"description": "My bucket", "source": "custom"}})
        self.assertEqual(ask.call_args.args[1][-1], (checkpoint.SKIP_TITLE, checkpoint.SKIP_VALUE))
        self.assertIn("buckets.json", text.call_args.args[0])

    def test_select_none_with_buckets_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "b.json")
            with open(path, "w") as f:
                json.dump({"mine": {"description": "d"}}, f)
            chosen = checkpoint.choose_buckets(self.suggested, "none", path)
            merged = checkpoint.choose_buckets(self.suggested, "post_punk", path)
        self.assertEqual(list(chosen), ["mine"])
        self.assertEqual({k: v["source"] for k, v in merged.items()}, {"post_punk": "recommended", "mine": "custom"})

    def test_select_none_alone_exits(self):
        with self.assertRaisesRegex(SystemExit, "No buckets selected"):
            checkpoint.choose_buckets(self.suggested, "none")

    def test_collision_names_key(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "b.json")
            with open(path, "w") as f:
                json.dump({"post_punk": {"description": "d"}}, f)
            with self.assertRaisesRegex(SystemExit, "'post_punk' collides"):
                checkpoint.choose_buckets(self.suggested, "post_punk", path)
            self.assertEqual(list(checkpoint.choose_buckets(self.suggested, "stoner_rock", path)), ["stoner_rock", "post_punk"])

    def test_write_recommended(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = checkpoint.write_recommended(tmp, self.suggested)
            with open(path) as f:
                self.assertEqual(json.load(f), self.suggested)
            self.assertEqual(os.path.basename(path), "recommended_buckets.json")

    def test_write_selected(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = checkpoint.write_selected(tmp, {"a": {"description": "d"}})
            self.assertEqual(os.path.basename(path), "selected_buckets.json")
            with open(path) as f:
                self.assertEqual(json.load(f), {"a": {"description": "d"}})


class CustomFileTest(unittest.TestCase):
    def load(self, content, taken=()):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "b.json")
            with open(path, "w") as f:
                f.write(content)
            return checkpoint.load_custom(path, set(taken))

    def test_valid(self):
        self.assertEqual(self.load('{"a": {"description": " d ", "tags": []}}'), {"a": {"description": "d"}})

    def test_errors(self):
        cases = [
            ("not json", "not valid JSON"),
            ("[]", "JSON object"),
            ('{"other": {"description": "d"}}', "reserved"),
            ('{"a": {"description": " "}}', "non-empty"),
            ('{"a": "x"}', "non-empty"),
            ('{"a": {"description": "d"}}', "collides"),
        ]
        for content, message in cases:
            with self.subTest(content=content), self.assertRaisesRegex(SystemExit, message):
                self.load(content, taken=["a"] if message == "collides" else ())

    def test_missing_file_prints_copy_hint(self):
        with self.assertRaisesRegex(
            SystemExit, r"not found: nope.json\ncp?|not found: nope.json\nto customize: cp runs/x/recommended_buckets.json buckets.json"
        ):
            checkpoint.load_custom("nope.json", set(), "runs/x")


SPEND_BUCKETS = {"punk": {"description": "Fast punk."}, "doom": {"description": "Slow."}}


class ConfirmSpendTest(unittest.TestCase):
    def run_confirm(self, texts, cached=(), **kw):
        pending = estimates.pending_texts(texts, lambda t: t in cached)
        plan = estimates.predict_plan(len(texts), pending, SPEND_BUCKETS)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            checkpoint.confirm_spend(plan, pending, 2, **kw)
        return out.getvalue()

    def test_counts_uncached_albums_and_shows_sample_before_asking(self):
        with (
            mock.patch.object(checkpoint, "interactive", return_value=True),
            mock.patch.object(checkpoint, "ask_confirm", return_value=True) as ask,
        ):
            out = self.run_confirm(["a", "b\nline2", "c"], cached={"a"})
        self.assertIn("2 call(s) needed for 3 album(s) (1 cached), each asking 2 bucket question(s)", out)
        self.assertIn("sample input: b\n", out)
        self.assertNotIn("sample input: a", out)
        ask.assert_called_once()

    def test_shows_predicted_cost_and_minutes_before_asking(self):
        plan = estimates.predict_plan(3, ["b", "c"], SPEND_BUCKETS)
        with (
            mock.patch.object(checkpoint, "interactive", return_value=True),
            mock.patch.object(checkpoint, "ask_confirm", return_value=True),
        ):
            out = self.run_confirm(["a", "b", "c"], cached={"a"})
        self.assertIn(f"predicted cost: ${plan['predicted_cost']:.4f}, predicted duration: about {plan['predicted_minutes']:.1f} min", out)
        self.assertLess(out.index("predicted cost"), out.index("sample input"))

    def test_format_plan_mentions_lastfm_calls_only_when_needed(self):
        plan = {"predicted_cost": 0.01234, "predicted_minutes": 2.04, "lastfm_calls": 0}
        self.assertEqual(checkpoint.format_plan(plan), "predicted cost: $0.0123, predicted duration: about 2.0 min")
        self.assertIn("incl. 7 Last.fm call(s)", checkpoint.format_plan({**plan, "lastfm_calls": 7}))

    def test_declined_or_cancelled_exits(self):
        for answer in (False, None):
            with (
                mock.patch.object(checkpoint, "interactive", return_value=True),
                mock.patch.object(checkpoint, "ask_confirm", return_value=answer),
                self.assertRaisesRegex(SystemExit, "Nothing was sent to the model"),
            ):
                self.run_confirm(["a"])

    def test_no_terminal_needs_yes(self):
        with mock.patch.object(checkpoint, "interactive", return_value=False), mock.patch.object(checkpoint, "ask_confirm") as ask:
            with self.assertRaisesRegex(SystemExit, "--yes"):
                self.run_confirm(["a"])
            self.run_confirm(["a"], yes=True)
        ask.assert_not_called()

    def test_nothing_to_send_needs_no_confirmation(self):
        with mock.patch.object(checkpoint, "ask_confirm") as ask:
            out = self.run_confirm(["a"], cached={"a"})
        self.assertIn("0 call(s) needed", out)
        ask.assert_not_called()

    def test_sample_is_limited(self):
        out = self.run_confirm(["a", "b", "c", "d", "e"], yes=True)
        self.assertEqual(out.count("sample input"), checkpoint.SAMPLE_TEXTS)


PLAN = {"albums": 3, "pending": 2, "cached": 1, "predicted_cost": 0.0123, "predicted_minutes": 1 / 3, "lastfm_calls": 40}


class CheckCapsTest(unittest.TestCase):
    def test_each_cap_under_equal_and_over(self):
        for flag, (key, unit) in checkpoint.CAPS.items():
            value = PLAN[key]
            with self.subTest(flag=flag):
                checkpoint.check_caps(PLAN, {flag: value * 2}, "-")  # under
                checkpoint.check_caps(PLAN, {flag: value}, "-")  # equal passes
                with self.assertRaises(SystemExit) as over:
                    checkpoint.check_caps(PLAN, {flag: value / 2}, "Nothing was sent.")
                self.assertEqual(str(over.exception), f"{flag}: predicted {value} {unit}, over the limit of {value / 2}. Nothing was sent.")

    def test_no_limits_means_no_cap(self):
        checkpoint.check_caps(PLAN, {flag: None for flag in checkpoint.CAPS}, "-")
        checkpoint.check_caps(PLAN, {}, "-")

    def test_zero_limit_passes_only_a_zero_prediction(self):
        checkpoint.check_caps({**PLAN, "pending": 0}, {"--max-jev-calls": 0}, "-")
        with self.assertRaisesRegex(SystemExit, "--max-jev-calls: predicted 2 model call"):
            checkpoint.check_caps(PLAN, {"--max-jev-calls": 0}, "-")


if __name__ == "__main__":
    unittest.main()
