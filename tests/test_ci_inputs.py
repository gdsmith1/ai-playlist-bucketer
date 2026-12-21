import os
import tempfile
import unittest
from unittest import mock

import requests

from bucketer import ci_inputs
from bucketer.ci_inputs import Rejected, download, find_upload, validate_csv

# Issue-form bodies as GitHub renders them: "### <label>", a blank line, then the value; an upload is a Markdown link,
# an empty field is "_No response_" and a ticked checkbox "- [X] <label>". Built from the documented format; replace or
# add a body copied from a real request (`gh issue view <n> --json body`) once the form exists (#26).
URL = "https://github.com/user-attachments/files/24680135/playlist.csv"
CONSENT = (
    "### Consent\n\n- [X] Your playlist, dashboards and results are public on GitHub Pages until about a week after this request closes."
)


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
        self.status_code, self.headers, self.error = status, headers or {}, error
        self.read = 0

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


class FindUploadTest(unittest.TestCase):
    def rejected(self, text):
        with self.assertRaises(Rejected) as ctx:
            find_upload(text)
        return str(ctx.exception)

    def test_valid_body(self):
        self.assertEqual(find_upload(VALID), URL)
        self.assertEqual(find_upload(VALID.replace("\n", "\r\n")), URL)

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
        session.get.assert_called_once_with(URL, stream=True, timeout=ci_inputs.TIMEOUT, allow_redirects=True)

    def test_session_ignores_netrc_and_limits_redirects(self):
        session = ci_inputs.make_session()
        self.assertFalse(session.trust_env)
        self.assertEqual(session.max_redirects, ci_inputs.MAX_REDIRECTS)
        self.assertNotIn("Authorization", session.headers)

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
        with (
            mock.patch.dict(os.environ, env),
            mock.patch.object(ci_inputs, "make_session", return_value=session_returning(response)),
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

    def test_rejected_writes_message(self):
        self.assertEqual(self.run_main(body("_No response_"), FakeResponse()), "accepted=false\n")
        with open(self.message) as f:
            self.assertEqual(f.read(), ci_inputs.MISSING_UPLOAD + "\n")
        self.assertFalse(os.path.exists(self.csv))


if __name__ == "__main__":
    unittest.main()
