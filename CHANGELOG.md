# Changelog

All notable changes to VIP Stream Resolver are documented here. Dates use ISO 8601.

## [Unreleased]

## [3.2.0] - 2026-12-01

### Added

- Native Bilibili engine (`bilibili_api.py`): recognises `ep` / `ss` / `BV` / `av` / `b23.tv` links, resolves season metadata via `pgc/view/web/season`, and fetches streams from `pgc/player/web/playurl` (`durl` mp4 or `dash`).
- Aggregation fallback for premium episodes: extracts season title and episode number, then races six verified macCMS endpoints (360 / 非凡 / 量子 / 魔都 / 百度 / 火狐) and picks the same-episode stream, skipping sources whose episode count is too small.
- `bili.json` configuration (`sessdata`, `qn`, `fourk`, `prefer`, `prefer_original`, `aggregate_fallback`, `aggregate_sources`, `timeout`), overridable with `BILI_SESSDATA`; the file is git-ignored.
- `/api/mp4` streaming endpoint with upstream `Range` passthrough, plus `kind=mp4` support in `player.html` with automatic multi-segment continuation.
- Bilibili platform entry in the launcher next to 爱奇艺 / 腾讯视频 / 优酷视频, `docs/BILIBILI.md`, and offline unit tests for the engine.
- Startup disclaimer dialog: every launch states that all sources come from third-party aggregation sites, that ads inside those streams are of unknown origin, and that losses from trusting such an ad are the user's own.

### Removed

- Ad detection removed entirely: no duration probing, no `trim`, no `skip_ranges`, no mid-roll heuristics, no head-trim seeking. Field reports showed the heuristics could flag a legitimate ending/preview block (360 resource, 23:00–23:18), so the whole feature was dropped in favour of plain playback.

### Changed

- Source selection follows `prefer_original` again: `true` prefers the site's uploaded mp4, `false` prefers a bare m3u8.
- Bilibili resolution time dropped from 4.4–7.3 s to 1.6–2.5 s on a cold start through gzip on aggregation JSON (量子 133 KB → 28 KB, 3.05 s → 1.12 s per source), concurrent queries with early exit, and skipping the official `playurl` call for premium episodes without a cookie; season structure is cached for 10 minutes and metadata for 30 minutes.
- mp4 playback now starts on the CDN directly and falls back to the local `/api/mp4` proxy once (after 6 s with `readyState<2` or an error); mp4 responses carry `Cache-Control: private, max-age=300`.
- Bilibili links bypass the 789 engine: a bangumi URL sent to that endpoint returns `code=200` with an unrelated video, which previously played the wrong content silently.
- Non-HLS results are no longer handed to the system browser; `.mp4` results open in the local player so the required `Referer` header is injected.
- Stage label `789 直解抢跑` renamed to `直解引擎抢跑` since it now covers the Bilibili channel too.

## [3.1.0] - 2026-11-30

### Added

- GitHub Release `v3.1.0` carrying the Windows executable, the release archive and `SHA256SUMS.txt`.
- English project identity, `vip-stream-resolver` executable, and yangyi-student attribution.
- Bilingual Chinese and English README, user guide, contribution guide, security policy, and code of conduct.
- Bilingual disclaimer covering tool scope, lack of platform affiliation, third-party dependency, user responsibility, warranty and liability limits, and rights-holder notices.
- MIT License, hls.js Apache-2.0 license materials, artifact hash, and provenance record.
- Strict `parsers.json` validation and JSON Schema.
- Offline regression tests for network boundaries, local API authentication, caches, and configuration.

### Changed

- Rewrote the README as a landing page: centred logo, status badges, quick links, Mermaid data-flow diagram, aligned tables, collapsible FAQ and per-language anchors.
- Maintainer and contributor identity is now the `@yangyi-student` account, which is also the author attribution. Added `.github/CODEOWNERS`.
- Replaced the application icon with the supplied artwork; the window and taskbar icon now use the same 256×256 PNG, embedded in the executable.
- Added `assets/icon-source.jpg` and `tools/make_icons.py` so the icon set (16–256) is reproducible.
- Separated source files from generated binaries and archives; renamed source and screenshot paths.
- Replaced default build-time online resolver checks with offline tests and an explicit integration-test command.
- Restored HTTPS certificate-chain and hostname validation.
- Enforced per-hop URL validation and public-address checks for remote requests and redirects.
- Added random per-process API sessions, exact Host/Origin checks, Sec-Fetch-Site checks, CSP, and nosniff.
- Replaced remote iframe fallback with an explicit external link.
- Limited reads, segment size, cache bytes, in-flight downloads, and prefetch workers.
- Removed incomplete `ui_kit` dependency by using the UI toolkit defined in the same source file.
- Replaced partial-ID manifest aliases with exact URL keys and removed routine URL-bearing disk logs.

### Security

The pre-release audit identified local cross-origin proxy exposure, disabled TLS verification, unbounded downloads and prefetch creation, and misleading network-behavior text. Version 3.1.0 implements code-level controls and offline regression coverage for these findings.

[3.2.0]: https://github.com/yangyi-student/vip-stream-resolver/releases/tag/v3.2.0
[3.1.0]: https://github.com/yangyi-student/vip-stream-resolver/releases/tag/v3.1.0
