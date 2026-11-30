# Changelog

All notable changes to VIP Stream Resolver are documented here. Dates use ISO 8601.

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

[3.1.0]: https://github.com/yangyi-student/vip-stream-resolver/releases/tag/v3.1.0
