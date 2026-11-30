# -*- coding: utf-8 -*-
"""Loopback-only HTTP tests: no GUI, external site or external network access."""
import http.client
import json
import os
import tempfile
import threading
import unittest
import urllib.parse
from unittest import mock

import vip_stream_resolver as resolver


class LocalPlayerHttpTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.html = b"<!doctype html><title>Offline Player Fixture</title>"
        cls.javascript = b"/* offline hls fixture */"
        with open(os.path.join(cls.temp.name, "player.html"), "wb") as stream:
            stream.write(cls.html)
        with open(os.path.join(cls.temp.name, "hls.min.js"), "wb") as stream:
            stream.write(cls.javascript)
        with open(os.path.join(cls.temp.name, "private.txt"), "wb") as stream:
            stream.write(b"TOP-SECRET-FIXTURE")
        cls.resource_patch = mock.patch.object(resolver, "resource_dir", return_value=cls.temp.name)
        cls.resource_patch.start()
        cls.server = resolver._QuietServer(("127.0.0.1", 0), resolver.PlayerHandler)
        cls.server.session_token = "offline-session-token_0123456789"
        cls.server.daemon_threads = True
        cls.port = cls.server.server_port
        cls.thread = threading.Thread(target=cls.server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(5)
        cls.resource_patch.stop()
        cls.temp.cleanup()

    def tearDown(self):
        with resolver._SEG_LOCK:
            resolver._SEG_CACHE.clear()
            resolver._SEG_ORDER.clear()
            resolver._SEG_BYTES = 0

    def request(self, target, method="GET", headers=None):
        request_headers = {"Host": "127.0.0.1:%d" % self.port, "Connection": "close"}
        request_headers.update(headers or {})
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        self.addCleanup(connection.close)
        connection.request(method, target, headers=request_headers)
        response = connection.getresponse()
        body = response.read()
        return response, body

    def api_path(self, path="/api/ping", token="default", **params):
        query = dict(params)
        if token == "default":
            query["session"] = self.server.session_token
        elif token is not None:
            query["session"] = token
        return path + ("?" + urllib.parse.urlencode(query) if query else "")

    def assert_json_error(self, response, body, status=403, message=None):
        self.assertEqual(response.status, status)
        self.assertTrue(response.getheader("Content-Type").startswith("application/json"))
        payload = json.loads(body.decode("utf-8"))
        self.assertFalse(payload["ok"])
        if message is not None:
            self.assertEqual(payload["msg"], message)
        self.assertNotIn(self.server.session_token, body.decode("utf-8"))

    def test_server_is_bound_to_loopback_and_ping_requires_session(self):
        self.assertEqual(self.server.server_address[0], "127.0.0.1")
        response, body = self.request(self.api_path())
        self.assertEqual(response.status, 200)
        self.assertEqual(json.loads(body), {
            "ok": True, "app": "VIP Stream Resolver", "version": "3.1.0",
        })
        response, body = self.request("/api/ping")
        self.assert_json_error(response, body, message="invalid player session")

    def test_api_rejects_missing_wrong_and_duplicate_session_credentials(self):
        for query in (
            "", "?session=wrong", "?session=", "?session=wrong&session=" + self.server.session_token,
            "?session=" + self.server.session_token + "extra",
        ):
            with self.subTest(query=query[:70]):
                response, body = self.request("/api/ping" + query)
                self.assert_json_error(response, body, message="invalid player session")
        # Duplicate session parameters are ambiguous and are rejected as one unit.
        response, body = self.request(self.api_path() + "&session=wrong")
        self.assert_json_error(response, body, message="invalid player session")

    def test_api_authenticates_every_protected_endpoint(self):
        upstream = "https://93.184.216.34/video"
        endpoints = (
            "/api/resolve?" + urllib.parse.urlencode({"src": upstream}),
            "/api/m3u8?" + urllib.parse.urlencode({"u": upstream}),
            "/api/seg?" + urllib.parse.urlencode({"u": upstream}),
            "/api/prefetch?" + urllib.parse.urlencode({"u": upstream}),
        )
        for path in endpoints:
            with self.subTest(path=path):
                with mock.patch.object(resolver, "resolve") as resolve, \
                        mock.patch.object(resolver, "validate_remote_url") as validate, \
                        mock.patch.object(resolver, "proxy_open") as opened:
                    response, body = self.request(path)
                self.assert_json_error(response, body, message="invalid player session")
                resolve.assert_not_called()
                validate.assert_not_called()
                opened.assert_not_called()

    def test_valid_host_header_accepts_only_exact_listener(self):
        for host in ("127.0.0.1:%d" % self.port, "localhost:%d" % self.port, "LOCALHOST:%d" % self.port):
            with self.subTest(host=host):
                response, body = self.request(self.api_path(), headers={"Host": host})
                self.assertEqual(response.status, 200)
                self.assertTrue(json.loads(body)["ok"])

    def test_invalid_host_is_rejected_before_session_or_resource_access(self):
        for host in (
            "evil.test:%d" % self.port, "localhost.evil.test:%d" % self.port,
            "127.0.0.1.evil.test:%d" % self.port, "127.0.0.1:%d" % (self.port + 1),
            "127.0.0.1", "[::1]:%d" % self.port, "127.0.0.1:0",
        ):
            with self.subTest(host=host):
                response, body = self.request(self.api_path(token="wrong"), headers={"Host": host})
                self.assert_json_error(response, body, message="invalid host")
                self.assertNotIn(self.server.session_token, body.decode("utf-8"))

    def test_same_origin_and_no_origin_are_accepted(self):
        for origin in (None, "http://127.0.0.1:%d" % self.port, "http://localhost:%d/" % self.port):
            with self.subTest(origin=origin):
                headers = {} if origin is None else {"Origin": origin}
                response, body = self.request(self.api_path(), headers=headers)
                self.assertEqual(response.status, 200)
                self.assertTrue(json.loads(body)["ok"])

    def test_cross_origin_is_rejected_before_api_session_check(self):
        for origin in (
            "https://evil.test", "http://evil.test:%d" % self.port,
            "http://localhost:%d/path" % self.port, "https://localhost:%d" % self.port,
            "http://localhost:%d/?x=1" % self.port, "null",
        ):
            with self.subTest(origin=origin):
                response, body = self.request(self.api_path(token="wrong"), headers={"Origin": origin})
                self.assert_json_error(response, body, message="cross-origin request rejected")

    def test_cross_site_fetch_metadata_is_rejected(self):
        for site in ("cross-site", "same-site"):
            with self.subTest(site=site):
                response, body = self.request(self.api_path(), headers={"Sec-Fetch-Site": site})
                self.assert_json_error(response, body, message="cross-site request rejected")
        for site in ("same-origin", "none"):
            with self.subTest(site=site):
                response, body = self.request(self.api_path(), headers={"Sec-Fetch-Site": site})
                self.assertEqual(response.status, 200)

    def test_static_resource_allowlist_and_security_headers(self):
        for path in ("/", "/index.html", "/player.html"):
            with self.subTest(path=path):
                response, body = self.request(path)
                self.assertEqual(response.status, 200)
                self.assertEqual(body, self.html)
                self.assertEqual(response.getheader("Cache-Control"), "no-store")
                self.assertEqual(response.getheader("X-Content-Type-Options"), "nosniff")
                self.assertEqual(response.getheader("Referrer-Policy"), "no-referrer")
                self.assertIn("default-src 'self'", response.getheader("Content-Security-Policy"))
                self.assertNotIn(self.server.session_token.encode(), body)
        response, body = self.request("/hls.min.js")
        self.assertEqual(response.status, 200)
        self.assertEqual(body, self.javascript)
        response, body = self.request("/favicon.ico")
        self.assertEqual((response.status, body), (204, b""))

    def test_session_javascript_is_same_origin_but_api_token_is_not_in_html(self):
        response, body = self.request("/session.js")
        self.assertEqual(response.status, 200)
        self.assertEqual(body.decode(), 'window.VIP_SESSION="%s";' % self.server.session_token)
        response, body = self.request("/session.js", headers={"Origin": "https://evil.test"})
        self.assert_json_error(response, body, message="cross-origin request rejected")
        self.assertNotIn(self.server.session_token.encode(), body)
        response, body = self.request("/player.html")
        self.assertNotIn(self.server.session_token.encode(), body)

    def test_private_files_traversal_and_source_files_are_not_served(self):
        paths = (
            "/private.txt", "/net_security.py", "/vip_stream_resolver.py", "/parsers.json",
            "/README.md", "/docs/USER_GUIDE.zh-CN.md", "/tests/test_local_player.py",
            "/..%2Fprivate.txt", "/%2e%2e/private.txt", "/../private.txt",
            "/..%5Cprivate.txt", "/static/player.html", "//private.txt",
        )
        for path in paths:
            with self.subTest(path=path):
                response, body = self.request(self.api_path(path))
                self.assert_json_error(response, body, status=404, message="not found")
                for secret in (b"TOP-SECRET-FIXTURE", b"JX_AES_KEY", b"ARTPLAYERliUlanG", b"offline-session-token"):
                    self.assertNotIn(secret, body)

    def test_missing_session_cannot_reach_private_static_paths(self):
        # Static allowlisting is independent of the API token; unknown paths remain 404.
        response, body = self.request("/private.txt?session=" + self.server.session_token)
        self.assert_json_error(response, body, status=404, message="not found")
        self.assertNotIn(b"TOP-SECRET-FIXTURE", body)

    def test_head_has_headers_without_leaking_body(self):
        response, body = self.request("/player.html", method="HEAD")
        self.assertEqual(response.status, 200)
        self.assertEqual(body, b"")
        self.assertEqual(response.getheader("Content-Length"), str(len(self.html)))
        response, body = self.request(self.api_path(), method="HEAD")
        self.assertEqual(response.status, 200)
        self.assertEqual(body, b"")

    def test_options_and_query_field_limit_do_not_expose_resources(self):
        response, body = self.request("/api/ping", method="OPTIONS")
        self.assert_json_error(response, body, status=405, message="method not allowed")
        query = "&".join("k%d=v" % index for index in range(17))
        response, body = self.request("/api/ping?" + query)
        self.assert_json_error(response, body, status=400, message="too many query fields")

    def test_valid_authenticated_segment_request_uses_exact_cache_without_network(self):
        target = "https://93.184.216.34/a.ts?id=1&sig=one"
        other = "https://93.184.216.34/a.ts?id=1&sig=two"
        resolver._cache_put(target, b"0123456789")

        path = self.api_path("/api/seg", u=target, r="https://ref.example/")
        with mock.patch.object(resolver, "proxy_open") as opened:
            response, body = self.request(path)
        self.assertEqual(response.status, 200)
        self.assertEqual(body, b"0123456789")
        self.assertEqual(response.getheader("Accept-Ranges"), "bytes")
        opened.assert_not_called()

    def test_authenticated_range_is_served_locally(self):
        target = "https://93.184.216.34/range.ts?token=offline"
        resolver._cache_put(target, b"0123456789")

        path = self.api_path("/api/seg", u=target)
        with mock.patch.object(resolver, "proxy_open") as opened:
            response, body = self.request(path, headers={"Range": "bytes=2-5"})
        self.assertEqual(response.status, 206)
        self.assertEqual(body, b"2345")
        self.assertEqual(response.getheader("Content-Range"), "bytes 2-5/10")
        opened.assert_not_called()


if __name__ == "__main__":
    unittest.main()
