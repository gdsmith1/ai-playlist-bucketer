# ai-playlist-bucketer

Sorts a playlist into genre buckets. You give it a CSV export of your playlist and get back one CSV per bucket, plus a dashboard page that shows how your music groups together.

> **Powered by** [jev](https://docs.typesafe.ai/) for scoring albums against your buckets, [Spotlistr](https://www.spotlistr.com/) for exporting your playlist from Spotify, and [Last.fm](https://www.last.fm/) for genre tags and similar artists.

The easiest way to use it is to [request a run on GitHub](#request-a-run-on-github), which needs only a GitHub account. You can also [run it yourself](#run-it-yourself-locally).

## How it works

1. It looks up each album and artist on [Last.fm](https://www.last.fm/), where listeners tag music with genres. Albums with overlapping tags are grouped, and each group becomes a recommended bucket, with a name like `post_hardcore` and a description listing its main tags.
2. You pick some of those buckets, write your own, or both. Your own buckets are a name and a description each, and the model often does better with them because you can say exactly what you mean. Names use lowercase letters and digits joined by underscores (`post_rock`). `other` is taken by the albums that fit nowhere (a request renames your `other` to `other_genre`).
3. A model reads each album's tags and similar artists and scores how well the album fits each bucket you picked. The album goes into every bucket it fits well enough, and albums that fit none go into `other`. All songs on an album end up in the same buckets.

For more detail, clone the repo and read the code, or ask a coding agent about it.

## Get your playlist CSV

1. Go to [Spotlistr](https://www.spotlistr.com/) and log in with your Spotify account.
2. Choose **Export from Spotify**.

   <img src=".github/images/spotlistr-export-from-spotify.png" alt="The Export from Spotify option on Spotlistr" width="365">

3. Under **Your Spotify Library**, pick your playlist and click **Import Playlist**.

   <img src=".github/images/spotlistr-import-playlist.png" alt="Spotlistr's playlist picker with the Import Playlist button" width="500">

4. Leave the options as they are: Artist(s) Name, Track Name, Album Name, Release Date, Length and ISRC ticked, and Separator set to Comma. The bucketer only reads files with exactly those columns.
5. Click **Download as .CSV file**.

   <img src=".github/images/spotlistr-options.png" alt="Spotlistr's default export options and the Download as .CSV file button" width="260">

Don't edit the file before using it. A request accepts files up to 5 MB.

## Request a run on GitHub

Open a [new issue](../../issues/new/choose), choose **Bucket request** and upload your playlist CSV. The form and the bot's replies on your issue explain each step, including how to pick buckets and how to send your own.

<img src=".github/images/github-bucket-request.png" alt="The Bucket request template on GitHub's new issue page" width="630">

Everything in a request is public. Your CSV is attached to a public issue, and your dashboards, bucket lists and result CSVs are published on this repo's GitHub Pages site and in public `request/*` branches until about a week after the request closes.

The repo owner approves every run by hand, so expect to wait. First the bot posts a link to your dashboard with the recommended buckets. You reply with the buckets you want, and when that run is done it posts the updated dashboard and one CSV per bucket. Requests have size and cost limits, and the bot tells you if yours goes over one.

## Run it yourself locally

You need:

- Python 3.11 or newer and [uv](https://docs.astral.sh/uv/).
- Your playlist CSV from Spotlistr.
- A [Last.fm API key](https://www.last.fm/api/account/create). Since 2026-12-01, Last.fm only answers these lookups when the key's owner has [Last.fm Pro](https://www.last.fm/pro). Without it, the run stops at the first lookup with Last.fm's error.
- A Typesafe API key for the model. Dry runs don't need it.

Clone only the `main` branch, since the repo also holds public `request/*` branches with other people's results:

```
git clone --single-branch --branch main https://github.com/gdsmith1/ai-playlist-bucketer.git
cd ai-playlist-bucketer
uv sync
```

Put your keys in a file called `.env` in that folder:

```
LASTFM_API_KEY=your-lastfm-key
TYPESAFE_API_KEY=your-model-key
```

Run everything from that folder, because the caches and results are written there. Start with a dry run on 300 random songs. It only calls Last.fm, so it doesn't spend anything on the model, and it writes the dashboard with your recommended buckets:

```
uv run python -m bucketer playlist.csv --sample 300 --dry-run
```

Last.fm lookups run at about two per second, so a first run on a big playlist takes a while. Results are cached, and later runs on the same albums are quick.

For the real run, leave out `--dry-run`. It asks which recommended buckets to use and for a file with your own, shows the predicted cost, and waits for you to confirm:

```
uv run python -m bucketer playlist.csv
```

This one costs money: each album the model hasn't already scored with the same buckets is one paid call, and without `--sample` or `--limit` it processes every song in the file. Try it on a sample first.

Options you're likely to want:

- `--dry-run`: Last.fm only, no model calls.
- `--sample N`: N random songs, the same ones each time (change them with `--seed`).
- `--limit N`: the first N songs.
- `--select all`, `--select none` or `--select a,b`: the recommended buckets to use, without the checklist.
- `--buckets buckets.json`: a file with your own buckets (see below).
- `--threshold X`: how well an album must fit to go into a bucket. Scores run from 0 to 2; the default is 0.8.

`uv run python -m bucketer -h` lists the rest.

A bucket file is JSON with one entry per bucket, shaped like `{"bucket_name": {"description": "..."}}`. Every bucket needs a description, since that is what the model reads. A bucket can't be called `other` or share a name with a recommended bucket you also picked. To start from the suggestions, copy `recommended_buckets.json` from a run folder and edit the descriptions; its other fields are ignored.

Each run writes a folder `runs/<timestamp>/` with:

- `dashboard.html`, which you open in a browser.
- One CSV per bucket in the same format as your export, plus `other.csv` for songs that fit no bucket. A song can be in several buckets. Dry runs write no CSVs.
- `summary.md`, a short report of the run.
- `recommended_buckets.json`, and `selected_buckets.json` with the buckets that were scored.
