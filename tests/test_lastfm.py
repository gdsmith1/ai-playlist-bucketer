import json
import os
import tempfile
import unittest
from unittest import mock

import requests

from bucketer import lastfm
from bucketer.lastfm import LastfmClient, Throttle


def tags_resp(*pairs, **attr):
    return {"toptags": {"tag": [{"name": n, "count": c} for n, c in pairs], "@attr": attr}}


def info_resp(listeners="1000", playcount="5000", similar=("a", "b", "c", "d", "e", "f")):
    return {
        "artist": {
            "name": "Kyuss",
            "stats": {"listeners": listeners, "playcount": playcount},
            "similar": {"artist": [{"name": s} for s in similar]},
            "bio": {"summary": "LONG"},
        }
    }


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.cache_path = os.path.join(self.tmp.name, "lastfm_cache.json")
        env = mock.patch.dict(os.environ, {"LASTFM_API_KEY": "k"})
        env.start()
        self.addCleanup(env.stop)
        self.sleeps = []
        self.p = LastfmClient(cache_path=self.cache_path, sleep=self.sleeps.append)
        self.p.throttle = mock.Mock()
        self.calls = []

    def script(self, fn):
        def fake(params):
            self.calls.append(params)
            return fn(params)

        patcher = mock.patch.object(LastfmClient, "_get_json", side_effect=fake)
        patcher.start()
        self.addCleanup(patcher.stop)

    def methods(self):
        return [c["method"] for c in self.calls]


class TagInfoTest(Base):
    WIKI = 'Stoner rock is slow. <a href="https://x">Read more on Last.fm</a>'

    def test_parses_and_strips_html(self):
        self.script(lambda p: (200, {"tag": {"name": "stoner rock", "total": 9, "reach": 3, "wiki": {"summary": self.WIKI}}}))
        self.assertEqual(self.p.tag_info("Stoner Rock"), {"summary": "Stoner rock is slow.", "reach": 3, "taggings": 9})

    def test_no_wiki_is_empty_summary(self):
        self.script(lambda p: (200, {"tag": {"name": "x", "total": 1, "reach": 1}}))
        self.assertEqual(self.p.tag_info("x")["summary"], "")

    def test_not_found_cached_as_none(self):
        self.script(lambda p: (200, {"error": 6, "message": "no"}))
        self.assertIsNone(self.p.tag_info("zzz"))
        self.assertIsNone(self.p.tag_info("zzz"))
        self.assertEqual(self.methods(), ["tag.getInfo"])

    def test_error_not_cached(self):
        self.script(lambda p: (500, None))
        self.assertIsNone(self.p.tag_info("x"))
        self.assertNotIn("x", self.p.cache.section("tag"))


def album_info(**sizes):
    return {"album": {"name": "Wretch", "image": [{"size": k, "#text": v} for k, v in sizes.items()]}}


class CoverTest(Base):
    def test_prefers_extralarge(self):
        self.script(lambda p: (200, album_info(small="s.jpg", extralarge="xl.jpg", large="l.jpg")))
        self.assertEqual(self.p.lookup_cover("Kyuss", "Wretch"), (lastfm.OK, "xl.jpg"))

    def test_placeholder_image_means_no_cover(self):
        ph = f"https://x/i/u/300x300/{lastfm.PLACEHOLDER_IMAGE_ID}.png"
        self.script(lambda p: (200, album_info(extralarge=ph, large=ph, medium="")))
        status, url = self.p.lookup_cover("Kyuss", "Wretch")
        self.assertEqual((status, url), (lastfm.NOT_FOUND, ""))

    def test_unknown_album_makes_no_call(self):
        self.script(lambda p: (200, album_info()))
        self.assertEqual(self.p.lookup_cover("Kyuss", "[unknown]")[0], lastfm.NOT_FOUND)
        self.assertEqual(self.calls, [])

    def test_fetch_stores_cover_once_in_album_cache(self):
        def respond(p):
            if p["method"] == "album.getTopTags":
                return 200, tags_resp(("stoner rock", 100))
            if p["method"] == "album.getInfo":
                return 200, album_info(extralarge="xl.jpg")
            if p["method"] == "artist.getTopTags":
                return 200, tags_resp(("stoner rock", 100))
            return 200, info_resp()

        self.script(respond)
        self.assertEqual(self.p.fetch("Kyuss", "Wretch").cover, "xl.jpg")
        self.assertEqual(self.p.fetch("Kyuss", "Wretch").cover, "xl.jpg")
        self.assertEqual(self.methods().count("album.getInfo"), 1)

    def test_old_cache_entry_without_cover_is_upgraded_and_missing_art_remembered(self):
        self.p.cache.section("album")["kyuss|wretch"] = {"tags": [{"name": "stoner rock", "count": 100}]}
        self.p.cache.section("artist")["kyuss"] = {"tags": [], "extras": {}}
        self.script(lambda p: (200, album_info()))
        self.assertIsNone(self.p.fetch("Kyuss", "Wretch").cover)
        self.assertEqual(self.p.cache.section("album")["kyuss|wretch"]["cover"], "")
        self.p.fetch("Kyuss", "Wretch")
        self.assertEqual(self.methods().count("album.getInfo"), 1)  # "no art" is remembered, so the second fetch makes no call

    def test_cover_error_not_cached(self):
        self.p.cache.section("album")["kyuss|wretch"] = {"tags": []}
        self.p.cache.section("artist")["kyuss"] = {"tags": [], "extras": {}}
        self.script(lambda p: (500, None))
        self.assertIsNone(self.p.fetch("Kyuss", "Wretch").cover)
        self.assertNotIn("cover", self.p.cache.section("album")["kyuss|wretch"])


class LastfmTest(Base):
    def test_missing_key_stops_at_the_first_request(self):
        self.script(lambda p: self.fail("request sent without a key"))
        with mock.patch.dict(os.environ, {}, clear=True):
            p = LastfmClient(cache_path=self.cache_path)
        with self.assertRaisesRegex(SystemExit, "LASTFM_API_KEY is not set"):
            p.fetch("Kyuss", "Wretch")
        self.assertEqual(self.calls, [])
        self.assertEqual(p.stats["calls"], 0)

    def test_full_fetch_and_tag_cleanup(self):
        def fn(p):
            m = p["method"]
            if m == "album.getTopTags":
                return 200, tags_resp(("Stoner Metal", 100), ("1991", 50), ("seen live", 40), ("Wretch", 30), ("reissue", 20))
            if m == "artist.getTopTags":
                return 200, tags_resp(("stoner rock", 100), ("Kyuss", 90))
            return 200, info_resp()

        self.script(fn)
        e = self.p.fetch("Kyuss", "Wretch (Deluxe Edition)")
        self.assertEqual([t["name"] for t in e.album_tags], ["stoner metal"])
        self.assertEqual([t["name"] for t in e.artist_tags], ["stoner rock"])
        self.assertEqual(e.similar_artists, ["a", "b", "c", "d", "e"])
        self.assertNotIn("track.getTopTags", self.methods())
        self.assertNotIn("bio", str(e))

    def test_album_retry_cleaned_then_original_and_not_found_cached(self):
        def fn(p):
            if p["method"] == "album.getTopTags":
                return 200, (tags_resp(("grunge", 100)) if p["album"] == "Alb (Deluxe Edition)" else tags_resp())
            return 200, {"error": 6, "message": "nf"}

        self.script(fn)
        e = self.p.fetch("Band", "Alb (Deluxe Edition)")
        self.assertEqual(e.album_tags[0]["name"], "grunge")
        self.assertEqual([c["album"] for c in self.calls if c["method"] == "album.getTopTags"], ["Alb", "Alb (Deluxe Edition)"])
        self.assertIsNone(e.artist_tags)
        self.assertIn("band", self.p.cache.section("artist"))
        self.assertEqual(self.p.stats["errors"], 0)

    def test_unknown_album_skips_lookup(self):
        self.script(lambda p: (200, {"error": 6, "message": "nf"}))
        e = self.p.fetch("Band", "Unknown")
        self.assertIsNone(e.album_tags)
        self.assertNotIn("album.getTopTags", self.methods())

    def test_deluxe_and_plain_album_share_cache(self):
        self.script(lambda p: (200, info_resp() if p["method"] == "artist.getInfo" else tags_resp(("grunge", 100))))
        self.p.fetch("Band", "Alb")
        self.p.fetch("Band", "Alb (Remastered 2009)")
        self.assertEqual(self.methods().count("album.getTopTags"), 1)

    def test_error_not_cached(self):
        self.script(lambda p: (200, {"error": 16, "message": "temporary error"}))
        e = self.p.fetch("Band", "Alb")
        self.assertEqual((e.album_tags, e.artist_tags), (None, None))
        self.assertEqual(self.p.stats["errors"], 2)
        self.assertEqual(self.p.cache.section("artist"), {})
        self.assertEqual(self.p.cache.section("album"), {})

    def test_rejected_key_stops_on_first_call(self):
        for code in (10, 26, 33):
            with self.subTest(code=code):
                self.calls.clear()
                self.script(lambda p, code=code: (403, {"error": code, "message": "Pro Required - subscribe"}))
                with self.assertRaises(SystemExit) as ctx:
                    self.p.fetch("Band", "Alb")
                self.assertEqual(len(self.calls), 1)
                self.assertIn(f"error {code}", str(ctx.exception))
                self.assertIn("Pro Required - subscribe", str(ctx.exception))
                self.assertEqual(self.p.cache.section("album"), {})

    def test_rejected_key_flushes_earlier_lookups(self):
        state = {"rejected": False}

        def fn(p):
            if state["rejected"]:
                return 403, {"error": 33, "message": "Pro Required"}
            return 200, info_resp() if p["method"] == "artist.getInfo" else tags_resp(("rock", 100))

        self.script(fn)
        self.p.fetch("Band", "Alb")
        state["rejected"] = True
        with self.assertRaises(SystemExit):
            self.p.fetch("Other", "Record")
        reloaded = LastfmClient(cache_path=self.cache_path)
        self.assertIn("band|alb", reloaded.cache.section("album"))
        self.assertIn("band", reloaded.cache.section("artist"))

    def test_rate_limit_backoff_then_success(self):
        state = {"n": 0}

        def fn(p):
            state["n"] += 1
            if state["n"] <= 2:
                return 200, {"error": 29, "message": "rate"}
            return 200, tags_resp(("rock", 100))

        self.script(fn)
        status, _tags = self.p._top_tags("artist.getTopTags", [("artist", "x")])
        self.assertEqual(status, lastfm.OK)
        self.assertEqual(self.sleeps, [2.0, 4.0])

    def test_rate_limit_persistent_is_error(self):
        self.script(lambda p: (200, {"error": 29}))
        status, _ = self.p._call("artist.getInfo", artist="x")
        self.assertEqual(status, lastfm.ERROR)
        self.assertEqual(self.p.stats["calls"], 5)

    def test_http_failure_is_error(self):
        self.script(lambda p: (503, None))
        self.assertEqual(self.p._call("artist.getInfo", artist="x")[0], lastfm.ERROR)

    def test_artist_shared_across_songs(self):
        def fn(p):
            return 200, info_resp() if p["method"] == "artist.getInfo" else tags_resp(("rock", 100))

        self.script(fn)
        self.p.fetch("Kyuss", "X")
        self.p.fetch("Kyuss; Someone", "Y")
        self.assertEqual(self.methods().count("artist.getTopTags"), 1)
        self.assertEqual(self.methods().count("artist.getInfo"), 1)
        self.assertGreaterEqual(self.p.stats["cache_hits"], 1)

    def test_flush_roundtrip(self):
        self.script(lambda p: (200, info_resp() if p["method"] == "artist.getInfo" else tags_resp(("rock", 100))))
        self.p.fetch("Kyuss", "X")
        self.p.flush()
        p2 = LastfmClient(cache_path=self.cache_path)
        self.assertIn("kyuss", p2.cache.section("artist"))

    def test_default_cache_path_is_lastfm_cache_json_in_cwd(self):
        cwd = os.getcwd()
        os.chdir(self.tmp.name)
        self.addCleanup(os.chdir, cwd)
        self.assertEqual(LastfmClient().cache.path, "lastfm_cache.json")

    def test_cache_path_in_missing_folder_is_created_and_refresh_ignores_it(self):
        path = os.path.join(self.tmp.name, "cache", "lastfm.json")
        p = LastfmClient(cache_path=path)
        p.cache.section("artist")["kyuss"] = {"tags": [], "extras": {}}
        p.flush()
        self.assertIn("kyuss", LastfmClient(cache_path=path).cache.section("artist"))
        fresh = LastfmClient(cache_path=path, refresh=True)
        self.assertEqual(fresh.cache.section("artist"), {})
        fresh.flush()
        with open(path) as f:
            self.assertNotIn("kyuss", json.load(f)["artist"])


class ThrottleTest(unittest.TestCase):
    def test_spaces_calls(self):
        now = [100.0]
        sleeps = []

        def sleep(seconds):
            sleeps.append(seconds)
            now[0] += seconds

        throttle = Throttle(lastfm.LASTFM_MIN_INTERVAL, clock=lambda: now[0], sleep=sleep)
        throttle.wait()  # first call never sleeps
        now[0] += lastfm.LASTFM_MIN_INTERVAL / 2
        throttle.wait()
        now[0] += 5
        throttle.wait()  # already past the interval
        self.assertEqual(sleeps, [lastfm.LASTFM_MIN_INTERVAL / 2])
        self.assertGreaterEqual(lastfm.LASTFM_MIN_INTERVAL, 0.5)  # Last.fm terms: about 2 requests/s at most


class GetJsonTest(Base):
    def resp(self, status, body=None):
        r = mock.Mock(status_code=status)
        if body is None:
            r.json.side_effect = ValueError("no json")
        else:
            r.json.return_value = body
        return r

    def test_success_and_throttled(self):
        self.p.session = mock.Mock()
        self.p.session.get.return_value = self.resp(200, {"ok": 1})
        self.assertEqual(self.p._get_json({"a": 1}), (200, {"ok": 1}))
        self.p.throttle.wait.assert_called_once()
        self.assertIn("timeout", self.p.session.get.call_args.kwargs)

    def test_network_error_never_raises(self):
        self.p.session = mock.Mock()
        self.p.session.get.side_effect = requests.ConnectionError("down")
        self.assertEqual(self.p._get_json({}), (0, None))

    def test_non_json_body(self):
        self.p.session = mock.Mock()
        self.p.session.get.return_value = self.resp(503)
        self.assertEqual(self.p._get_json({}), (503, None))

    def test_retry_adapter_is_mounted_for_transient_statuses(self):
        adapter = self.p.session.get_adapter(lastfm.LASTFM_URL)
        self.assertEqual(adapter.max_retries.total, 4)
        self.assertIn(429, adapter.max_retries.status_forcelist)
        self.assertIn(503, adapter.max_retries.status_forcelist)


OFFLINE_CACHE = {
    "album": {
        "kyuss|wretch": {"tags": [{"name": "stoner rock", "count": 100}], "cover": ""},
        "sleep|dopesmoker": {"tags": []},
    },
    "artist": {"kyuss": {"tags": [{"name": "desert rock", "count": 90}], "extras": {"similar_artists": ["Fu Manchu"], "similar_full": []}}},
    "tag": {"stoner rock": {"summary": "Heavy.", "reach": 5, "taggings": 9}},
}


class OfflineTest(unittest.TestCase):
    """Plan mode: cache only, no key, no request, nothing written; misses are recorded for the prediction."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = os.path.join(tmp.name, "lastfm_cache.json")
        with open(self.path, "w") as f:
            json.dump(OFFLINE_CACHE, f)
        env = mock.patch.dict(os.environ)
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop("LASTFM_API_KEY", None)
        network = mock.patch.object(requests.Session, "request", side_effect=AssertionError("network call"))
        network.start()
        self.addCleanup(network.stop)
        self.p = LastfmClient(cache_path=self.path, offline=True, sleep=self.fail)

    def test_online_needs_the_key_only_for_a_request(self):
        p = LastfmClient(cache_path=self.path, sleep=self.fail)
        e = p.fetch("Kyuss", "Wretch", similar=True)  # album, cover, artist and similar artists all cached
        self.assertEqual([t["name"] for t in e.album_tags], ["stoner rock"])
        self.assertEqual(p.tag_info("stoner rock")["summary"], "Heavy.")
        self.assertEqual(p.stats["calls"], 0)
        with self.assertRaisesRegex(SystemExit, "LASTFM_API_KEY is not set"):
            p.fetch("Sleep", "Holy Mountain")
        self.assertEqual(p.stats["calls"], 0)

    def test_cached_album_is_read_and_nothing_recorded(self):
        e = self.p.fetch("Kyuss", "Wretch (Deluxe Edition)")
        self.assertEqual([t["name"] for t in e.album_tags], ["stoner rock"])
        self.assertEqual(e.similar_artists, ["Fu Manchu"])
        self.assertTrue(self.p.is_cached("Kyuss", "Wretch"))
        self.assertEqual(self.p.missing, {k: set() for k in ("album", "artist", "tag", "cover", "similar")})

    def test_misses_are_recorded_once_and_not_cached(self):
        self.p.fetch("Sleep", "Dopesmoker", similar=True)  # album cached without cover, artist missing
        self.p.fetch("Sleep", "Holy Mountain")
        self.p.fetch("Kyuss", "Wretch", similar=True)  # similar_full cached
        self.assertIsNone(self.p.tag_info("doom"))
        self.assertEqual(self.p.tag_info("stoner rock")["summary"], "Heavy.")
        self.assertEqual(
            self.p.missing,
            {"album": {"sleep|holy mountain"}, "artist": {"sleep"}, "tag": {"doom"}, "cover": {"sleep|dopesmoker"}, "similar": set()},
        )
        self.assertFalse(self.p.is_cached("Sleep", "Dopesmoker"))
        self.assertNotIn("sleep", self.p.cache.section("artist"))
        self.assertEqual(self.p.stats["errors"], 0)

    def test_missing_similar_artists_recorded(self):
        with open(self.path, "w") as f:
            json.dump({"artist": {"kyuss": {"tags": [], "extras": {}}}}, f)
        p = LastfmClient(cache_path=self.path, offline=True)
        self.assertEqual(p.fetch("Kyuss", "Wretch", similar=True).similar_full, [])
        self.assertEqual(p.missing["similar"], {"kyuss"})

    def test_unknown_album_needs_no_call(self):
        self.p.fetch("Kyuss", "")
        self.assertEqual(self.p.missing["album"], set())
        self.assertTrue(self.p.is_cached("Kyuss", ""))

    def test_flush_writes_nothing_and_missing_file_is_not_created(self):
        with open(self.path) as f:
            before = f.read()
        self.p.fetch("Sleep", "Holy Mountain")
        self.p.flush()
        with open(self.path) as f:
            self.assertEqual(f.read(), before)
        missing = os.path.join(os.path.dirname(self.path), "new", "lastfm.json")
        p = LastfmClient(cache_path=missing, offline=True)
        p.fetch("Kyuss", "Wretch")
        p.flush()
        self.assertFalse(os.path.exists(os.path.dirname(missing)))
        self.assertEqual(p.missing["album"], {"kyuss|wretch"})


if __name__ == "__main__":
    unittest.main()


class SimilarFullTest(Base):
    def seed(self):
        self.p.cache.section("artist")["kyuss"] = {"tags": [], "extras": {"similar_artists": ["a"]}}

    def similar_resp(self):
        return {"similarartists": {"artist": [{"name": "Fu Manchu", "match": "0.9"}, {"name": "Unida", "match": "0.5"}]}}

    def test_old_entry_upgraded_once(self):
        self.seed()
        self.script(lambda p: (200, self.similar_resp()))
        expected = [{"name": "Fu Manchu", "match": 0.9}, {"name": "Unida", "match": 0.5}]
        self.assertEqual(self.p.similar_artists("Kyuss"), expected)
        self.assertEqual(self.p.similar_artists("Kyuss"), expected)
        self.assertEqual(self.methods(), ["artist.getSimilar"])
        self.assertEqual(self.p.cache.section("artist")["kyuss"]["extras"]["similar_artists"], ["a"])

    def test_error_not_cached(self):
        self.seed()
        self.script(lambda p: (500, None))
        self.assertEqual(self.p.similar_artists("Kyuss"), [])
        self.assertNotIn("similar_full", self.p.cache.section("artist")["kyuss"]["extras"])

    def test_not_found_remembered_as_empty(self):
        self.seed()
        self.script(lambda p: (200, {"error": 6, "message": "no"}))
        self.assertEqual(self.p.similar_artists("Kyuss"), [])
        self.assertEqual(self.p.cache.section("artist")["kyuss"]["extras"]["similar_full"], [])

    def test_unknown_artist_makes_no_call(self):
        self.script(lambda p: (200, self.similar_resp()))
        self.assertEqual(self.p.similar_artists("Nobody"), [])
        self.assertEqual(self.calls, [])


class FetchSimilarTest(Base):
    def script_all(self):
        def answer(p):
            if p["method"] == "artist.getSimilar":
                return 200, {"similarartists": {"artist": [{"name": "Unida", "match": "0.5"}]}}
            if p["method"].endswith("getTopTags"):
                return 200, tags_resp(("stoner rock", 100))
            return 200, info_resp()

        self.script(answer)

    def test_fetch_without_flag_makes_no_similar_call(self):
        self.script_all()
        self.assertEqual(self.p.fetch("Kyuss", "Wretch").similar_full, [])
        self.assertNotIn("artist.getSimilar", self.methods())

    def test_fetch_with_flag_returns_and_caches_similar(self):
        self.script_all()
        self.assertEqual(self.p.fetch("Kyuss", "Wretch", similar=True).similar_full, [{"name": "Unida", "match": 0.5}])
        self.assertEqual(self.p.fetch("Kyuss", "Wretch").similar_full, [{"name": "Unida", "match": 0.5}])
        self.assertEqual(self.methods().count("artist.getSimilar"), 1)
