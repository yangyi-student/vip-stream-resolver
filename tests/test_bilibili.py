# Copyright (c) 2026 yangyi-student
# SPDX-License-Identifier: MIT
"""Offline tests for the Bilibili engine (no network access)."""
import json
import os
import pathlib
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import bilibili_api as b  # noqa: E402


class BiliUrlTests(unittest.TestCase):
    def test_detect_bili_hosts(self):
        self.assertTrue(b.is_bili_url("https://www.bilibili.com/bangumi/play/ep3854826"))
        self.assertTrue(b.is_bili_url("https://b23.tv/abcdefg"))
        self.assertTrue(b.is_bili_url("http://m.bilibili.com/video/BV1xx"))
        self.assertFalse(b.is_bili_url("https://v.qq.com/x/cover/mzc.html"))
        self.assertFalse(b.is_bili_url("https://www.iqiyi.com/v_19rr.html"))
        self.assertFalse(b.is_bili_url("not a url"))

    def test_parse_target_kinds(self):
        cases = {
            "https://www.bilibili.com/bangumi/play/ep3854826?from_spmid=666.25": ("ep", "3854826"),
            "https://www.bilibili.com/bangumi/play/ss28747": ("ss", "28747"),
            "https://www.bilibili.com/video/BV13n1tzaEfL": ("bv", "BV13n1tzaEfL"),
            "https://www.bilibili.com/video/av123456": ("av", "123456"),
        }
        for url, expect in cases.items():
            t = b.parse_target(url, {})
            self.assertEqual((t["kind"], t["id"]), expect, url)

    def test_parse_target_rejects_other_sites(self):
        with self.assertRaises(ValueError):
            b.parse_target("https://v.qq.com/x/cover/abc.html", {})

    def test_short_link_is_followed(self):
        old = b._short_link_target
        b._short_link_target = lambda u, o: \
            "https://www.bilibili.com/bangumi/play/ep3854826"
        try:
            t = b.parse_target("https://b23.tv/xyz", {})
        finally:
            b._short_link_target = old
        self.assertEqual(t["kind"], "ep")
        self.assertEqual(t["id"], "3854826")


class BiliParseTests(unittest.TestCase):
    def test_norm_title_strips_book_marks(self):
        self.assertEqual(b._norm_title("《凡人修仙传》"), "凡人修仙传")
        self.assertEqual(b._norm_title("凡人修仙传 第二季"), "凡人修仙传")
        self.assertEqual(b._norm_title(" 凡人 修仙传 "), "凡人修仙传")

    def test_pick_episode_index_by_number(self):
        names = ["第%02d集" % i for i in range(1, 205)]
        self.assertEqual(b._pick_episode_index(names, 202, "第202集"), 201)
        self.assertEqual(b._pick_episode_index(names, 1, ""), 0)

    def test_pick_episode_index_by_label(self):
        names = ["虚天战纪", "虚天战纪下"]
        self.assertEqual(b._pick_episode_index(names, None, "虚天战纪下"), 1)

    def test_parse_lines_prefers_direct_m3u8(self):
        play_url = (
            "第01集$https://a.example/share/aaa#第02集$https://a.example/share/bbb"
            "$$$"
            "第01集$https://a.example/1/index.m3u8#第02集$https://a.example/2/index.m3u8"
        )
        lines = b._parse_eps(play_url, "feifan$$$ffm3u8")
        self.assertEqual(len(lines), 2)
        self.assertEqual(lines[0][0], "ffm3u8")
        self.assertTrue(lines[0][1][0][1].endswith("/1/index.m3u8"))

    def test_ep_number_from_title_and_share_copy(self):
        self.assertEqual(b._ep_number({"title": "202"}), 202)
        self.assertEqual(b._ep_number({"title": "慕兰之战26", "share_copy": "第202话 慕兰之战26"}), 202)
        self.assertIsNone(b._ep_number({"title": "虚天战纪"}))


class BiliAggregateTests(unittest.TestCase):
    def _fake_search(self, mapping):
        def fake(src, keyword, opts):
            items = mapping.get(src["name"])
            if items is None:
                return {"src": src, "err": "TimeoutError"}
            return {"src": src, "items": items}
        return fake

    def test_aggregate_skips_series_with_too_few_episodes(self):
        short = [{
            "vod_name": "凡人修仙传 慕兰之战",
            "vod_play_from": "x",
            "vod_play_url": "#".join(
                "第%02d集$https://short.example/%d/index.m3u8" % (i, i) for i in range(1, 27)),
        }]
        full = [{
            "vod_name": "凡人修仙传",
            "vod_play_from": "m",
            "vod_play_url": "#".join(
                "第%02d集$https://full.example/%d/index.m3u8" % (i, i) for i in range(1, 205)),
        }]
        old = b._agg_search_one
        b._agg_search_one = self._fake_search({"甲": short, "乙": full})
        try:
            r = b.aggregate_lookup("凡人修仙传", 202, "第202集", {
                "aggregate_sources": [{"name": "甲", "api": "http://a"},
                                      {"name": "乙", "api": "http://b"}],
                "timeout": 2,
            })
        finally:
            b._agg_search_one = old
        self.assertTrue(r["ok"])
        self.assertIn("/202/index.m3u8", r["url"])
        self.assertEqual(r["source"], "乙")

    def test_aggregate_reports_when_nothing_matches(self):
        old = b._agg_search_one
        b._agg_search_one = self._fake_search({})
        try:
            r = b.aggregate_lookup("凡人修仙传", 202, "第202集", {
                "aggregate_sources": [{"name": "甲", "api": "http://a"}], "timeout": 1})
        finally:
            b._agg_search_one = old
        self.assertFalse(r["ok"])
        self.assertIn("TimeoutError", " ".join(r["diag"]))

    def test_aggregate_surfaces_original_mp4(self):
        """vod_down_url 是采集站保存的上传原片，必须能按集号取到。"""
        item = {
            "vod_name": "牧神记",
            "vod_play_from": "lzm3u8",
            "vod_play_url": "#".join(
                "第%02d集$https://play.example/%d/index.m3u8" % (i, i) for i in range(1, 112)),
            "vod_down_from": "http",
            "vod_down_url": "#".join(
                "第%02d集$https://down.example/%d.mp4" % (i, i) for i in range(1, 112)),
        }
        old = b._agg_search_one
        b._agg_search_one = self._fake_search({"甲": [item]})
        try:
            r = b.aggregate_lookup("牧神记", 111, "第111话 神船", {
                "aggregate_sources": [{"name": "甲", "api": "http://a"}],
                "timeout": 2, "prefer_original": True})
        finally:
            b._agg_search_one = old
        self.assertTrue(r["ok"])
        self.assertEqual(r["down"], "https://down.example/111.mp4")
        self.assertEqual(r["url"], "")          # 原片模式：只给 mp4，不带 m3u8
        self.assertEqual(r["from"], "down")

class BiliResolveTests(unittest.TestCase):
    META = {
        "kind": "pgc", "title": "凡人修仙传 第202话 慕兰之战26",
        "season_title": "凡人修仙传", "ep_label": "《凡人修仙传》第202话 慕兰之战26",
        "ep_number": 202, "ep_id": 3854826, "bvid": "BV13n1tzaEfL",
        "aid": 117688932238758, "cid": 43978788519, "duration": 1171.0,
        "badge": "会员", "cover": "", "season_id": 28747,
    }

    def _run(self, playurl, aggregate=None, prefer="durl", prefer_original=True, sessdata=""):
        calls = {"agg": 0}

        def fake_desc(target, opts=None):
            return dict(self.META)

        def fake_playurl(meta, opts, fnval, qn=None):
            return dict(playurl)

        def fake_agg(*a, **k):
            calls["agg"] += 1
            return aggregate or {"ok": False, "diag": ["no"]}

        names = ("describe", "fetch_playurl", "aggregate_lookup")
        old = {n: getattr(b, n) for n in names}
        b.describe = fake_desc
        b.fetch_playurl = fake_playurl
        b.aggregate_lookup = fake_agg
        try:
            out = b.resolve("https://www.bilibili.com/bangumi/play/ep3854826",
                            {"aggregate_fallback": True, "prefer": prefer,
                             "prefer_original": prefer_original, "sessdata": sessdata})
        finally:
            for name, fn in old.items():
                setattr(b, name, fn)
        return out, calls

    def test_preview_falls_back_to_aggregate_m3u8(self):
        playurl = {
            "is_preview": 1, "quality": 32,
            "durl": [{"url": "https://cdn.example/preview.mp4",
                      "length": 180200, "size": 19168970, "order": 1}],
        }
        agg = {"ok": True, "url": "https://agg.example/202/index.m3u8",
               "down": "", "from": "m3u8",
               "source": "非凡资源", "ep": "第202集", "diag": ["hit"]}
        out, calls = self._run(playurl, agg)
        self.assertEqual(calls["agg"], 1)
        self.assertTrue(out["ok"])
        self.assertEqual(out["mode"], "aggregate")
        self.assertEqual(out["play_url"], "https://agg.example/202/index.m3u8")
        self.assertFalse(out["is_preview"])

    def test_official_full_episode_uses_durl(self):
        playurl = {
            "is_preview": 0, "quality": 112,
            "durl": [{"url": "https://cdn.example/full-1.mp4",
                      "length": 600000, "size": 400000000, "order": 1},
                     {"url": "https://cdn.example/full-2.mp4",
                      "length": 571000, "size": 380000000, "order": 2}],
        }
        out, calls = self._run(playurl, sessdata="SESSDATA=fake")
        self.assertEqual(calls["agg"], 0)
        self.assertTrue(out["ok"])
        self.assertEqual(out["mode"], "durl")
        self.assertEqual(len(out["segments"]), 2)
        self.assertEqual(out["play_url"], "https://cdn.example/full-1.mp4")

    def test_preview_survives_when_aggregate_fails(self):
        playurl = {"is_preview": 1, "quality": 32,
                   "durl": [{"url": "https://cdn.example/preview.mp4",
                             "length": 180200, "size": 1, "order": 1}]}
        out, _ = self._run(playurl, {"ok": False, "diag": ["no hit"]})
        self.assertTrue(out["ok"])
        self.assertEqual(out["mode"], "durl")
        self.assertTrue(out["is_preview"])

    def test_original_file_wins_over_m3u8(self):
        playurl = {"is_preview": 1, "quality": 32,
                   "durl": [{"url": "https://cdn.example/preview.mp4",
                             "length": 180200, "size": 1, "order": 1}]}
        agg = {"ok": True, "url": "https://agg.example/202/index.m3u8",
               "down": "https://down.example/202.mp4", "from": "down",
               "source": "量子资源", "ep": "第202集", "diag": ["hit"]}
        out, _ = self._run(playurl, agg)
        self.assertEqual(out["mode"], "original")
        self.assertEqual(out["play_url"], "https://down.example/202.mp4")

class BiliConfigTests(unittest.TestCase):
    def test_env_sessdata_overrides_config(self):
        old = os.environ.get("BILI_SESSDATA")
        os.environ["BILI_SESSDATA"] = "SESSDATA=abc123"
        try:
            opts = b.load_opts()
        finally:
            if old is None:
                os.environ.pop("BILI_SESSDATA", None)
            else:
                os.environ["BILI_SESSDATA"] = old
        self.assertEqual(opts["sessdata"], "SESSDATA=abc123")

    def test_default_sources_are_https_or_http(self):
        for s in b.DEFAULT_AGG_SOURCES:
            self.assertTrue(s["api"].startswith(("http://", "https://")))
            self.assertIn("api.php", s["api"])


if __name__ == "__main__":
    unittest.main()
