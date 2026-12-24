import os
import re
import tempfile
import unittest

from bucketer.estimates import JEV_USD_PER_MTOK_INPUT
from bucketer.summary import MAX_LISTED, RunFacts, code, exit_reason, render_summary, write_summary

PLAN = {"albums": 2, "pending": 2, "cached": 0, "predicted_cost": 0.0123, "predicted_minutes": 4.25, "lastfm_calls": 4}
COVERAGE = {"albums": 2, "album": 1, "artist": 2, "any": 2, "none": 0}
NASTY = [
    "Kyuss | Sleep",
    "@gdsmith1 and @github/security",
    "`Wretch` ``x``",
    "<b>bold</b> <!-- c --> &amp;",
    "#1 gh-1 https://github.com/o/r/issues/1",
    "*a* _b_ ~~c~~ $x$ [l](http://e.com) :smile:",
    "line\nbreak\r\n- # heading",
]


def strip_code_spans(line: str) -> str:
    """The line with every inline code span removed (fences of equal length, as CommonMark matches them)."""
    return re.sub(r"(?<!`)(`+)(?!`).*?(?<!`)\1(?!`)", "", line)


class CodeTest(unittest.TestCase):
    def test_plain_text_is_one_code_span(self):
        self.assertEqual(code("Kyuss - Wretch"), "`Kyuss - Wretch`")

    def test_specials_stay_inside_the_span(self):
        for text in ("a | b", "@gdsmith1", "<b>x</b>", "#12", "$x$", "&amp;", "*a* _b_"):
            with self.subTest(text=text):
                self.assertEqual(code(text), f"`{text}`")

    def test_backticks_get_a_longer_fence(self):
        self.assertEqual(code("a`b"), "``a`b``")
        self.assertEqual(code("a``b`c"), "```a``b`c```")

    def test_backtick_at_an_edge_is_padded(self):
        self.assertEqual(code("`x`"), "`` `x` ``")
        self.assertEqual(code("x`"), "`` x` ``")

    def test_whitespace_collapsed_and_invisible_characters_dropped(self):
        self.assertEqual(code("a\nb\r\n\tc  d"), "`a b c d`")
        self.assertEqual(code("a\u200b\u202eb\x00c\x1b"), "`abc`")

    def test_long_text_is_cut(self):
        self.assertEqual(code("x" * 100, limit=10), "`" + "x" * 9 + "…`")

    def test_blank(self):
        self.assertEqual(code(" \n "), "(blank)")


def facts(**overrides) -> RunFacts:
    base = {
        "mode": "real run",
        "songs": 3,
        "albums": 2,
        "coverage": COVERAGE,
        "lastfm_stats": {"calls": 4, "cache_hits": 10, "errors": 1},
        "elapsed": 90,
        "recommended": 3,
        "buckets": {"stoner_rock": {}, "doom": {}},
        "plan": PLAN,
        "threshold": 0.8,
        "bucket_songs": {"stoner_rock": 2, "doom": 0, "other": 1},
        "jev_usage": {"call_count": 2, "input_tokens": 1000, "output_tokens": 5},
    }
    return RunFacts(**{**base, **overrides})


class RenderSummaryTest(unittest.TestCase):
    def test_real_run(self):
        spent = f"${1000 / 1_000_000 * JEV_USD_PER_MTOK_INPUT:.4f}"
        self.assertEqual(
            render_summary(facts()),
            "## Real run: 3 songs, 2 albums\n"
            "\n"
            "- Last.fm tags found for 2 of 2 albums (album tags for 1, artist tags for 2, none for 0)\n"
            "- Last.fm: 4 calls, 10 answered from the cache, 1 failed\n"
            "- Took 90 seconds\n"
            "- Recommended buckets: 3 (in `recommended_buckets.json`)\n"
            "- Selected buckets (2): `stoner_rock`, `doom`\n"
            "\n"
            "### Prediction\n"
            "\n"
            "|  | Predicted | Actual |\n"
            "|---|---:|---:|\n"
            "| Model calls | 2 (0 cached) | 2 |\n"
            "| Model input tokens |  | 1000 |\n"
            f"| Model cost | $0.0123 | {spent} |\n"
            "| Last.fm calls | 4 | 4 |\n"
            "| Minutes | 4.2 | 1.5 |\n"
            "\n"
            "### Songs per bucket\n"
            "\n"
            "A song is in every bucket its album scored at least 0.8 for, and in `other` if it fits none.\n"
            "\n"
            "- `stoner_rock`: 2\n"
            "- `doom`: 0\n"
            "- `other`: 1\n",
        )

    def test_plan_has_no_actual_column_and_no_buckets_section(self):
        text = render_summary(facts(mode="plan", bucket_songs=None, jev_usage=None))
        self.assertTrue(text.startswith("## Plan: 3 songs, 2 albums\n"))
        self.assertIn("|  | Predicted |\n|---|---:|\n| Model calls | 2 (0 cached) |\n| Model cost | $0.0123 |\n", text)
        self.assertNotIn("Actual", text)
        self.assertNotIn("Songs per bucket", text)

    def test_plan_before_any_buckets_predicts_lastfm_only(self):
        plan = {**PLAN, "pending": 0, "predicted_cost": 0.0}
        text = render_summary(facts(mode="plan", buckets={}, plan=plan, bucket_songs=None, jev_usage=None))
        self.assertIn("| Last.fm calls | 4 |\n| Minutes | 4.2 |\n", text)
        self.assertNotIn("Model", text)
        self.assertNotIn("Selected buckets", text)

    def test_dry_run_without_prediction(self):
        text = render_summary(facts(mode="dry run", buckets={}, plan=None, bucket_songs=None, jev_usage=None))
        self.assertTrue(text.startswith("## Dry run: 3 songs, 2 albums\n"))
        self.assertIn("- Recommended buckets: 3", text)
        self.assertNotIn("###", text)

    def test_dry_run_with_lastfm_prediction(self):
        plan = {**PLAN, "pending": 0, "predicted_cost": 0.0}
        text = render_summary(facts(mode="dry run", buckets={}, plan=plan, bucket_songs=None, jev_usage=None))
        self.assertIn("|  | Predicted | Actual |\n|---|---:|---:|\n| Last.fm calls | 4 | 4 |\n| Minutes | 4.2 | 1.5 |\n", text)

    def test_real_run_without_lastfm_prediction(self):
        text = render_summary(facts(lastfm_predicted=False))
        self.assertIn("| Last.fm calls | not predicted | 4 |\n| Minutes | 4.2 (model only) | 1.5 |\n", text)

    def test_stopped_early(self):
        text = render_summary(facts(stopped="Not confirmed. Nothing was sent to the model.", bucket_songs=None))
        self.assertIn("\n**Stopped early:** `Not confirmed. Nothing was sent to the model.`\n", text)
        self.assertNotIn("Songs per bucket", text)

    def test_long_runs_report_minutes(self):
        self.assertIn("- Took 119 seconds\n", render_summary(facts(elapsed=119)))
        self.assertIn("- Took 90 minutes\n", render_summary(facts(elapsed=5400)))

    def test_stopped_before_anything_is_known(self):
        text = render_summary(RunFacts(mode="dry run", songs=3, albums=2, stopped="Last.fm rejected LASTFM_API_KEY"))
        self.assertEqual(
            text,
            "## Dry run: 3 songs, 2 albums\n\n**Stopped early:** `Last.fm rejected LASTFM_API_KEY`\n\n"
            "- Last.fm: 0 calls, 0 answered from the cache, 0 failed\n- Took 0 seconds\n",
        )

    def test_long_lists_are_cut(self):
        untagged = [(f"Artist {i}", f"Album {i}") for i in range(MAX_LISTED + 2)]
        buckets = {f"b{i}": {} for i in range(MAX_LISTED + 3)}
        text = render_summary(facts(untagged=untagged, buckets=buckets, bucket_songs=None))
        self.assertIn(f"### Albums with no Last.fm tags ({MAX_LISTED + 2})\n\n- `Artist 0 - Album 0`\n", text)
        self.assertTrue(text.endswith(f"- `Artist {MAX_LISTED - 1} - Album {MAX_LISTED - 1}`\n- and 2 more\n"))
        self.assertIn(f"- Selected buckets ({MAX_LISTED + 3}): `b0`, ", text)
        self.assertIn(f"`b{MAX_LISTED - 1}` and 3 more\n", text)

    def test_playlist_text_only_ever_appears_inside_code_spans(self):
        untagged = [(name, name) for name in NASTY]
        buckets = {name: {} for name in NASTY}
        text = render_summary(
            facts(untagged=untagged, buckets=buckets, bucket_songs={**dict.fromkeys(NASTY, 1), "other": 0}, stopped=" / ".join(NASTY))
        )
        lines = text.splitlines()
        for line in lines:
            outside = strip_code_spans(line).replace("**Stopped early:**", "")
            table_row, heading = line.startswith("|"), line.startswith("#")
            for char in "@<>&*_~[`\\" + ("" if heading else "#") + ("" if table_row else "$"):
                with self.subTest(line=line, char=char):
                    self.assertNotIn(char, outside)
            if table_row:  # tables only hold numbers and fixed labels
                self.assertEqual((outside, line.count("|")), (line, 4))
        # Each name stays on one line, so nothing can start a heading, list item or table row of its own.
        headings = ["Real run: 3 songs, 2 albums", "Prediction", "Songs per bucket"]
        self.assertEqual([line.lstrip("# ") for line in lines if line.startswith("#")], [*headings, "Albums with no Last.fm tags (7)"])
        self.assertIn("- `line break - # heading - line break - # heading`\n", text)
        self.assertIn("- ``` `Wretch` ``x`` - `Wretch` ``x`` ```\n", text)
        self.assertIn("- `Kyuss | Sleep`: 1\n", text)


class ExitReasonTest(unittest.TestCase):
    def test_reasons(self):
        self.assertEqual(exit_reason(SystemExit("No buckets selected.")), "No buckets selected.")
        self.assertEqual(exit_reason(SystemExit(2)), "exit code 2")
        self.assertEqual(exit_reason(KeyboardInterrupt()), "Interrupted.")
        self.assertEqual(exit_reason(RuntimeError("secret @someone")), "Unexpected error (RuntimeError).")


class WriteSummaryTest(unittest.TestCase):
    def test_writes_summary_md_as_utf8(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = write_summary(tmp, facts(untagged=[("Sigur Rós", "( )")]))
            self.assertEqual(path, os.path.join(tmp, "summary.md"))
            with open(path, encoding="utf-8") as f:
                self.assertIn("- `Sigur Rós - ( )`\n", f.read())


if __name__ == "__main__":
    unittest.main()
