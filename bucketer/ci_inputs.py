"""Untrusted request input for the GitHub Actions workflows, parsed in Python so no requester text reaches a `run:` line.

`python -m bucketer.ci_inputs request --csv PATH --message PATH` reads the issue body from the ISSUE_BODY environment
variable, finds the playlist upload under the form's "Playlist CSV" heading, downloads it from GitHub and validates it.
Accepted: the CSV is written to --csv. Rejected: a short message for the bot comment is written to --message. Either way
the exit code is 0 and `accepted=true|false` is appended to $GITHUB_OUTPUT; only crashes exit non-zero. Nothing from the
body is ever printed, shelled out or evaluated.
"""

import argparse
import os
import re
import sys
import time

import requests

from .pipeline import SPOTLISTR_COLUMNS, PlaylistError, split_lines

BODY_ENV = "ISSUE_BODY"
# The issue form's upload field label (.github/ISSUE_TEMPLATE/bucket-request.yml); the body shows it as "### Playlist CSV".
UPLOAD_LABEL = "Playlist CSV"
ATTACHMENT_PREFIX = "https://github.com/user-attachments/files/"
# github.com/user-attachments/files/<numeric id>/<file name>; anything else (query, fragment, extra path) is refused.
ATTACHMENT_URL = re.compile(r"https://github\.com/user-attachments/files/\d+/[^/?#\s\\]+")
MAX_BYTES = 5 * 1024 * 1024
TIMEOUT = (10, 30)  # connect, read (seconds per socket operation)
DEADLINE = 120  # seconds for the whole download
MAX_REDIRECTS = 3  # github.com redirects once, to a pre-signed URL valid for about 5 minutes
CHUNK = 64 * 1024

HEADING = re.compile(r"###\s+(.*?)\s*")
LINK = re.compile(r"\[[^\]\n]*\]\(([^)\s]*)\)")

AGAIN = "Please open a new request: editing this one doesn't start a new check."
MISSING_UPLOAD = f"No playlist CSV is attached under **{UPLOAD_LABEL}**. {AGAIN}"
MULTIPLE_UPLOADS = f"More than one file is attached under **{UPLOAD_LABEL}**; attach exactly one Spotlistr CSV. {AGAIN}"
WRONG_HOST = (
    f"The playlist must be a file uploaded to the issue form (a `{ATTACHMENT_PREFIX}` link); other links aren't downloaded. {AGAIN}"
)
TOO_BIG = f"The playlist CSV is larger than {MAX_BYTES // (1024 * 1024)} MB. {AGAIN}"
DOWNLOAD_FAILED = "The playlist CSV couldn't be downloaded from GitHub. The owner can re-run the check."
NOT_UTF8 = f"The playlist CSV isn't UTF-8 text. {AGAIN}"
WRONG_HEADER = (
    f"The playlist CSV doesn't start with the Spotlistr header `{','.join(SPOTLISTR_COLUMNS)}`. "
    f"Upload the file exported from https://www.spotlistr.com/ unchanged. {AGAIN}"
)
NO_ROWS = f"The playlist CSV has the header but no songs. {AGAIN}"


class Rejected(Exception):
    """The request can't be used; the message is safe to post as a comment (it never contains requester text)."""


def find_upload(body: str) -> str:
    """The upload URL under the "### Playlist CSV" heading (the section ends at the next "### " heading)."""
    sections: list[list[str]] = []
    current = None
    for line in body.splitlines():
        heading = HEADING.fullmatch(line)
        if heading:
            current = [] if heading.group(1) == UPLOAD_LABEL else None
            if current is not None:
                sections.append(current)
        elif current is not None:
            current.append(line)
    if not sections:
        raise Rejected(MISSING_UPLOAD)
    urls = [url for section in sections for url in LINK.findall("\n".join(section))]
    if not urls:
        raise Rejected(MISSING_UPLOAD)
    if len(urls) > 1:
        raise Rejected(MULTIPLE_UPLOADS)
    if not ATTACHMENT_URL.fullmatch(urls[0]):
        raise Rejected(WRONG_HOST)
    return urls[0]


def make_session() -> requests.Session:
    session = requests.Session()
    session.trust_env = False  # no ~/.netrc credentials and no proxy settings from the environment
    session.max_redirects = MAX_REDIRECTS
    return session


def download(url: str, session: requests.Session) -> bytes:
    """Fetch an attachment URL already checked by `find_upload`, stopping past MAX_BYTES. No auth header is sent."""
    if not ATTACHMENT_URL.fullmatch(url):
        raise Rejected(WRONG_HOST)
    deadline = time.monotonic() + DEADLINE
    try:
        with session.get(url, stream=True, timeout=TIMEOUT, allow_redirects=True) as response:
            if response.status_code != 200:
                raise Rejected(DOWNLOAD_FAILED)
            length = response.headers.get("Content-Length", "")
            if length.isdigit() and int(length) > MAX_BYTES:
                raise Rejected(TOO_BIG)
            data = bytearray()
            for chunk in response.iter_content(CHUNK):
                data += chunk
                if len(data) > MAX_BYTES:
                    raise Rejected(TOO_BIG)
                if time.monotonic() > deadline:
                    raise Rejected(DOWNLOAD_FAILED)
    except requests.RequestException:
        raise Rejected(DOWNLOAD_FAILED) from None
    return bytes(data)


def validate_csv(data: bytes) -> str:
    """The CSV as text (UTF-8, BOM dropped) if it has the Spotlistr header and at least one song row."""
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise Rejected(NOT_UTF8) from None
    try:
        _, rows = split_lines(text.splitlines(keepends=True))
    except PlaylistError:
        raise Rejected(WRONG_HEADER) from None
    if not rows:
        raise Rejected(NO_ROWS)
    return text


def fetch_request_csv(body: str, session: requests.Session) -> str:
    return validate_csv(download(find_upload(body), session))


def write_output(name: str, value: str) -> None:
    path = os.environ.get("GITHUB_OUTPUT")
    if path:
        with open(path, "a") as f:
            f.write(f"{name}={value}\n")


def request_command(args: argparse.Namespace) -> None:
    try:
        text = fetch_request_csv(os.environ.get(BODY_ENV, ""), make_session())
    except Rejected as rejection:
        with open(args.message, "w") as f:
            f.write(str(rejection) + "\n")
        write_output("accepted", "false")
        print(f"rejected: {rejection}", file=sys.stderr)
        return
    with open(args.csv, "w", encoding="utf-8", newline="") as f:
        f.write(text)
    write_output("accepted", "true")
    print(f"accepted: wrote {args.csv}", file=sys.stderr)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="python -m bucketer.ci_inputs", description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    request = commands.add_parser("request", help=f"fetch and validate the playlist CSV from the issue body in ${BODY_ENV}")
    request.add_argument("--csv", required=True, help="where to write the accepted CSV")
    request.add_argument("--message", required=True, help="where to write the rejection message (Markdown, for the bot comment)")
    request.set_defaults(handler=request_command)
    args = parser.parse_args(argv)
    args.handler(args)


if __name__ == "__main__":
    main()
