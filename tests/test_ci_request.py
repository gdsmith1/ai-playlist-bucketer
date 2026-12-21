import json
import os
import re
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from bucketer import ci_request, ci_ttl
from bucketer.ci_request import MAX_DASHBOARDS, MAX_LASTFM_CALLS, MAX_MINUTES, decide, fenced, live_dashboards, render_comment

WORKFLOW = Path(__file__).resolve().parent.parent / ".github" / "workflows" / "dry-run-request.yml"
SITE = "https://gdsmith1.github.io/jev-playlist-bucketer/"


def plan(calls: int = 90, minutes: float = 0.75, albums: int = 2) -> dict:
    return {"albums": albums, "pending": 0, "cached": 0, "predicted_cost": 0.0, "predicted_minutes": minutes, "lastfm_calls": calls}


def run_blocks(text: str) -> list[str]:
    """The shell of every `run:` step (inline or block scalar); PyYAML isn't a dependency, so blocks are cut by indentation."""
    lines = text.splitlines()
    blocks = []
    for i, line in enumerate(lines):
        match = re.match(r"^(\s*)(?:- )?run: ?(.*)$", line)
        if not match:
            continue
        if match.group(2) not in ("|", ">", "|-", ">-"):
            blocks.append(match.group(2))
            continue
        indent, body = len(match.group(1)), []
        for following in lines[i + 1 :]:
            if following.strip() and len(following) - len(following.lstrip()) <= indent:
                break
            body.append(following)
        blocks.append("\n".join(body))
    return blocks


class DecideTest(unittest.TestCase):
    def test_accepts_within_the_caps(self):
        accepted, message = decide(plan(calls=MAX_LASTFM_CALLS, minutes=MAX_MINUTES), MAX_DASHBOARDS - 1)
        self.assertTrue(accepted)
        self.assertIn("waiting for the owner's approval", message)
        self.assertIn("8,000 Last.fm calls", message)
        self.assertIn("about 240 minutes", message)

    def test_short_runs_read_naturally(self):
        self.assertIn("less than a minute", decide(plan(minutes=0.75), 0)[1])
        self.assertIn("about 1 minute.", decide(plan(minutes=1.2), 0)[1])

    def test_refuses_over_the_lastfm_call_cap(self):
        accepted, message = decide(plan(calls=MAX_LASTFM_CALLS + 1), 0)
        self.assertFalse(accepted)
        self.assertIn("8,001 Last.fm calls", message)
        self.assertIn("closed", message)

    def test_refuses_over_the_duration_cap(self):
        accepted, message = decide(plan(minutes=MAX_MINUTES + 0.5), 0)
        self.assertFalse(accepted)
        self.assertIn("over the limit of 240 minutes", message)

    def test_refuses_when_the_dashboards_are_full(self):
        accepted, message = decide(plan(), MAX_DASHBOARDS)
        self.assertFalse(accepted)
        self.assertIn("10 dashboards are already online", message)


class LiveDashboardsTest(unittest.TestCase):
    def test_counts_only_dry_run_branches(self):
        refs = [
            "refs/heads/request/1",
            "refs/heads/request/12",
            "refs/heads/request/12-run1",
            "refs/heads/request/12-run2",
            "refs/heads/request/probe",
            "refs/heads/request/0",
            "",
        ]
        self.assertEqual(live_dashboards(refs), 2)


class CommentTest(unittest.TestCase):
    def test_fence_outlasts_backticks_inside(self):
        self.assertEqual(fenced('{"a": 1}', "json"), '```json\n{"a": 1}\n```')
        block = fenced('{"d": "`````x"}', "json")
        self.assertTrue(block.startswith("``````json\n"))
        self.assertTrue(block.endswith("\n``````"))

    def test_comment_has_url_buckets_syntax_and_summary(self):
        recommended = json.dumps({"shoegaze": {"description": "Albums tagged shoegaze."}}, indent=2)
        comment = render_comment(12, SITE, recommended, "## Dry run: 3 songs, 2 albums\n")
        self.assertIn("https://gdsmith1.github.io/jev-playlist-bucketer/request/12/dashboard.html", comment)
        self.assertIn(f"```json\n{recommended}\n```", comment)
        self.assertIn("`/run recommended a,b`", comment)
        self.assertTrue(comment.endswith("## Dry run: 3 songs, 2 albums\n"))

    def test_site_url_without_trailing_slash(self):
        comment = render_comment(3, SITE.rstrip("/"), "{}", "")
        self.assertIn("/jev-playlist-bucketer/request/3/dashboard.html", comment)

    def test_long_bucket_lists_are_linked_instead(self):
        recommended = json.dumps({f"b{i}": {"description": "x" * 100} for i in range(1000)})
        comment = render_comment(12, SITE, recommended, "summary\n")
        self.assertLess(len(comment), ci_request.MAX_COMMENT)
        self.assertIn("/request/12/recommended_buckets.json", comment)
        self.assertNotIn('"b0"', comment)

    def test_refuses_odd_site_urls(self):
        for url in ("http://example.com/", "https://example.com/a b", "https://example.com/?q=1", "javascript:alert(1)"):
            with self.assertRaises(SystemExit):
                render_comment(1, url, "{}", "")


class CommandTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.path = Path(self.dir.name)
        self.output = self.path / "github_output"
        patcher = mock.patch.dict(os.environ, {"GITHUB_OUTPUT": str(self.output)})
        patcher.start()
        self.addCleanup(patcher.stop)

    def check(self, data: dict, refs: list[str]) -> tuple[str, str]:
        (self.path / "plan.json").write_text(json.dumps(data))
        (self.path / "refs.txt").write_text("\n".join(refs) + ("\n" if refs else ""))
        message = self.path / "message.md"
        ci_request.main(["check", "--plan", str(self.path / "plan.json"), "--refs", str(self.path / "refs.txt"), "--message", str(message)])
        return self.output.read_text(), message.read_text()

    def test_check_accepts(self):
        output, message = self.check(plan(), ["refs/heads/request/4"])
        self.assertEqual(output, "accepted=true\n")
        self.assertIn("waiting for the owner's approval", message)

    def test_check_refuses_with_ten_dashboards(self):
        output, message = self.check(plan(), [f"refs/heads/request/{n}" for n in range(1, 11)])
        self.assertEqual(output, "accepted=false\n")
        self.assertIn("dashboards", message)

    def test_check_with_no_request_branches(self):
        output, _ = self.check(plan(), [])
        self.assertEqual(output, "accepted=true\n")

    def test_comment_reads_the_run_folder(self):
        run = self.path / "out"
        run.mkdir()
        (run / "recommended_buckets.json").write_text('{"dream_pop": {"description": "Albums tagged dream pop."}}')
        (run / "summary.md").write_text("## Dry run: 1 songs, 1 albums\n")
        out = self.path / "comment.md"
        ci_request.main(["comment", "--run-dir", str(run), "--issue", "7", "--site-url", SITE, "--output", str(out)])
        text = out.read_text()
        self.assertIn("/request/7/dashboard.html", text)
        self.assertIn("dream_pop", text)

    def test_comment_refuses_a_bad_issue_number(self):
        for bad in ("0", "-1", "7; rm -rf /", "1e3"):
            with self.assertRaises(SystemExit):
                ci_request.main(["comment", "--run-dir", ".", "--issue", bad, "--site-url", SITE, "--output", "x"])


class WorkflowTest(unittest.TestCase):
    """dry-run-request.yml stays in step with the module and with the injection rules."""

    def setUp(self):
        self.text = WORKFLOW.read_text(encoding="utf-8")

    def test_dry_run_passes_the_same_caps(self):
        self.assertIn(f"--max-lastfm-calls {MAX_LASTFM_CALLS} --max-minutes {MAX_MINUTES}", self.text)

    def test_run_name_matches_ttl(self):
        template = re.search(r"format\('([^']*)', github\.event\.issue\.number\)", self.text).group(1)
        match = ci_ttl.RUN_TITLE.match(template.format(42))
        self.assertIsNotNone(match)
        self.assertEqual(match.group(1), "42")

    def test_no_expressions_inside_run(self):
        blocks = run_blocks(self.text)
        self.assertGreater(len(blocks), 5)
        for block in blocks:
            self.assertNotIn("${{", block)

    def test_issue_text_only_reaches_ci_inputs_through_env(self):
        self.assertEqual(re.findall(r"github\.event\.issue\.(\w+)", self.text).count("body"), 1)
        self.assertIn("ISSUE_BODY: ${{ github.event.issue.body }}", self.text)
        for field in ("title", "user"):
            self.assertNotIn(f"github.event.issue.{field}", self.text)
        self.assertNotIn("github.event.comment", self.text)

    def test_default_token_is_read_only(self):
        self.assertRegex(self.text, r"(?m)^permissions: \{\}$")


if __name__ == "__main__":
    unittest.main()
