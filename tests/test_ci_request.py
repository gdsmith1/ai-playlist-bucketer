import json
import os
import re
import tempfile
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest import mock

from bucketer import ci_inputs, ci_request, ci_ttl
from bucketer.ci_request import (
    EXPIRED_AFTER,
    MAX_COST,
    MAX_DASHBOARDS,
    MAX_LASTFM_CALLS,
    MAX_MINUTES,
    MAX_REAL_RUNS,
    decide,
    decide_limits,
    decide_plan,
    dry_run_id,
    fenced,
    live_dashboards,
    next_run_index,
    outcome,
    parse_bypass,
    playlist_kept,
    preflight,
    render_comment,
    render_outcome,
    render_run_comment,
    requester_issues,
    usd,
)

WORKFLOWS = Path(__file__).resolve().parent.parent / ".github" / "workflows"
WORKFLOW = WORKFLOWS / "dry-run-request.yml"
RUN_WORKFLOW = WORKFLOWS / "run-command.yml"
BYPASS = WORKFLOWS / "run-limit-bypass.txt"
OWNER_ID = 123333011  # gh api users/gdsmith1 --jq .id
RUNS_URL = "https://github.com/gdsmith1/jev-playlist-bucketer/actions/runs/"
SITE = "https://gdsmith1.github.io/jev-playlist-bucketer/"


def plan(calls: int = 90, minutes: float = 0.75, albums: int = 2, pending: int = 0, cost: float = 0.0) -> dict:
    return {"albums": albums, "pending": pending, "cached": 0, "predicted_cost": cost, "predicted_minutes": minutes, "lastfm_calls": calls}


def refs(*names: str) -> list[str]:
    return [f"refs/heads/request/{name}" for name in names]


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


def not_run_job(test: unittest.TestCase, text: str, kind: str, result: str) -> None:
    """The `not-run` job: last in the file, no secrets or environment, the listed permissions, `ci_request outcome`."""
    body = text[text.index("\n  not-run:\n") :]
    test.assertEqual(re.findall(r"(?m)^  [\w-]+:$", body), ["  not-run:"])
    test.assertNotIn("secrets.", body)
    test.assertNotIn("environment:", body)
    test.assertIn(
        "    permissions:\n      # actions/checkout, for bucketer/ci_request.py.\n      contents: read\n      issues: write\n", body
    )
    test.assertIn("      actions: read\n    cache-mode: none\n", body)
    test.assertIn(f"RESULT: ${{{{ {result} }}}}", body)
    test.assertIn(f"python -m bucketer.ci_request outcome --kind {kind} ", body)
    test.assertIn('/approvals" --jq', body)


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
        self.assertIn("the limit is 240 minutes", message)

    def test_refuses_when_the_dashboards_are_full(self):
        accepted, message = decide(plan(), MAX_DASHBOARDS)
        self.assertFalse(accepted)
        self.assertIn("already 10 dashboards online", message)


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
    def test_run_instructions_state_the_cli_threshold(self):
        from bucketer.cli import build_parser

        self.assertIn(f"({build_parser().get_default('threshold')})", ci_request.RUN_COMMANDS)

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

    def test_requester_text_names_the_model_and_needs_no_readme(self):
        # Requesters see these strings in bot comments; they call jev "the model" and must make sense on their own.
        texts = [
            value for module in (ci_request, ci_inputs) for name, value in vars(module).items() if name.isupper() and isinstance(value, str)
        ]
        texts += [text for kind in ci_request.OUTCOMES.values() for text in kind.values()] + list(ci_request.STOPPED.values())
        for text in texts:
            with self.subTest(text=text[:40]):
                self.assertNotIn("jev", text)
                self.assertNotIn("README", text)
        self.assertIn(f"${MAX_COST:.2f}", ci_request.RUN_COMMANDS)
        self.assertIn(f"{MAX_MINUTES // 60} hours", ci_request.RUN_COMMANDS)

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


class PurgeWorkflowTest(unittest.TestCase):
    """purge-requests.yml: owner only, explicit confirmation, no input or secret in a shell command."""

    def setUp(self):
        self.text = (WORKFLOWS / "purge-requests.yml").read_text(encoding="utf-8")

    def test_only_the_owner_after_typing_the_confirmation(self):
        self.assertIn("github.actor == github.repository_owner && inputs.confirm == 'delete all requests'", self.text)
        self.assertEqual(self.text.count("inputs.confirm"), 1)
        self.assertIn("workflow_dispatch:", self.text)
        for trigger in ("schedule:", "issues:", "issue_comment:", "pull_request"):
            self.assertNotIn(f"\n  {trigger}", self.text)

    def test_no_expressions_inside_run_and_no_secrets(self):
        blocks = run_blocks(self.text)
        self.assertGreater(len(blocks), 1)
        for block in blocks:
            self.assertNotIn("${{", block)
        self.assertNotIn("secrets.", self.text)
        self.assertRegex(self.text, r"(?m)^permissions: \{\}$")

    def test_same_concurrency_group_as_the_daily_cleanup(self):
        self.assertIn("group: ttl", self.text)
        self.assertIn("group: ttl", (WORKFLOWS / "ttl.yml").read_text(encoding="utf-8"))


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

    def test_not_run_comments_only_after_an_accepted_check(self):
        self.assertIn("if: always() && needs.check.outputs.accepted == 'true' && needs.dry-run.result != 'success'", self.text)
        not_run_job(self, self.text, "dry-run", "needs.dry-run.result")


class RunLimitsTest(unittest.TestCase):
    def test_first_run_gets_index_one(self):
        self.assertEqual(decide_limits(refs("12"), {12}, 12, "open"), (True, "", 1))

    def test_next_index_follows_the_highest_run_of_this_request(self):
        self.assertEqual(next_run_index(refs("12", "12-run1", "12-run3", "123-run7", "1-run9", "12-runx"), 12), 4)
        self.assertEqual(next_run_index([], 12), 1)
        self.assertEqual(decide_limits(refs("12", "12-run1", "12-run2"), {12}, 12, "open"), (True, "", 3))

    def test_refuses_a_closed_request(self):
        accepted, message, _ = decide_limits(refs("12"), set(), 12, "closed")
        self.assertFalse(accepted)
        self.assertIn("This request is closed", message)

    def test_refuses_before_the_dry_run_is_published(self):
        accepted, message, _ = decide_limits(refs("4", "12-run1"), {12}, 12, "open")
        self.assertFalse(accepted)
        self.assertIn("dry run for this request isn't finished yet", message)
        self.assertIn("post a new `/run` comment", message)

    def test_counts_real_runs_across_the_requesters_open_requests(self):
        branches = refs("12", "12-run1", "7", "7-run1", "7-run2", "9-run1", "9-run2", "5-run1")
        # 7 is another open request by the same requester; 9 is someone else's; 5 is closed, so neither counts.
        accepted, message, _ = decide_limits(branches, {12, 7}, 12, "open")
        self.assertFalse(accepted)
        self.assertIn(f"already have 3 runs across your open requests, and the limit is {MAX_REAL_RUNS}", message)
        self.assertEqual(decide_limits(branches, {12}, 12, "open"), (True, "", 2))

    def test_this_requests_runs_count_even_if_the_list_misses_it(self):
        accepted, _, _ = decide_limits(refs("12", "12-run1", "12-run2", "12-run3"), set(), 12, "open")
        self.assertFalse(accepted)

    def test_a_listed_requester_skips_only_the_real_run_count(self):
        branches = refs("12", "12-run1", "12-run2", "7", "7-run1")
        self.assertFalse(decide_limits(branches, {12, 7}, 12, "open")[0])
        self.assertEqual(decide_limits(branches, {12, 7}, 12, "open", bypass=True), (True, "", 3))
        full = refs("12", "12-run1", "12-run2", "12-run3", *[f"{n}" for n in range(20, 26)])
        accepted, message, _ = decide_limits(full, {12}, 12, "open", bypass=True)
        self.assertFalse(accepted)
        self.assertIn("already 10 dashboards online", message)
        self.assertFalse(decide_limits(refs("12"), {12}, 12, "closed", bypass=True)[0])
        self.assertFalse(decide_limits(refs("12", "12-run999"), {12}, 12, "open", bypass=True)[0])

    def test_refuses_with_ten_live_dashboards_dry_or_real(self):
        branches = refs("12", "12-run1", *[f"{n}" for n in range(20, 26)], "20-run1", "21-run1")
        self.assertEqual(len(branches), MAX_DASHBOARDS)
        accepted, message, _ = decide_limits(branches, {12}, 12, "open")
        self.assertFalse(accepted)
        self.assertIn("already 10 dashboards online", message)
        self.assertTrue(decide_limits(branches[:-1], {12}, 12, "open")[0])

    def test_requester_issues(self):
        rows = [
            {"number": 12, "author": 501, "pull_request": False},
            {"number": 7, "author": 501, "pull_request": False},
            {"number": 8, "author": 501, "pull_request": True},
            {"number": 9, "author": 77, "pull_request": False},
        ]
        self.assertEqual(requester_issues(rows, 501), {12, 7})
        for bad in ({"number": "12", "author": 501}, {"number": 12, "author": None}, {"number": 12}):
            with self.assertRaises(ValueError):
                requester_issues([bad], 501)


class BypassTest(unittest.TestCase):
    def test_parses_ids_and_ignores_comments_and_blank_lines(self):
        text = "# header\n\n  # indented comment\n501 # someone\n77\t#\tother-user\n501 # someone\n"
        self.assertEqual(parse_bypass(text), {501, 77})
        self.assertEqual(parse_bypass(""), set())

    def test_refuses_malformed_lines_without_echoing_them(self):
        for line in ("501", "501 #", "501 someone", "0 # zero", "-5 # neg", "5x # bad", "501 # some one", "501 # -dash", "@x # y"):
            with self.subTest(line=line), self.assertRaises(ValueError) as caught:
                parse_bypass(f"# ok\n{line}\n")
            self.assertEqual(str(caught.exception), "bypass file line 2 is not '<user id> # <login>'")

    def test_checked_in_file_lists_the_owner(self):
        self.assertIn(OWNER_ID, parse_bypass(BYPASS.read_text(encoding="utf-8")))


class RunSourceTest(unittest.TestCase):
    MESSAGE = f"request/12: dry run\n\nWorkflow run: {RUNS_URL}4242\n"

    def test_finds_the_dry_runs_workflow_run(self):
        self.assertEqual(dry_run_id(self.MESSAGE, RUNS_URL), 4242)

    def test_refuses_other_repositories_and_odd_messages(self):
        messages = (
            self.MESSAGE.replace("gdsmith1/jev-playlist-bucketer", "someone/else"),
            "request/12: dry run\n",
            self.MESSAGE + f"Workflow run: {RUNS_URL}1\n",
            self.MESSAGE.replace("4242", "4242x"),
            self.MESSAGE.replace("Workflow run: ", "Workflow run: x"),
        )
        for message in messages:
            with self.subTest(message=message), self.assertRaises(SystemExit):
                dry_run_id(message, RUNS_URL)
        with self.assertRaises(SystemExit):
            dry_run_id(self.MESSAGE, "https://github.com/gdsmith1/jev-playlist-bucketer/")

    def test_playlist_must_be_kept_by_that_run(self):
        rows = [{"id": 1, "expired": True, "run": 4242}, {"id": 2, "expired": False, "run": 99}]
        self.assertFalse(playlist_kept(rows, 4242))
        self.assertTrue(playlist_kept([*rows, {"id": 3, "expired": False, "run": 4242}], 4242))
        self.assertFalse(playlist_kept([], 4242))


class RunPlanTest(unittest.TestCase):
    SUMMARY = "## Plan: 3 songs, 2 albums\n\n- Selected buckets (1): `mine`\n"

    def test_accepts_and_says_it_waits(self):
        accepted, message = decide_plan(plan(calls=0, pending=2, cost=0.0012, minutes=0.03), 2, self.SUMMARY)
        self.assertTrue(accepted)
        self.assertIn("Run 2 needs about 2 model calls for 2 albums. It should cost about $0.0012", message)
        self.assertIn("less than a minute", message)
        self.assertIn("waiting for the owner's approval", message)
        self.assertTrue(message.endswith(self.SUMMARY))

    def test_the_cost_cap_is_inclusive(self):
        self.assertTrue(decide_plan(plan(calls=0, cost=MAX_COST, minutes=MAX_MINUTES), 1, "")[0])
        accepted, message = decide_plan(plan(calls=0, cost=1.234), 1, "")
        self.assertFalse(accepted)
        self.assertIn("cost about $1.23, and the limit is $1.00 per run", message)

    def test_refuses_over_the_duration_cap(self):
        accepted, message = decide_plan(plan(calls=0, minutes=MAX_MINUTES + 1), 1, "")
        self.assertFalse(accepted)
        self.assertIn("the limit is 240 minutes", message)

    def test_refuses_any_lastfm_call(self):
        accepted, message = decide_plan(plan(calls=1), 1, "")
        self.assertFalse(accepted)
        self.assertIn("Last.fm data has expired", message)
        self.assertIn("open a new request", message)

    def test_usd(self):
        self.assertEqual((usd(0.00012), usd(0.0099), usd(0.01), usd(1.0)), ("$0.0001", "$0.0099", "$0.01", "$1.00"))

    def test_preflight(self):
        approved = plan(calls=0, pending=2, cost=0.0012)
        self.assertEqual(preflight(approved, 2, 0.0012), "")
        self.assertEqual(preflight(plan(calls=0, pending=3, cost=0.0012), 2, 0.0012), "plan")
        self.assertEqual(preflight(plan(calls=0, pending=2, cost=0.0013), 2, 0.0012), "plan")
        self.assertEqual(preflight(plan(calls=0, pending=2, cost=0.0012, minutes=MAX_MINUTES + 1), 2, 0.0012), "plan")
        self.assertEqual(preflight(plan(calls=4, pending=2, cost=0.0012), 2, 0.0012), "lastfm")


class RunCommentTest(unittest.TestCase):
    def test_links_the_dashboard_and_bucket_csvs(self):
        files = ["dashboard.html", "summary.md", "selected_buckets.json", "post_rock.csv", "other.csv", "a b.csv", "X.csv", ".csv"]
        comment = render_run_comment(12, 2, SITE, files, "## Real run: 3 songs, 2 albums\n")
        self.assertIn("Run 2 is done", comment)
        self.assertIn("https://gdsmith1.github.io/jev-playlist-bucketer/request/12-run2/dashboard.html", comment)
        self.assertIn("- [other.csv](https://gdsmith1.github.io/jev-playlist-bucketer/request/12-run2/other.csv)\n", comment)
        self.assertIn("- [post_rock.csv](https://gdsmith1.github.io/jev-playlist-bucketer/request/12-run2/post_rock.csv)", comment)
        for name in ("a b.csv", "X.csv", "[.csv]"):
            self.assertNotIn(name, comment)
        self.assertLess(comment.index("other.csv"), comment.index("post_rock.csv"))
        self.assertTrue(comment.endswith("## Real run: 3 songs, 2 albums\n"))

    def test_no_csv(self):
        self.assertIn("No bucket has any songs.", render_run_comment(3, 1, SITE.rstrip("/"), ["dashboard.html"], ""))

    def test_refuses_odd_site_urls(self):
        with self.assertRaises(SystemExit):
            render_run_comment(1, 1, "http://example.com/", [], "")


NOW = datetime(2026, 12, 21, 12, 0, tzinfo=UTC)


def job(name: str = "dry-run", steps: int = 0, waited: timedelta = timedelta(minutes=5), completed: bool = True) -> dict:
    created = NOW - waited
    return {
        "name": name,
        "created_at": created.isoformat(),
        "completed_at": NOW.isoformat() if completed else None,
        "steps": steps,
    }


def review(state: str, environment: str = "lastfm") -> dict:
    return {"state": state, "environments": [environment]}


class OutcomeTest(unittest.TestCase):
    def decide(self, result="failure", state="open", approvals=(), jobs=None, kind="dry-run"):
        jobs = [job("check", steps=9), job()] if jobs is None else jobs
        return outcome(kind, result, state, list(approvals), jobs, NOW)

    def test_silent_on_success_skip_or_closed_request(self):
        self.assertEqual(self.decide(result="success"), "")
        self.assertEqual(self.decide(result="skipped"), "")
        self.assertEqual(self.decide(state="closed", approvals=[review("rejected")]), "")

    def test_declined(self):
        self.assertEqual(self.decide(approvals=[review("rejected")]), "declined")
        jobs = [job("plan", steps=12), job("real-run")]
        self.assertEqual(self.decide(kind="run", approvals=[review("rejected", "jev")], jobs=jobs), "declined")

    def test_a_rejection_of_another_environment_is_not_this_one(self):
        self.assertEqual(self.decide(approvals=[review("rejected", "jev")]), "failed")

    def test_a_job_that_started_failed_even_after_an_earlier_rejection(self):
        # A re-run attempt: the approvals keep the first attempt's rejection, but this attempt was approved and ran.
        jobs = [job(steps=6)]
        self.assertEqual(self.decide(approvals=[review("rejected"), review("approved")], jobs=jobs), "failed")
        self.assertEqual(self.decide(result="cancelled", jobs=jobs), "")

    def test_expired_after_waiting_about_thirty_days(self):
        for result in ("failure", "cancelled"):
            with self.subTest(result=result):
                self.assertEqual(self.decide(result=result, jobs=[job(waited=EXPIRED_AFTER)]), "expired")
        self.assertEqual(self.decide(jobs=[job(waited=EXPIRED_AFTER - timedelta(minutes=1))]), "failed")
        self.assertEqual(self.decide(jobs=[job(waited=EXPIRED_AFTER, completed=False)]), "expired")

    def test_a_rejection_wins_over_a_long_wait(self):
        self.assertEqual(self.decide(approvals=[review("rejected")], jobs=[job(waited=timedelta(days=30))]), "declined")

    def test_a_cancelled_wait_stays_silent(self):
        # ttl.yml cancels the waiting runs of a request it closes, possibly before the issue is closed.
        self.assertEqual(self.decide(result="cancelled", jobs=[job(waited=timedelta(days=7))]), "")

    def test_malformed_input_fails(self):
        for jobs in ([], [job(), job()], [job("real-run")], [{**job(), "steps": None}], [{**job(), "created_at": "2026-12-21"}]):
            with self.subTest(jobs=jobs), self.assertRaises((SystemExit, ValueError, TypeError)):
                self.decide(jobs=jobs)
        with self.assertRaises(TypeError):
            self.decide(approvals=[{"state": "rejected", "environments": "lastfm"}])
        with self.assertRaises(ValueError):
            self.decide(result="timed_out")

    def test_comments(self):
        url = RUNS_URL + "4242"
        self.assertIn("declined", render_outcome("dry-run", "declined", url))
        self.assertIn("expired", render_outcome("run", "expired", url))
        for kind in ("dry-run", "run"):
            self.assertIn(f"details: {url}\n", render_outcome(kind, "failed", url))
        self.assertIn("nothing was sent to the model", render_outcome("run", "declined", url))
        for bad in (RUNS_URL, RUNS_URL + "1/attempts/2", "http://github.com/a/b/actions/runs/1", url + ")"):
            with self.subTest(bad=bad), self.assertRaises(SystemExit):
                render_outcome("dry-run", "failed", bad)


class RunCommandTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.path = Path(self.dir.name)
        self.output = self.path / "github_output"
        patcher = mock.patch.dict(os.environ, {"GITHUB_OUTPUT": str(self.output)})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.message = self.path / "message.md"

    def outputs(self) -> dict[str, str]:
        return dict(line.split("=", 1) for line in self.output.read_text().splitlines())

    def limits(self, branches: list[str], rows: list[dict], state: str = "open", bypass: str = "") -> dict[str, str]:
        (self.path / "refs.txt").write_text("".join(f"{ref}\n" for ref in branches))
        (self.path / "open.jsonl").write_text("".join(json.dumps(row) + "\n" for row in rows))
        (self.path / "bypass.txt").write_text(bypass)
        ci_request.main(
            ["run-limits", "--refs", str(self.path / "refs.txt"), "--issues", str(self.path / "open.jsonl"), "--author", "501"]
            + ["--bypass", str(self.path / "bypass.txt"), "--issue", "12", "--state", state, "--message", str(self.message)]
        )
        return self.outputs()

    def test_run_limits(self):
        rows = [{"number": 12, "author": 501, "pull_request": False}]
        self.assertEqual(self.limits(refs("12", "12-run1"), rows), {"accepted": "true", "run-index": "2"})
        self.assertFalse(self.message.exists())
        self.output.unlink()
        self.assertEqual(self.limits(refs("12"), rows, state="closed"), {"accepted": "false"})
        self.assertIn("closed", self.message.read_text())

    def test_run_limits_bypass(self):
        rows = [{"number": 12, "author": 501, "pull_request": False}]
        branches = refs("12", "12-run1", "12-run2", "12-run3")
        self.assertEqual(self.limits(branches, rows, bypass="77 # other\n"), {"accepted": "false"})
        self.assertIn("already have 3 runs", self.message.read_text())
        self.output.unlink()
        self.assertEqual(self.limits(branches, rows, bypass="# list\n501 # requester\n"), {"accepted": "true", "run-index": "4"})
        with self.assertRaises(ValueError):
            self.limits(branches, rows, bypass="501\n")

    def test_run_source(self):
        (self.path / "commit.txt").write_text(RunSourceTest.MESSAGE)
        (self.path / "artifacts.jsonl").write_text(json.dumps({"id": 1, "expired": False, "run": 4242}) + "\n")
        argv = ["run-source", "--commit", str(self.path / "commit.txt"), "--artifacts", str(self.path / "artifacts.jsonl")]
        ci_request.main([*argv, "--run-url", RUNS_URL, "--message", str(self.message)])
        self.assertEqual(self.outputs(), {"accepted": "true", "run-id": "4242"})
        self.output.unlink()
        (self.path / "artifacts.jsonl").write_text(json.dumps({"id": 1, "expired": True, "run": 4242}) + "\n")
        ci_request.main([*argv, "--run-url", RUNS_URL, "--message", str(self.message)])
        self.assertEqual(self.outputs(), {"accepted": "false"})
        self.assertIn("expired", self.message.read_text())

    def test_run_plan_outputs_the_exact_approved_numbers(self):
        run = self.path / "plan"
        run.mkdir()
        cost = 0.1 + 0.2  # not representable in a few decimals
        (run / "plan.json").write_text(json.dumps(plan(calls=0, pending=7, cost=cost)))
        (run / "summary.md").write_text("## Plan: 9 songs, 7 albums\n")
        ci_request.main(["run-plan", "--run-dir", str(run), "--run-index", "1", "--message", str(self.message)])
        outputs = self.outputs()
        self.assertEqual((outputs["accepted"], outputs["pending"]), ("true", "7"))
        self.assertEqual(float(outputs["max-cost"]), cost)
        self.assertIn("waiting for the owner's approval", self.message.read_text())
        self.assertTrue(self.message.read_text().endswith("## Plan: 9 songs, 7 albums\n"))

    def test_run_preflight_and_index(self):
        (self.path / "plan.json").write_text(json.dumps(plan(calls=0, pending=2, cost=0.5)))
        ci_request.main(["run-preflight", "--plan", str(self.path / "plan.json"), "--pending", "2", "--max-cost", "0.5"])
        (self.path / "refs.txt").write_text("refs/heads/request/12-run1\nrefs/heads/request/12-run2\n")
        ci_request.main(["run-index", "--refs", str(self.path / "refs.txt"), "--issue", "12"])
        self.assertEqual(self.output.read_text(), "stopped=\nrun-index=3\n")

    def test_bad_numbers_are_refused(self):
        for argv in (
            ["run-preflight", "--plan", "p", "--pending", "-1", "--max-cost", "1"],
            ["run-preflight", "--plan", "p", "--pending", "1", "--max-cost", "nan"],
            ["run-preflight", "--plan", "p", "--pending", "1", "--max-cost", "inf"],
            ["run-plan", "--run-dir", ".", "--run-index", "0", "--message", "m"],
            ["run-comment", "--run-dir", ".", "--issue", "1", "--run-index", "1000", "--site-url", SITE, "--output", "o"],
            ["run-limits", "--refs", "r", "--issues", "i", "--author", "x", "--bypass", "b"]
            + ["--issue", "1", "--state", "open", "--message", "m"],
            ["stopped-comment", "--reason", "other", "--output", "o"],
        ):
            with self.subTest(argv=argv), self.assertRaises(SystemExit), mock.patch("sys.stderr"):
                ci_request.main(argv)

    def test_comments(self):
        run = self.path / "out"
        run.mkdir()
        for name in ("dashboard.html", "mine.csv", "summary.md"):
            (run / name).write_text("x\n")
        out = self.path / "comment.md"
        ci_request.main(
            ["run-comment", "--run-dir", str(run), "--issue", "7", "--run-index", "1", "--site-url", SITE, "--output", str(out)]
        )
        self.assertIn("/request/7-run1/mine.csv", out.read_text())
        for reason in ("lastfm", "plan"):
            ci_request.main(["stopped-comment", "--reason", reason, "--output", str(out)])
            self.assertIn("stopped before anything was sent to the model", out.read_text())

    def test_outcome_writes_a_comment_only_when_there_is_one(self):
        (self.path / "approvals.jsonl").write_text(json.dumps(review("rejected", "jev")) + "\n")
        (self.path / "jobs.jsonl").write_text(json.dumps(job("plan", steps=3)) + "\n" + json.dumps(job("real-run")) + "\n")
        out = self.path / "outcome.md"
        argv = ["outcome", "--kind", "run", "--approvals", str(self.path / "approvals.jsonl"), "--jobs", str(self.path / "jobs.jsonl")]
        argv += ["--run-url", RUNS_URL + "77", "--output", str(out)]
        with mock.patch("sys.stdout"):
            ci_request.main([*argv, "--result", "failure", "--state", "closed"])
            self.assertFalse(out.exists())
            ci_request.main([*argv, "--result", "failure", "--state", "open"])
        self.assertIn("The owner declined this run", out.read_text())
        for bad in (["--result", "timed_out", "--state", "open"], ["--result", "failure", "--state", "OPEN"]):
            with self.subTest(bad=bad), self.assertRaises(SystemExit), mock.patch("sys.stderr"):
                ci_request.main([*argv, *bad])


class RunWorkflowTest(unittest.TestCase):
    """run-command.yml stays in step with the module, the CLI caps and the injection rules."""

    def setUp(self):
        self.text = RUN_WORKFLOW.read_text(encoding="utf-8")

    def test_real_run_passes_the_approved_plan_as_caps(self):
        self.assertIn(f'--max-lastfm-calls 0 --max-jev-calls "$PENDING" --max-cost "$MAX_COST" --max-minutes {MAX_MINUTES}', self.text)
        self.assertEqual(sum(block.count("--yes") for block in run_blocks(self.text)), 1)
        self.assertIn("PENDING: ${{ needs.plan.outputs.pending }}", self.text)
        self.assertIn("MAX_COST: ${{ needs.plan.outputs.max-cost }}", self.text)

    def test_bypass_list_comes_from_the_default_branch_checkout(self):
        plan_job = self.text[self.text.index("\n  plan:\n") : self.text.index("\n  real-run:\n")]
        limits = plan_job.index("--bypass .github/workflows/run-limit-bypass.txt ")
        self.assertLess(limits, plan_job.index("path: dry\n"))
        self.assertEqual(plan_job.count("--bypass "), 1)

    def test_only_created_comments_trigger_it(self):
        self.assertRegex(self.text, r"(?m)^  issue_comment:\n    types: \[created\]\n")

    def test_run_name_matches_ttl(self):
        template = re.search(r"format\('([^']*)', github\.event\.issue\.number\)", self.text).group(1)
        match = ci_ttl.RUN_TITLE.match(template.format(42))
        self.assertIsNotNone(match)
        self.assertEqual(match.group(1), "42")

    def test_no_expressions_inside_run(self):
        blocks = run_blocks(self.text)
        self.assertGreater(len(blocks), 10)
        for block in blocks:
            self.assertNotIn("${{", block)

    def test_comment_text_only_reaches_ci_inputs_through_env(self):
        uses = re.findall(r"github\.event\.comment\.(\w+(?:\.\w+)*)", self.text)
        self.assertEqual(sorted(set(uses)), ["body", "user.id", "user.login"])
        self.assertEqual(self.text.count("COMMENT_BODY: ${{ github.event.comment.body }}"), 1)
        bodies = re.findall(r"[^\s]*github\.event\.comment\.body[^\s]*", self.text)
        self.assertEqual(bodies.count("startsWith(github.event.comment.body,"), 2)  # if: and run-name
        self.assertEqual(len(bodies), 3)
        self.assertEqual(
            sorted(set(re.findall(r"github\.event\.issue\.(\w+(?:\.\w+)*)", self.text))),
            ["labels", "number", "pull_request", "state", "user.id"],
        )

    def test_only_the_real_run_has_a_secret(self):
        self.assertEqual(re.findall(r"\$\{\{ *secrets\.(\w+)", self.text), ["TYPESAFE_API_KEY"])
        self.assertEqual(re.findall(r"(?m)^    environment: (\w+)$", self.text), ["jev"])
        self.assertNotIn("LASTFM_API_KEY", self.text)

    def test_never_writes_the_actions_cache(self):
        self.assertNotIn("cache/save", self.text)
        self.assertEqual(sorted(set(re.findall(r"(?m)^    cache-mode: (\S+)$", self.text))), ["none", "read"])

    def test_default_token_is_read_only(self):
        self.assertRegex(self.text, r"(?m)^permissions: \{\}$")

    def test_not_run_comments_only_after_an_accepted_plan(self):
        self.assertIn("if: always() && needs.plan.outputs.accepted == 'true' && needs.real-run.result != 'success'", self.text)
        not_run_job(self, self.text, "run", "needs.real-run.result")


if __name__ == "__main__":
    unittest.main()
