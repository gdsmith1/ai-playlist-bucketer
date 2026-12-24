import json
import os
import tempfile
import unittest
from unittest import mock

import requests
from requests.models import REDIRECT_STATI
from requests.structures import CaseInsensitiveDict

from bucketer import ci_inputs, ci_request
from bucketer.ci_inputs import Rejected, download, find_upload, validate_csv

# Issue-form bodies as GitHub renders them: "### <label>", a blank line, then the value; an upload is a Markdown link,
# an empty field is "_No response_" and a ticked checkbox "- [x] <label>". REAL_BODY is a real request's body exactly as
# `gh api repos/<owner>/<repo>/issues/<n> --jq .body` returns it (LF line ends, no trailing newline), with the consent
# line updated to the current form's text; `body` rebuilds it.
URL = "https://github.com/user-attachments/files/24680135/playlist.csv"
REAL_URL = "https://github.com/user-attachments/files/36785761/blend-playlist.csv"
REAL_BODY = (
    "### Playlist CSV\n\n"
    "[blend-playlist.csv](https://github.com/user-attachments/files/36785761/blend-playlist.csv)\n\n"
    "### Consent\n\n"
    "- [x] I understand that my playlist, dashboards and results will be public."
)
CONSENT = "### Consent\n\n- [x] I understand that my playlist, dashboards and results will be public."


def body(upload: str) -> str:
    return f"### Playlist CSV\n\n{upload}\n\n{CONSENT}"


VALID = body(f"[playlist.csv]({URL})")
CSV = (
    "Artist(s) Name,Track Name,Album Name,Release Date,Length,ISRC\n"
    "Kyuss , Gardenia , Welcome to Sky Valley , 1994-06-28 , 00:06:54 , USEE19400001\n"
)


class FakeResponse:
    def __init__(self, chunks=None, status=200, headers=None, error=None):
        self.chunks = [CSV.encode()] if chunks is None else chunks
        self.status_code, self.headers, self.error = status, CaseInsensitiveDict(headers), error
        self.read = 0

    @property
    def is_redirect(self):
        return "location" in self.headers and self.status_code in REDIRECT_STATI

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def iter_content(self, size):
        for chunk in self.chunks:
            if self.error:
                raise self.error
            self.read += len(chunk)
            yield chunk


def session_returning(response):
    session = mock.Mock()
    session.get.return_value = response
    return session


FILE_HOST_URL = "https://objects.githubusercontent.com/github-production-repository-file-0/1/24680135"


def redirect(location, status=302):
    return FakeResponse(chunks=[], status=status, headers={"Location": location})


class FindUploadTest(unittest.TestCase):
    def rejected(self, text):
        with self.assertRaises(Rejected) as ctx:
            find_upload(text)
        return str(ctx.exception)

    def test_valid_body(self):
        self.assertEqual(find_upload(VALID), URL)
        self.assertEqual(find_upload(VALID.replace("\n", "\r\n")), URL)

    def test_fixture_helper_matches_a_real_body(self):
        self.assertEqual(body(f"[blend-playlist.csv]({REAL_URL})"), REAL_BODY)

    def test_no_upload(self):
        self.assertEqual(self.rejected(body("_No response_")), ci_inputs.MISSING_UPLOAD)
        self.assertEqual(self.rejected(CONSENT), ci_inputs.MISSING_UPLOAD)
        self.assertEqual(self.rejected(""), ci_inputs.MISSING_UPLOAD)

    def test_upload_under_another_heading_does_not_count(self):
        self.assertEqual(self.rejected(f"### Notes\n\n[playlist.csv]({URL})\n\n{CONSENT}"), ci_inputs.MISSING_UPLOAD)

    def test_two_uploads(self):
        two = body(f"[a.csv]({URL})\n[b.csv](https://github.com/user-attachments/files/24680136/b.csv)")
        self.assertEqual(self.rejected(two), ci_inputs.MULTIPLE_UPLOADS)
        twice = f"{VALID}\n\n### Playlist CSV\n\n[b.csv]({URL})"
        self.assertEqual(self.rejected(twice), ci_inputs.MULTIPLE_UPLOADS)

    def test_non_attachment_and_other_hosts(self):
        for url in [
            "https://github.com/user-attachments/assets/24680135/playlist.csv",
            "https://github.com/gdsmith1/jev-playlist-bucketer/raw/main/playlist.csv",
            "https://github.com.evil.example/user-attachments/files/1/playlist.csv",
            "https://evil.example/user-attachments/files/1/playlist.csv",
            "http://github.com/user-attachments/files/1/playlist.csv",
            "https://github.com/user-attachments/files/1/../../evil/playlist.csv",
            "https://github.com/user-attachments/files/1/playlist.csv?redirect=https://evil.example",
            "https://github.com/user-attachments/files/abc/playlist.csv",
            "javascript:alert(1)",
            "file:///etc/passwd",
        ]:
            with self.subTest(url=url):
                self.assertEqual(self.rejected(body(f"[playlist.csv]({url})")), ci_inputs.WRONG_HOST)

    def test_messages_never_echo_body_text(self):
        for text in [body("[x](https://evil.example/@someone)"), body("_No response_ @someone")]:
            self.assertNotIn("someone", self.rejected(text))


class DownloadTest(unittest.TestCase):
    def test_fetches_the_github_url_without_auth(self):
        session = session_returning(FakeResponse())
        self.assertEqual(download(URL, session), CSV.encode())
        session.get.assert_called_once_with(URL, stream=True, timeout=ci_inputs.TIMEOUT, allow_redirects=False)

    def test_session_ignores_netrc(self):
        session = ci_inputs.make_session()
        self.assertFalse(session.trust_env)
        self.assertNotIn("Authorization", session.headers)

    def test_follows_redirects_to_the_file_host(self):
        for location, final in [
            (FILE_HOST_URL + "?X-Amz-Signature=abc", FILE_HOST_URL + "?X-Amz-Signature=abc"),
            ("/user-attachments/files/24680135/moved.csv", "https://github.com/user-attachments/files/24680135/moved.csv"),
        ]:
            with self.subTest(location=location):
                session = mock.Mock()
                session.get.side_effect = [redirect(location), FakeResponse()]
                self.assertEqual(download(URL, session), CSV.encode())
                kwargs = {"stream": True, "timeout": ci_inputs.TIMEOUT, "allow_redirects": False}
                self.assertEqual(session.get.call_args_list, [mock.call(URL, **kwargs), mock.call(final, **kwargs)])

    def test_refuses_redirects_off_the_allow_list(self):
        for location in [
            "https://evil.example/playlist.csv",
            "http://objects.githubusercontent.com/github-production-repository-file-0/1/24680135",
            "https://objects.githubusercontent.com.evil.example/x",
            "https://user@objects.githubusercontent.com/x",
            "https://objects.githubusercontent.com:8443/x",
            "//evil.example/x",
            "https://[objects.githubusercontent.com/x",
        ]:
            with self.subTest(location=location):
                session = mock.Mock()
                session.get.side_effect = [redirect(location), FakeResponse()]
                with self.assertRaises(Rejected) as ctx:
                    download(URL, session)
                self.assertEqual(str(ctx.exception), ci_inputs.BAD_REDIRECT)
                self.assertEqual(session.get.call_count, 1)

    def test_refuses_a_fourth_redirect(self):
        session = mock.Mock()
        session.get.side_effect = [redirect(FILE_HOST_URL, status) for status in (301, 302, 307, 308)] + [FakeResponse()]
        with self.assertRaises(Rejected) as ctx:
            download(URL, session)
        self.assertEqual(str(ctx.exception), ci_inputs.BAD_REDIRECT)
        self.assertEqual(session.get.call_count, ci_inputs.MAX_REDIRECTS + 1)

    def test_redirect_message_never_echoes_the_location(self):
        session = mock.Mock()
        session.get.side_effect = [redirect("https://evil.example/@someone")]
        with self.assertRaises(Rejected) as ctx:
            download(URL, session)
        self.assertNotIn("someone", str(ctx.exception))
        self.assertNotIn("evil", str(ctx.exception))

    def test_refuses_unchecked_url(self):
        session = session_returning(FakeResponse())
        with self.assertRaises(Rejected):
            download("https://evil.example/x.csv", session)
        session.get.assert_not_called()

    def test_oversize_stops_reading(self):
        response = FakeResponse(chunks=[b"x" * ci_inputs.CHUNK] * 200)
        with mock.patch.object(ci_inputs, "MAX_BYTES", 3 * ci_inputs.CHUNK), self.assertRaises(Rejected) as ctx:
            download(URL, session_returning(response))
        self.assertEqual(str(ctx.exception), ci_inputs.TOO_BIG)
        self.assertEqual(response.read, 4 * ci_inputs.CHUNK)

    def test_oversize_content_length_rejected_before_reading(self):
        response = FakeResponse(headers={"Content-Length": str(ci_inputs.MAX_BYTES + 1)})
        with self.assertRaises(Rejected) as ctx:
            download(URL, session_returning(response))
        self.assertEqual(str(ctx.exception), ci_inputs.TOO_BIG)
        self.assertEqual(response.read, 0)

    def test_http_error_and_transport_error(self):
        for response in [FakeResponse(status=404), FakeResponse(error=requests.ConnectionError())]:
            with self.subTest(status=response.status_code):
                with self.assertRaises(Rejected) as ctx:
                    download(URL, session_returning(response))
                self.assertEqual(str(ctx.exception), ci_inputs.DOWNLOAD_FAILED)
        session = mock.Mock()
        session.get.side_effect = requests.Timeout()
        with self.assertRaises(Rejected):
            download(URL, session)


class ValidateCsvTest(unittest.TestCase):
    def rejected(self, data):
        with self.assertRaises(Rejected) as ctx:
            validate_csv(data)
        return str(ctx.exception)

    def test_valid_csv_with_bom_and_spaced_header(self):
        self.assertEqual(validate_csv(CSV.encode()), CSV)
        self.assertEqual(validate_csv(b"\xef\xbb\xbf" + CSV.encode()), CSV)
        spaced = CSV.replace(",", " , ", 5)
        self.assertEqual(validate_csv(spaced.encode()), spaced)

    def test_bad_header(self):
        self.assertEqual(self.rejected(b"name,artist\nKyuss , Gardenia , Welcome , 1994\n"), ci_inputs.WRONG_HEADER)
        self.assertEqual(self.rejected(b""), ci_inputs.WRONG_HEADER)

    def test_no_rows(self):
        self.assertEqual(self.rejected(CSV.splitlines(keepends=True)[0].encode() + b"\n\n"), ci_inputs.NO_ROWS)
        with mock.patch("sys.stderr"):
            self.assertEqual(self.rejected(CSV.splitlines(keepends=True)[0].encode() + b"garbage\n"), ci_inputs.NO_ROWS)

    def test_not_utf8(self):
        self.assertEqual(self.rejected(CSV.encode("utf-16")), ci_inputs.NOT_UTF8)


class MainTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.csv, self.message, self.output = (os.path.join(tmp.name, n) for n in ("playlist.csv", "rejection.md", "output"))

    def run_main(self, issue_body, response):
        env = {"ISSUE_BODY": issue_body, "GITHUB_OUTPUT": self.output}
        self.session = session_returning(response)
        with (
            mock.patch.dict(os.environ, env),
            mock.patch.object(ci_inputs, "make_session", return_value=self.session),
            mock.patch("sys.stderr"),
        ):
            ci_inputs.main(["request", "--csv", self.csv, "--message", self.message])
        with open(self.output) as f:
            return f.read()

    def test_accepted_writes_csv(self):
        self.assertEqual(self.run_main(VALID, FakeResponse()), "accepted=true\n")
        with open(self.csv, newline="") as f:
            self.assertEqual(f.read(), CSV)
        self.assertFalse(os.path.exists(self.message))

    def test_real_body_accepted(self):
        self.assertEqual(self.run_main(REAL_BODY, FakeResponse()), "accepted=true\n")
        self.session.get.assert_called_once_with(REAL_URL, stream=True, timeout=ci_inputs.TIMEOUT, allow_redirects=False)
        with open(self.csv, newline="") as f:
            self.assertEqual(f.read(), CSV)

    def test_rejected_writes_message(self):
        self.assertEqual(self.run_main(body("_No response_"), FakeResponse()), "accepted=false\n")
        with open(self.message) as f:
            self.assertEqual(f.read(), ci_inputs.MISSING_UPLOAD + "\n")
        self.assertFalse(os.path.exists(self.csv))


# Run command comments.
RECOMMENDED = {
    "stoner_rock": {"description": "Albums tagged stoner rock.", "tags": ["stoner rock"], "albums": 3, "songs": 9},
    "post_punk": {"description": "Albums tagged post-punk.", "tags": ["post-punk"], "albums": 2, "songs": 5},
    "shoegaze": {"description": "Albums tagged shoegaze.", "tags": ["shoegaze"], "albums": 1, "songs": 2},
}
JSON_URL = "https://github.com/user-attachments/files/24680199/custom.json"
CUSTOM = {"desert": {"description": " Heavy, fuzzy desert rock. ", "tags": ["ignored"]}}
FENCED = "```json\n" + json.dumps(CUSTOM, indent=2) + "\n```"
ATTACHED = f"[custom.json]({JSON_URL})"


class RunMainTest(unittest.TestCase):
    """`run` end to end: comment in COMMENT_BODY, outputs in GITHUB_OUTPUT, custom JSON and message files."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.recommended, self.custom, self.message, self.output = (
            os.path.join(tmp.name, n) for n in ("recommended_buckets.json", "custom.json", "rejection.md", "output")
        )
        with open(self.recommended, "w") as f:
            json.dump(RECOMMENDED, f)

    def run_main(self, comment, response=None):
        session = session_returning(response or FakeResponse(chunks=[json.dumps(CUSTOM).encode()]))
        env = {"COMMENT_BODY": comment, "GITHUB_OUTPUT": self.output}
        with (
            mock.patch.dict(os.environ, env),
            mock.patch.object(ci_inputs, "make_session", return_value=session),
            mock.patch("sys.stderr"),
        ):
            ci_inputs.main(["run", "--recommended", self.recommended, "--custom", self.custom, "--message", self.message])
        self.session = session
        with open(self.output) as f:
            return dict(line.split("=", 1) for line in f.read().splitlines())

    def accepted(self, comment, select, custom=None, response=None):
        self.assertEqual(self.run_main(comment, response), {"accepted": "true", "select": select, "custom": "true" if custom else "false"})
        self.assertFalse(os.path.exists(self.message))
        if custom is None:
            self.assertFalse(os.path.exists(self.custom))
        else:
            with open(self.custom) as f:
                self.assertEqual(json.load(f), custom)

    def rejected(self, comment, response=None):
        self.assertEqual(self.run_main(comment, response), {"accepted": "false", "select": "", "custom": "false"})
        self.assertFalse(os.path.exists(self.custom))
        with open(self.message) as f:
            return f.read().removesuffix("\n")

    # The four rows of the Run command table.
    def test_recommended_selects_all(self):
        self.accepted("/run recommended", "all")
        self.accepted("\r\n  /run   recommended  \r\n\r\n", "all")

    def test_recommended_names(self):
        self.accepted("/run recommended stoner_rock,shoegaze", "stoner_rock,shoegaze")
        self.accepted("/run recommended stoner_rock, shoegaze, stoner_rock", "stoner_rock,shoegaze")

    def test_custom_only_fenced_block(self):
        self.accepted(f"/run\n\n{FENCED}\n", "", {"desert": {"description": "Heavy, fuzzy desert rock."}})
        self.session.get.assert_not_called()
        self.accepted("/run\n```\n" + json.dumps(CUSTOM) + "\n```", "", {"desert": {"description": "Heavy, fuzzy desert rock."}})
        self.accepted(f"/run\r\n{FENCED}".replace("\n", "\r\n"), "", {"desert": {"description": "Heavy, fuzzy desert rock."}})

    def test_the_example_in_the_dry_run_comment_is_accepted(self):
        example = ci_request.RUN_COMMANDS.split("\n````\n")[1]  # the comment inside the four-backtick block
        custom = json.loads(example.split("```json\n")[1].removesuffix("\n```"))
        self.accepted(example, "", custom)
        self.accepted(example.replace("/run", "/run recommended shoegaze", 1), "shoegaze", custom)

    def test_custom_only_attachment(self):
        self.accepted(f"/run\n\n{ATTACHED}\n", "", {"desert": {"description": "Heavy, fuzzy desert rock."}})
        self.session.get.assert_called_once_with(JSON_URL, stream=True, timeout=ci_inputs.TIMEOUT, allow_redirects=False)
        bom = FakeResponse(chunks=[b"\xef\xbb\xbf" + json.dumps(CUSTOM).encode()])
        self.accepted(f"/run\n{ATTACHED}", "", {"desert": {"description": "Heavy, fuzzy desert rock."}}, response=bom)

    def test_recommended_names_and_custom(self):
        expected = {"desert": {"description": "Heavy, fuzzy desert rock."}}
        self.accepted(f"/run recommended post_punk,shoegaze\n{FENCED}", "post_punk,shoegaze", expected)
        self.accepted(f"/run recommended post_punk\n\n{ATTACHED}", "post_punk", expected)
        self.accepted(f"/run recommended\n{FENCED}", "all", expected)

    # Custom bucket validation.
    def test_other_is_renamed(self):
        both = {"other": {"description": "Misc."}, "other_genre": {"description": "Taken."}}
        self.accepted(
            f"/run\n```json\n{json.dumps(both)}\n```",
            "",
            {"other_genre_2": {"description": "Misc."}, "other_genre": {"description": "Taken."}},
        )
        self.accepted('/run\n```json\n{"other": {"description": "Misc."}}\n```', "", {"other_genre": {"description": "Misc."}})

    def test_malformed_json(self):
        for block in ["{not json", "[]", '"text"', "", "[" * 100000, '{"a": 1']:
            with self.subTest(block=block[:20]):
                self.assertEqual(self.rejected(f"/run\n```json\n{block}\n```"), ci_inputs.MALFORMED_JSON)
        self.assertEqual(self.rejected(f"/run\n```json\n{json.dumps(CUSTOM)}"), ci_inputs.MALFORMED_JSON)
        for data in [b"{not json", "{}".encode("utf-16")]:
            with self.subTest(data=data):
                self.assertEqual(self.rejected(f"/run\n{ATTACHED}", FakeResponse(chunks=[data])), ci_inputs.MALFORMED_JSON)

    def test_load_custom_rejections(self):
        for custom in [{"a": {"description": " "}}, {"a": "text"}, {"a": {}}, {"post_punk": {"description": "Mine."}}]:
            with self.subTest(custom=custom):
                comment = f"/run recommended post_punk\n```json\n{json.dumps(custom)}\n```"
                self.assertEqual(self.rejected(comment), ci_inputs.INVALID_CUSTOM)

    def test_custom_name_matching_unselected_recommended_bucket_is_allowed(self):
        self.accepted(
            '/run recommended shoegaze\n```json\n{"post_punk": {"description": "Mine."}}\n```',
            "shoegaze",
            {"post_punk": {"description": "Mine."}},
        )

    def test_bad_custom_names(self):
        for key in ["Post Rock", "post-rock", "post__rock", "_a", "a_", "--threshold", "a,b", "a b", "", "émo", "a\nb"]:
            with self.subTest(key=key):
                comment = f"/run\n```json\n{json.dumps({key: {'description': 'd'}})}\n```"
                self.assertEqual(self.rejected(comment), ci_inputs.BAD_NAME)

    def test_empty_custom_and_nothing_selected(self):
        self.assertEqual(self.rejected("/run"), ci_inputs.NO_BUCKETS)
        self.assertEqual(self.rejected("/run\n```json\n{}\n```"), ci_inputs.NO_BUCKETS)
        self.assertEqual(self.rejected("/run recommended none"), ci_inputs.NO_BUCKETS)
        with open(self.recommended, "w") as f:
            json.dump({}, f)
        self.assertEqual(self.rejected("/run recommended"), ci_inputs.NO_BUCKETS)

    # Attachments.
    def test_attachment_host_allow_list(self):
        for url in [
            "https://evil.example/user-attachments/files/1/custom.json",
            "https://github.com/user-attachments/assets/1/custom.json",
            "https://github.com/user-attachments/files/1/custom.json?x=1",
            "http://github.com/user-attachments/files/1/custom.json",
        ]:
            with self.subTest(url=url):
                self.assertEqual(self.rejected(f"/run\n[custom.json]({url})"), ci_inputs.CUSTOM_WRONG_HOST)
                self.session.get.assert_not_called()

    def test_attachment_must_be_json(self):
        url = "https://github.com/user-attachments/files/1/custom.txt"
        self.assertEqual(self.rejected(f"/run\n[custom.txt]({url})"), ci_inputs.NOT_JSON_FILE)
        self.session.get.assert_not_called()

    def test_attachment_download_failures(self):
        with mock.patch.object(ci_inputs, "MAX_BYTES", 10):
            self.assertEqual(self.rejected(f"/run\n{ATTACHED}"), ci_inputs.CUSTOM_TOO_BIG)
        self.assertEqual(self.rejected(f"/run\n{ATTACHED}", FakeResponse(status=404)), ci_inputs.CUSTOM_DOWNLOAD_FAILED)
        failing = FakeResponse(error=requests.ConnectionError())
        self.assertEqual(self.rejected(f"/run\n{ATTACHED}", failing), ci_inputs.CUSTOM_DOWNLOAD_FAILED)
        moved = redirect("https://evil.example/custom.json")
        self.assertEqual(self.rejected(f"/run\n{ATTACHED}", moved), ci_inputs.CUSTOM_BAD_REDIRECT)

    def test_two_custom_sources(self):
        second = "https://github.com/user-attachments/files/24680200/more.json"
        for comment in [f"/run\n{FENCED}\n{ATTACHED}", f"/run\n{FENCED}\n{FENCED}", f"/run\n{ATTACHED}\n[more.json]({second})"]:
            with self.subTest(comment=comment):
                self.assertEqual(self.rejected(comment), ci_inputs.MULTIPLE_CUSTOM)

    # Bucket names after `recommended`.
    def test_unknown_bucket_names(self):
        for comment in [
            "/run recommended doom",
            "/run recommended post_punk,doom",
            "/run recommended Post_Punk",
            "/run recommended post_punk,",
        ]:
            with self.subTest(comment=comment):
                message = self.rejected(comment)
                self.assertEqual(message, ci_inputs.UNKNOWN_BUCKET.format(names="`stoner_rock`, `post_punk`, `shoegaze`"))
                self.assertNotIn("doom", message)

    # Flags and extra text.
    def test_flags_are_rejected(self):
        for comment in [
            "/run recommended --threshold 0.1",
            "/run --threshold=0.1",
            "/run recommended post_punk,--threshold",
            "/run recommended -t 0.1",
            "/run recommended \u2014threshold 0.1",
            f"/run recommended\n--threshold 0.1\n{FENCED}",
            "/run recommended\nplease use --yes",
        ]:
            with self.subTest(comment=comment):
                self.assertEqual(self.rejected(comment), ci_inputs.FLAG_TEXT)

    def test_flag_text_inside_a_description_is_just_text(self):
        custom = {"desert": {"description": "Not a flag: --threshold 0"}}
        self.accepted(f"/run\n```json\n{json.dumps(custom)}\n```", "", custom)

    def test_not_a_run_command(self):
        for comment in ["", "  \n", "run recommended", "/running", "Please /run recommended", "/RUN recommended"]:
            with self.subTest(comment=comment):
                self.assertEqual(self.rejected(comment), ci_inputs.NOT_A_COMMAND)

    def test_bad_run_line(self):
        for comment in ["/run all", "/run recommended post_punk please", "/run recommend", "/run Recommended"]:
            with self.subTest(comment=comment):
                self.assertEqual(self.rejected(comment), ci_inputs.BAD_COMMAND)

    def test_extra_text(self):
        for comment in [
            "/run recommended\nthanks!",
            f"/run\nhere it is: {ATTACHED}",
            f"/run\n{FENCED}\nthanks",
            "/run\n```yaml\ndesert: {}\n```",
            "/run recommended\n/run recommended",
        ]:
            with self.subTest(comment=comment):
                self.assertEqual(self.rejected(comment), ci_inputs.EXTRA_TEXT)

    def test_messages_never_echo_comment_text(self):
        for comment in [
            "/run recommended @someone",
            "/run recommended someone",
            "/run --someone",
            "/run\n@someone",
            '/run\n```json\n{"someone": {"description": ""}}\n```',
            "/run\n```json\n@someone\n```",
            "/run\n[someone.json](https://evil.example/someone.json)",
        ]:
            with self.subTest(comment=comment):
                self.assertNotIn("someone", self.rejected(comment))


if __name__ == "__main__":
    unittest.main()
