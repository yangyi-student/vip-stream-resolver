# -*- coding: utf-8 -*-
"""Offline regression tests for URL, TLS, response and diagnostic boundaries."""
import io
import socket
import ssl
import unittest
import urllib.request
from unittest import mock

import net_security as ns


class TlsContextTests(unittest.TestCase):
    def test_ssl_ctx_uses_default_secure_context(self):
        sentinel = object()
        import vip_stream_resolver
        with mock.patch("net_security.ssl.create_default_context", return_value=sentinel) as create, \
                mock.patch.object(vip_stream_resolver, "create_ssl_context", return_value=sentinel) as resolver_create:
            self.assertIs(ns.create_ssl_context(), sentinel)
            self.assertIs(vip_stream_resolver.ssl_ctx(), sentinel)
        create.assert_called_once_with()
        resolver_create.assert_called_once_with()

    def test_default_context_verifies_certificates_and_hostnames(self):
        context = ns.create_ssl_context()
        self.assertIsInstance(context, ssl.SSLContext)
        self.assertEqual(context.verify_mode, ssl.CERT_REQUIRED)
        self.assertTrue(context.check_hostname)
        self.assertEqual(context.minimum_version, ssl.TLSVersion.TLSv1_2)

    def test_open_remote_uses_secure_context_and_guarded_redirects(self):
        context = ssl.create_default_context()
        opener = mock.MagicMock()
        opener.open.return_value = object()
        request = urllib.request.Request("https://93.184.216.34/index")
        with mock.patch.object(ns, "validate_remote_url") as validate, \
                mock.patch.object(ns, "create_ssl_context", return_value=context), \
                mock.patch.object(ns.urllib.request, "build_opener", return_value=opener) as build:
            result = ns.open_remote(request, timeout=7)
        self.assertIs(result, opener.open.return_value)
        validate.assert_called_once_with(request.full_url)
        handlers = build.call_args.args
        self.assertTrue(any(isinstance(h, ns.SafeRedirectHandler) for h in handlers))
        https = [h for h in handlers if isinstance(h, urllib.request.HTTPSHandler)]
        self.assertEqual(len(https), 1)
        self.assertIs(https[0]._context, context)
        opener.open.assert_called_once_with(request, timeout=7)

    def test_redirect_is_validated_before_parent_handler(self):
        handler = ns.SafeRedirectHandler()
        request = urllib.request.Request("https://93.184.216.34/")
        parent = mock.patch.object(
            urllib.request.HTTPRedirectHandler, "redirect_request", return_value="next"
        )
        with mock.patch.object(ns, "validate_remote_url") as validate, parent as super_redirect:
            result = handler.redirect_request(
                request, None, 302, "Found", {}, "https://198.51.100.7/private"
            )
        self.assertEqual(result, "next")
        validate.assert_called_once_with("https://198.51.100.7/private")
        super_redirect.assert_called_once()


class RemoteUrlTests(unittest.TestCase):
    def test_public_http_and_https_literals_are_accepted(self):
        for url in (
            "http://93.184.216.34/video",
            "https://[2606:2800:21f:cb07:6820:80da:af6b:8b2c]:443/v",
            "HTTPS://93.184.216.34./video",
        ):
            with self.subTest(url=url):
                with mock.patch.object(ns.socket, "getaddrinfo") as dns:
                    self.assertEqual(ns.validate_remote_url(url), url)
                dns.assert_not_called()

    def test_only_http_and_https_schemes_are_accepted(self):
        for url in (
            "file:///C:/Windows/win.ini", "ftp://93.184.216.34/a",
            "gopher://93.184.216.34/a", "data:text/plain,hello",
            "javascript:alert(1)", "//93.184.216.34/a", "93.184.216.34/a",
        ):
            with self.subTest(url=url):
                with mock.patch.object(ns.socket, "getaddrinfo") as dns:
                    with self.assertRaises(ns.SecurityError):
                        ns.validate_remote_url(url)
                dns.assert_not_called()

    def test_user_credentials_are_rejected(self):
        for url in (
            "https://user@93.184.216.34/v",
            "https://user:password@93.184.216.34/v",
            "https://:password@93.184.216.34/v",
            "https://user:password@[2606:2800:21f:cb07:6820:80da:af6b:8b2c]/v",
        ):
            with self.subTest(url=url):
                with self.assertRaises(ns.SecurityError):
                    ns.validate_remote_url(url)

    def test_non_global_literal_addresses_are_rejected(self):
        hosts = (
            "127.0.0.1", "127.8.9.10", "10.1.2.3", "172.16.1.2",
            "192.168.1.2", "169.254.169.254", "0.0.0.0", "224.0.0.1",
            "255.255.255.255", "192.0.2.10", "198.51.100.8", "203.0.113.9",
            "192.0.0.1", "100.64.0.1", "198.18.0.1", "240.0.0.1",
            "[::1]", "[::]", "[::ffff:127.0.0.1]", "[fc00::1]",
            "[fe80::1]", "[2001:db8::1]", "[ff02::1]",
        )
        for host in hosts:
            with self.subTest(host=host):
                with mock.patch.object(ns.socket, "getaddrinfo") as dns:
                    with self.assertRaises(ns.SecurityError):
                        ns.validate_remote_url("http://" + host + "/video")
                dns.assert_not_called()

    def test_local_documentation_and_reserved_domains_are_rejected(self):
        # These names are non-routable by RFC 6761/2606; validation must not depend on DNS.
        for host in (
            "localhost", "LOCALHOST", "localhost.", "foo.localhost",
            "example", "www.example", "test", "foo.test", "invalid", "foo.invalid",
            "local", "printer.local", "internal", "service.internal",
            "home.arpa", "router.home.arpa",
        ):
            with self.subTest(host=host):
                with mock.patch.object(ns.socket, "getaddrinfo") as dns:
                    with self.assertRaises(ns.SecurityError):
                        ns.validate_remote_url("https://" + host + "/video")
                dns.assert_not_called()

    def test_hostname_resolution_checks_every_answer(self):
        calls = []

        def answers(host, port, type):
            calls.append((host, port, type))
            return [
                (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", port)),
                (socket.AF_INET6, socket.SOCK_STREAM, 6, "", ("2606:2800:21f:cb07:6820:80da:af6b:8b2c", port, 0, 0)),
            ]

        with mock.patch.object(ns.socket, "getaddrinfo", side_effect=answers):
            url = "https://media.example.net:8443/v"
            self.assertEqual(ns.validate_remote_url(url), url)
        self.assertEqual(calls, [("media.example.net", 8443, socket.SOCK_STREAM)])

        for answer in ("127.0.0.1", "10.0.0.8", "192.0.2.1", "::1", "2001:db8::2"):
            with self.subTest(answer=answer):
                results = [
                    (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443)),
                    (socket.AF_INET, socket.SOCK_STREAM, 6, "", (answer, 443)),
                ]
                with mock.patch.object(ns.socket, "getaddrinfo", return_value=results):
                    with self.assertRaises(ns.SecurityError):
                        ns.validate_remote_url("https://media.example.net/v")

    def test_dns_failure_empty_or_invalid_results_are_rejected(self):
        cases = (
            OSError("offline"), [], [
                (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("not-an-ip", 443))
            ],
        )
        for result in cases:
            with self.subTest(result=result):
                patch = mock.patch.object(ns.socket, "getaddrinfo", side_effect=result) \
                    if isinstance(result, OSError) else mock.patch.object(ns.socket, "getaddrinfo", return_value=result)
                with patch:
                    with self.assertRaises(ns.SecurityError):
                        ns.validate_remote_url("https://media.example.net/v")

    def test_disabled_resolution_still_enforces_host_policy(self):
        with mock.patch.object(ns.socket, "getaddrinfo") as dns:
            self.assertEqual(
                ns.validate_remote_url("https://media.example.net/v", resolve=False),
                "https://media.example.net/v",
            )
            with self.assertRaises(ns.SecurityError):
                ns.validate_remote_url("https://localhost/v", resolve=False)
        dns.assert_not_called()

    def test_malformed_ports_lengths_and_control_characters_are_rejected(self):
        for url in (
            "", "   ", "https://93.184.216.34:0/", "https://93.184.216.34:65536/",
            "https://93.184.216.34:nope/", "https://93.184.216.34\n@localhost/",
            "https://93.184.216.34/" + "a" * 8192,
            "https://[fe80::1%25eth0]/", "https://[fe80::1%eth0]/",
        ):
            with self.subTest(url=url):
                with self.assertRaises(ns.SecurityError):
                    ns.validate_remote_url(url)


class LocalRequestValidationTests(unittest.TestCase):
    PORT = 18765

    def test_exact_listener_host_is_accepted(self):
        for host in ("127.0.0.1", "localhost", "LOCALHOST", "LocalHost"):
            with self.subTest(host=host):
                self.assertTrue(ns.valid_local_host(host + ":" + str(self.PORT), self.PORT))

    def test_wrong_or_ambiguous_host_headers_are_rejected(self):
        for host in (
            None, "", "127.0.0.1", "localhost", "127.0.0.1:18764",
            "127.0.0.1:018765", "localhost:18765:80", "127.0.0.1:18765,evil.test",
            "evil.test:18765", "localhost.evil.test:18765", "127.0.0.1.evil.test:18765",
            "[::1]:18765", "127.0.0.1:99999", "127.0.0.1:http", "127.0.0.1:+18765",
        ):
            with self.subTest(host=host):
                self.assertFalse(ns.valid_local_host(host, self.PORT))

    def test_exact_same_origin_and_absent_origin_are_accepted(self):
        for origin in (
            None, "", "http://127.0.0.1:18765", "http://localhost:18765/",
            "HTTP://LOCALHOST:18765/", " http://127.0.0.1:18765 ",
        ):
            with self.subTest(origin=origin):
                self.assertTrue(ns.valid_local_origin(origin, self.PORT))

    def test_cross_origins_and_non_origin_urls_are_rejected(self):
        for origin in (
            "null", "https://localhost:18765", "http://localhost:18764",
            "http://localhost:18765/path", "http://localhost:18765/?x=1",
            "http://localhost:18765/#fragment", "http://localhost.:18765",
            "http://user@localhost:18765", "http://evil.test:18765",
            "http://127.0.0.1.evil.test:18765", "http://[::1]:18765",
        ):
            with self.subTest(origin=origin):
                self.assertFalse(ns.valid_local_origin(origin, self.PORT))


class BoundedReadAndRedactionTests(unittest.TestCase):
    def test_read_limited_returns_data_at_or_below_limit(self):
        response = mock.Mock()
        response.read.side_effect = [b"ab", b"c", b""]
        self.assertEqual(ns.read_limited(response, 3, chunk_size=2), b"abc")
        self.assertEqual(response.read.call_args_list, [mock.call(2), mock.call(2), mock.call(1)])
        self.assertEqual(ns.read_limited(io.BytesIO(b"abc"), 5), b"abc")

    def test_read_limited_rejects_overflow_without_unbounded_read(self):
        for chunks, expected_calls in (
            ([b"abc", b"d"], [mock.call(4), mock.call(1)]),
            ([b"abcd"], [mock.call(4)]),
        ):
            with self.subTest(chunks=chunks):
                response = mock.Mock()
                response.read.side_effect = chunks
                with self.assertRaises(ValueError):
                    ns.read_limited(response, 3, chunk_size=4)
                self.assertEqual(response.read.call_args_list, expected_calls)

    def test_read_limited_rejects_non_positive_limits(self):
        for limit in (0, -1):
            with self.subTest(limit=limit):
                with self.assertRaises(ValueError):
                    ns.read_limited(io.BytesIO(b"secret"), limit)

    def test_url_queries_and_fragments_are_redacted_in_diagnostics(self):
        source = (
            "before https://media.example.net/v.m3u8?token=abc123&sig=xyz#key=private "
            "and http://cdn.example/a.ts?auth=secret, then "
            "https://user:pass@media.example/v?x=1。 tail"
        )
        cleaned = ns.redact_text(source)
        for secret in ("abc123", "xyz", "private", "secret", "x=1"):
            self.assertNotIn(secret, cleaned)
        self.assertEqual(
            cleaned,
            "before https://media.example.net/v.m3u8 and http://cdn.example/a.ts, then "
            "https://user:pass@media.example/v。 tail",
        )

    def test_redaction_handles_multiple_urls_and_plain_text(self):
        self.assertEqual(ns.redact_text("nothing secret here"), "nothing secret here")
        self.assertEqual(
            ns.redact_text("https://a.example/p?q=1 https://b.example/p#private"),
            "https://a.example/p https://b.example/p",
        )


if __name__ == "__main__":
    unittest.main()
