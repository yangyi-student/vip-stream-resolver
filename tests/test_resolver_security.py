# -*- coding: utf-8 -*-
"""Offline tests for resolver configuration, AES decoding and bounded caches."""
import base64
import json
import os
import tempfile
import threading
import unittest
from unittest import mock

import net_security as ns
import vip_stream_resolver as resolver


class ParserConfigTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = os.path.join(self.temp.name, "parsers.json")
        self.config_patch = mock.patch.object(resolver, "config_path", return_value=self.path)
        self.config_patch.start()
        self.addCleanup(self.config_patch.stop)
        # Replace DNS with a mock directly so an unexpected call fails at the boundary.
        self.dns_mock = mock.Mock(side_effect=AssertionError("unexpected DNS lookup"))
        self.dns_patch = mock.patch.object(ns.socket, "getaddrinfo", self.dns_mock)
        self.dns_patch.start()
        self.addCleanup(self.dns_patch.stop)

    def write_config(self, data):
        with open(self.path, "w", encoding="utf-8") as stream:
            json.dump(data, stream, ensure_ascii=False)

    def test_valid_config_is_normalized_without_dns(self):
        self.write_config({"version": 2, "parsers": [
            {"name": "  本地测试线路  ", "url": "https://media.example.net/index.php?url=",
             "tier": 3, "timeout": 4.5},
        ]})
        self.assertEqual(resolver.load_parsers(), [{
            "name": "本地测试线路", "url": "https://media.example.net/index.php?url=",
            "tier": 3, "timeout": 4.5,
        }])
        self.dns_mock.assert_not_called()

    def test_missing_file_uses_builtin_defaults(self):
        result = resolver.load_parsers()
        self.assertEqual(len(result), len(resolver.DEFAULT_PARSERS))
        self.assertTrue(all(line["url"].startswith("https://") for line in result))
        self.assertTrue(all(line["url"].endswith("=") for line in result))
        self.dns_mock.assert_not_called()

    def test_top_level_shape_and_entry_count_are_validated(self):
        cases = [
            [], {}, {"parsers": {}}, {"parsers": []},
            {"parsers": [{"name": "x", "url": "https://media.example.net/?url="}] * 33},
        ]
        for config in cases:
            with self.subTest(config=str(config)[:100]):
                self.write_config(config)
                with self.assertRaises(ValueError):
                    resolver.load_parsers()
        self.dns_mock.assert_not_called()

    def test_entry_fields_names_and_tiers_are_validated(self):
        valid = {"name": "line", "url": "https://media.example.net/?url=", "tier": 2}
        cases = [
            "not-an-object", dict(valid, extra=1), dict(valid, name=""),
            dict(valid, name="x" * 81), dict(valid, tier=-1), dict(valid, tier=20),
            dict(valid, tier=1.5), dict(valid, tier=True), dict(valid, tier="2"), dict(valid, tier="bad"),
        ]
        for line in cases:
            with self.subTest(line=line):
                self.write_config({"parsers": [line]})
                with self.assertRaises(ValueError):
                    resolver.load_parsers()

    def test_timeout_range_and_type_are_validated(self):
        for timeout in (True, False, "8", None, 0, 0.9, 60.1, 61, float("nan"), float("inf")):
            with self.subTest(timeout=timeout):
                self.write_config({"parsers": [{
                    "name": "line", "url": "https://media.example.net/?url=", "timeout": timeout,
                }]})
                with self.assertRaises(ValueError):
                    resolver.load_parsers()

    def test_parser_endpoints_require_public_https_and_query_prefix(self):
        for url in (
            "http://media.example.net/?url=", "https://localhost/?url=",
            "https://example/?url=", "https://user:pass@media.example.net/?url=",
            "https://127.0.0.1/?url=", "https://192.0.2.1/?url=",
            "file:///tmp/parsers?url=", "https://media.example.net/?url=fixed",
        ):
            with self.subTest(url=url):
                self.write_config({"parsers": [{"name": "line", "url": url}]})
                with self.assertRaises((ValueError, ns.SecurityError)):
                    resolver.load_parsers()
        self.dns_mock.assert_not_called()

    def test_hostname_length_and_scheme_case(self):
        # HTTPS scheme matching is case-insensitive under RFC 3986.
        self.write_config({"parsers": [{
            "name": "line", "url": "HTTPS://MEDIA.EXAMPLE.NET/?url=",
        }]})
        try:
            lines = resolver.load_parsers()
        except ValueError as exc:
            self.fail("valid uppercase HTTPS scheme was rejected: %s" % exc)
        self.assertEqual(lines[0]["url"], "HTTPS://MEDIA.EXAMPLE.NET/?url=")


class AesValidationTests(unittest.TestCase):
    VECTOR_URL = "fzx6RKG+4Ml0quoD3Zi+8t8JDl1i88CP/9CJq8l1fMCGpQ0oQmA+DSbUWf4JScoktteOtGU3Qy7eDI5vgx0BvA=="
    VECTOR_FULL_PAD = "j+euFwl2Z57hhkzkRogjkg=="

    def test_known_aes_cbc_vector_decrypts_offline(self):
        self.assertEqual(
            resolver._aes_decrypt(self.VECTOR_URL),
            "https://media.example.com/video.m3u8?token=offline",
        )
        self.assertEqual(resolver._aes_decrypt(self.VECTOR_FULL_PAD), "123456789012345")

    def test_invalid_pkcs7_padding_is_rejected(self):
        raw = bytearray(base64.b64decode(self.VECTOR_FULL_PAD))
        for index in (0, 5, 14, 15):
            with self.subTest(index=index):
                tampered = bytearray(raw)
                tampered[index] ^= 0x01
                with self.assertRaises((ValueError, UnicodeDecodeError)):
                    resolver._aes_decrypt(base64.b64encode(tampered).decode("ascii"))

    def test_invalid_ciphertext_key_and_iv_lengths_are_rejected(self):
        key = resolver.JX_AES_KEY
        iv = resolver.JX_AES_IV
        for data in (b"", b"a", b"a" * 15, b"a" * 17, b"a" * 31):
            with self.subTest(data_length=len(data)):
                with self.assertRaises(ValueError):
                    resolver._aes_decrypt_py(data, key, iv)
        for bad_key, bad_iv in ((b"", iv), (b"a" * 15, iv), (b"a" * 17, iv), (key, b""), (key, b"a" * 15), (key, b"a" * 17)):
            with self.subTest(key_length=len(bad_key), iv_length=len(bad_iv)):
                with self.assertRaises(ValueError):
                    resolver._aes_decrypt_py(b"a" * 16, bad_key, bad_iv)

    def test_malformed_base64_and_response_lengths_are_rejected(self):
        for encoded in (
            None, b"bytes", "", "short", "a" * 15, "not!base64!", "abc", "a===",
            "A" * (resolver.MAX_BYTES + 1), "A" * resolver.MAX_BYTES,
        ):
            with self.subTest(encoded=str(encoded)[:30]):
                with self.assertRaises(ValueError):
                    resolver._aes_decrypt(encoded)


class ManifestCacheTests(unittest.TestCase):
    def setUp(self):
        self.saved = (dict(resolver._MAN_CACHE), list(resolver._MAN_ORDER), resolver._MAN_MAX)
        resolver._MAN_CACHE.clear()
        resolver._MAN_ORDER.clear()
        self.addCleanup(self.restore)

    def restore(self):
        resolver._MAN_CACHE.clear()
        resolver._MAN_ORDER.clear()
        resolver._MAN_CACHE.update(self.saved[0])
        resolver._MAN_ORDER.extend(self.saved[1])
        resolver._MAN_MAX = self.saved[2]

    def test_exact_url_is_the_only_manifest_key(self):
        first = "https://media.example.net/watch?id=shared&token=first"
        second = "https://media.example.net/watch?id=shared&token=second"
        self.assertEqual(resolver._man_keys(first), [first])
        self.assertEqual(resolver._man_keys(second), [second])
        self.assertNotEqual(resolver._man_keys(first), resolver._man_keys(second))
        resolver._man_put(first, ("first-body", "first-ref"))
        self.assertEqual(resolver._man_get(first), ("first-body", "first-ref"))
        self.assertIsNone(resolver._man_get(second))

    def test_fetch_manifest_cache_hit_does_not_open_network(self):
        url = "https://media.example.net/playlist?id=7&token=secret"
        resolver._man_put(url, ("#EXTM3U\na.ts\n", "https://ref.example.net/"))
        with mock.patch.object(resolver, "proxy_open") as opened:
            self.assertEqual(
                resolver.fetch_manifest(url),
                ("#EXTM3U\na.ts\n", "https://ref.example.net/"),
            )
        opened.assert_not_called()

    def test_distinct_signed_urls_are_fetched_and_cached_separately(self):
        urls = [
            "https://media.example.net/playlist?id=7&token=one",
            "https://media.example.net/playlist?id=7&token=two",
        ]
        bodies = ["#EXTM3U\none.ts\n", "#EXTM3U\ntwo.ts\n"]
        calls = []

        class Response:
            def __init__(self, body):
                self.body = body
                self.closed = False

            def read(self, size):
                body, self.body = self.body, b""
                return body

            def close(self):
                self.closed = True

        def opened(url, referer, timeout):
            calls.append((url, referer, timeout))
            return Response(bodies[len(calls) - 1].encode())

        with mock.patch.object(resolver, "referer_candidates", return_value=["https://ref.example.net/"]), \
                mock.patch.object(resolver, "proxy_open", side_effect=opened):
            self.assertEqual(resolver.fetch_manifest(urls[0]), (bodies[0], "https://ref.example.net/"))
            self.assertEqual(resolver.fetch_manifest(urls[1]), (bodies[1], "https://ref.example.net/"))
            self.assertEqual(resolver.fetch_manifest(urls[0]), (bodies[0], "https://ref.example.net/"))
        self.assertEqual([call[0] for call in calls], urls)
        self.assertEqual(set(resolver._MAN_CACHE), set(urls))

    def test_manifest_cache_is_entry_bounded_and_lru(self):
        resolver._MAN_MAX = 3
        for index in range(3):
            resolver._man_put(str(index), (str(index), ""))
        self.assertEqual(resolver._man_get("0"), ("0", ""))
        resolver._man_put("3", ("3", ""))
        self.assertNotIn("1", resolver._MAN_CACHE)
        self.assertEqual(set(resolver._MAN_CACHE), {"0", "2", "3"})
        self.assertEqual(len(resolver._MAN_CACHE), len(resolver._MAN_ORDER))

    def test_replacing_manifest_does_not_duplicate_lru_order(self):
        resolver._MAN_MAX = 2
        resolver._man_put("a", ("old", ""))
        resolver._man_put("a", ("new", ""))
        self.assertEqual(resolver._man_get("a"), ("new", ""))
        self.assertEqual(resolver._MAN_ORDER, ["a"])


class SegmentCacheTests(unittest.TestCase):
    def setUp(self):
        self.saved = (
            dict(resolver._SEG_CACHE), list(resolver._SEG_ORDER), resolver._SEG_BYTES,
            dict(resolver._SEG_INFLIGHT), resolver._CACHE_MAX, resolver._CACHE_MAX_BYTES,
            resolver.SEGMENT_MAX_BYTES,
        )
        resolver._SEG_CACHE.clear()
        resolver._SEG_ORDER.clear()
        resolver._SEG_INFLIGHT.clear()
        resolver._SEG_BYTES = 0
        self.addCleanup(self.restore)

    def restore(self):
        resolver._SEG_CACHE.clear()
        resolver._SEG_ORDER.clear()
        resolver._SEG_INFLIGHT.clear()
        resolver._SEG_CACHE.update(self.saved[0])
        resolver._SEG_ORDER.extend(self.saved[1])
        resolver._SEG_BYTES = self.saved[2]
        resolver._SEG_INFLIGHT.update(self.saved[3])
        resolver._CACHE_MAX = self.saved[4]
        resolver._CACHE_MAX_BYTES = self.saved[5]
        resolver.SEGMENT_MAX_BYTES = self.saved[6]

    def test_exact_url_isolates_cached_bytes(self):
        one = "https://media.example.net/a.ts?id=1&sig=one"
        two = "https://media.example.net/a.ts?id=1&sig=two"
        resolver._cache_put(one, b"first")
        self.assertEqual(resolver._cache_get(one), b"first")
        self.assertIsNone(resolver._cache_get(two))
        self.assertEqual(resolver._SEG_BYTES, 5)

    def test_byte_limit_evicts_oldest_items_and_keeps_accounting_exact(self):
        resolver._CACHE_MAX = 96
        resolver._CACHE_MAX_BYTES = 10
        resolver._cache_put("a", b"1234")
        resolver._cache_put("b", b"5678")
        resolver._cache_put("c", b"90")
        self.assertEqual(set(resolver._SEG_CACHE), {"a", "b", "c"})
        self.assertEqual(resolver._SEG_BYTES, 10)
        self.assertEqual(resolver._SEG_ORDER, ["a", "b", "c"])
        resolver._cache_put("d", b"z")
        self.assertEqual(set(resolver._SEG_CACHE), {"b", "c", "d"})
        self.assertEqual(resolver._SEG_BYTES, 7)
        self.assertEqual(resolver._SEG_ORDER, ["b", "c", "d"])
        resolver._cache_put("b", b"xy")
        self.assertEqual(resolver._SEG_BYTES, 5)
        self.assertEqual(resolver._SEG_ORDER, ["c", "d", "b"])
        self.assertEqual(resolver._cache_get("b"), b"xy")

    def test_single_oversize_item_does_not_exceed_byte_limit(self):
        resolver._CACHE_MAX_BYTES = 10
        resolver._cache_put("large", b"x" * 11)
        self.assertEqual(resolver._SEG_CACHE, {})
        self.assertEqual(resolver._SEG_ORDER, [])
        self.assertEqual(resolver._SEG_BYTES, 0)
        self.assertIsNone(resolver._cache_get("large"))

    def test_entry_count_limit_and_replacement_accounting(self):
        resolver._CACHE_MAX = 2
        resolver._CACHE_MAX_BYTES = 1024
        resolver._cache_put("a", b"12345")
        resolver._cache_put("b", b"12345")
        resolver._cache_put("a", b"1")
        self.assertEqual(resolver._SEG_BYTES, 6)
        self.assertEqual(resolver._SEG_ORDER, ["b", "a"])
        resolver._cache_put("c", b"1")
        self.assertEqual(set(resolver._SEG_CACHE), {"a", "c"})
        self.assertEqual(resolver._SEG_BYTES, 2)

    def test_cache_get_refreshes_lru_recency(self):
        resolver._CACHE_MAX = 2
        resolver._CACHE_MAX_BYTES = 1024
        resolver._cache_put("a", b"a")
        resolver._cache_put("b", b"b")
        self.assertEqual(resolver._cache_get("a"), b"a")
        resolver._cache_put("c", b"c")
        self.assertEqual(resolver._cache_get("a"), b"a")
        self.assertIsNone(resolver._cache_get("b"), "a cache hit must make 'b' the LRU victim")
        self.assertEqual(resolver._cache_get("c"), b"c")

    def test_singleflight_coalesces_concurrent_downloads(self):
        payload = b"x" * 2048
        worker_count = 12
        barrier = threading.Barrier(worker_count)
        entered = threading.Event()
        release = threading.Event()
        calls = []
        errors = []
        results = []

        def download(url, referer):
            calls.append((url, referer))
            entered.set()
            self.assertTrue(release.wait(5), "download was not released")
            resolver._cache_put(url, payload)
            return payload

        def worker():
            try:
                barrier.wait(5)
                results.append(resolver._grab("https://media.example.net/a.ts", "https://ref.example.net/"))
            except Exception as exc:
                errors.append(exc)

        with mock.patch.object(resolver, "_download_grab", side_effect=download):
            threads = [threading.Thread(target=worker) for _ in range(worker_count)]
            for thread in threads:
                thread.start()
            self.assertTrue(entered.wait(5), "no download started")
            release.set()
            for thread in threads:
                thread.join(5)
        self.assertFalse(errors)
        self.assertEqual(results, [payload] * worker_count)
        self.assertEqual(calls, [("https://media.example.net/a.ts", "https://ref.example.net/")])
        self.assertEqual(resolver._SEG_INFLIGHT, {})

    def test_failed_singleflight_releases_waiters_and_cleans_state(self):
        """Concurrent callers all fail, the in-flight registry is cleaned up, and no
        caller starts more than one upstream attempt for the same burst."""
        url = "https://media.example.net/fail.ts"
        worker_count = 6
        barrier = threading.Barrier(worker_count)
        entered = threading.Event()
        release = threading.Event()
        calls = []
        errors = []

        def download(target, referer):
            calls.append(target)
            entered.set()
            self.assertTrue(release.wait(5), "owner was never released")
            raise OSError("offline")

        def worker():
            try:
                barrier.wait(5)
                resolver._grab(url, None)
            except Exception as exc:
                errors.append(exc)

        with mock.patch.object(resolver, "_download_grab", side_effect=download):
            threads = [threading.Thread(target=worker) for _ in range(worker_count)]
            for thread in threads:
                thread.start()
            self.assertTrue(entered.wait(5), "no download started")
            release.set()
            for thread in threads:
                thread.join(10)
            self.assertTrue(all(not thread.is_alive() for thread in threads))

        self.assertEqual(len(errors), worker_count)
        self.assertTrue(all(isinstance(exc, (OSError, RuntimeError)) for exc in errors))
        self.assertTrue(1 <= len(calls) <= worker_count, calls)
        self.assertEqual(set(calls), {url})
        self.assertEqual(resolver._SEG_INFLIGHT, {})

    def test_download_grab_enforces_segment_size_and_minimum_length(self):
        class Response:
            def __init__(self, data):
                self.data = data

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        url = "https://media.example.net/a.ts"
        with mock.patch.object(resolver, "proxy_open", return_value=Response(b"short")), \
                mock.patch.object(resolver, "read_with_deadline", side_effect=lambda response, limit, stall: response.data), \
                mock.patch.object(resolver, "_cache_put") as put:
            with self.assertRaises(ValueError):
                resolver._download_grab(url, None)
        put.assert_not_called()


if __name__ == "__main__":
    unittest.main()
