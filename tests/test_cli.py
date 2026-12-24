import contextlib
import hashlib
import importlib
import io
import json
import os
import tempfile
import unittest
from unittest import mock

import requests

from bucketer import cli, estimates, jev
from bucketer.dashboard import analysis as analysis_module
from bucketer.formatting import format_for_jev
from bucketer.lastfm import LastfmClient
from bucketer.models import Enrichment

HEADER = "Artist(s) Name , Track Name , Album Name , Release Date , Length , ISRC"
ROWS = [
    "Kyuss , Green Machine , Wretch , 1991 , 3:00 , X",
    "Kyuss , Demon Cleaner , Wretch (Deluxe Edition) , 1991 , 3:00 , X",
    "Sleep , Dopesmoker , Dopesmoker , 2003 , 3:00 , X",
]


def write_custom():
    with open("custom.json", "w") as f:
        f.write('{"mine": {"description": "Mine"}}')


class EndToEndTest(unittest.TestCase):
    def setUp(self):
        for name in ("MIN_CLUSTER_ALBUMS", "MIN_CLUSTER_SONGS", "MIN_TAG_ALBUMS"):
            patcher = mock.patch.object(analysis_module, name, 1)
            patcher.start()
            self.addCleanup(patcher.stop)

    def run_main(self, *extra, scores=None, select="all", yes=True, prep=None, fetch=None):
        extra = (*(("--select", select) if select else ()), *(("--yes",) if yes else ()), *extra)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        cwd = os.getcwd()
        os.chdir(tmp.name)
        self.addCleanup(os.chdir, cwd)
        with open("p.csv", "w") as f:
            f.write("\n".join([HEADER, *ROWS]) + "\n")
        if prep:
            prep()
        self.lastfm = fake_lastfm = mock.Mock(stats={"calls": 0, "cache_hits": 0, "errors": 0})
        fake_lastfm.missing = {kind: set() for kind in ("album", "artist", "tag", "cover", "similar")}
        fake_lastfm.fetch.return_value = Enrichment(artist_tags=[{"name": "stoner rock", "count": 100}])
        if fetch:
            fake_lastfm.fetch.side_effect = fetch
        fake_lastfm.tag_info.return_value = {"summary": "Heavy.", "reach": 5, "taggings": 9}
        fake_jev = mock.Mock(usage={"input_tokens": 0, "output_tokens": 0, "call_count": 0})
        fake_jev.is_cached.return_value = False

        def fake_score(text, label):
            fake_jev.usage["call_count"] += 1
            fake_jev.usage["input_tokens"] += 100
            return (scores or {})[label]

        fake_jev.score.side_effect = fake_score
        with (
            mock.patch.object(cli, "load_dotenv"),
            mock.patch.object(cli, "LastfmClient", return_value=fake_lastfm) as self.lastfm_cls,
            mock.patch.object(cli, "JevClient", return_value=fake_jev) as self.jev_cls,
            contextlib.redirect_stdout(io.StringIO()),
        ):
            cli.main(["p.csv", *extra])
        if "--run-dir" in extra:
            return fake_jev, extra[extra.index("--run-dir") + 1]
        return fake_jev, os.path.join("runs", os.listdir("runs")[0])

    def read(self, run_dir, name):
        with open(os.path.join(run_dir, name)) as f:
            return f.read().splitlines()

    def test_real_run_writes_buckets_one_jev_call_per_album(self):
        jev, run_dir = self.run_main(scores={"kyuss|wretch": {"stoner_rock": 2}, "sleep|dopesmoker": {"stoner_rock": 0}})
        self.assertEqual(jev.score.call_count, 2)
        self.assertEqual(
            sorted(os.listdir(run_dir)),
            ["dashboard.html", "other.csv", "recommended_buckets.json", "selected_buckets.json", "stoner_rock.csv", "summary.md"],
        )
        self.assertEqual(self.read(run_dir, "stoner_rock.csv"), [HEADER, *ROWS[:2]])
        self.assertEqual(self.read(run_dir, "other.csv"), [HEADER, ROWS[2]])

    def test_dry_run_never_scores_and_writes_nothing(self):
        jev, run_dir = self.run_main("--dry-run", select=None)
        jev.score.assert_not_called()
        self.assertEqual(sorted(os.listdir(run_dir)), ["dashboard.html", "recommended_buckets.json", "summary.md"])
        self.assertFalse(self.lastfm_cls.call_args.kwargs["offline"])

    def test_dry_run_never_builds_jev_client(self):
        for select in (None, "all"):  # plain dry run and plan mode
            with self.subTest(select=select), mock.patch.object(cli, "JevClient") as jev_cls:
                self.run_main("--dry-run", "--no-dashboard", select=select)
            jev_cls.assert_not_called()

    def test_all_albums_fetched_before_selection_and_scoring(self):
        seen = {}

        def fake_choose(suggested, select, buckets_path=None, run_dir=None):
            seen["fetched"] = fake_lastfm_calls()
            seen["suggested"] = list(suggested)
            return {"stoner_rock": {"description": "d", "source": "recommended"}}

        fake_lastfm_calls = lambda: self.lastfm.fetch.call_count
        with mock.patch.object(cli, "choose_buckets", side_effect=fake_choose):
            self.run_main(scores={"kyuss|wretch": {"stoner_rock": 0}, "sleep|dopesmoker": {"stoner_rock": 0}})
        self.assertEqual(seen, {"fetched": 2, "suggested": ["stoner_rock"]})

    def test_dry_run_no_dashboard_writes_nothing(self):
        jev, run_dir = self.run_main("--dry-run", "--no-dashboard", select=None)
        jev.score.assert_not_called()
        self.assertEqual(sorted(os.listdir(run_dir)), ["recommended_buckets.json", "summary.md"])
        with open(os.path.join(run_dir, "recommended_buckets.json")) as f:
            self.assertEqual(list(json.load(f)), ["stoner_rock"])

    def test_real_run_writes_dashboard_and_selected_buckets_before_scoring(self):
        _, run_dir = self.run_main(scores={"kyuss|wretch": {"stoner_rock": 0}, "sleep|dopesmoker": {"stoner_rock": 0}})
        self.assertIn("dashboard.html", os.listdir(run_dir))
        with open(os.path.join(run_dir, "selected_buckets.json")) as f:
            self.assertEqual(list(json.load(f)), ["stoner_rock"])

    def test_select_none_with_custom_buckets_file_and_jev_result(self):
        scores = {"kyuss|wretch": {"mine": 2}, "sleep|dopesmoker": {"mine": 0}}
        with mock.patch.object(cli, "write_dashboard", return_value="d.html") as wd:
            _jev, run_dir = self.run_main("--buckets", "custom.json", scores=scores, select="none", prep=write_custom)
        with open(os.path.join(run_dir, "selected_buckets.json")) as f:
            self.assertEqual(json.load(f), {"mine": {"description": "Mine", "source": "custom"}})
        self.assertEqual(self.jev_cls.call_args.args[0], {"mine": {"description": "Mine", "source": "custom"}})
        self.assertEqual(wd.call_count, 2)
        self.assertNotIn("jev_result", wd.call_args_list[0].kwargs)
        self.assertEqual(
            wd.call_args.kwargs["jev_result"],
            {
                "threshold": 0.8,
                "buckets": {"mine": {"description": "Mine", "source": "custom"}},
                "albums": [{"scores": {"mine": 2}, "matched": ["mine"]}, {"scores": {"mine": 0}, "matched": []}],
            },
        )

    def test_real_run_no_dashboard_flag(self):
        _, run_dir = self.run_main("--no-dashboard", scores={"kyuss|wretch": {"stoner_rock": 0}, "sleep|dopesmoker": {"stoner_rock": 0}})
        self.assertNotIn("dashboard.html", os.listdir(run_dir))

    def test_real_run_confirmation_gets_the_prediction(self):
        with mock.patch.object(cli, "confirm_spend") as confirm:
            self.run_main(scores={"kyuss|wretch": {"stoner_rock": 0}, "sleep|dopesmoker": {"stoner_rock": 0}})
        plan, pending, bucket_count, yes = confirm.call_args.args
        self.assertEqual((plan["albums"], plan["pending"], plan["cached"], plan["lastfm_calls"]), (2, 2, 0, 0))
        self.assertGreater(plan["predicted_cost"], 0)
        self.assertEqual(plan["predicted_minutes"], estimates.predict_minutes(jev_calls=2))
        self.assertEqual((len(pending), bucket_count, yes), (2, 1, True))

    def test_real_run_declined_at_confirmation_never_scores(self):
        with (
            mock.patch("bucketer.checkpoint.interactive", return_value=True),
            mock.patch("bucketer.checkpoint.ask_confirm", return_value=False),
            self.assertRaises(SystemExit),
        ):
            self.run_main(yes=False)
        self.jev_cls.return_value.score.assert_not_called()

    def test_real_run_without_yes_and_without_terminal_never_scores(self):
        with mock.patch("bucketer.checkpoint.interactive", return_value=False), self.assertRaisesRegex(SystemExit, "--yes"):
            self.run_main(yes=False)
        self.jev_cls.return_value.score.assert_not_called()

    def test_real_run_without_terminal_or_select_exits_before_jev(self):
        with mock.patch("bucketer.checkpoint.interactive", return_value=False), self.assertRaises(SystemExit):
            self.run_main(select=None)
        self.jev_cls.assert_not_called()

    def test_defaults_lastfm_cache_in_cwd_and_timestamped_run_folder(self):
        _, run_dir = self.run_main("--dry-run", select=None)
        self.assertEqual(self.lastfm_cls.call_args.kwargs, {"cache_path": "lastfm_cache.json", "refresh": False, "offline": False})
        self.assertRegex(run_dir, r"^runs[/\\]\d{8}-\d{6}$")

    def test_run_dir_and_lastfm_cache_flags(self):
        _, run_dir = self.run_main("--dry-run", "--run-dir", "out", "--lastfm-cache", "cache/lastfm.json", "--refresh-lastfm", select=None)
        self.assertEqual(run_dir, "out")
        self.assertEqual(sorted(os.listdir("out")), ["dashboard.html", "recommended_buckets.json", "summary.md"])
        self.assertFalse(os.path.exists("runs"))
        self.assertEqual(self.lastfm_cls.call_args.kwargs, {"cache_path": "cache/lastfm.json", "refresh": True, "offline": False})

    def test_run_dir_may_be_an_existing_empty_folder(self):
        _, run_dir = self.run_main("--dry-run", "--no-dashboard", "--run-dir", "out", select=None, prep=lambda: os.mkdir("out"))
        self.assertEqual(sorted(os.listdir(run_dir)), ["recommended_buckets.json", "summary.md"])

    def test_run_dir_not_empty_fails_before_lastfm(self):
        def prep():
            os.mkdir("out")
            open(os.path.join("out", "old.csv"), "w").close()

        with self.assertRaisesRegex(SystemExit, "out"):
            self.run_main("--dry-run", "--run-dir", "out", prep=prep)
        self.lastfm_cls.assert_not_called()
        self.assertEqual(os.listdir("out"), ["old.csv"])

    def test_run_dir_that_is_a_file_fails(self):
        with self.assertRaisesRegex(SystemExit, "not an empty folder"):
            self.run_main("--dry-run", "--run-dir", "p.csv")

    # -- summary.md -------------------------------------------------------------------------------

    def test_real_run_summary_has_songs_per_bucket_and_jev_usage(self):
        _, run_dir = self.run_main(scores={"kyuss|wretch": {"stoner_rock": 2}, "sleep|dopesmoker": {"stoner_rock": 0}})
        summary = read_summary(run_dir)
        self.assertTrue(summary.startswith("## Real run: 3 songs, 2 albums\n\n- Last.fm tags found for 2 of 2 albums"))
        self.assertIn("- Selected buckets (1): `stoner_rock`\n", summary)
        self.assertIn("| Model calls | 2 (0 cached) | 2 |\n| Model input tokens |  | 200 |\n", summary)
        self.assertIn("| Last.fm calls | not predicted | 0 |\n", summary)  # no Last.fm cap, so no Last.fm prediction
        self.assertIn("- `stoner_rock`: 2\n- `other`: 1\n", summary)
        self.assertNotIn("Stopped early", summary)

    def test_dry_run_summary_lists_albums_without_tags(self):
        def fetch(artist, album, similar=False):
            return Enrichment() if artist == "Sleep" else Enrichment(artist_tags=[{"name": "stoner rock", "count": 100}])

        _, run_dir = self.run_main("--dry-run", "--no-dashboard", select=None, fetch=fetch)
        summary = read_summary(run_dir)
        self.assertTrue(summary.startswith("## Dry run: 3 songs, 2 albums\n\n- Last.fm tags found for 1 of 2 albums"))
        self.assertIn("### Albums with no Last.fm tags (1)\n\n- `Sleep - Dopesmoker`\n", summary)
        self.assertNotIn("Prediction", summary)
        self.assertNotIn("Selected buckets", summary)

    def test_declined_confirmation_still_writes_summary(self):
        with (
            mock.patch("bucketer.checkpoint.interactive", return_value=True),
            mock.patch("bucketer.checkpoint.ask_confirm", return_value=False),
            self.assertRaises(SystemExit),
        ):
            self.run_main(yes=False)
        summary = read_summary(os.path.join("runs", os.listdir("runs")[0]))
        self.assertIn("\n**Stopped early:** `Not confirmed. Nothing was sent to the model.`\n", summary)
        self.assertIn("| Model calls | 2 (0 cached) | 0 |\n", summary)
        self.assertNotIn("Songs per bucket", summary)

    def test_error_during_scoring_still_writes_summary_and_is_raised(self):
        with self.assertRaises(KeyError):
            self.run_main("--run-dir", "out", scores={"kyuss|wretch": {"stoner_rock": 2}})  # no score for Sleep
        summary = read_summary("out")
        self.assertIn("**Stopped early:** `Unexpected error (KeyError).`", summary)
        self.assertIn("| Model calls | 2 (0 cached) | 2 |\n", summary)


def read_summary(run_dir):
    with open(os.path.join(run_dir, "summary.md"), encoding="utf-8") as f:
        return f.read()


STONER = [{"name": "stoner rock", "count": 100}]
LASTFM_CACHE = {
    "album": {"kyuss|wretch": {"tags": STONER, "cover": ""}, "sleep|dopesmoker": {"tags": STONER, "cover": ""}},
    "artist": {
        "kyuss": {"tags": [{"name": "desert rock", "count": 90}], "extras": {"similar_artists": [], "similar_full": []}},
        "sleep": {"tags": [{"name": "doom metal", "count": 90}], "extras": {"similar_artists": [], "similar_full": []}},
    },
    "tag": {t: {"summary": "s", "reach": 1, "taggings": 1} for t in ("stoner rock", "desert rock", "doom metal")},
}
CUSTOM = {"mine": {"description": "Mine"}}


class PlanModeTest(unittest.TestCase):
    """Plan mode with the real Last.fm client and jev cache: no API keys, and any HTTP request or jev SDK use fails."""

    def setUp(self):
        for name in ("MIN_CLUSTER_ALBUMS", "MIN_CLUSTER_SONGS", "MIN_TAG_ALBUMS"):
            patcher = mock.patch.object(analysis_module, name, 1)
            patcher.start()
            self.addCleanup(patcher.stop)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        cwd = os.getcwd()
        os.chdir(tmp.name)
        self.addCleanup(os.chdir, cwd)
        with open("p.csv", "w") as f:
            f.write("\n".join([HEADER, *ROWS]) + "\n")
        with open("custom.json", "w") as f:
            json.dump(CUSTOM, f)
        env = mock.patch.dict(os.environ)
        env.start()
        self.addCleanup(env.stop)
        for key in ("LASTFM_API_KEY", "TYPESAFE_API_KEY"):
            os.environ.pop(key, None)
        for patcher in (
            mock.patch.object(cli, "load_dotenv"),
            mock.patch.object(requests.Session, "request", side_effect=AssertionError("HTTP request in plan mode")),
            mock.patch.object(jev, "TypeSafeClient", side_effect=AssertionError("jev SDK built in plan mode")),
            mock.patch.object(cli, "JevClient", side_effect=AssertionError("JevClient built in plan mode")),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def write_lastfm(self, cache):
        os.makedirs("cache", exist_ok=True)
        with open("cache/lastfm.json", "w") as f:
            json.dump(cache, f)

    def cache_jev(self, buckets, artist, album, year):
        """Store a jev score for this album's text, as an earlier real run would have."""
        text = format_for_jev(artist, album, year, LastfmClient("cache/lastfm.json", offline=True).fetch(artist, album))
        key = hashlib.sha256(f"{jev.fingerprint(buckets)}\n{text}".encode()).hexdigest()
        with open("jev.json", "w") as f:
            json.dump({key: {"label": "x", "scores": {k: 0 for k in buckets}, "fingerprint": jev.fingerprint(buckets)}}, f)

    def plan(self, *extra):
        argv = ["p.csv", "--dry-run", "--run-dir", "out", "--lastfm-cache", "cache/lastfm.json", "--jev-cache", "jev.json", *extra]
        with contextlib.redirect_stdout(io.StringIO()):
            cli.main(argv)
        with open("out/plan.json") as f:
            return json.load(f)

    def test_all_cached_writes_plan_without_network_or_keys(self):
        self.write_lastfm(LASTFM_CACHE)
        with open("cache/lastfm.json") as f:
            before = f.read()
        plan = self.plan("--select", "all")
        self.assertEqual((plan["albums"], plan["pending"], plan["cached"], plan["lastfm_calls"]), (2, 2, 0, 0))
        self.assertGreater(plan["predicted_cost"], 0)
        self.assertAlmostEqual(plan["predicted_minutes"], estimates.predict_minutes(jev_calls=2))
        self.assertEqual(set(plan), {"albums", "pending", "cached", "predicted_cost", "predicted_minutes", "lastfm_calls"})
        self.assertEqual(
            sorted(os.listdir("out")), ["dashboard.html", "plan.json", "recommended_buckets.json", "selected_buckets.json", "summary.md"]
        )
        with open("cache/lastfm.json") as f:
            self.assertEqual(f.read(), before)
        self.assertFalse(os.path.exists("jev.json"))

    def test_plan_summary_has_the_prediction_only(self):
        self.write_lastfm(LASTFM_CACHE)
        self.plan("--select", "all")
        summary = read_summary("out")
        self.assertTrue(summary.startswith("## Plan: 3 songs, 2 albums\n"))
        self.assertIn("|  | Predicted |\n|---|---:|\n| Model calls | 2 (0 cached) |\n", summary)
        self.assertIn("| Last.fm calls | 0 |\n", summary)
        self.assertNotIn("Actual", summary)

    def test_jev_cached_album_is_not_pending(self):
        self.write_lastfm(LASTFM_CACHE)
        self.cache_jev(CUSTOM, "Kyuss", "Wretch", "1991")
        plan = self.plan("--buckets", "custom.json", "--no-dashboard")
        self.assertEqual((plan["pending"], plan["cached"], plan["lastfm_calls"]), (1, 1, 0))
        with open("out/selected_buckets.json") as f:
            self.assertEqual(json.load(f), {"mine": {"description": "Mine", "source": "custom"}})

    def test_uncached_album_counts_toward_lastfm_calls_and_pending(self):
        cache = json.loads(json.dumps(LASTFM_CACHE))
        del cache["album"]["sleep|dopesmoker"], cache["artist"]["sleep"]
        self.write_lastfm(cache)
        self.cache_jev(CUSTOM, "Kyuss", "Wretch", "1991")
        plan = self.plan("--buckets", "custom.json", "--no-dashboard")
        self.assertEqual((plan["pending"], plan["cached"]), (1, 1))
        self.assertEqual(plan["lastfm_calls"], estimates.predict_lastfm_calls(albums=1, artists=1))
        unfetched = estimates.predict_plan(2, [], CUSTOM, unfetched=1, lastfm_calls=plan["lastfm_calls"])
        self.assertEqual(plan, unfetched)
        with_dashboard = self.plan_again("--buckets", "custom.json", "--similar")
        self.assertEqual(
            with_dashboard["lastfm_calls"],
            estimates.predict_lastfm_calls(albums=1, artists=1, tags=estimates.LASTFM_MAX_TAGS_PER_RUN, similar_artists=1),
        )

    def plan_again(self, *extra):
        for name in os.listdir("out"):
            os.remove(os.path.join("out", name))
        return self.plan(*extra)

    def test_uncached_dashboard_tags_count(self):
        cache = json.loads(json.dumps(LASTFM_CACHE))
        del cache["tag"]["doom metal"]
        self.write_lastfm(cache)
        self.assertEqual(self.plan("--select", "all")["lastfm_calls"], estimates.predict_lastfm_calls(tags=1))

    def test_custom_plus_recommended_buckets_cost_more(self):
        self.write_lastfm(LASTFM_CACHE)
        recommended = self.plan("--select", "all")
        both = self.plan_again("--select", "all", "--buckets", "custom.json")
        with open("out/selected_buckets.json") as f:
            self.assertEqual({b["source"] for b in json.load(f).values()}, {"recommended", "custom"})
        self.assertEqual(both["pending"], recommended["pending"])
        self.assertGreater(both["predicted_cost"], recommended["predicted_cost"])

    def test_select_none_without_buckets_predicts_the_dry_run_before_any_buckets_exist(self):
        plan = self.plan("--select", "none", "--similar")  # no Last.fm cache at all
        lastfm_calls = estimates.predict_lastfm_calls(albums=2, artists=2, tags=estimates.LASTFM_MAX_TAGS_PER_RUN, similar_artists=2)
        self.assertEqual(
            plan,
            {
                "albums": 2,
                "pending": 0,
                "cached": 0,
                "predicted_cost": 0.0,
                "predicted_minutes": estimates.predict_minutes(lastfm_calls=lastfm_calls),
                "lastfm_calls": lastfm_calls,
            },
        )
        self.assertNotIn("selected_buckets.json", os.listdir("out"))
        self.assertFalse(os.path.exists("cache"))

    def test_select_all_with_no_suggestions_exits_instead_of_predicting_nothing(self):
        with self.assertRaisesRegex(SystemExit, "No buckets selected"):
            self.plan("--select", "all")  # no Last.fm cache, so no tags and no suggested buckets

    def test_buckets_without_select_never_prompts(self):
        self.write_lastfm(LASTFM_CACHE)
        with mock.patch("bucketer.checkpoint.interactive", return_value=True), mock.patch("bucketer.checkpoint.ask_checkbox") as ask:
            self.plan("--buckets", "custom.json")
        ask.assert_not_called()


class CapsTest(unittest.TestCase):
    """--max-* caps with the real Last.fm and jev clients; the HTTP session and the jev SDK record every request."""

    def setUp(self):
        for name in ("MIN_CLUSTER_ALBUMS", "MIN_CLUSTER_SONGS", "MIN_TAG_ALBUMS"):
            patcher = mock.patch.object(analysis_module, name, 1)
            patcher.start()
            self.addCleanup(patcher.stop)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        cwd = os.getcwd()
        os.chdir(tmp.name)
        self.addCleanup(os.chdir, cwd)
        with open("p.csv", "w") as f:
            f.write("\n".join([HEADER, *ROWS]) + "\n")
        env = mock.patch.dict(os.environ, {"LASTFM_API_KEY": "k", "TYPESAFE_API_KEY": "t"})
        env.start()
        self.addCleanup(env.stop)
        not_found = mock.Mock(status_code=200, json=mock.Mock(return_value={"error": 6}))
        self.sdk = mock.Mock()
        self.sdk.system_one.side_effect = lambda state, questions: mock.Mock(
            scores={k: mock.Mock(score=0, confidence=1) for k in questions}, usage=mock.Mock(input_tokens=10, output_tokens=1)
        )
        http = mock.patch.object(requests.Session, "request", return_value=not_found)
        self.http = http.start()
        self.addCleanup(http.stop)
        for patcher in (
            mock.patch.object(cli, "load_dotenv"),
            mock.patch("bucketer.lastfm.LASTFM_MIN_INTERVAL", 0),  # no throttle sleeps; predictions keep the real rate
            mock.patch.object(jev, "TypeSafeClient", return_value=self.sdk),
            mock.patch("bucketer.checkpoint.interactive", return_value=False),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def write_lastfm(self, cache):
        with open("lastfm.json", "w") as f:
            json.dump(cache, f)

    def main(self, *extra, run_dir="out"):
        argv = ["p.csv", "--run-dir", run_dir, "--lastfm-cache", "lastfm.json", "--jev-cache", "jev.json", *extra]
        with contextlib.redirect_stdout(io.StringIO()):
            cli.main(argv)

    def assert_over(self, flag, *extra):
        with self.assertRaisesRegex(SystemExit, rf"^{flag}: predicted .* over the limit of .*Nothing was sent") as over:
            self.main(*extra)
        return str(over.exception)

    # -- Last.fm side: checked before the first Last.fm request ----------------------------------

    def lastfm_dry_run(self, *caps):
        """Dry run that needs 4 Last.fm calls: Sleep's album and artist are missing from the cache."""
        cache = json.loads(json.dumps(LASTFM_CACHE))
        del cache["album"]["sleep|dopesmoker"], cache["artist"]["sleep"]
        self.write_lastfm(cache)
        self.assertEqual(estimates.predict_lastfm_calls(albums=1, artists=1), 4)
        return "--dry-run", "--no-dashboard", *caps

    def test_max_lastfm_calls_under_and_equal_fetch(self):
        for limit in ("5", "4"):
            with self.subTest(limit=limit):
                self.http.reset_mock()
                self.main(*self.lastfm_dry_run("--max-lastfm-calls", limit), run_dir=f"out{limit}")
                self.assertTrue(self.http.called)

    def test_max_lastfm_calls_over_sends_nothing(self):
        message = self.assert_over("--max-lastfm-calls", *self.lastfm_dry_run("--max-lastfm-calls", "3"))
        self.assertEqual(
            message, "--max-lastfm-calls: predicted 4 Last.fm call(s), over the limit of 3. Nothing was sent to Last.fm or jev."
        )
        self.http.assert_not_called()
        self.assertFalse(os.path.exists("out"))
        with open("lastfm.json") as f:
            self.assertNotIn("sleep", json.load(f)["artist"])

    def test_dry_run_needing_more_lastfm_calls_than_the_cap_exits_before_any_request(self):
        with self.assertRaisesRegex(SystemExit, "--max-lastfm-calls: predicted"):
            self.main("--dry-run", "--similar", "--max-lastfm-calls", "10")
        self.http.assert_not_called()

    def test_max_minutes_on_a_dry_run_counts_lastfm(self):
        minutes = estimates.predict_minutes(lastfm_calls=4)
        for limit in (repr(minutes * 2), repr(minutes)):
            with self.subTest(limit=limit):
                self.http.reset_mock()
                self.main(*self.lastfm_dry_run("--max-minutes", limit), run_dir=f"out-{len(limit)}-{limit[-3:]}")
                self.assertTrue(self.http.called)
        self.http.reset_mock()
        self.assert_over("--max-minutes", *self.lastfm_dry_run("--max-minutes", repr(minutes / 2)))
        self.http.assert_not_called()

    def test_no_caps_skip_the_prediction_pass(self):
        with mock.patch.object(cli, "predict_fetch") as predict:
            self.main(*self.lastfm_dry_run())
        predict.assert_not_called()
        self.assertTrue(self.http.called)

    # -- jev side: checked before the first jev request -------------------------------------------

    def approved_plan(self):
        """plan.json for --select all, as the CI plan job writes it; Last.fm is fully cached so no request is needed."""
        self.write_lastfm(LASTFM_CACHE)
        self.main("--dry-run", "--select", "all", run_dir="plan")
        with open("plan/plan.json") as f:
            plan = json.load(f)
        self.assertEqual((plan["pending"], plan["lastfm_calls"]), (2, 0))
        return plan

    def real_run(self, *caps, run_dir="out"):
        self.main("--select", "all", "--yes", *caps, run_dir=run_dir)

    def test_real_run_within_the_approved_plan_scores(self):
        plan = self.approved_plan()
        caps = ("--max-jev-calls", str(plan["pending"]), "--max-cost", repr(plan["predicted_cost"]), "--max-minutes", "240")
        self.real_run(*caps, "--max-lastfm-calls", "0")
        self.assertEqual(self.sdk.system_one.call_count, 2)
        self.http.assert_not_called()

    def test_real_run_without_a_lastfm_key_when_everything_is_cached(self):
        """The CI real run: the `jev` environment holds no LASTFM_API_KEY, and the plan guaranteed no Last.fm call."""
        plan = self.approved_plan()
        caps = ("--max-jev-calls", str(plan["pending"]), "--max-cost", repr(plan["predicted_cost"]), "--max-minutes", "240")
        with mock.patch.dict(os.environ):
            del os.environ["LASTFM_API_KEY"]
            self.real_run(*caps, "--max-lastfm-calls", "0")
        self.assertEqual(self.sdk.system_one.call_count, 2)
        self.http.assert_not_called()
        self.assertIn("selected_buckets.json", os.listdir("out"))

    def test_run_without_a_lastfm_key_stops_at_the_first_uncached_lookup(self):
        cache = json.loads(json.dumps(LASTFM_CACHE))
        del cache["album"]["sleep|dopesmoker"]
        self.write_lastfm(cache)
        with mock.patch.dict(os.environ), self.assertRaisesRegex(SystemExit, "LASTFM_API_KEY is not set"):
            del os.environ["LASTFM_API_KEY"]
            self.main("--dry-run", "--no-dashboard")
        self.http.assert_not_called()
        self.assertIn("**Stopped early:** `LASTFM_API_KEY is not set", read_summary("out"))

    def test_each_jev_cap_under_and_equal_score(self):
        plan = self.approved_plan()
        for flag, key in (("--max-jev-calls", "pending"), ("--max-cost", "predicted_cost"), ("--max-minutes", "predicted_minutes")):
            for name, limit in (("under", plan[key] * 2), ("equal", plan[key])):
                with self.subTest(flag=flag, limit=name):
                    self.sdk.system_one.reset_mock()
                    if os.path.exists("jev.json"):
                        os.remove("jev.json")
                    self.real_run(flag, repr(limit), run_dir=f"out-{flag}-{name}")
                    self.assertEqual(self.sdk.system_one.call_count, 2)

    def test_each_jev_cap_over_sends_nothing_even_with_yes(self):
        plan = self.approved_plan()
        for flag, key in (("--max-jev-calls", "pending"), ("--max-cost", "predicted_cost"), ("--max-minutes", "predicted_minutes")):
            with self.subTest(flag=flag), mock.patch("bucketer.checkpoint.ask_confirm") as ask:
                limit = plan[key] - 1 if flag == "--max-jev-calls" else plan[key] / 2
                with self.assertRaisesRegex(SystemExit, rf"^{flag}: predicted {plan[key]} .*Nothing was sent to the model\.$"):
                    self.real_run(flag, repr(limit), run_dir=f"out{flag}")
                ask.assert_not_called()
        jev.TypeSafeClient.assert_not_called()
        self.sdk.system_one.assert_not_called()
        self.assertFalse(os.path.exists("jev.json"))

    def test_cap_exits_after_the_run_folder_exists_still_write_summary(self):
        plan = self.approved_plan()
        with self.assertRaises(SystemExit):
            self.real_run("--max-jev-calls", "1", "--max-lastfm-calls", "0")
        summary = read_summary("out")
        self.assertIn(
            "**Stopped early:** `--max-jev-calls: predicted 2 model call(s), over the limit of 1. Nothing was sent to the model.`", summary
        )
        self.assertIn(f"| Model calls | {plan['pending']} (0 cached) | 0 |\n| Model input tokens |  | 0 |\n", summary)
        self.assertIn("| Last.fm calls | 0 | 0 |\n", summary)  # a Last.fm cap makes the run predict Last.fm too
        with self.assertRaises(SystemExit):
            self.main("--dry-run", "--select", "all", "--max-cost", "0", run_dir="plan-over")
        self.assertIn("**Stopped early:** `--max-cost: predicted", read_summary("plan-over"))

    def test_lastfm_key_rejected_mid_fetch_still_writes_summary(self):
        self.http.return_value = mock.Mock(status_code=403, json=mock.Mock(return_value={"error": 33, "message": "Pro Required"}))
        with self.assertRaisesRegex(SystemExit, "rejected LASTFM_API_KEY"):
            self.main("--dry-run")
        summary = read_summary("out")
        self.assertIn(
            "**Stopped early:** `Last.fm rejected LASTFM_API_KEY (error 33, Last.fm Pro required): Pro Required Run stopped;", summary
        )
        self.assertIn("- Last.fm: 1 calls, 0 answered from the cache, 0 failed\n", summary)
        self.assertNotIn("Last.fm tags", summary)

    def test_real_run_with_max_jev_calls_zero_exits_before_any_jev_request(self):
        self.write_lastfm(LASTFM_CACHE)
        with self.assertRaisesRegex(SystemExit, r"--max-jev-calls: predicted 2 model call\(s\), over the limit of 0\."):
            self.real_run("--max-jev-calls", "0")
        jev.TypeSafeClient.assert_not_called()

    def test_real_run_minutes_include_the_predicted_lastfm_calls(self):
        cache = json.loads(json.dumps(LASTFM_CACHE))
        del cache["album"]["sleep|dopesmoker"]["cover"]  # one cover lookup: 1 Last.fm call
        self.write_lastfm(cache)
        jev_only = estimates.predict_minutes(jev_calls=2)
        with self.assertRaisesRegex(SystemExit, "--max-minutes: predicted .*Nothing was sent to the model"):
            self.real_run("--max-minutes", repr(jev_only))
        self.assertTrue(self.http.called)  # the Last.fm part was within the cap
        self.sdk.system_one.assert_not_called()

    # -- plan mode and flag parsing -----------------------------------------------------------------

    def test_plan_mode_checks_caps_after_writing_plan(self):
        self.write_lastfm(LASTFM_CACHE)
        with self.assertRaisesRegex(SystemExit, r"--max-jev-calls: predicted 2 .*Plan mode sends nothing\.$"):
            self.main("--dry-run", "--select", "all", "--max-jev-calls", "1")
        self.assertIn("plan.json", os.listdir("out"))
        self.http.assert_not_called()

    def test_caps_must_be_non_negative_numbers(self):
        for flag, value in (("--max-cost", "nan"), ("--max-cost", "-1"), ("--max-minutes", "-0.5"), ("--max-jev-calls", "1.5")):
            with self.subTest(flag=flag, value=value), contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as err:
                cli.parse_args(["p.csv", flag, value])
            self.assertEqual(err.exception.code, 2)
        self.assertEqual(cli.parse_args(["p.csv", "--max-cost", "0.25"]).max_cost, 0.25)
        self.assertIsNone(cli.parse_args(["p.csv"]).max_lastfm_calls)


class HelpTest(unittest.TestCase):
    def test_help_lists_settings_that_exist(self):
        """Every constant the -h epilog names exists in its file, so the list can't go stale silently."""
        text = cli.build_parser().format_help()
        for names, path, _ in cli.SETTINGS:
            module = importlib.import_module(path.removesuffix(".py").replace("/", "."))
            for name in names:
                with self.subTest(name=name, path=path):
                    self.assertTrue(hasattr(module, name))
                    self.assertIn(name, text)

    def test_help_shows_defaults_and_keys(self):
        with mock.patch.dict(os.environ, {"COLUMNS": "80"}):
            text = cli.build_parser().format_help()
        for expected in ("(default: 0.8)", "(default: 7)", "(default: lastfm_cache.json)", "LASTFM_API_KEY", "TYPESAFE_API_KEY"):
            self.assertIn(expected, text)
        self.assertLessEqual(max(map(len, text.splitlines())), 80)


class DemoRunDirTest(unittest.TestCase):
    def test_demo_writes_to_run_dir(self):
        cwd = os.getcwd()
        with tempfile.TemporaryDirectory() as tmp:
            os.chdir(tmp)
            self.addCleanup(os.chdir, cwd)
            with contextlib.redirect_stdout(io.StringIO()):
                cli.main(["--demo", "--run-dir", "out/demo"])
            self.assertEqual(os.listdir("out/demo"), ["dashboard.html"])
            self.assertFalse(os.path.exists("runs"))


if __name__ == "__main__":
    unittest.main()
