import contextlib
import io
import json
import os
import tempfile
import unittest
from datetime import UTC, datetime, timedelta

from bucketer import ci_ttl
from bucketer.ci_ttl import branch_names, cache_keys, cleanup, expired, inactive, purge, request_numbers, waiting_runs

NOW = datetime(2026, 12, 21, 4, 17, tzinfo=UTC)


def ago(**delta) -> str:
    return (NOW - timedelta(**delta)).strftime("%Y-%m-%dT%H:%M:%SZ")


class ExpiredTest(unittest.TestCase):
    def test_seven_days_is_the_boundary(self):
        self.assertTrue(expired("2026-12-14T04:17:00Z", NOW))
        self.assertTrue(expired("2026-12-01T00:00:00Z", NOW))
        self.assertFalse(expired("2026-12-14T04:17:01Z", NOW))
        self.assertFalse(expired("2026-12-21T04:17:00Z", NOW))

    def test_offsets_are_respected(self):
        # 2026-12-14T06:17+02:00 is exactly 7 days before NOW.
        self.assertTrue(expired("2026-12-14T06:17:00+02:00", NOW))
        self.assertFalse(expired("2026-12-14T06:18:00+02:00", NOW))

    def test_naive_or_missing_timestamps_raise(self):
        for value in ("2026-12-01T00:00:00", None, 5, "yesterday"):
            with self.subTest(value=value), self.assertRaises((ValueError, TypeError)):
                expired(value, NOW)


class InactiveTest(unittest.TestCase):
    def test_only_requests_idle_for_seven_days(self):
        issues = [
            {"number": 3, "updated_at": ago(days=7), "pull_request": False},
            {"number": 4, "updated_at": ago(days=6, hours=23), "pull_request": False},
            {"number": 5, "updated_at": ago(days=30), "pull_request": False},
            {"number": 6, "updated_at": ago(minutes=1), "pull_request": False},
        ]
        self.assertEqual(inactive(issues, NOW), [3, 5])

    def test_pull_requests_are_skipped(self):
        self.assertEqual(inactive([{"number": 8, "updated_at": ago(days=9), "pull_request": True}], NOW), [])

    def test_bad_numbers_raise(self):
        for number in (0, -1, "7", True, None):
            with self.subTest(number=number), self.assertRaises(ValueError):
                inactive([{"number": number, "updated_at": ago(days=9)}], NOW)


class WaitingRunsTest(unittest.TestCase):
    def test_matches_run_names_of_expired_requests(self):
        runs = [
            {"id": 101, "event": "issues", "display_title": "request #12"},
            {"id": 102, "event": "issue_comment", "display_title": "request #12: /run"},
            {"id": 103, "event": "issue_comment", "display_title": "request #13"},
            {"id": 104, "event": "issues", "display_title": "request #120"},
            {"id": 105, "event": "issues", "display_title": "request #1"},
        ]
        self.assertEqual(waiting_runs(runs, [12, 1]), [(101, 12), (102, 12), (105, 1)])

    def test_other_events_and_titles_are_ignored(self):
        runs = [
            {"id": 201, "event": "workflow_dispatch", "display_title": "request #12"},
            {"id": 202, "event": "pull_request", "display_title": "request #12"},
            {"id": 203, "event": "issues", "display_title": "Please cancel request #12"},
            {"id": 204, "event": "issues", "display_title": "Request #12"},
            {"id": 205, "event": "issues", "display_title": None},
            {"id": 206, "event": "issues"},
        ]
        self.assertEqual(waiting_runs(runs, [12]), [])


class NamesTest(unittest.TestCase):
    def test_request_branches(self):
        refs = [
            "refs/heads/request/12",
            "refs/heads/request/12-run1",
            "refs/heads/request/12-run10",
            "refs/heads/request/7",
            "refs/heads/request/probe",
            "refs/heads/request/0",
            "refs/heads/request/12-run0",
            "refs/heads/request/12/extra",
            "refs/heads/main",
            "refs/heads/request/12 ",
        ]
        self.assertEqual(branch_names(refs), {"request/12": 12, "request/12-run1": 12, "request/12-run10": 12, "request/7": 7})

    def test_cache_keys(self):
        keys = ["lastfm-request-12", "lastfm-request-012", "lastfm-request-12-x", "setup-python-Linux", "lastfm-request-"]
        self.assertEqual(cache_keys(keys), {"lastfm-request-12": 12})

    def test_request_numbers_unions_branches_and_caches(self):
        refs = ["refs/heads/request/4", "refs/heads/request/4-run2", "refs/heads/request/9-run1"]
        self.assertEqual(request_numbers(refs, ["lastfm-request-4", "lastfm-request-21"]), [4, 9, 21])


class CleanupTest(unittest.TestCase):
    REFS = ("refs/heads/request/4", "refs/heads/request/4-run1", "refs/heads/request/5", "refs/heads/request/6", "refs/heads/request/x")
    KEYS = ("lastfm-request-4", "lastfm-request-5", "lastfm-request-8")

    def test_deletes_only_requests_closed_seven_days_ago(self):
        issues = [
            {"number": 4, "state": "closed", "closed_at": ago(days=7)},
            {"number": 5, "state": "closed", "closed_at": ago(days=6)},
            {"number": 6, "state": "open", "closed_at": None},
            {"number": 8, "state": "closed", "closed_at": ago(days=40)},
        ]
        self.assertEqual(
            cleanup(self.REFS, self.KEYS, issues, NOW),
            (["request/4", "request/4-run1"], ["lastfm-request-4", "lastfm-request-8"]),
        )

    def test_reopened_and_unknown_requests_are_kept(self):
        # A reopened issue is open again even though closed_at still holds the old close time.
        issues = [{"number": 4, "state": "open", "closed_at": ago(days=20)}]
        self.assertEqual(cleanup(self.REFS, self.KEYS, issues, NOW), ([], []))

    def test_nothing_live_is_a_no_op(self):
        self.assertEqual(cleanup([], [], [], NOW), ([], []))


class PurgeTest(unittest.TestCase):
    def test_every_request_branch_and_cache_whatever_its_age(self):
        refs = ["refs/heads/request/3", "refs/heads/request/3-run1", "refs/heads/request/9", "refs/heads/main"]
        keys = ["lastfm-request-3", "lastfm-request-9", "something-else"]
        self.assertEqual(
            purge(refs, keys),
            (["request/3", "request/3-run1", "request/9"], ["lastfm-request-3", "lastfm-request-9"]),
        )

    def test_names_that_are_not_request_names_are_left_alone(self):
        refs = ["refs/heads/request/a", "refs/heads/request/1/2", "refs/heads/request/0", "refs/heads/dependabot/uv/x"]
        self.assertEqual(purge(refs, ["lastfm-request-x", "lastfm-request-"]), ([], []))

    def test_nothing_live_is_a_no_op(self):
        self.assertEqual(purge([], []), ([], []))


class MainTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)

    def write(self, name, lines):
        path = os.path.join(self.dir.name, name)
        with open(path, "w", encoding="utf-8") as handle:
            handle.write("".join(f"{line}\n" for line in lines))
        return path

    def run_main(self, *argv):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(ci_ttl.main(["--now", "2026-12-21T04:17:00Z", *argv]), 0)
        return out.getvalue().splitlines()

    def test_inactive(self):
        issues = self.write(
            "open.jsonl",
            [
                json.dumps({"number": 3, "updated_at": "2026-12-10T00:00:00Z", "pull_request": False}),
                json.dumps({"number": 4, "updated_at": "2026-12-20T00:00:00Z", "pull_request": False}),
            ],
        )
        self.assertEqual(self.run_main("inactive", issues), ["3"])

    def test_empty_files_print_nothing(self):
        empty = self.write("empty", [])
        self.assertEqual(self.run_main("inactive", empty), [])
        self.assertEqual(self.run_main("waiting-runs", empty, empty), [])
        self.assertEqual(self.run_main("numbers", empty, empty), [])
        self.assertEqual(self.run_main("cleanup", empty, empty, empty), [])

    def test_waiting_runs(self):
        runs = self.write("runs.jsonl", [json.dumps({"id": 77, "event": "issues", "display_title": "request #3"})])
        self.assertEqual(self.run_main("waiting-runs", runs, self.write("numbers", ["3"])), ["77 3"])

    def test_numbers_and_cleanup(self):
        refs = self.write("refs", ["refs/heads/request/3", "refs/heads/request/3-run1", "refs/heads/request/9"])
        keys = self.write("keys", ["lastfm-request-3"])
        self.assertEqual(self.run_main("numbers", refs, keys), ["3", "9"])
        issues = self.write(
            "issues.jsonl",
            [
                json.dumps({"number": 3, "state": "closed", "closed_at": "2026-12-01T00:00:00Z"}),
                json.dumps({"number": 9, "state": "closed", "closed_at": "2026-12-20T00:00:00Z"}),
            ],
        )
        self.assertEqual(
            self.run_main("cleanup", refs, keys, issues),
            ["branch request/3", "branch request/3-run1", "cache lastfm-request-3"],
        )

    def test_purge_ignores_issues_and_age(self):
        refs = self.write("refs", ["refs/heads/request/9", "refs/heads/main"])
        keys = self.write("keys", ["lastfm-request-9"])
        self.assertEqual(self.run_main("purge", refs, keys), ["branch request/9", "cache lastfm-request-9"])
        empty = self.write("empty", [])
        self.assertEqual(self.run_main("purge", empty, empty), [])

    def test_malformed_lines_raise(self):
        with self.assertRaises(TypeError):
            self.run_main("inactive", self.write("bad.jsonl", ["[1, 2]"]))
        with self.assertRaises(ValueError):
            self.run_main("waiting-runs", self.write("empty", []), self.write("numbers", ["abc"]))


if __name__ == "__main__":
    unittest.main()
