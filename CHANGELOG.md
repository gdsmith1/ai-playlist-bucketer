# CHANGELOG

<!-- version list -->

## v0.5.0 (2026-12-16)


## v0.4.0 (2026-12-16)

### Build System

- Pin every dependency exactly, upgrade the lock, audit in CI
  ([`bc0f3cd`](https://github.com/gdsmith1/jev-playlist-bucketer/commit/bc0f3cdaafdb9896ae3a7e8777e54824ba86e106))

### Chores

- Drop .git-blame-ignore-revs
  ([`d3ad3b1`](https://github.com/gdsmith1/jev-playlist-bucketer/commit/d3ad3b112530e08e671d8704a8945329fadb50f8))

- Ignore the ruff format commit in git blame
  ([`5265627`](https://github.com/gdsmith1/jev-playlist-bucketer/commit/526562781414a6a211eda0aaa5ac67e9b8a0f034))

### Code Style

- Apply ruff format to the whole repo
  ([`0ece796`](https://github.com/gdsmith1/jev-playlist-bucketer/commit/0ece7967a623519284269246209fd894aeefc811))

### Continuous Integration

- Conventional commits, semantic release and an actions lockfile
  ([`1761376`](https://github.com/gdsmith1/jev-playlist-bucketer/commit/176137690e2998f1207b7eb7c8a77191ee07574c))

- Hold Dependabot version updates until a release is 7 days old
  ([`f50abf5`](https://github.com/gdsmith1/jev-playlist-bucketer/commit/f50abf56e58137bbc99e53e2aa433d19ed2c150a))

- Lint and test workflow for PRs
  ([`c27be64`](https://github.com/gdsmith1/jev-playlist-bucketer/commit/c27be643895eacbd569fe7a3325f913c8ed1c30f))

### Breaking Changes

- Requires Python 3.11 or newer. typesafe-sdk 0.7.6 dropped 3.10, which reached end of life on
  2026-10-01.


## v0.3.0 (2026-10-26)

### Bug Fixes

- Checkpoint reads example dicts from cluster analysis
  ([`2d15577`](https://github.com/gdsmith1/jev-playlist-bucketer/commit/2d155772f0af36c626cd001aa763a1c01793ea92))

- Keep two genre-like descriptive tags out of the noise list
  ([`391aa49`](https://github.com/gdsmith1/jev-playlist-bucketer/commit/391aa4908c2d17d4aef14e90db2b2f036d330b3c))

- Tests and README for noise filtering
  ([`2509b81`](https://github.com/gdsmith1/jev-playlist-bucketer/commit/2509b81a224c5d9fad73ec8994cbdbc7821d2403))

### Chores

- Ignore .claude
  ([`cdb33f6`](https://github.com/gdsmith1/jev-playlist-bucketer/commit/cdb33f6b03f49697b83cfc77021e890cf1b4b9ce))

- Last pass, fix remaining ruff findings and align docs
  ([`f4a4380`](https://github.com/gdsmith1/jev-playlist-bucketer/commit/f4a43808ce8644dcaee176566dfaddae5367f0fe))

- Stop ignoring docs/ (kept untracked)
  ([`ac4afb8`](https://github.com/gdsmith1/jev-playlist-bucketer/commit/ac4afb854c7459f4337b4d71878579df5ee0eaa7))

- Untrack docs/ and gitignore it
  ([`64daaaa`](https://github.com/gdsmith1/jev-playlist-bucketer/commit/64daaaabc34812cdd6d1c99c25987985bc7d9e6d))

### Documentation

- Align README, AGENTS and research notes with the two-pass flow
  ([`8a86c22`](https://github.com/gdsmith1/jev-playlist-bucketer/commit/8a86c2290ee16d0f5a86a4b11e70ac7966bf26e5))

- DASH-12 spike, jev vs tag clustering recommendation
  ([`7eef300`](https://github.com/gdsmith1/jev-playlist-bucketer/commit/7eef300bd4b39b4ac9dd0163c905773ad922e5f6))

### Features

- Bucket and per-album drill-down with searchable paginated album list
  ([`5a0f106`](https://github.com/gdsmith1/jev-playlist-bucketer/commit/5a0f106416b5fe5502d051fbb4e0afdef3b89432))

- Bucket checklist, --select and selected_buckets.json before jev
  ([`41d95df`](https://github.com/gdsmith1/jev-playlist-bucketer/commit/41d95df85a7bb4670b58188491227e5db5630928))

- Bucket size and coverage preview with borderline filter
  ([`98ba217`](https://github.com/gdsmith1/jev-playlist-bucketer/commit/98ba21733f70d22f54f5660b9113603e087abef8))

- Card labels from top tags, cohesion score, similar artists and album examples
  ([`95eb439`](https://github.com/gdsmith1/jev-playlist-bucketer/commit/95eb4399561cd0d21e8ed6fd7e3df913032d57ae))

- Data-quality tiles and artist-only album list on the dashboard
  ([`5e63215`](https://github.com/gdsmith1/jev-playlist-bucketer/commit/5e632159374a6497b1a79f96d69e927a4b02aa2a))

- Decade distribution per suggested bucket on the dashboard
  ([`7f62dd4`](https://github.com/gdsmith1/jev-playlist-bucketer/commit/7f62dd40e4c955efba62bb75aca2e58fef2db5d3))

- Drop guitar/era/tv chatter and rating and personal tags in clean_tags
  ([`6e92e89`](https://github.com/gdsmith1/jev-playlist-bucketer/commit/6e92e89fca489575d2ed323628913bcbf6b0eadb))

- Drop non-genre noise tags in clean_tags, keep nationalities
  ([`6dacb2e`](https://github.com/gdsmith1/jev-playlist-bucketer/commit/6dacb2e07c241dfbcb372690eb7e88601ed03d43))

- Explain fit and specific outlier reasons, merge outliers by artist, collapse zero-fit rows
  ([`dffe4c8`](https://github.com/gdsmith1/jev-playlist-bucketer/commit/dffe4c82dc02244733c95f5900cca50756020f89))

- Heatmap fixed scale, larger cells, keyboard focus, tag-count note
  ([`2e40a77`](https://github.com/gdsmith1/jev-playlist-bucketer/commit/2e40a7741f48aec4d9c35ba0381c1dad1989aa27))

- Jev call count and input preview with explicit proceed before scoring
  ([`ee04532`](https://github.com/gdsmith1/jev-playlist-bucketer/commit/ee04532625beaee7a46defdb1707c91f76a743cd))

- Lazily cached full similar-artists list per artist
  ([`c85d9e1`](https://github.com/gdsmith1/jev-playlist-bucketer/commit/c85d9e1424cbb4150070d21644390cd4dd9dbbb9))

- Recommended/custom bucket flow, post-jev dashboard with tabs
  ([`09aed7d`](https://github.com/gdsmith1/jev-playlist-bucketer/commit/09aed7dd58c090d6d3ae3f198bba379579910366))

- Similar-to-outliers dashboard section and --similar flag, with spike findings
  ([`84e4bc0`](https://github.com/gdsmith1/jev-playlist-bucketer/commit/84e4bc0d54a01aebaffeb62d64614a916b491369))

- Suggest up to 30 buckets with size limits and collapsible ranked cards
  ([`b4a53f8`](https://github.com/gdsmith1/jev-playlist-bucketer/commit/b4a53f81aeda6fde6ce66382c9d762b4667b7b70))

- Tag noise audit section with a dashboard-only blocklist
  ([`4fea159`](https://github.com/gdsmith1/jev-playlist-bucketer/commit/4fea159c70a86d1aff036d6c6cc32fde8967a169))

- Two-pass pipeline with selection seam and bucket-aware jev cache (DASH-11a)
  ([`203f199`](https://github.com/gdsmith1/jev-playlist-bucketer/commit/203f199ae39d6823dbbb613aa3a0d2016f3eb153))

### Refactoring

- Drop unused import and dead CSS, fix stale comments
  ([`a0533b3`](https://github.com/gdsmith1/jev-playlist-bucketer/commit/a0533b323178559357cd666a0366bd2b7a9d0510))

- Split dashboard into a package and add per-album records
  ([`d242575`](https://github.com/gdsmith1/jev-playlist-bucketer/commit/d2425756a5dabc4ac0262f0888ee626147e5bbb4))


## v0.2.0 (2026-10-20)

### Features

- Album covers on the genre dashboard
  ([`3199e76`](https://github.com/gdsmith1/jev-playlist-bucketer/commit/3199e76504e87b4f2e972d34e329beea923d7be4))

- Genre dashboard from Last.fm tags on dry runs
  ([`1710f31`](https://github.com/gdsmith1/jev-playlist-bucketer/commit/1710f310e3e68208c909b8777ba656d864ef8285))


## v0.1.0 (2026-10-17)

- Initial Release
