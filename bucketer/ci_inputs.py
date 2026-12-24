"""Untrusted request input for the GitHub Actions workflows, parsed in Python so no requester text reaches a `run:` line.

Nothing from the issue body or comment is ever printed, shelled out or evaluated, and rejection messages are fixed text
that never echoes it. Both subcommands exit 0 whether the input is accepted or rejected (only crashes exit non-zero),
append `accepted=true|false` to $GITHUB_OUTPUT and, when rejected, write a short Markdown message for the bot comment
to --message.

`request --csv PATH --message PATH` reads the issue body from ISSUE_BODY, finds the playlist upload under the form's
"Playlist CSV" heading, downloads it from GitHub and validates it. Accepted: the CSV is written to --csv. An upload link is
`https://github.com/user-attachments/files/<numeric id>/<name>`; on a public repo it downloads without auth, through one
redirect to a pre-signed `objects.githubusercontent.com` URL. Redirects are followed by hand, at most MAX_REDIRECTS, each
checked before it is requested: only https URLs on ALLOWED_HOSTS; any other target is refused with a fixed message.

`run --recommended PATH --custom PATH --message PATH` reads a Run command comment from COMMENT_BODY and the request's
recommended buckets from --recommended (`recommended_buckets.json` on `request/<n>`). Accepted comments:

    /run recommended               every recommended bucket        select=all
    /run recommended a,b           the listed recommended buckets  select=a,b
    /run + custom bucket JSON      custom buckets                  custom=true
    /run recommended a,b + JSON    both                            select=a,b, custom=true

The custom JSON (`{bucket: {"description": ...}}`, as for `--buckets`) is either one attached `.json` file (a
`https://github.com/user-attachments/files/<id>/<name>.json` link alone on its line, downloaded like the CSV: no auth,
5 MB cap) or one fenced ```json block. Parsing is strict: the first non-blank line must be the `/run` line, and every
other line must be blank, the attachment link or inside the fenced block; any other text is rejected, and flag-looking
text (`--threshold`, `-t`) anywhere outside the block gets its own message, since requesters can't set options. Listed
names must be keys of --recommended (spaces after commas are allowed). Custom bucket names must look like generated keys
(lowercase letters and digits joined by single underscores), `other` is renamed `other_genre` as for suggested buckets,
and the file must pass `checkpoint.load_custom` (non-empty descriptions, no clash with a selected recommended bucket).

Outputs on acceptance: `accepted=true`, `select=<all|a,b|none>` (empty when `recommended` wasn't given) and
`custom=true|false` in $GITHUB_OUTPUT; with `custom=true` the validated buckets (descriptions only) are written to
--custom. The workflow passes `--select "$SELECT"` and `--buckets PATH` as separate argv items; `select` only ever holds
validated bucket keys, commas or the words all/none. On rejection `select` is empty and `custom=false`.
"""

import argparse
import json
import os
import re
import sys
import time
from dataclasses import dataclass
from urllib.parse import urljoin, urlsplit

import requests

from .checkpoint import bucket_key, load_custom, parse_select
from .ci_request import write_output
from .jev import FALLBACK_BUCKET
from .pipeline import SPOTLISTR_COLUMNS, PlaylistError, split_lines

BODY_ENV = "ISSUE_BODY"
COMMENT_ENV = "COMMENT_BODY"
# The issue form's upload field label (.github/ISSUE_TEMPLATE/bucket-request.yml); the body shows it as "### Playlist CSV".
UPLOAD_LABEL = "Playlist CSV"
ATTACHMENT_PREFIX = "https://github.com/user-attachments/files/"
# github.com/user-attachments/files/<numeric id>/<file name>; anything else (query, fragment, extra path) is refused.
ATTACHMENT_URL = re.compile(r"https://github\.com/user-attachments/files/\d+/[^/?#\s\\]+")
MAX_BYTES = 5 * 1024 * 1024
TIMEOUT = (10, 30)  # connect, read (seconds per socket operation)
DEADLINE = 120  # seconds for the whole download
MAX_REDIRECTS = 3
ALLOWED_HOSTS = frozenset({"github.com", "objects.githubusercontent.com"})  # matched against the whole netloc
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
BAD_REDIRECT = (
    "GitHub redirected the playlist CSV download too often or away from its file host, so it wasn't downloaded. "
    "The owner has to look into it."
)
NOT_UTF8 = f"The playlist CSV isn't UTF-8 text. {AGAIN}"
WRONG_HEADER = (
    f"The playlist CSV doesn't start with the Spotlistr header `{','.join(SPOTLISTR_COLUMNS)}`. "
    f"Upload the file exported from https://www.spotlistr.com/ unchanged. {AGAIN}"
)
NO_ROWS = f"The playlist CSV has the header but no songs. {AGAIN}"

# Run command comments.
COMMAND = re.compile(r"/run(?:\s+recommended(?:\s+(.*))?)?")
BUCKET_NAME = re.compile(r"[a-z0-9]+(?:_[a-z0-9]+)*")  # what checkpoint.bucket_key produces
FLAG = re.compile(r"(?:^|[\s,])(?:--?|[\u2013\u2014])[A-Za-z]")
FENCE_OPEN = re.compile(r"```\s*(\S*)")  # only ```json or a bare ``` fence holds custom buckets
FENCE_CLOSE = "```"
CUSTOM_EXAMPLE = '`{"bucket_name": {"description": "..."}}`'

RETRY = "Post a new `/run` comment to try again (editing this one does nothing)."
SYNTAX = (
    "Use `/run recommended` (every recommended bucket), `/run recommended a,b` (some of them, comma-separated names "
    "from the dashboard) or `/run` with custom buckets as one attached `.json` file or one ```json block; "
    "`/run recommended a,b` can be combined with custom buckets."
)
NOT_A_COMMAND = f"The comment doesn't start with a `/run` line. {SYNTAX} {RETRY}"
BAD_COMMAND = f"The `/run` line isn't one of the accepted forms. {SYNTAX} {RETRY}"
FLAG_TEXT = f"Options such as `--threshold` can't be set from a comment; only buckets can be chosen. {SYNTAX} {RETRY}"
EXTRA_TEXT = (
    "The comment has text besides the `/run` line and the custom buckets (an attachment link alone on its line, "
    f"or one ```json block). Remove it. {RETRY}"
)
UNKNOWN_BUCKET = "A name after `recommended` isn't one of this request's recommended buckets ({names}). " + RETRY
NO_BUCKETS = f"Nothing to score: no recommended bucket was chosen and there are no custom buckets. {SYNTAX} {RETRY}"
MULTIPLE_CUSTOM = f"Attach one custom bucket `.json` file or paste one ```json block, not more. {RETRY}"
CUSTOM_WRONG_HOST = (
    f"Custom buckets must be a file attached to the comment (a `{ATTACHMENT_PREFIX}` link); other links aren't downloaded. {RETRY}"
)
NOT_JSON_FILE = f"The attached custom bucket file must be a `.json` file. {RETRY}"
CUSTOM_TOO_BIG = f"The custom bucket file is larger than {MAX_BYTES // (1024 * 1024)} MB. {RETRY}"
CUSTOM_DOWNLOAD_FAILED = "The custom bucket file couldn't be downloaded from GitHub. The owner can re-run the check."
CUSTOM_BAD_REDIRECT = (
    "GitHub redirected the custom bucket file download too often or away from its file host, so it wasn't downloaded. "
    "The owner has to look into it."
)
MALFORMED_JSON = f"The custom buckets aren't a valid JSON object like {CUSTOM_EXAMPLE}. {RETRY}"
BAD_NAME = "Custom bucket names may only use lowercase letters and digits joined by single underscores, like `post_rock`. " + RETRY
INVALID_CUSTOM = (
    'Every custom bucket needs a non-empty `"description"`, and a custom bucket can\'t reuse the name of a recommended '
    f"bucket you selected. {RETRY}"
)
CUSTOM_DOWNLOAD_ERRORS = {
    TOO_BIG: CUSTOM_TOO_BIG,
    DOWNLOAD_FAILED: CUSTOM_DOWNLOAD_FAILED,
    WRONG_HOST: CUSTOM_WRONG_HOST,
    BAD_REDIRECT: CUSTOM_BAD_REDIRECT,
}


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
    return session


def redirect_target(url: str, location: str) -> str:
    """`location` resolved against `url`, refused unless it is an https URL on ALLOWED_HOSTS."""
    try:
        target = urljoin(url, location)
        parts = urlsplit(target)
    except ValueError:
        raise Rejected(BAD_REDIRECT) from None
    if parts.scheme != "https" or parts.netloc not in ALLOWED_HOSTS:
        raise Rejected(BAD_REDIRECT)
    return target


def read_body(response: requests.Response, deadline: float) -> bytes:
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
    return bytes(data)


def download(url: str, session: requests.Session) -> bytes:
    """Fetch an attachment URL already checked by `find_upload`, stopping past MAX_BYTES. No auth header is sent, and
    each redirect is checked by `redirect_target` before it is requested."""
    if not ATTACHMENT_URL.fullmatch(url):
        raise Rejected(WRONG_HOST)
    deadline = time.monotonic() + DEADLINE
    try:
        for _ in range(MAX_REDIRECTS + 1):
            if time.monotonic() > deadline:
                raise Rejected(DOWNLOAD_FAILED)
            with session.get(url, stream=True, timeout=TIMEOUT, allow_redirects=False) as response:
                if not response.is_redirect:
                    return read_body(response, deadline)
                url = redirect_target(url, response.headers["location"])
    except requests.RequestException:
        raise Rejected(DOWNLOAD_FAILED) from None
    raise Rejected(BAD_REDIRECT)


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


@dataclass
class RunCommand:
    names: list[str] | None  # None: `recommended` not given; []: every recommended bucket; else the listed names
    url: str | None = None  # attached custom bucket file
    block: str | None = None  # fenced custom bucket JSON


def parse_run(body: str) -> RunCommand:
    """The parts of a Run command comment, checked for shape only (bucket names are checked by `resolve_select`)."""
    lines = body.splitlines()
    while lines and not lines[0].strip():
        lines.pop(0)
    if not lines or (lines[0].split() or [""])[0] != "/run":
        raise Rejected(NOT_A_COMMAND)
    first, rest = lines[0].strip(), lines[1:]
    other, urls, blocks = [first], [], []
    i = 0
    while i < len(rest):
        line = rest[i].strip()
        i += 1
        fence = FENCE_OPEN.fullmatch(line)
        if fence:
            end = next((j for j in range(i, len(rest)) if rest[j].strip() == FENCE_CLOSE), None)
            if end is None:
                raise Rejected(MALFORMED_JSON)
            if fence.group(1).lower() in ("", "json"):
                blocks.append("\n".join(rest[i:end]))
            else:
                other.append(line)
            i = end + 1
        elif link := LINK.fullmatch(line):
            urls.append(link.group(1))
        elif line:
            other.append(line)
    if any(FLAG.search(line) for line in other):
        raise Rejected(FLAG_TEXT)
    command = COMMAND.fullmatch(first)
    if not command:
        raise Rejected(BAD_COMMAND)
    if len(other) > 1:
        raise Rejected(EXTRA_TEXT)
    if len(urls) + len(blocks) > 1:
        raise Rejected(MULTIPLE_CUSTOM)
    if urls and not ATTACHMENT_URL.fullmatch(urls[0]):
        raise Rejected(CUSTOM_WRONG_HOST)
    if urls and not urls[0].lower().endswith(".json"):
        raise Rejected(NOT_JSON_FILE)
    if command.group(0) == "/run":
        names = None
    elif command.group(1) is None:
        names = []
    else:
        names = [name.strip() for name in command.group(1).split(",")]
        if any(len(name.split()) > 1 for name in names):
            raise Rejected(BAD_COMMAND)
    return RunCommand(names, urls[0] if urls else None, blocks[0] if blocks else None)


def resolve_select(names: list[str] | None, recommended: dict[str, dict]) -> tuple[str, list[str]]:
    """The `select` output value and the recommended keys it chooses. Names must be existing recommended keys."""
    if names is None:
        return "", []
    if not names:
        return "all", list(recommended)
    unknown = Rejected(UNKNOWN_BUCKET.format(names=", ".join(f"`{key}`" for key in recommended) or "none"))
    if not all(BUCKET_NAME.fullmatch(name) for name in names):
        raise unknown
    try:
        keys = list(dict.fromkeys(parse_select(",".join(names), recommended)))
    except SystemExit:
        raise unknown from None
    return ",".join(keys) or "none", keys


def custom_text(command: RunCommand, session: requests.Session) -> str | None:
    if command.block is not None:
        return command.block
    if command.url is None:
        return None
    try:
        data = download(command.url, session)
    except Rejected as rejection:
        raise Rejected(CUSTOM_DOWNLOAD_ERRORS.get(str(rejection), CUSTOM_DOWNLOAD_FAILED)) from None
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise Rejected(MALFORMED_JSON) from None


def validate_custom(text: str, selected: list[str], path: str) -> dict[str, dict]:
    """Custom buckets checked by `load_custom` and written to `path` as {key: {"description"}}; `other` becomes `other_genre`."""
    try:
        data = json.loads(text)
    except (ValueError, RecursionError):
        raise Rejected(MALFORMED_JSON) from None
    if not isinstance(data, dict):
        raise Rejected(MALFORMED_JSON)
    renamed = {}
    for key, bucket in data.items():
        if key == FALLBACK_BUCKET:
            key = bucket_key(key, set(data) | set(selected))
        if not BUCKET_NAME.fullmatch(key):
            raise Rejected(BAD_NAME)
        renamed[key] = bucket
    with open(path, "w") as f:
        json.dump(renamed, f)
    try:
        custom = load_custom(path, set(selected))
    except SystemExit:
        os.remove(path)
        raise Rejected(INVALID_CUSTOM) from None
    with open(path, "w") as f:
        json.dump(custom, f, indent=2)
    return custom


def run_command(args: argparse.Namespace) -> None:
    with open(args.recommended) as f:
        recommended = json.load(f)
    try:
        command = parse_run(os.environ.get(COMMENT_ENV, ""))
        select, keys = resolve_select(command.names, recommended)
        text = custom_text(command, make_session())
        custom = validate_custom(text, keys, args.custom) if text is not None else {}
        if not keys and not custom:
            if text is not None:
                os.remove(args.custom)
            raise Rejected(NO_BUCKETS)
    except Rejected as rejection:
        with open(args.message, "w") as f:
            f.write(str(rejection) + "\n")
        for name, value in [("accepted", "false"), ("select", ""), ("custom", "false")]:
            write_output(name, value)
        print(f"rejected: {rejection}", file=sys.stderr)
        return
    for name, value in [("accepted", "true"), ("select", select), ("custom", "true" if custom else "false")]:
        write_output(name, value)
    print(f"accepted: select={select or '(none)'}, {len(custom)} custom bucket(s)", file=sys.stderr)


def request_command(args: argparse.Namespace) -> None:
    try:
        text = validate_csv(download(find_upload(os.environ.get(BODY_ENV, "")), make_session()))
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
    run = commands.add_parser("run", help=f"parse the Run command comment in ${COMMENT_ENV} into --select and --buckets values")
    run.add_argument("--recommended", required=True, help="the request's recommended_buckets.json")
    run.add_argument("--custom", required=True, help="where to write the validated custom buckets (only when there are any)")
    run.add_argument("--message", required=True, help="where to write the rejection message (Markdown, for the bot comment)")
    run.set_defaults(handler=run_command)
    args = parser.parse_args(argv)
    args.handler(args)


if __name__ == "__main__":
    main()
