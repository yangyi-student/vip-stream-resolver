# Copyright (c) 2026 yangyi-student
# SPDX-License-Identifier: MIT
"""Repository, third-party and release-preparation invariants."""
import hashlib
import json
import pathlib
import re
import struct
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]


class ReleaseResourceTests(unittest.TestCase):
    def test_project_identity_and_bilingual_readme(self):
        source = (ROOT / "vip_stream_resolver.py").read_text(encoding="utf-8")
        self.assertIn('APP_NAME = "VIP Stream Resolver"', source)
        self.assertIn('APP_VERSION = "3.1.0"', source)
        self.assertIn('AUTHOR = "yangyi-student"', source)
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        for heading in ("## 中文", "## English"):
            self.assertIn(heading, readme)
        self.assertNotIn("D:\\vip", readme)
        self.assertNotIn("lyy", readme)
        self.assertIn("api-api.789jiexi.net", readme)
        self.assertIn("third-party", readme.lower())

    def test_required_licenses_and_third_party_provenance(self):
        license_text = (ROOT / "LICENSE").read_text(encoding="utf-8")
        self.assertIn("MIT License", license_text)
        self.assertIn("Copyright (c) 2026 yangyi-student", license_text)
        notices = (ROOT / "THIRD_PARTY_NOTICES.md").read_text(encoding="utf-8")
        for text in ("hls.js", "1.5.17", "Apache", "cdn.jsdelivr.net", "484054E8"):
            self.assertIn(text, notices)
        self.assertIn("Apache License", (ROOT / "licenses" / "Apache-2.0.txt").read_text(encoding="utf-8"))
        self.assertIn("Dailymotion", (ROOT / "licenses" / "hls.js.LICENSE").read_text(encoding="utf-8"))

    def test_hls_executable_bytes_and_absent_map_reference(self):
        data = (ROOT / "hls.min.js").read_bytes()
        self.assertEqual(len(data), 413916)
        self.assertIn(b'1.5.17', data)
        self.assertNotIn(b"sourceMappingURL=", data)
        self.assertEqual(hashlib.sha256(data).hexdigest().upper(),
                         "EB7794F2634EDF8002D4DCA419FFD84698166B285AA57A983E0602E921F76C96")

    def test_configuration_and_schema(self):
        config = json.loads((ROOT / "parsers.json").read_text(encoding="utf-8"))
        schema = json.loads((ROOT / "parsers.schema.json").read_text(encoding="utf-8"))
        self.assertEqual(config["version"], schema["properties"]["version"]["const"])
        self.assertLessEqual(len(config["parsers"]), schema["properties"]["parsers"]["maxItems"])
        for item in config["parsers"]:
            self.assertEqual(set(item), {"name", "url", "tier"})
            self.assertRegex(item["url"], schema["properties"]["parsers"]["items"]["properties"]["url"]["pattern"])
            self.assertIs(type(item["tier"]), int)

    def test_icon_assets_are_complete_and_reproducible(self):
        """Icon files must carry every Windows size without needing Pillow at test time."""
        ico = (ROOT / "app.ico").read_bytes()
        reserved, kind, count = struct.unpack_from("<HHH", ico, 0)
        self.assertEqual((reserved, kind), (0, 1), "not an ICO directory")
        self.assertGreaterEqual(count, 6)
        sizes = set()
        for index in range(count):
            width, height = struct.unpack_from("<BB", ico, 6 + index * 16)
            sizes.add((width or 256, height or 256))
        self.assertTrue({(16, 16), (32, 32), (48, 48), (256, 256)} <= sizes, sizes)

        png = (ROOT / "app.png").read_bytes()
        self.assertEqual(png[:8], b"\x89PNG\r\n\x1a\n")
        width, height = struct.unpack_from(">II", png, 16)
        self.assertEqual((width, height), (256, 256))
        self.assertEqual(png[24], 8, "expected 8-bit channels")
        self.assertEqual(png[25], 6, "expected RGBA")

        self.assertTrue((ROOT / "assets" / "icon-source.jpg").is_file())
        self.assertTrue((ROOT / "tools" / "make_icons.py").is_file())
        self.assertIn("app.png", (ROOT / "build.ps1").read_text(encoding="utf-8"))

    def test_readme_layout_is_presentable(self):
        """The landing page must stay structured: logo, badges, diagram, details, anchors."""
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        self.assertIn('<img src="app.png"', readme)
        self.assertIn("img.shields.io/badge/license-MIT", readme)
        self.assertIn("```mermaid", readme)
        self.assertIn("<details>", readme)
        self.assertIn("> [!IMPORTANT]", readme)
        for anchor in ("## 中文", "## English", "### 免责声明", "### Disclaimer",
                       "### Contributors", "### 贡献者"):
            self.assertIn(anchor, readme)
        self.assertIn("@yangyi-student", readme)
        self.assertIn("href=\"#vip-stream-resolver\"", readme)
        # Table rows must stay aligned enough for GitHub to render them.
        for line in readme.splitlines():
            if line.startswith("|:"):
                self.assertRegex(line, r"^\|(:?-+:?\|)+$")

    def test_readme_disclaimer_is_present_in_both_languages(self):
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        self.assertIn("### 免责声明", readme)
        self.assertIn("### Disclaimer", readme)
        # Each language must state scope, non-affiliation, warranty and liability limits.
        for marker in ("工具性质", "无关联", "无担保", "责任限制", "权利通知"):
            self.assertIn(marker, readme)
        for marker in ("What this is", "No affiliation", "No warranty",
                       "Limitation of liability", "Rights notices"):
            self.assertIn(marker, readme)
        self.assertLess(readme.index("### 免责声明"), readme.index("## English"))
        self.assertGreater(readme.index("### Disclaimer"), readme.index("## English"))

    def test_build_dependency_hashes_are_present(self):
        text = (ROOT / "requirements-build.txt").read_text(encoding="utf-8")
        entries = [line for line in text.splitlines() if line and not line.startswith("#")]
        self.assertEqual(len(entries), 7)
        for entry in entries:
            self.assertRegex(entry, r"^[A-Za-z0-9_-]+==[^\s]+ --hash=sha256:[0-9a-f]{64}$")
        self.assertIn("PyInstaller==6.22.3", text)

    def test_security_and_session_boundaries_are_wired(self):
        source = (ROOT / "vip_stream_resolver.py").read_text(encoding="utf-8")
        self.assertNotIn("CERT_NONE", source)
        self.assertNotIn("check_hostname = False", source)
        self.assertNotRegex(source, r"(?m)^\s*import\s+ui_kit\b")
        self.assertIn("open_remote", source)
        self.assertIn("secrets.token_urlsafe(32)", source)
        self.assertIn("secrets.compare_digest", source)
        html = (ROOT / "player.html").read_text(encoding="utf-8")
        self.assertIn("/session.js", html)
        self.assertIn("XMLHttpRequest.prototype.open", html)
        self.assertIn("window.fetch", html)
        self.assertNotIn("createElement('iframe')", html)

    def test_no_build_artifacts_in_source_inventory(self):
        for path in ROOT.rglob("*"):
            if not path.is_file() or any(part in {".git", ".venv", "__pycache__", "dist", "release"} for part in path.parts):
                continue
            relative = path.relative_to(ROOT)
            self.assertNotIn(path.suffix.lower(), {".exe", ".zip", ".pyc", ".log"}, str(relative))
            if path.suffix.lower() in {".py", ".md", ".txt", ".ps1", ".json", ".html"}:
                text = path.read_text(encoding="utf-8")
                self.assertNotIn("D:\\vip", text, str(relative))


if __name__ == "__main__":
    unittest.main()
