# Security Policy

## Supported version

The `main` branch and version **3.1.0** are the maintenance baseline, maintained by **[@yangyi-student](https://github.com/yangyi-student)**. Code is attributed to **zhiye**.

## Reporting a vulnerability

1. Create a GitHub private vulnerability report in the repository's **Security → Advisories** section after the repository is published.
2. Include the affected version, Windows/Python versions, reproduction steps, expected behavior, actual behavior, and a minimal proof of concept.
3. Replace session tokens, URL credentials, personal identifiers, and signed query parameters with `[redacted]` in the report.
4. Give the report a narrow technical title such as “Local player rejects a redirected private address incorrectly”.

A regular Issue is suitable for UI, build, configuration, and non-security playback defects. Use the private advisory channel for exploitable local API, TLS, redirect, SSRF, untrusted-content, or information-disclosure findings.

## Security architecture

- Loopback-only listener, random per-process API session token.
- Exact Host and Origin checks, Sec-Fetch-Site enforcement, no wildcard CORS.
- Public HTTP(S) destination validation, DNS result checks, and per-redirect validation.
- System certificate-store and hostname verification for HTTPS.
- Bounded reads, segment-size limit, byte-accounted LRU cache, bounded prefetch executor.
- No remote iframe embedding, no automatic update or executable download.
- Query-redacted diagnostics and no routine URL log file.

The local player processes third-party network responses. Its controls protect local boundaries; they do not assert the availability or integrity of an external resolver service.

## Auditing

Run `python -m unittest discover -s tests -v`. The tests use simulated addresses and responses; online resolver tests are explicit and separate from the default build.
