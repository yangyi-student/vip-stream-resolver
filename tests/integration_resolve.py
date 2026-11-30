# Copyright (c) 2026 yangyi-student
# SPDX-License-Identifier: MIT
"""Explicit online integration test; never called by the offline test suite."""
import argparse
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import vip_stream_resolver as app


def main():
    parser = argparse.ArgumentParser(description="Resolve a supplied public video-page URL online.")
    parser.add_argument("url", help="Public HTTP(S) video-page URL supplied by the tester")
    args = parser.parse_args()
    line, url, diagnostics = app.resolve(app.normalize(args.url))
    for item in diagnostics:
        print(app.redact_text(item))
    if not url:
        print("No configured resolver returned a result")
        return 1
    print("Resolver:", line["name"] if line else "")
    print("Result:", app.redact_text(url))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
