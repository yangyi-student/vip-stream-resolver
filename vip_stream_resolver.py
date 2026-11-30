# -*- coding: utf-8 -*-
# Copyright (c) 2026 yangyi-student
# SPDX-License-Identifier: MIT
"""VIP Stream Resolver 3.2.0 — desktop video-link resolver and local HLS player.

The application sends user-supplied video page URLs to configured third-party
resolvers, then serves the resulting media through a loopback-only player.
All third-party endpoints, request keys and decryption constants are public
protocol configuration; they are not user credentials.
"""
import base64
import http.server
import ipaddress
import json
import os
import re
import secrets
import sys
import threading
import tkinter
import urllib.parse
import urllib.request
import webbrowser
from concurrent.futures import ThreadPoolExecutor
from tkinter import messagebox

from net_security import (
    SecurityError, create_ssl_context, open_remote, read_limited,
    read_with_deadline, redact_text, valid_local_host, valid_local_origin,
    validate_remote_url,
)

# B 站原生引擎（官方 playurl + 聚合兜底）。缺失时主程序的其它平台照常工作。
try:
    import bilibili_api as bili
except Exception:  # pragma: no cover - 打包缺失/损坏时降级
    bili = None

APP_NAME = "VIP Stream Resolver"
APP_VERSION = "3.2.0"
AUTHOR = "yangyi-student"
APP_TITLE = APP_NAME + " · by " + AUTHOR
CONFIG_SCHEMA = "https://raw.githubusercontent.com/yangyi-student/vip-stream-resolver/main/parsers.schema.json"

# ------------------------------------------------------------------
# 789 直解引擎（api-api.789jiexi.net）
# POST api.php 拿 AES-CBC-128 密文，本地解出真实 m3u8
# ------------------------------------------------------------------
JX_API = "https://api-api.789jiexi.net/api.php"
JX_REFERER = "https://api-api.789jiexi.net/jiexi.php?url="
JX_KEY = "e1aca235013445cb706fe003834be25d"
JX_AES_KEY = b"ARTPLAYERliUlanG"
JX_AES_IV = b"ArtplayerliUlanG"
DISCLAIMER = "VIP Stream Resolver · 视频链接解析与本地播放 · 作者：yangyi-student"

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")

MAX_BYTES = 120000
PROBE_TIMEOUT = 8

# ------------------------------------------------------------------
# 解析线路池
# tier 越小越优先；同一 tier 内并发抢跑，谁先返回可用就打开谁
# ------------------------------------------------------------------
DEFAULT_PARSERS = [
    {"name": "YParse 主线路", "url": "https://jx.yparse.com/index.php?url=", "tier": 0},
    {"name": "YParse 镜像",   "url": "https://yparse.ik9.cc/index.php?url=",  "tier": 0},
    {"name": "YParse 直连",   "url": "https://jx.yparse.com/?url=",           "tier": 0},
    {"name": "OK 解析",       "url": "https://okjx.cc/?url=",                 "tier": 1},
    {"name": "ikanbot",       "url": "https://jx.ikanbot.com/?url=",          "tier": 1},
    {"name": "点点解析",       "url": "https://jx.diandian.com/?url=",         "tier": 2},
    {"name": "SDYY",          "url": "https://jx.sdyy.com/?url=",             "tier": 2},
    {"name": "Goudy",         "url": "https://jx.goudy.com/?url=",            "tier": 3},
    {"name": "Henghengmao",   "url": "https://jx.henghengmao.com/?url=",      "tier": 3},
    {"name": "M1907",         "url": "https://z1.m1907.cn/?jx=",              "tier": 3},
    {"name": "TVB8",          "url": "https://jx.tvb8.com/?url=",             "tier": 3},
    {"name": "4KDQ",          "url": "https://jx.4kdq.com/?url=",             "tier": 4},
]

BAD_MARKERS = (
    "后会无期",
    "created successfully",
    "接口不存在",
    "404 Not Found",
    "播放视频异常",
    "请稍候重",
    "视频解析失败",
    "视频不存在",
    "资源不存在或已删除",
    "禁止盗链",
    "无法播放",
    "403 Forbidden",
    "该视频已下线",
    "暂不支持",
)
PLAYER_MARKERS = (
    "<iframe",
    "<video",
    ".m3u8",
    "eval(",
    "dplayer",
    "hls.js",
    "player",
    "m3u8",
)
VIDEO_HOST_HINTS = (
    "qq.com", "iqiyi.com", "youku.com", "mgtv.com", "bilibili.com",
    "le.com", "sohu.com", "pptv.com", "wasitv", "wasu", "1905.com",
    "acfun.cn", "ixigua.com", "douyin.com", "kuaishou.com", "migu",
)


def app_dir():
    if getattr(sys, "frozen", False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.abspath(__file__))


def config_path():
    return os.path.join(app_dir(), "parsers.json")


def load_parsers():
    """Load and strictly validate at most 32 public HTTPS resolver endpoints."""
    p = config_path()
    source = p if os.path.isfile(p) else None
    if source:
        with open(source, "r", encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, dict) or not isinstance(data.get("parsers"), list):
            raise ValueError("parsers.json 顶层必须包含 parsers 数组")
        lines = data["parsers"]
    else:
        lines = DEFAULT_PARSERS
    if not 1 <= len(lines) <= 32:
        raise ValueError("解析线路数量必须在 1–32 之间")
    out = []
    for item in lines:
        if not isinstance(item, dict) or set(item) - {"name", "url", "tier", "timeout"}:
            raise ValueError("解析线路含未知字段或类型错误")
        name = str(item.get("name") or "").strip()
        url = str(item.get("url") or "").strip()
        tier = item.get("tier", 2)
        timeout = item.get("timeout", PROBE_TIMEOUT)
        if (not 1 <= len(name) <= 80 or isinstance(tier, bool)
                or not isinstance(tier, int) or not 0 <= tier <= 19):
            raise ValueError("线路名称或 tier 无效")
        if (isinstance(timeout, bool) or not isinstance(timeout, (int, float))
                or not 1 <= timeout <= 60 or timeout != timeout or timeout == float("inf")):
            raise ValueError("线路 timeout 必须在 1–60 秒之间")
        parsed = urllib.parse.urlsplit(url)
        query = urllib.parse.parse_qs(parsed.query, keep_blank_values=True)
        placeholder = query.get("url", query.get("jx", [""]))[0]
        validate_remote_url(url, resolve=False)
        if (parsed.scheme.lower() != "https" or parsed.username is not None
                or parsed.password is not None or placeholder not in ("", "{url}")):
            raise ValueError("线路必须是 HTTPS URL，并使用 url= 或 jx= 目标参数")
        out.append({"name": name, "url": url, "tier": int(tier), "timeout": float(timeout)})
    return out


def save_default_config():
    p = config_path()
    if os.path.isfile(p):
        return
    try:
        with open(p, "x", encoding="utf-8") as f:
            json.dump({"version": 2, "parsers": DEFAULT_PARSERS}, f,
                      ensure_ascii=False, indent=2)
            f.write("\n")
    except OSError:
        # Portable installations can be read-only; the built-in pool still works.
        return


def ssl_ctx():
    return create_ssl_context()


def http_get(url, timeout=PROBE_TIMEOUT, referer=None):
    headers = {"User-Agent": UA, "Accept": "*/*",
               "Accept-Language": "zh-CN,zh;q=0.9"}
    if referer:
        headers["Referer"] = referer
    req = urllib.request.Request(url, headers=headers)
    with open_remote(req, timeout=timeout) as resp:
        raw = read_limited(resp, MAX_BYTES)
        return getattr(resp, "status", 200), raw.decode("utf-8", "ignore")


def normalize(url):
    """补协议、去空白、去首尾引号。"""
    u = (url or "").strip().strip('"').strip("'").strip()
    if not u or len(u) > 8192 or re.search(r"[\x00-\x20\x7f]", u):
        return ""
    if u.startswith("//"):
        u = "https:" + u
    if "://" not in u:
        u = "https://" + u
    return u


PARSER_HOSTS = (
    "yparse.com", "ik9.cc", "okjx.cc", "ikanbot.com", "diandian.com",
    "sdyy.com", "goudy.com", "henghengmao.com", "m1907.cn", "tvb8.com",
    "4kdq.com", "nmjsjs.com", "xmflv.cc", "m3u8.tv",
)


def is_parsed_link(u):
    """只有当链接本身就是解析接口地址时才直通，避免误判普通站点 URL。"""
    try:
        q = urllib.parse.urlparse(u)
    except Exception:
        return False
    host = (q.netloc or "").lower()
    if host.startswith("www."):
        host = host[4:]
    if not any(host == h or host.endswith("." + h) for h in PARSER_HOSTS):
        return False
    params = urllib.parse.parse_qs(q.query or "")
    for key in ("url", "jx", "u"):
        vals = params.get(key) or []
        for v in vals:
            if v.startswith("http://") or v.startswith("https://"):
                return True
    return False


def quote_target(u):
    return urllib.parse.quote(u, safe="")


def build(line, target):
    template = line["url"]
    if "{url}" in template:
        return template.replace("{url}", quote_target(target))
    return template + quote_target(target)


# ------------------------------------------------------------------
# 789 直解引擎
# ------------------------------------------------------------------
_AES_SBOX = (
    0x63,0x7c,0x77,0x7b,0xf2,0x6b,0x6f,0xc5,0x30,0x01,0x67,0x2b,0xfe,0xd7,0xab,0x76,
    0xca,0x82,0xc9,0x7d,0xfa,0x59,0x47,0xf0,0xad,0xd4,0xa2,0xaf,0x9c,0xa4,0x72,0xc0,
    0xb7,0xfd,0x93,0x26,0x36,0x3f,0xf7,0xcc,0x34,0xa5,0xe5,0xf1,0x71,0xd8,0x31,0x15,
    0x04,0xc7,0x23,0xc3,0x18,0x96,0x05,0x9a,0x07,0x12,0x80,0xe2,0xeb,0x27,0xb2,0x75,
    0x09,0x83,0x2c,0x1a,0x1b,0x6e,0x5a,0xa0,0x52,0x3b,0xd6,0xb3,0x29,0xe3,0x2f,0x84,
    0x53,0xd1,0x00,0xed,0x20,0xfc,0xb1,0x5b,0x6a,0xcb,0xbe,0x39,0x4a,0x4c,0x58,0xcf,
    0xd0,0xef,0xaa,0xfb,0x43,0x4d,0x33,0x85,0x45,0xf9,0x02,0x7f,0x50,0x3c,0x9f,0xa8,
    0x51,0xa3,0x40,0x8f,0x92,0x9d,0x38,0xf5,0xbc,0xb6,0xda,0x21,0x10,0xff,0xf3,0xd2,
    0xcd,0x0c,0x13,0xec,0x5f,0x97,0x44,0x17,0xc4,0xa7,0x7e,0x3d,0x64,0x5d,0x19,0x73,
    0x60,0x81,0x4f,0xdc,0x22,0x2a,0x90,0x88,0x46,0xee,0xb8,0x14,0xde,0x5e,0x0b,0xdb,
    0xe0,0x32,0x3a,0x0a,0x49,0x06,0x24,0x5c,0xc2,0xd3,0xac,0x62,0x91,0x95,0xe4,0x79,
    0xe7,0xc8,0x37,0x6d,0x8d,0xd5,0x4e,0xa9,0x6c,0x56,0xf4,0xea,0x65,0x7a,0xae,0x08,
    0xba,0x78,0x25,0x2e,0x1c,0xa6,0xb4,0xc6,0xe8,0xdd,0x74,0x1f,0x4b,0xbd,0x8b,0x8a,
    0x70,0x3e,0xb5,0x66,0x48,0x03,0xf6,0x0e,0x61,0x35,0x57,0xb9,0x86,0xc1,0x1d,0x9e,
    0xe1,0xf8,0x98,0x11,0x69,0xd9,0x8e,0x94,0x9b,0x1e,0x87,0xe9,0xce,0x55,0x28,0xdf,
    0x8c,0xa1,0x89,0x0d,0xbf,0xe6,0x42,0x68,0x41,0x99,0x2d,0x0f,0xb0,0x54,0xbb,0x16,
)
_AES_INV_SBOX = [0] * 256
for _i, _v in enumerate(_AES_SBOX):
    _AES_INV_SBOX[_v] = _i


def _gmul(a, b):
    p = 0
    for _ in range(8):
        if b & 1:
            p ^= a
        hi = a & 0x80
        a = (a << 1) & 0xff
        if hi:
            a ^= 0x1b
        b >>= 1
    return p


def _key_expansion(key):
    nk, nr = 4, 10
    w = [list(key[i * 4:(i + 1) * 4]) for i in range(nk)]
    rcon = 1
    for i in range(nk, 4 * (nr + 1)):
        temp = list(w[i - 1])
        if i % nk == 0:
            temp = temp[1:] + temp[:1]
            temp = [_AES_SBOX[b] for b in temp]
            temp[0] ^= rcon
            rcon = (rcon << 1) ^ (0x11b if rcon & 0x80 else 0)
        w.append([w[i - nk][j] ^ temp[j] for j in range(4)])
    return w


def _dec_block(block, w):
    st = [[block[c * 4 + r] for r in range(4)] for c in range(4)]
    for c in range(4):
        for r in range(4):
            st[c][r] ^= w[40 + c][r]
    for rnd in range(9, -1, -1):
        for r in range(1, 4):
            row = [st[c][r] for c in range(4)]
            row = row[-r:] + row[:-r]
            for c in range(4):
                st[c][r] = row[c]
        for c in range(4):
            for r in range(4):
                st[c][r] = _AES_INV_SBOX[st[c][r]]
        for c in range(4):
            for r in range(4):
                st[c][r] ^= w[rnd * 4 + c][r]
        if rnd:
            for c in range(4):
                a = [st[c][i] for i in range(4)]
                st[c][0] = _gmul(a[0], 14) ^ _gmul(a[1], 11) ^ _gmul(a[2], 13) ^ _gmul(a[3], 9)
                st[c][1] = _gmul(a[0], 9) ^ _gmul(a[1], 14) ^ _gmul(a[2], 11) ^ _gmul(a[3], 13)
                st[c][2] = _gmul(a[0], 13) ^ _gmul(a[1], 9) ^ _gmul(a[2], 14) ^ _gmul(a[3], 11)
                st[c][3] = _gmul(a[0], 11) ^ _gmul(a[1], 13) ^ _gmul(a[2], 9) ^ _gmul(a[3], 14)
    return bytes(st[c][r] for c in range(4) for r in range(4))


def _aes_decrypt_py(data, key, iv):
    if len(key) != 16 or len(iv) != 16 or not data or len(data) % 16:
        raise ValueError("AES-128-CBC 密文、密钥或 IV 长度无效")
    w = _key_expansion(key)
    out = bytearray()
    prev = iv
    for i in range(0, len(data), 16):
        blk = data[i:i + 16]
        dec = _dec_block(blk, w)
        out.extend(bytes(a ^ b for a, b in zip(dec, prev)))
        prev = blk
    pad = out[-1] if out else 0
    if not 1 <= pad <= 16 or bytes(out[-pad:]) != bytes([pad]) * pad:
        raise ValueError("PKCS#7 填充无效")
    return out[:-pad].decode("utf-8", "strict")


def _aes_decrypt(enc):
    import binascii
    if not isinstance(enc, str) or not 16 <= len(enc) <= MAX_BYTES:
        raise ValueError("AES 响应字段无效")
    try:
        raw = base64.b64decode(enc, validate=True)
    except (ValueError, binascii.Error) as exc:
        raise ValueError("AES 响应不是有效 Base64") from exc
    return _aes_decrypt_py(raw, JX_AES_KEY, JX_AES_IV)


def jx_parse(target, timeout=25, retries=3):
    import time as _time
    last = None
    for _ in range(max(1, retries)):
        r = _jx_parse_once(target, timeout=timeout)
        if r.get("ok"):
            return r
        last = r
        _time.sleep(0.8)
    return last or {"ok": False, "url": "", "title": "", "ua": "", "err": "no-try"}


def _jx_parse_once(target, timeout=25):
    import time as _time
    body = urllib.parse.urlencode({
        "url": target, "time": str(int(_time.time())), "key": JX_KEY,
    }).encode()
    headers = {
        "User-Agent": UA,
        "Content-Type": "application/x-www-form-urlencoded",
        "Origin": "https://api-api.789jiexi.net",
        "Referer": JX_REFERER + urllib.parse.quote(target, safe=""),
    }
    req = urllib.request.Request(JX_API, data=body, headers=headers)
    try:
        with open_remote(req, timeout=timeout) as resp:
            raw = read_limited(resp, MAX_BYTES).decode("utf-8", "ignore")
    except Exception as e:
        return {"ok": False, "url": "", "title": "", "ua": "", "err": type(e).__name__}
    try:
        data = json.loads(raw)
        if not isinstance(data, dict):
            raise TypeError("JSON root must be an object")
    except (ValueError, TypeError):
        return {"ok": False, "url": "", "title": "", "ua": "", "err": "bad-json"}
    if str(data.get("code")) != "200":
        return {"ok": False, "url": "", "title": "", "ua": "",
                "err": str(data.get("msg") or data.get("code"))}
    try:
        play = _aes_decrypt(data.get("url") or "")
        validate_remote_url(play)
    except Exception as e:
        return {"ok": False, "url": "", "title": "", "ua": "", "err": "decrypt:" + type(e).__name__}
    title = data.get("title") or ""
    upstream_ua = data.get("user-agent") or UA
    return {
        "ok": True, "url": play,
        "title": title[:160] if isinstance(title, str) else "",
        "ua": upstream_ua[:512] if isinstance(upstream_ua, str) else UA,
        "err": "",
    }


SPEED_MIN_KBPS = 300      # 首片低于这个速度判劣质节点（1080p 约需 330KB/s，300 是底线）
SPEED_SAMPLE = 131072      # 采样 128KB
SPEED_DEADLINE = 8.0       # 超过 8 秒没采完 128KB 就判慢
SHORT_DURATION = 600       # 剧集页给 <10 分钟，视为片段/预告

_RE_EXTINF = re.compile(r"#EXTINF:\s*([0-9.]+)")
_RE_STREAM = re.compile(r"#EXT-X-STREAM-INF")


def _m3u8_duration(body):
    vals = [float(x) for x in _RE_EXTINF.findall(body)]
    return sum(vals) if vals else 0.0


def _seg_speed_multi(urls, ua, referer=None, timeout=25, workers=4):
    """
    多分片并发测速。浏览器走 6 路并发，单连接速度完全不能代表实际播放能力。
    返回 (ok, kbps_total, bytes_total)
    """
    import time as _t
    urls = [u for u in urls if u][:workers]
    if not urls:
        return False, 0.0, 0

    out = {"bytes": 0}
    lock = threading.Lock()
    t0 = _t.time()

    def _one(u):
        h = {"User-Agent": ua, "Accept": "*/*", "Accept-Encoding": "identity",
             "Connection": "close"}
        if referer:
            h["Referer"] = referer
        got = 0
        try:
            resp = open_remote(urllib.request.Request(u, headers=h), timeout=timeout)
            while got < (SPEED_SAMPLE // len(urls)) + 16384:
                if _t.time() - t0 > SPEED_DEADLINE:
                    break
                chunk = resp.read(32768)
                if not chunk:
                    break
                got += len(chunk)
            try:
                resp.close()
            except Exception:
                pass
        except Exception:
            pass
        with lock:
            out["bytes"] += got

    ths = [threading.Thread(target=_one, args=(u,), daemon=True) for u in urls]
    for t in ths:
        t.start()
    for t in ths:
        t.join(timeout=SPEED_DEADLINE + 3)

    dt = max(0.08, _t.time() - t0)
    total = out["bytes"]
    kbps = (total / 1024.0) / dt
    if total < 65536:
        return False, kbps, total
    if kbps < SPEED_MIN_KBPS:
        return False, kbps, total
    return True, kbps, total


def _seg_speed(url, ua, referer=None, timeout=25):
    """
    测首片速度，返回 (ok, kbps, bytes)。
    关键：绝对不能带 Range 头。腾讯 apdcdn 对 Range 请求会退化成 1KB/s，
    同一分片普通 GET 是 1.8MB/s。踩过这个坑。
    """
    import time as _t
    h = {"User-Agent": ua, "Accept": "*/*", "Accept-Encoding": "identity",
         "Connection": "close"}
    if referer:
        h["Referer"] = referer
    t0 = _t.time()
    got = 0
    try:
        req = urllib.request.Request(url, headers=h)
        resp = open_remote(req, timeout=timeout)
        while got < SPEED_SAMPLE:
            if _t.time() - t0 > SPEED_DEADLINE:
                break
            chunk = resp.read(32768)
            if not chunk:
                break
            got += len(chunk)
        try:
            resp.close()
        except Exception:
            pass
    except Exception:
        return False, 0.0, got
    dt = max(0.05, _t.time() - t0)
    kbps = (got / 1024.0) / dt
    if got < 32768:
        return False, kbps, got
    if kbps < SPEED_MIN_KBPS:
        return False, kbps, got
    return True, kbps, got


def _pick_variant(body, m3u8_url):
    """若是 master playlist，挑最高码率的子清单。"""
    if _RE_STREAM.search(body) and "#EXTINF" not in body:
        uris = [x.strip() for x in body.splitlines()
                if x.strip() and not x.startswith("#")]
        if uris:
            return _abs(m3u8_url, uris[-1])
    return ""


def _abs(base, ref):
    if ref.startswith("http://") or ref.startswith("https://"):
        return ref
    if ref.startswith("//"):
        return "https:" + ref
    return urllib.parse.urljoin(base, ref)


def _first_seg_ok(seg_url, ua, budget=3.0):
    import time as _t
    h = {"User-Agent": ua, "Accept": "*/*", "Accept-Encoding": "identity",
         "Connection": "close", "Referer": "https://api-api.789jiexi.net/"}
    t0 = _t.time()
    got = 0
    try:
        resp = open_remote(urllib.request.Request(seg_url, headers=h), timeout=budget)
        while got < 40960:
            if _t.time() - t0 > budget:
                break
            chunk = resp.read(32768)
            if not chunk:
                break
            got += len(chunk)
        try:
            resp.close()
        except Exception:
            pass
    except Exception:
        return False, got, _t.time() - t0
    return (got >= 32768), got, _t.time() - t0


def jx_probe(target, timeout=25):
    """解析 + 拉 m3u8 + 首片测速。劣质节点直接判失败，让上层换一次。"""
    r = jx_parse(target, timeout=timeout, retries=1)
    if not r["ok"]:
        return False, r, "789:" + (r["err"] or "?")

    url = r["url"]
    # 必须走 fetch_manifest：优酷的 playlist 只能用一次，这里拉过之后
    # manifest_meta / /api/m3u8 都要复用缓存，不能再拉第二次。
    body, _ref = fetch_manifest(url, target=target, timeout=timeout)
    if not body:
        return False, r, "m3u8:empty"
    if not body.lstrip().startswith("#EXTM3U"):
        return False, r, "非m3u8"

    variant = _pick_variant(body, url)
    if variant:
        url = variant
        body, _ref2 = fetch_manifest(url, target=target, timeout=timeout)
        if not body.lstrip().startswith("#EXTM3U"):
            return False, r, "子清单坏"

    segs = [x.strip() for x in body.splitlines() if x.strip() and not x.startswith("#")]
    if not segs:
        return False, r, "m3u8无分片"

    dur = _m3u8_duration(body)
    r["segments"] = len(segs)
    r["duration"] = round(dur, 1)

    # 测速只作排序参考。Python 单连接测出来的速度远低于浏览器
    # （浏览器走 HTTP/2 多路复用 + 6 路并发），不能当硬门槛用。
    # 不在解析阶段碰分片！腾讯 CDN 对同 IP 的并发请求会限流到 1~3KB/s，
    # 一旦被限流，连浏览器都播不动。校验清单结构就够了，播放交给浏览器并发拉。
    first = _abs(url, segs[0])
    good, nbytes, dt = _first_seg_ok(first, r["ua"])
    r["kbps"] = round(nbytes / 1024.0 / max(0.05, dt))
    r["sample"] = nbytes
    r["fast"] = bool(good)
    if not good:
        return False, r, "首片卡 %dKB/s(%dB/%.1fs)" % (r["kbps"], nbytes, dt)
    return True, r, "OK %d段 %.0fs %dKB/s %s" % (len(segs), dur, r["kbps"], r["title"])


def check_line(line, target):
    """返回 (可用?, 说明)"""
    try:
        url = build(line, target)
    except Exception as e:
        return False, "构造失败:%s" % e
    try:
        code, body = http_get(url, timeout=line.get("timeout", PROBE_TIMEOUT))
    except Exception as e:
        return False, type(e).__name__
    if code != 200:
        return False, "HTTP %s" % code
    if len(body) < 500:
        return False, "空响应 %d 字节" % len(body)
    for m in BAD_MARKERS:
        if m in body:
            return False, m
    low = body.lower()
    if not any(m in low for m in PLAYER_MARKERS):
        return False, "无播放器特征"
    return True, "OK"


def _resolve_bili(target, log=None):
    """
    B 站专用通道：官方 playurl 直取（有大会员 Cookie 就是整集 1080P/4K），
    拿不到整集时自动走聚合站同名同集的 m3u8，效果对齐腾讯/爱奇艺。
    """
    diag = []
    if bili is None:
        return None, None, ["[bili] 引擎未加载（bilibili_api.py 缺失）"]
    try:
        r = bili.resolve(target)
    except Exception as e:  # noqa: BLE001
        return None, None, ["[bili] 引擎异常: %s" % type(e).__name__]
    for d in r.get("diag") or []:
        line = "[bili] " + str(d)
        diag.append(line)
        if log:
            log(line)
    if not r.get("ok") or not r.get("play_url"):
        diag.append("[bili] 未取到可播地址")
        return None, None, diag
    name = {"aggregate": "B站聚合", "original": "B站原片"}.get(r.get("mode") or "", "B站直取")
    return {"name": name, "url": "", "tier": -1}, r["play_url"], diag


def resolve(target, parsers=None, log=None, rounds=3):
    """
    按 tier 逐层并发探测，返回 (line, url, 诊断列表) 或 (None, None, 诊断列表)
    rounds 控制 789 并发抢跑的轮数
    """
    # B 站走自己的通道：789 直解会把番剧链接解成完全不相干的视频，必须绕开
    if bili is not None and bili.is_bili_url(target):
        return _resolve_bili(target, log)

    diag = []
    best_info = None

    # 并发抢跑：789 每次分配的 CDN 节点质量差异极大，而且同一集可能返回
    # 多个版本（200 秒预告片 / 1971 秒正片）。必须抢到"正片"才算命中。
    pool = []
    for rnd in range(max(1, int(rounds))):
        results = []
        lock = threading.Lock()

        def _shoot(idx):
            ok, info, why = jx_probe(target)
            with lock:
                results.append((idx, ok, info, why))

        if log:
            log("[round] 第 %d/%d 轮：789 并发抢跑 2 路" % (rnd + 1, int(rounds)))
        shooters = [threading.Thread(target=_shoot, args=(i,), daemon=True) for i in range(2)]
        for t in shooters:
            t.start()
        for t in shooters:
            t.join(timeout=50)

        results.sort(key=lambda r: r[0])
        for idx, ok, info, why in results:
            diag.append('[tier-1] %-16s %s' % ('789-%d-%d' % (rnd + 1, idx + 1), why))
            if log:
                log(diag[-1])
            if ok:
                pool.append(info)

        longs = [i for i in pool if i.get("duration", 0) >= SHORT_DURATION]
        if longs:
            longs.sort(key=lambda i: (i.get("duration", 0), i.get("kbps", 0)), reverse=True)
            return {'name': '789直解', 'url': '', 'tier': -1}, longs[0]['url'], diag
        if rnd < int(rounds) - 1:
            import time as _t3
            _t3.sleep(0.6)

    # 全是短片段也没有：退而求其次
    if pool:
        pool.sort(key=lambda i: i.get("duration", 0), reverse=True)
        diag.append('[tier-1] 只抢到短片段 %ds' % pool[0].get("duration", 0))
        return {'name': '789直解', 'url': '', 'tier': -1}, pool[0]['url'], diag

    parsers = parsers or load_parsers()
    tiers = {}
    for p in parsers:
        tiers.setdefault(int(p.get("tier", 2)), []).append(p)

    for tier in sorted(tiers):
        group = tiers[tier]
        results = []
        lock = threading.Lock()

        def worker(line):
            ok, why = check_line(line, target)
            with lock:
                results.append((line, ok, why))

        if log:
            log("[tier%d] 探测 %d 条线路（tier %d）" % (tier, len(group), tier))
        threads = []
        for line in group:
            t = threading.Thread(target=worker, args=(line,), daemon=True)
            t.start()
            threads.append(t)
        for t in threads:
            t.join(timeout=line_timeout(group))

        alive = [(l, w) for (l, ok, w) in results if ok]
        for l, ok, why in results:
            diag.append("[tier%d] %-16s %s" % (tier, l["name"], "可用" if ok else why))
            if log:
                log("[tier%d] %-16s %s" % (tier, l["name"], "可用" if ok else why))
        if alive:
            line = alive[0][0]
            return line, build(line, target), diag
    return None, None, diag


def line_timeout(group):
    t = PROBE_TIMEOUT
    for l in group:
        t = max(t, int(l.get("timeout", PROBE_TIMEOUT)))
    return t + 2


def extract_m3u8(body):
    import re
    m = re.search(r'https?://[^\s"\'<>\\]+\.m3u8[^\s"\'<>\\]*', body)
    if m:
        return m.group(0).replace("\\/", "/")
    m = re.search(r'(?:url|src)\s*[:=]\s*["\']([^"\']+\.m3u8[^"\']*)["\']', body)
    if m:
        return m.group(1).replace("\\/", "/")
    return ""


PLAYLIST_HINTS = (".m3u8", "/m3u8", "playlist", "m3u8?")


def is_playlist_url(u):
    """优酷是 https://pl-ali.youku.com/playlist/m3u8?... 不带 .m3u8，必须一并识别。"""
    lu = (u or "").lower()
    return any(h in lu for h in PLAYLIST_HINTS)


def referer_candidates(target=""):
    """优酷/爱奇艺的清单和分片都校验 Referer，Referer 不对会回空清单。"""
    out = []
    lt = (target or "").lower()
    if "youku.com" in lt:
        out += ["https://v.youku.com/", "https://www.youku.com/"]
    if "iqiyi.com" in lt:
        out += ["https://www.iqiyi.com/", "https://www.iq.com/"]
    if "qq.com" in lt:
        out += ["https://v.qq.com/"]
    if "mgtv.com" in lt:
        out += ["https://www.mgtv.com/"]
    if "bilibili.com" in lt:
        out += ["https://www.bilibili.com/"]
    out.append("https://api-api.789jiexi.net/")
    seen = set()
    uniq = []
    for x in out:
        if x not in seen:
            seen.add(x)
            uniq.append(x)
    return uniq


_MAN_CACHE = {}
_MAN_ORDER = []
_MAN_LOCK = threading.Lock()
_MAN_MAX = 24


def _man_keys(url):
    """Only an exact URL identifies a manifest; IDs do not prove equivalence."""
    return [url]


def _man_get(url):
    with _MAN_LOCK:
        value = _MAN_CACHE.get(url)
        if value is not None:
            _MAN_ORDER.remove(url)
            _MAN_ORDER.append(url)
        return value


def _man_put(url, item):
    with _MAN_LOCK:
        if url in _MAN_CACHE:
            _MAN_ORDER.remove(url)
        _MAN_ORDER.append(url)
        _MAN_CACHE[url] = item
        while len(_MAN_ORDER) > _MAN_MAX:
            old = _MAN_ORDER.pop(0)
            _MAN_CACHE.pop(old, None)


def fetch_manifest(url, target="", timeout=30, use_cache=True):
    """
    逐个 Referer 试，返回 (text, 成功 referer)。
    优酷的 playlist 地址只能用一次：第二次拉会回
    #EXT-X-TARGETDURATION:-403002 + #EXT-X-ENDLIST 的空清单。
    所以第一次拿到就缓存，后续全部复用。
    """
    if use_cache:
        hit = _man_get(url)
        if hit:
            return hit
    last = ""
    for ref in referer_candidates(target):
        try:
            resp = proxy_open(url, referer=ref, timeout=timeout)
            raw = read_limited(resp, MANIFEST_MAX_BYTES)
            try:
                resp.close()
            except Exception:
                pass
        except Exception:
            continue
        text = raw.decode("utf-8", "ignore")
        if text.lstrip().startswith("#EXTM3U"):
            segs = [x.strip() for x in text.splitlines() if x.strip() and not x.startswith("#")]
            if segs:
                if use_cache:
                    _man_put(url, (text, ref))
                return text, ref
        last = text
    return last, ""


def manifest_meta(m3u8_url, timeout=20):
    """探测清单的 CORS、分片协议、是否 PNG 伪装，决定播放器该直连还是走本机代理。"""
    cors = ""
    try:
        resp = proxy_open(m3u8_url, referer="https://api-api.789jiexi.net/", timeout=timeout)
        cors = resp.headers.get("Access-Control-Allow-Origin") or ""
        try:
            resp.close()
        except Exception:
            pass
    except Exception:
        pass

    text, ref = fetch_manifest(m3u8_url, target=m3u8_url, timeout=timeout)
    segs = [x.strip() for x in text.splitlines()
            if x.strip() and not x.startswith("#")]
    if not segs:
        return {"cors": bool(cors), "httpseg": False, "wrapped": False}
    httpseg = any(x.startswith("http://") for x in segs)

    # 抓第一个分片看 magic：PNG 开头的就是伪装分片，必须走本机代理剥头
    wrapped = False
    first = _abs_url(m3u8_url, segs[0])
    try:
        r2 = proxy_open(first, referer=(ref or "https://api-api.789jiexi.net/"), timeout=timeout)
        head = r2.read(16)
        try:
            r2.close()
        except Exception:
            pass
        wrapped = head.startswith(PNG_MAGIC)
    except Exception:
        pass

    return {"cors": bool(cors), "httpseg": httpseg, "wrapped": wrapped}


def dig_m3u8(page_url, timeout=20):
    """抓解析页，抠出真 m3u8 并验证可用。返回 (m3u8, 标题)。"""
    try:
        code, body = http_get(page_url, timeout=timeout)
    except Exception:
        return "", ""
    if code != 200 or not body:
        return "", ""
    title = ""
    m = re.search(r"<title[^>]*>([^<]{1,120})</title>", body, re.I)
    if m:
        title = m.group(1).strip()
    cand = extract_m3u8(body)
    if not cand:
        # 有些解析页把 m3u8 藏在 JS 转义里
        m2 = re.search(r"(https?:\\?/\\?/[^\s\"'<>]+?\.m3u8[^\s\"'<>]*)", body)
        if m2:
            cand = m2.group(1).replace("\\/", "/").replace("\\u0026", "&")
    if not cand:
        return "", title
    cand = cand.replace("\\/", "/").replace("\\u0026", "&")
    if cand.startswith("//"):
        cand = "https:" + cand
    try:
        req = urllib.request.Request(cand, headers={"User-Agent": UA,
                                                    "Referer": page_url})
        with open_remote(req, timeout=timeout) as resp:
            head = read_limited(resp, 4096).decode("utf-8", "ignore")
    except Exception:
        return "", title
    if "#EXTM3U" not in head:
        return "", title
    return cand, title


# ------------------------------------------------------------------
# 本地播放器服务
# 浏览器直接打开 m3u8 会触发下载，这里起一个 127.0.0.1 的 HTTP 服务：
#   /                 -> player.html（hls.js 播放器）
#   /hls.min.js       -> hls.js 1.5.17
#   /api/resolve?src= -> 现场解析源页，返回真实 m3u8
#   /api/m3u8?u=      -> 反代 m3u8 并把分片/密钥 URI 改写成 /api/seg
#   /api/seg?u=       -> 反代 ts/fmp4/key，带 Range 支持
# ------------------------------------------------------------------
PLAYER_PORT = 0
_player_srv = None
_SESSION_LOCK = threading.Lock()


def resource_dir():
    """打包后资源在 sys._MEIPASS，源码运行在本文件目录，另兼容 exe 同目录。"""
    cands = []
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        cands.append(meipass)
        cands.append(os.path.join(meipass, "resources"))
    cands.append(os.path.dirname(os.path.abspath(__file__)))
    cands.append(app_dir())
    cands.append(os.path.join(app_dir(), "resources"))
    for p in cands:
        if p and os.path.isfile(os.path.join(p, "player.html")):
            return p
    return app_dir()


def read_res(name):
    if name not in ("player.html", "hls.min.js", "app.png"):
        raise ValueError("未知内置资源")
    with open(os.path.join(resource_dir(), name), "rb") as f:
        return f.read(1024 * 1024 + 1)


def _abs_url(base, ref):
    ref = ref.strip()
    if ref.startswith("http://") or ref.startswith("https://"):
        return ref
    if ref.startswith("//"):
        return "https:" + ref
    return urllib.parse.urljoin(base, ref)


def _clean_arg(v):
    """
    注意：这里绝对不能再 unquote。
    arg() 取的值来自 parse_qs，已经解码过一次；
    二次解码会把优酷分片里的 vid=...%3D%3D 变成 ==，签名直接失效。
    """
    v = (v or "").strip()
    if v.startswith("//"):
        v = "https:" + v
    return v


def proxy_open(url, referer=None, timeout=40, range_hdr=None):
    headers = {
        "User-Agent": UA,
        "Accept": "*/*",
        "Accept-Language": "zh-CN,zh;q=0.9",
    }
    if referer:
        headers["Referer"] = referer
    if range_hdr:
        headers["Range"] = range_hdr
    validate_remote_url(url)
    req = urllib.request.Request(url, headers=headers)
    return open_remote(req, timeout=timeout)


_RE_URI_ATTR = re.compile(r'URI="([^"]+)"')


def rewrite_tag(line, base, referer=""):
    """改写 #EXT-X-KEY / #EXT-X-MAP / #EXT-X-MEDIA 等标签里的 URI="..."。"""
    m = _RE_URI_ATTR.search(line)
    if not m:
        return line
    absu = _abs_url(base, m.group(1))
    validate_remote_url(absu, resolve=False)
    rep = ('URI="/api/seg?u=' + urllib.parse.quote(absu, safe="") +
           '&r=' + urllib.parse.quote(referer or base, safe="") + '"')
    return line[:m.start()] + rep + line[m.end():]


def _fetch_seg(url, referer=None, tries=6, stall=7.0):
    """
    分片抓取：单连接 + 卡顿检测。
    腾讯 apdcdn 按连接随机限速，读不动就掐断重连（新连接 = 重新抽档位）。
    绝不做多路竞速——并发一多整条 IP 会被限到 1KB/s，越抢越慢。
    """
    import time as _t
    last = None
    for _ in range(max(1, min(3, int(tries)))):
        try:
            with proxy_open(url, referer=referer, timeout=8, range_hdr=None) as resp:
                data = read_with_deadline(resp, SEGMENT_MAX_BYTES, stall=stall)
            if not data:
                raise ValueError("empty")
            return data
        except urllib.error.HTTPError as e:
            if 400 <= e.code < 500:
                raise
            last = e
        except Exception as e:
            last = e
    raise last if last else RuntimeError("fetch failed")


# ------------------------------------------------------------------
# 分片缓存 + 后台预取
# 腾讯 apdcdn 的分片是"随机冷热"：同一个清单里 seg1 能 1.1MB/s，
# seg0 却卡在 1KB/s 直到超时。解决方案不是让浏览器干等，
# 而是服务端开一组 worker 反复重连把分片抢下来存本地，
# 浏览器来要的时候直接秒回。
# ------------------------------------------------------------------
_SEG_CACHE = {}
_SEG_ORDER = []
_SEG_BYTES = 0
_SEG_LOCK = threading.Lock()
_SEG_INFLIGHT = {}
_SEG_INFLIGHT_LOCK = threading.Lock()
_CACHE_MAX = 96
_CACHE_MAX_BYTES = 128 * 1024 * 1024
SEGMENT_MAX_BYTES = 16 * 1024 * 1024
MANIFEST_MAX_BYTES = 2 * 1024 * 1024
_PREFETCH_WORKERS = 2
_PREFETCH_AHEAD = 8
_PREFETCH_QUEUE_LIMIT = 4
_PREFETCH_ACTIVE = 0
_PREFETCH_LOCK = threading.Lock()
_PREFETCH_EXECUTOR = ThreadPoolExecutor(max_workers=2, thread_name_prefix="vip-prefetch")


PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
PNG_HDR = 4096


def unwrap_seg(data):
    """爱奇艺分片是 .png：4096 字节假 PNG 头 + 完整 TS 流。必须剥头。"""
    if not data or not data.startswith(PNG_MAGIC):
        return data, None
    off = data.find(b"IEND")
    off = (off + 8) if off != -1 else PNG_HDR
    if off >= len(data):
        return data, None
    payload = data[off:]
    p = 0
    limit = min(4096, len(payload))
    while p < limit and payload[p:p + 1] != b"\x47":
        p += 1
    if p >= limit:
        return data, None
    payload = payload[p:]
    if len(payload) % 188:
        payload = payload[:len(payload) - (len(payload) % 188)]
    return payload, "video/MP2T"


def _cache_put(url, data):
    global _SEG_BYTES
    if len(data) > SEGMENT_MAX_BYTES or len(data) > _CACHE_MAX_BYTES:
        return
    with _SEG_LOCK:
        previous = _SEG_CACHE.get(url)
        if previous is not None:
            _SEG_ORDER.remove(url)
        _SEG_ORDER.append(url)
        if previous is not None:
            _SEG_BYTES -= len(previous)
        _SEG_CACHE[url] = data
        _SEG_BYTES += len(data)
        while _SEG_ORDER and (len(_SEG_ORDER) > _CACHE_MAX or _SEG_BYTES > _CACHE_MAX_BYTES):
            old = _SEG_ORDER.pop(0)
            _SEG_BYTES -= len(_SEG_CACHE.pop(old, b""))


def _cache_get(url):
    with _SEG_LOCK:
        data = _SEG_CACHE.get(url)
        if data is not None:
            _SEG_ORDER.remove(url)
            _SEG_ORDER.append(url)
        return data


def _download_grab(url, referer):
    for attempt in range(3):
        try:
            with proxy_open(url, referer=referer, timeout=8, range_hdr=None) as resp:
                data = read_with_deadline(resp, SEGMENT_MAX_BYTES, stall=6.0)
            if len(data) < 1024:
                raise ValueError("分片过短")
            _cache_put(url, data)
            return data
        except Exception:
            if attempt == 2:
                raise
    raise RuntimeError("grab failed")


def _grab(url, referer):
    """Coalesce duplicate requests and cap downloads at 16 MiB per item."""
    data = _cache_get(url)
    if data is not None:
        return data
    with _SEG_INFLIGHT_LOCK:
        if len(_SEG_INFLIGHT) >= 16 and url not in _SEG_INFLIGHT:
            raise RuntimeError("分片下载队列已满")
        event = _SEG_INFLIGHT.get(url)
        owner = event is None
        if owner:
            event = threading.Event()
            _SEG_INFLIGHT[url] = event
    if not owner:
        if not event.wait(timeout=90):
            raise TimeoutError("等待分片下载超时")
        data = _cache_get(url)
        if data is None:
            raise RuntimeError("分片下载失败")
        return data
    try:
        return _download_grab(url, referer)
    finally:
        with _SEG_INFLIGHT_LOCK:
            _SEG_INFLIGHT.pop(url, None)
        event.set()


def _prefetch(urls, referer):
    global _PREFETCH_ACTIVE
    try:
        for url in urls[:_PREFETCH_AHEAD]:
            if _cache_get(url) is None:
                try:
                    _grab(url, referer)
                except Exception:
                    continue
    finally:
        with _PREFETCH_LOCK:
            _PREFETCH_ACTIVE -= 1


def schedule_prefetch(urls, referer):
    global _PREFETCH_ACTIVE
    with _PREFETCH_LOCK:
        if _PREFETCH_ACTIVE >= _PREFETCH_QUEUE_LIMIT:
            return False
        _PREFETCH_ACTIVE += 1
    try:
        _PREFETCH_EXECUTOR.submit(_prefetch, list(urls), referer)
    except RuntimeError:
        with _PREFETCH_LOCK:
            _PREFETCH_ACTIVE -= 1
        return False
    return True


class PlayerHandler(http.server.BaseHTTPRequestHandler):
    server_version = "VIPPlayer/3.1"
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def _send(self, code, ctype, body, extra=None):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy",
                         "default-src 'self'; script-src 'self' 'unsafe-inline'; "
                         "style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
                         "media-src 'self' blob: http: https:; connect-src 'self' http: https:; "
                         "frame-src 'none'; object-src 'none'; base-uri 'none'; "
                         "form-action 'none'; frame-ancestors 'none'")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command == "HEAD":
            return
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError, OSError):
            return

    def _json(self, obj, code=200):
        self._send(code, "application/json; charset=utf-8",
                   json.dumps(obj, ensure_ascii=False).encode("utf-8"))

    def _check_request(self, params):
        if not valid_local_host(self.headers.get("Host"), self.server.server_port):
            self._json({"ok": False, "msg": "invalid host"}, 403)
            return False
        if not valid_local_origin(self.headers.get("Origin"), self.server.server_port):
            self._json({"ok": False, "msg": "cross-origin request rejected"}, 403)
            return False
        if (self.headers.get("Sec-Fetch-Site") or "").lower() not in ("", "same-origin", "none"):
            self._json({"ok": False, "msg": "cross-site request rejected"}, 403)
            return False
        return True

    def _check_api(self, params):
        if not self._check_request(params):
            return False
        credentials = params.get("session") or [""]
        supplied = credentials[0] if len(credentials) == 1 else ""
        if not secrets.compare_digest(supplied, self.server.session_token):
            self._json({"ok": False, "msg": "invalid player session"}, 403)
            return False
        return True

    def do_HEAD(self):
        self.do_GET()

    def do_POST(self):
        self._json({"ok": False, "msg": "method not allowed"}, 405)

    def do_OPTIONS(self):
        self._json({"ok": False, "msg": "method not allowed"}, 405)

    def do_GET(self):
        try:
            self._route()
        except (BrokenPipeError, ConnectionResetError):
            return
        except Exception as e:
            _log("player request failed: " + type(e).__name__)
            try:
                self._json({"ok": False, "msg": "request failed: " + type(e).__name__}, 500)
            except Exception:
                return

    def _route(self):
        q = urllib.parse.urlparse(self.path)
        path = q.path or "/"
        try:
            params = urllib.parse.parse_qs(q.query or "", max_num_fields=16)
        except ValueError:
            return self._json({"ok": False, "msg": "too many query fields"}, 400)
        if not self._check_request(params):
            return

        def arg(k):
            vals = params.get(k) or [""]
            return vals[0]

        if path in ("/", "/index.html", "/player.html"):
            return self._send(200, "text/html; charset=utf-8", read_res("player.html"))
        if path == "/hls.min.js":
            return self._send(200, "application/javascript; charset=utf-8", read_res("hls.min.js"))
        if path == "/favicon.ico":
            return self._send(204, "image/x-icon", b"")
        if path == "/session.js":
            body = "window.VIP_SESSION=" + json.dumps(self.server.session_token) + ";"
            return self._send(200, "application/javascript; charset=utf-8", body.encode("utf-8"))
        if not self._check_api(params):
            return None
        if path == "/api/ping":
            return self._json({"ok": True, "app": APP_NAME, "version": APP_VERSION})
        if path == "/api/resolve":
            return self._api_resolve(arg("src"))
        if path == "/api/m3u8":
            return self._api_m3u8(arg("u"), arg("r"), arg("raw") == "1")
        if path == "/api/seg":
            return self._api_seg(arg("u"), arg("r"))
        if path == "/api/mp4":
            return self._api_mp4(arg("u"), arg("r"))
        if path == "/api/prefetch":
            return self._api_prefetch(arg("u"), arg("r"))
        return self._json({"ok": False, "msg": "not found"}, 404)

    # ---------- 现场解析 ----------
    def _api_resolve(self, src):
        target = normalize(_clean_arg(src))
        try:
            validate_remote_url(target)
        except SecurityError:
            return self._json({"ok": False, "msg": "请输入完整的公网 HTTP/HTTPS 视频页链接"}, 400)
        fresh = (urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query).get("fresh") or ["0"])[0] == "1"

        # B 站：番剧需要 ep/cid + 会员 Cookie，789 直解会返回不相干内容，直接走原生引擎
        if bili is not None and bili.is_bili_url(target):
            return self._api_resolve_bili(target)

        url = ""
        line = None
        diag = []
        kind = "page"
        title = ""

        # 最多 3 次：789 抽风时会掉到"解析页"线路，那种给不出 m3u8，必须重抢
        for attempt in range(3):
            rounds = (4 if fresh else 3) + attempt * 2
            line, url, diag = resolve(target, rounds=rounds)
            if not url:
                continue
            kind = "m3u8" if is_playlist_url(url) else "page"
            if kind == "m3u8":
                break
            # 解析页：先试着抠直链
            m3u8, title = dig_m3u8(url)
            if m3u8:
                url, kind = m3u8, "m3u8"
                break
            # 抠不出来就换一轮重新抢 789
            fresh = True

        if not url:
            return self._json({"ok": False, "msg": "所有线路均未通过检测", "diag": diag[-10:]})

        if kind == "page":
            return self._json({
                "ok": True, "kind": "page", "line": line["name"] if line else "",
                "url": url, "msg": "降级线路仅返回解析页", "diag": diag[-6:],
            })

        meta = manifest_meta(url)
        return self._json({
            "ok": True, "kind": "m3u8",
            "line": line["name"] if line else "",
            "url": url, "title": title, "diag": diag[-6:],
            "cors": meta["cors"], "httpseg": meta["httpseg"],
            "wrapped": meta["wrapped"],
            "fallback": JX_REFERER + urllib.parse.quote(target, safe=""),
        })

    # ---------- B 站：官方直取 / 聚合兜底 ----------
    def _api_resolve_bili(self, target):
        try:
            r = bili.resolve(target)
        except Exception as e:  # noqa: BLE001
            return self._json({"ok": False, "msg": "B站解析异常: " + type(e).__name__,
                               "diag": []})
        diag = ["[bili] " + str(d) for d in (r.get("diag") or [])][-10:]
        if not r.get("ok") or not r.get("play_url"):
            return self._json({"ok": False, "msg": "B站未取到可播地址", "diag": diag})

        referer = (r.get("headers") or {}).get("Referer") or "https://www.bilibili.com/"
        title = r.get("title") or ""
        mode = r.get("mode") or ""
        line_name = {"aggregate": "B站聚合", "original": "B站原片"}.get(mode, "B站直取")

        # 聚合兜底给的是标准 m3u8：沿用原有 HLS 管线（hls.js + 本地反代）
        if mode == "aggregate" or is_playlist_url(r.get("play_url") or ""):
            # 不再额外拉一次清单做探测（manifest_meta 要多花 1~2 秒）；
            # B站这条链路的 m3u8 都允许直连分片，按最宽松的默认值下发，播放器出问题会自动切代理
            meta = {"cors": True, "httpseg": False, "wrapped": False}
            return self._json({
                "ok": True, "kind": "m3u8", "line": line_name,
                "url": r["play_url"], "title": title, "diag": diag,
                "cors": meta.get("cors", True), "httpseg": meta.get("httpseg", False),
                "wrapped": meta.get("wrapped", False),
                "referer": referer, "fallback": "",
                "preview": bool(r.get("is_preview")), "quality": r.get("quality") or "",
            })

        # 官方 durl：mp4 分段，播放器逐段接续（多段时由前端排队）
        segs = [s.get("url") for s in (r.get("segments") or []) if s.get("url")]
        if not segs:
            segs = [r["play_url"]]
        return self._json({
            "ok": True, "kind": "mp4", "line": line_name,
            "url": segs[0], "segments": segs, "title": title, "diag": diag,
            "referer": referer, "preview": bool(r.get("is_preview")),
            "quality": r.get("quality") or "", "fallback": "",
            # 聚合站的原始 mp4 实测可直接跨域播放：前端先直连，失败再切本地代理
            "direct": bool(r.get("direct_capable")),
        })

    # ---------- mp4 流式反代（B站 durl / 官方直链，带 Range 透传）----------
    MP4_CHUNK = 65536

    def _api_mp4(self, u, r):
        target = _clean_arg(u)
        try:
            validate_remote_url(target)
        except SecurityError:
            return self._json({"ok": False, "msg": "mp4 URL rejected"}, 400)
        referer = _clean_arg(r) or "https://www.bilibili.com/"
        rng = self.headers.get("Range")
        try:
            resp = proxy_open(target, referer=referer, timeout=30, range_hdr=rng)
        except Exception as e:  # noqa: BLE001
            return self._send(504, "text/plain; charset=utf-8",
                              ("upstream: %s" % type(e).__name__).encode("utf-8", "ignore"))

        status = int(getattr(resp, "status", 200) or 200)
        if status not in (200, 206):
            status = 200
        try:
            self.send_response(status)
            self.send_header("Content-Type", "video/mp4")
            self.send_header("Accept-Ranges", "bytes")
            # 允许浏览器自己缓存已看片段：拖动/重播不用回源，也不再走本地代理
            self.send_header("Cache-Control", "private, max-age=300")
            self.send_header("X-Content-Type-Options", "nosniff")
            for h in ("Content-Range", "Content-Length"):
                v = resp.headers.get(h)
                if v:
                    self.send_header(h, v)
            self.end_headers()
            if self.command == "HEAD":
                return None
            while True:
                chunk = resp.read(self.MP4_CHUNK)
                if not chunk:
                    break
                self.wfile.write(chunk)
        except (BrokenPipeError, ConnectionResetError, OSError):
            return None
        finally:
            try:
                resp.close()
            except Exception:  # noqa: BLE001
                pass
        return None

    # ---------- m3u8 反代 + 重写 ----------
    def _rewrite_manifest(self, text, base, referer, rawmode=False):
        """把清单里的相对地址补成绝对，再改成 /api/seg 反代（rawmode 则保留 CDN 直链）。"""
        out = []
        for ln in text.splitlines():
            s = ln.strip()
            if not s:
                continue
            if s.startswith("#"):
                if rawmode:
                    out.append(s)
                else:
                    out.append(rewrite_tag(s, base, referer))
            else:
                absu = _abs_url(base, s)
                if rawmode:
                    # 保持原始 CDN 地址：浏览器 6 路并发直连，比本地代理快得多
                    out.append(absu)
                else:
                    out.append("/api/seg?u=" + urllib.parse.quote(absu, safe="") +
                               "&r=" + urllib.parse.quote(referer, safe=""))
        return ("\n".join(out) + "\n").encode("utf-8")

    def _api_m3u8(self, u, r, rawmode=False):
        target = _clean_arg(u)
        try:
            validate_remote_url(target)
        except SecurityError:
            return self._json({"ok": False, "msg": "manifest URL rejected"}, 400)
        text, ref = fetch_manifest(target, target=target, timeout=30)
        if not text:
            return self._send(502, "text/plain; charset=utf-8",
                              b"manifest fetch failed")
        if not text.lstrip().startswith("#EXTM3U"):
            return self._send(502, "text/plain; charset=utf-8",
                              b"not a m3u8")
        referer = ref or _clean_arg(r) or "https://api-api.789jiexi.net/"
        return self._send(200, "application/vnd.apple.mpegurl",
                          self._rewrite_manifest(text, target, referer, rawmode))

    # ---------- 分片/密钥反代（本地缓存 + 抢连接 + Range 本地切片） ----------
    def _api_seg(self, u, r):
        target = _clean_arg(u)
        try:
            validate_remote_url(target)
        except SecurityError:
            return self._json({"ok": False, "msg": "segment URL rejected"}, 400)
        referer = _clean_arg(r) or None

        body = _cache_get(target)
        if body is None:
            try:
                body = _grab(target, referer)
            except Exception as e:
                return self._send(504, "text/plain; charset=utf-8",
                                  ("upstream: %s" % type(e).__name__).encode("utf-8", "ignore"))

        # 子清单也走这个端点（母清单里的变体行已被改写成 /api/seg?u=...）。
        # 内容若还是 m3u8，必须再改写一次：子清单里的分片常是相对路径，
        # 原样返回会让 hls.js 拿相对地址去本地端口找片，必然 404。
        if body and body.lstrip()[:7] == b"#EXTM3U":
            text = body.decode("utf-8", "ignore")
            return self._send(200, "application/vnd.apple.mpegurl",
                              self._rewrite_manifest(text, target, referer or target))

        ctype = "video/MP2T"
        if target.split("?")[0].endswith(".mp4"):
            ctype = "video/mp4"
        elif target.split("?")[0].endswith(".m4s"):
            ctype = "video/iso.segment"
        elif ".key" in target:
            ctype = "application/octet-stream"

        payload, mime = unwrap_seg(body)
        if mime:
            body, ctype = payload, mime

        # 上游不支持 Range（会掉速），Range 在本地切
        rng = self.headers.get("Range")
        if rng and body:
            m = re.match(r"bytes=(\d*)-(\d*)", rng.strip())
            if m:
                size = len(body)
                a = int(m.group(1)) if m.group(1) else 0
                b = int(m.group(2)) if m.group(2) else size - 1
                a = max(0, min(a, size - 1))
                b = max(a, min(b, size - 1))
                return self._send(206, ctype, body[a:b + 1], {
                    "Content-Range": "bytes %d-%d/%d" % (a, b, size),
                    "Accept-Ranges": "bytes",
                })
        return self._send(200, ctype, body, {"Accept-Ranges": "bytes"})

    # ---------- 预取触发 ----------
    def _api_prefetch(self, u, r):
        target = _clean_arg(u)
        try:
            validate_remote_url(target)
        except SecurityError:
            return self._json({"ok": False, "msg": "manifest URL rejected"}, 400)
        referer = _clean_arg(r) or None
        try:
            with proxy_open(target, referer=referer, timeout=20, range_hdr=None) as resp:
                text = read_limited(resp, MANIFEST_MAX_BYTES).decode("utf-8", "ignore")
        except Exception as e:
            return self._json({"ok": False, "msg": type(e).__name__})
        if not text.lstrip().startswith("#EXTM3U"):
            return self._json({"ok": False, "msg": "not m3u8"})
        segs = []
        for ln in text.splitlines():
            t = ln.strip()
            if not t or t.startswith("#"):
                continue
            segs.append(_abs_url(target, t))
        if not segs:
            return self._json({"ok": False, "msg": "no segments"}, 400)
        if len(segs) > 10000:
            return self._json({"ok": False, "msg": "too many segments"}, 400)
        return self._json({"ok": True, "scheduled": schedule_prefetch(segs, referer)})


class _QuietServer(http.server.ThreadingHTTPServer):
    """浏览器随时会中断分片请求，静默掉这些正常现象。"""
    daemon_threads = True
    allow_reuse_address = True

    def handle_error(self, request, client_address):
        pass


def ensure_player_server():
    """懒启动本地播放器服务，返回端口。"""
    global _player_srv, PLAYER_PORT
    with _SESSION_LOCK:
        if _player_srv is not None:
            return PLAYER_PORT
        srv = _QuietServer(("127.0.0.1", 0), PlayerHandler)
        srv.session_token = secrets.token_urlsafe(32)
        srv.daemon_threads = True
        PLAYER_PORT = int(srv.server_address[1])
        _player_srv = srv
        threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.2},
                         daemon=True).start()
        return PLAYER_PORT


def player_url(src="", m3u8=""):
    """拼本地播放器地址。src=源页（现场解析，重试时用），m3u8=现成直链（首发用）。"""
    port = ensure_player_server()
    qs = []
    if m3u8:
        qs.append("u=" + urllib.parse.quote(m3u8, safe=""))
    if src:
        qs.append("src=" + urllib.parse.quote(src, safe=""))
    return "http://127.0.0.1:%d/%s" % (port, ("?" + "&".join(qs)) if qs else "")


def open_in_player(src="", m3u8=""):
    u = player_url(src=src, m3u8=m3u8)
    webbrowser.open(u)
    return u


def _log(msg):
    """Print redacted diagnostics without writing sensitive URLs to disk."""
    try:
        if sys.stdout is not None:
            print(redact_text(msg), flush=True)
    except (OSError, UnicodeError):
        return


def serve_only(port=8765):
    """Run the loopback player: python vip_stream_resolver.py --serve 8765."""
    global _player_srv, PLAYER_PORT
    srv = _QuietServer(("127.0.0.1", int(port)), PlayerHandler)
    srv.session_token = secrets.token_urlsafe(32)
    srv.daemon_threads = True
    PLAYER_PORT = int(port)
    _player_srv = srv
    _log("player: http://127.0.0.1:%d/" % PLAYER_PORT)
    srv.serve_forever()

# ==================================================================

#  界面渲染内核（纯 Python 光栅化 -> PhotoImage）

# ==================================================================

# -*- coding: utf-8 -*-
"""VIP 追剧神器 UI 渲染内核：纯 Python 光栅化 -> Tk PhotoImage"""
import math
import struct
import sys
import zlib

import tkinter

# ---------------------------------------------------------------- 颜色
def rgb(h):
    h = h.lstrip("#")
    return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16))


def hx(c):
    return "#%02x%02x%02x" % (int(c[0] + .5), int(c[1] + .5), int(c[2] + .5))


def mix(a, b, t):
    if isinstance(a, str):
        a = rgb(a)
    if isinstance(b, str):
        b = rgb(b)
    if t <= 0:
        return a
    if t >= 1:
        return b
    return (a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t, a[2] + (b[2] - a[2]) * t)


def shade(c, k):
    """k>1 提亮, k<1 压暗"""
    if isinstance(c, str):
        c = rgb(c)
    return (c[0] * k, c[1] * k, c[2] * k)


def clamp(v, lo, hi):
    return lo if v < lo else (hi if v > hi else v)


# ---------------------------------------------------------------- PNG
def _chunk(tag, data):
    return (struct.pack(">I", len(data)) + tag + data +
            struct.pack(">I", zlib.crc32(tag + data) & 0xffffffff))


def png_bytes(w, h, buf):
    stride = w * 4
    raw = bytearray()
    for y in range(h):
        raw.append(0)
        raw += buf[y * stride:(y + 1) * stride]
    return (b"\x89PNG\r\n\x1a\n" +
            _chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0)) +
            _chunk(b"IDAT", zlib.compress(bytes(raw), 1)) +
            _chunk(b"IEND", b""))


def photo(w, h, buf):
    """RGBA bytearray -> PhotoImage"""
    return tkinter.PhotoImage(data=png_bytes(w, h, buf))


def blank(w, h):
    return bytearray(w * h * 4)


def blit_rows(buf, w, h, dt, dc):
    """填充底色渐变：垂直方向"""
    a = (clamp(a, 0, 255) for a in ())
    tmpl = bytearray(w * 4)
    for y in range(h):
        c = mix(dt, dc, y / max(1, h - 1))
        px = bytes((int(c[0] + .5), int(c[1] + .5), int(c[2] + .5), 255))
        row = px * w
        buf[y * w * 4:(y + 1) * w * 4] = row
    return buf


# ---------------------------------------------------------------- 圆角面板
def _sdf_round(cx, cy, w, h, r):
    qx = r if cx < r else (w - r if cx > w - r else cx)
    qy = r if cy < r else (h - r if cy > h - r else cy)
    if qx == cx and qy == cy:
        return min(cx, cy, w - cx, h - cy)
    return r - math.hypot(cx - qx, cy - qy)


def panel(w, h, r, top, bottom, border=None, bw=1, light=None, inner=None):
    """
    w,h,r 全部是物理像素。
    top/bottom: 渐变色；border: 描边色；bw: 描边宽；light: 顶部内高光色
    """
    W, H = int(w), int(h)
    buf = blank(W, H)
    r = min(r, W // 2, H // 2)
    bt = rgb(top) if isinstance(top, str) else top
    bb = rgb(bottom) if isinstance(bottom, str) else bottom
    bd = rgb(border) if border else None
    lt = rgb(light) if light else None
    for y in range(H):
        t = y / max(1, H - 1)
        col = mix(bt, bb, t)
        row = y * W * 4
        # 该行的左右边界（圆角区）
        if y < r:
            dy = r - y - 0.5
            dx = math.sqrt(max(0.0, r * r - dy * dy))
        elif y >= H - r:
            dy = y + 0.5 - (H - r)
            dx = math.sqrt(max(0.0, r * r - dy * dy))
        else:
            dx = r
        left = r - dx
        right = W - r + dx
        is_top_edge = y < bw
        is_bot_edge = y >= H - bw
        if is_top_edge or is_bot_edge:
            # 整行逐像素（上下描边跨越整宽）
            edge_col = bd if bd else col
            if y == bw - 1 and lt is not None:
                edge_col = lt
            r8, g8, b8 = int(edge_col[0] + .5), int(edge_col[1] + .5), int(edge_col[2] + .5)
            for x in range(W):
                cov = clamp(min(x + 1, right) - max(x, left), 0.0, 1.0)
                if cov <= 0:
                    continue
                o = row + x * 4
                buf[o] = r8
                buf[o + 1] = g8
                buf[o + 2] = b8
                buf[o + 3] = int(255 * cov)
            continue
        # 中间行：左右各画描边带，中间填渐变色
        r8, g8, b8 = int(col[0] + .5), int(col[1] + .5), int(col[2] + .5)
        x_start = int(math.floor(left)) - 1
        x_end = int(math.ceil(right)) + 1
        # 内部填充
        a0 = int(math.ceil(left + (bw if bd else 0)))
        a1 = int(math.floor(right - (bw if bd else 0)))
        if a1 > a0:
            buf[row + a0 * 4: row + a1 * 4] = bytes((r8, g8, b8, 255)) * (a1 - a0)
        # 左侧
        for x in range(x_start, min(a0 + 1, W)):
            if x < 0:
                continue
            cov = clamp(min(x + 1, right) - max(x, left), 0.0, 1.0)
            if cov <= 0:
                continue
            cc = col if bd is None else bd
            o = row + x * 4
            buf[o] = int(cc[0] + .5)
            buf[o + 1] = int(cc[1] + .5)
            buf[o + 2] = int(cc[2] + .5)
            buf[o + 3] = int(255 * cov)
        # 右侧
        for x in range(max(a1 - 1, 0), x_end):
            if x >= W:
                break
            cov = clamp(min(x + 1, right) - max(x, left), 0.0, 1.0)
            if cov <= 0:
                continue
            cc = col if bd is None else bd
            o = row + x * 4
            buf[o] = int(cc[0] + .5)
            buf[o + 1] = int(cc[1] + .5)
            buf[o + 2] = int(cc[2] + .5)
            buf[o + 3] = int(255 * cov)
    return photo(W, H, buf)


def gradient(w, h, top, bottom, horizontal=False):
    W, H = int(w), int(h)
    buf = blank(W, H)
    bt, bb = rgb(top), rgb(bottom)
    if horizontal:
        for x in range(W):
            c = mix(bt, bb, x / max(1, W - 1))
            px = bytes((int(c[0] + .5), int(c[1] + .5), int(c[2] + .5), 255))
            for y in range(H):
                o = (y * W + x) * 4
                buf[o:o + 4] = px
    else:
        for y in range(H):
            c = mix(bt, bb, y / max(1, H - 1))
            px = bytes((int(c[0] + .5), int(c[1] + .5), int(c[2] + .5), 255))
            buf[y * W * 4:(y + 1) * W * 4] = px * W
    return photo(W, H, buf)


def diag_gradient(w, h, c0, c1, c2=None, r=0):
    """对角渐变 + 可选圆角遮罩"""
    W, H = int(w), int(h)
    buf = blank(W, H)
    a, b = rgb(c0), rgb(c1)
    cc = rgb(c2) if c2 else b
    for y in range(H):
        for x in range(W):
            if r:
                if _sdf_round(x + .5, y + .5, W, H, r) < -0.5:
                    continue
            t = (x / max(1, W - 1)) * .45 + (y / max(1, H - 1)) * .55
            c = mix(mix(a, b, min(1.0, t * 1.6)), cc, max(0.0, (t - .55) / .45)) if t > .55 else mix(a, b, t / .55)
            o = (y * W + x) * 4
            buf[o] = int(c[0] + .5)
            buf[o + 1] = int(c[1] + .5)
            buf[o + 2] = int(c[2] + .5)
            buf[o + 3] = 255
    if r:
        buf = _aa_edges(buf, W, H, r)
    return photo(W, H, buf)


def _aa_edges(buf, W, H, r):
    for y in range(H):
        for x in range(W):
            d = _sdf_round(x + .5, y + .5, W, H, r)
            if d < 0.5:
                o = (y * W + x) * 4
                a = clamp(d + 0.5, 0.0, 1.0)
                buf[o + 3] = min(buf[o + 3], int(255 * a))
    return buf


def glow(w, h, color, strength=0.5, down=4, power=2.2, squash=None):
    W = max(4, int(w) // down)
    H = max(4, int(h) // down)
    c = rgb(color)
    buf = blank(W, H)
    cx, cy = W / 2.0, H / 2.0
    for y in range(H):
        ny = (y + .5 - cy) / cy
        for x in range(W):
            nx = (x + .5 - cx) / cx
            d = math.sqrt(nx * nx + ny * ny)
            if d >= 1.0:
                continue
            v = (1.0 - d) ** power
            a = int(255 * strength * v)
            if a <= 1:
                continue
            o = (y * W + x) * 4
            buf[o] = c[0]
            buf[o + 1] = c[1]
            buf[o + 2] = c[2]
            buf[o + 3] = a
    im = photo(W, H, buf)
    return im.zoom(down)


def disc(size, color, soft=0.0):
    S = int(size)
    buf = blank(S, S)
    c = rgb(color)
    r = S / 2.0 - 0.5
    for y in range(S):
        for x in range(S):
            d = math.hypot(x + .5 - S / 2.0, y + .5 - S / 2.0)
            a = clamp(r - d + 0.5, 0.0, 1.0)
            if soft:
                a = (1.0 - clamp(d / r, 0, 1)) ** soft * a
            if a <= 0:
                continue
            o = (y * S + x) * 4
            buf[o] = c[0]
            buf[o + 1] = c[1]
            buf[o + 2] = c[2]
            buf[o + 3] = int(255 * a)
    return photo(S, S, buf)


def rounded_fill(w, h, r, color, ss=3):
    W, H = int(w), int(h)
    buf = blank(W, H)
    c = rgb(color) if isinstance(color, str) else color
    for y in range(H):
        for x in range(W):
            d = _sdf_round(x + .5, y + .5, W, H, r)
            a = clamp(d + 0.5, 0.0, 1.0)
            if a <= 0:
                continue
            o = (y * W + x) * 4
            buf[o] = int(c[0] + .5)
            buf[o + 1] = int(c[1] + .5)
            buf[o + 2] = int(c[2] + .5)
            buf[o + 3] = int(255 * a)
    return photo(W, H, buf)


def logo(size):
    S = int(size)
    N = 1
    W = S
    buf = blank(W, W)
    r = W * 0.29
    c1, c2 = rgb("#4F7CFF"), rgb("#A855F7")
    for y in range(W):
        for x in range(W):
            d = _sdf_round(x + .5, y + .5, W, W, r)
            a = clamp(d + 0.5, 0, 1)
            if a <= 0:
                continue
            t = clamp((x / W) * .5 + (y / W) * .5, 0, 1)
            c = mix(c1, c2, t)
            o = (y * W + x) * 4
            buf[o] = int(c[0] + .5)
            buf[o + 1] = int(c[1] + .5)
            buf[o + 2] = int(c[2] + .5)
            buf[o + 3] = int(255 * a)
    # 播放三角
    cx, cy = W * 0.53, W * 0.5
    tr = W * 0.155
    for y in range(int(cy - tr - 2), int(cy + tr + 2)):
        for x in range(int(cx - tr - 2), int(cx + tr + 3)):
            cov = 0
            for sy in range(3):
                for sx in range(3):
                    px = x + (sx + .5) / 3.0 - cx
                    py = y + (sy + .5) / 3.0 - cy
                    if -tr * .72 <= px <= tr * 1.05:
                        hh = tr * 0.92 * (1.0 - (px + tr * .72) / (tr * 1.77))
                        if -hh <= py <= hh:
                            cov += 1
            if not cov:
                continue
            a = cov / 9.0
            o = (y * W + x) * 4
            for k in range(3):
                buf[o + k] = int(buf[o + k] * (1 - a) + 255 * a)
    return photo(W, W, buf)


def ring(size, width, color, track=None, start=0, extent=360, ss=2):
    S = int(size)
    buf = blank(S, S)
    c = rgb(color)
    R = S / 2.0 - width / 2.0 - 0.5
    for y in range(S):
        for x in range(S):
            d = math.hypot(x + .5 - S / 2.0, y + .5 - S / 2.0)
            a = clamp(width / 2.0 + 0.5 - abs(d - R), 0.0, 1.0)
            if a <= 0:
                continue
            ang = math.degrees(math.atan2(y + .5 - S / 2.0, x + .5 - S / 2.0)) % 360
            rel = (ang - start) % 360
            if rel > extent:
                continue
            o = (y * S + x) * 4
            buf[o] = c[0]
            buf[o + 1] = c[1]
            buf[o + 2] = c[2]
            buf[o + 3] = int(255 * a)
    return photo(S, S, buf)


def check_glyph(size, color, width=2.0):
    S = int(size)
    buf = blank(S, S)
    c = rgb(color)
    pts = [(0.26, 0.54), (0.44, 0.71), (0.75, 0.32)]
    for y in range(S):
        for x in range(S):
            px, py = (x + .5) / S, (y + .5) / S
            best = 9
            for i in range(len(pts) - 1):
                ax, ay = pts[i]
                bx, by = pts[i + 1]
                vx, vy = bx - ax, by - ay
                L2 = vx * vx + vy * vy
                t = clamp(((px - ax) * vx + (py - ay) * vy) / L2, 0, 1)
                d = math.hypot(px - (ax + vx * t), py - (ay + vy * t))
                best = min(best, d)
            half = (width / S) / 2.0
            a = clamp((half + 0.6 / S - best) * S * 1.2, 0, 1)
            if a <= 0:
                continue
            o = (y * S + x) * 4
            buf[o] = c[0]
            buf[o + 1] = c[1]
            buf[o + 2] = c[2]
            buf[o + 3] = int(255 * a)
    return photo(S, S, buf)

# ==================================================================

#  UI 组件层

# ==================================================================

# -*- coding: utf-8 -*-
"""VIP 追剧神器 v3.0 —— UI 组件层（纯 Tk Canvas 自绘）"""
import math
import time
import tkinter
from tkinter import font as tkfont


F_UI = "Microsoft YaHei UI"
F_MONO = "Cascadia Mono"

DARK = "#0A1120"
WELL = "#070B14"
TXT = "#EDF2FF"
TXT2 = "#A8B8D8"
MUTED = "#7486A8"
DIM = "#4C5C7C"
ACCENT = "#5B8CFF"
ACCENT2 = "#8B5CF6"
MINT = "#38D9A9"
WARN = "#FFB84D"
DANGER = "#FF6B81"
INFO = "#6FA8FF"

LEVELS = {
    "info": ("INFO", "#B6C4DE", "#5C7BB5"),
    "step": ("STEP", "#93A6C6", "#4E6FA8"),
    "run": ("RUN", "#8FA4C8", "#6E8FD0"),
    "ok": ("OK", "#4FE3B0", "#2E9C77"),
    "hit": ("HIT", "#9DC0FF", "#5B8CFF"),
    "warn": ("WARN", "#FFC061", "#B8873A"),
    "err": ("ERR", "#FF8296", "#C24D63"),
    "dim": ("····", "#5B6C8C", "#46577A"),
    "sys": ("SYS", "#A8B8D8", "#7C8FB8"),
}


def ease_out(t):
    return 1 - (1 - t) ** 3


class Assets(object):
    """位图素材缓存（按物理像素渲染）"""

    def __init__(self, scale):
        self.s = scale
        self.cache = {}
        self.refs = []

    def px(self, v):
        return int(round(v * self.s))

    def _c(self, key, fn):
        if key not in self.cache:
            im = fn()
            self.refs.append(im)
            self.cache[key] = im
        return self.cache[key]

    def panel(self, w, h, r, top, bot, border=None, bw=1, light=None):
        key = ("p", self.px(w), self.px(h), self.px(r), top, bot, border, self.px(bw), light)
        return self._c(key, lambda: panel(self.px(w), self.px(h), self.px(r), top, bot,
                                            border, self.px(bw), light))

    def bg(self, w, h, top, bot):
        key = ("g", self.px(w), self.px(h), top, bot)
        return self._c(key, lambda: gradient(self.px(w), self.px(h), top, bot))

    def glow(self, w, h, color, strength, down=6, power=2.2):
        key = ("gl", self.px(w), self.px(h), color, strength, down, power)
        return self._c(key, lambda: glow(self.px(w), self.px(h), color, strength, down, power))

    def logo(self, size):
        key = ("logo", self.px(size))
        return self._c(key, lambda: logo(self.px(size)))

    def disc(self, size, color, soft=0.0):
        key = ("d", self.px(size), color, soft)
        return self._c(key, lambda: disc(self.px(size), color, soft))

    def check(self, size, color, w=1.9):
        key = ("ck", self.px(size), color, w)
        return self._c(key, lambda: check_glyph(self.px(size), color, w * self.s))

    def rounded(self, w, h, r, color):
        key = ("rr", self.px(w), self.px(h), self.px(r), color)
        return self._c(key, lambda: rounded_fill(self.px(w), self.px(h), self.px(r), color))

    def alpha_round(self, w, h, r, color, alpha):
        key = ("ar", self.px(w), self.px(h), self.px(r), color, alpha)
        if key in self.cache:
            return self.cache[key]
        W, H, rp = self.px(w), self.px(h), self.px(r)
        c = rgb(color)
        buf = bytearray(W * H * 4)
        step = 1
        for y in range(H):
            for x in range(W):
                d = _sdf_round(x + .5, y + .5, W, H, rp)
                a = clamp(d + .5, 0.0, 1.0) * alpha
                if a <= 0:
                    continue
                o = (y * W + x) * 4
                buf[o] = c[0]
                buf[o + 1] = c[1]
                buf[o + 2] = c[2]
                buf[o + 3] = int(255 * a)
        im = photo(W, H, buf)
        self.refs.append(im)
        self.cache[key] = im
        return im

    def arc(self, size, width, color, start, extent):
        key = ("arc", self.px(size), self.px(width), color, start, extent)
        return self._c(key, lambda: ring(self.px(size), self.px(width), color,
                                           start=start, extent=extent))


class Button(object):
    """自绘按钮：chip / soft / ghost"""

    def __init__(self, app, x, y, w, h, label, kind="chip", onClick=None,
                 icon=None, font_size=10.5, tone=None, r=None, dot=None):
        self.app = app
        self.x, self.y, self.w, self.h = x, y, w, h
        self.label = label
        self.kind = kind
        self.onClick = onClick
        self.icon = icon
        self.font_size = font_size
        self.tone = tone
        self.dot = dot
        self.enabled = True
        self.hover = False
        self.press = False
        self.items = []
        self._r = r if r is not None else min(h / 2.0, 12)
        self.draw()

    def colors(self):
        if self.kind == "soft":
            base = self.tone or ACCENT
            if not self.enabled:
                return ("#101827", "#0E1626", "#18243D", "#4A5B7C")
            return (("#16233C", "#132038", "#2C4570", base) if self.hover
                    else ("#111B30", "#0E1728", "#213053", base))
        if self.kind == "ghost":
            if not self.enabled:
                return ("#0B1322", "#0B1322", "#141F35", "#3B4A66")
            return (("#131E34", "#111A2C", "#24365C", TXT2) if self.hover
                    else ("#0B1322", "#0B1322", "#18243D", MUTED))
        if not self.enabled:
            return ("#0C1424", "#0B1220", "#16203A", "#3F4E6C")
        return (("#15213A", "#121C31", "#2A3E66", TXT) if self.hover
                else ("#0E1729", "#0C1424", "#1E2C48", TXT2))

    def draw(self):
        cv = self.app.cv
        a = self.app.A
        for it in self.items:
            cv.delete(it)
        self.items = []
        top, bot, border, fg = self.colors()
        dy = 1 if (self.press and self.enabled) else 0
        img = a.panel(self.w, self.h, self._r, top, bot, border if border else None, 1, None)
        self.items.append(cv.create_image(a.px(self.x), a.px(self.y + dy), image=img, anchor="nw"))
        cx = self.x + self.w / 2.0
        cy = self.y + self.h / 2.0 + dy
        if self.icon or self.dot:
            if self.dot:
                img = a.disc(7, self.dot if self.enabled else "#3C4A66")
                self.items.append(cv.create_image(a.px(self.x + 17), a.px(cy), image=img, anchor="w"))
            if self.icon:
                self.app.glyph(self.icon, self.x + 17, cy, 11, fg)
            self.items.append(cv.create_text(a.px(self.x + 31), a.px(cy), text=self.label,
                                             anchor="w", fill=fg,
                                             font=self.app.f(F_UI, self.font_size)))
        else:
            self.items.append(cv.create_text(a.px(cx), a.px(cy), text=self.label, anchor="center",
                                             fill=fg, font=self.app.f(F_UI, self.font_size)))

    def bounds(self):
        return (self.x, self.y, self.x + self.w, self.y + self.h)

    def set_hover(self, v):
        if self.hover != v:
            self.hover = v
            self.draw()

    def click(self):
        if self.enabled and self.onClick:
            self.onClick()

    def set_enabled(self, v):
        if self.enabled != v:
            self.enabled = v
            self.hover = False
            self.draw()


class Console(object):
    """Canvas 日志流"""

    def __init__(self, app, x, y, w, h, row_h=20):
        self.app = app
        self.x, self.y, self.w, self.h = x, y, w, h
        self.row_h = row_h
        self.nrows = max(3, int((h - 12) / row_h))
        self.entries = []
        self.autoscroll = True
        self.scroll = 0
        self.pool = []
        self.font = tkfont.Font(family=F_MONO, size=-max(1, int(round(10.5 * app.A.s))))
        self.small = tkfont.Font(family=F_MONO, size=-max(1, int(round(9.5 * app.A.s))))
        self._make_pool()
        self.newest = None
        self.fade_start = 0.0

    def _make_pool(self):
        cv = self.app.cv
        for i in range(self.nrows):
            it = {
                "gutter": cv.create_rectangle(0, 0, 0, 0, fill="", outline=""),
                "time": cv.create_text(0, 0, anchor="w", text="", font=self.small, fill=DIM),
                "tag": cv.create_text(0, 0, anchor="w", text="", font=self.small, fill=DIM),
                "msg": cv.create_text(0, 0, anchor="w", text="", font=self.font, fill=TXT2),
            }
            self.pool.append(it)

    def add(self, text, level="info"):
        self.entries.append({"ts": time.strftime("%H:%M:%S"), "lvl": level, "text": text})
        if len(self.entries) > 500:
            self.entries = self.entries[-500:]
        self.fade_start = time.time()
        self.newest = self.entries[-1]
        if self.autoscroll:
            self.scroll = 0
        self.render()

    def clear(self):
        self.entries = []
        self.scroll = 0
        self.render()

    def lines(self):
        return ["%s  %s" % (e["ts"], e["text"]) for e in self.entries]

    def visible(self):
        end = len(self.entries) - self.scroll
        start = max(0, end - self.nrows)
        return self.entries[start:end]

    def render(self):
        cv = self.app.cv
        a = self.app.A
        s = a.s
        pad_l = 12
        cx0 = self.x + pad_l
        cy0 = self.y + 10
        col_tag = self.x + 66
        col_msg = self.x + 112
        maxw = (self.w - 112 - 16) * s
        vis = self.visible()
        now = time.time()
        for i in range(len(self.pool)):
            it = self.pool[i]
            if i >= len(vis):
                for k in ("time", "tag", "msg"):
                    cv.itemconfig(it[k], text="")
                cv.itemconfig(it["gutter"], fill="")
                continue
            e = vis[i]
            yy = cy0 + i * self.row_h
            label, msgc, tagc = LEVELS.get(e["lvl"], LEVELS["info"])
            # 新行淡入
            if e is self.newest:
                k = min(1.0, (now - self.fade_start) / 0.25)
                if k < 1:
                    msgc = hx(mix(rgb(WELL), rgb(msgc), k))
                    tagc = hx(mix(rgb(WELL), rgb(tagc), k))
                    self.app.request_frame()
            # 顶部渐隐
            fade = 1.0
            if i == 0 and len(vis) > 2:
                fade = 0.42
            elif i == 1 and len(vis) > 3:
                fade = 0.72
            if fade < 1:
                msgc = hx(mix(rgb(WELL), rgb(msgc), fade))
                tagc = hx(mix(rgb(WELL), rgb(tagc), fade))
            cv.coords(it["time"], a.px(cx0), a.px(yy))
            cv.coords(it["tag"], a.px(col_tag), a.px(yy))
            cv.coords(it["msg"], a.px(col_msg), a.px(yy))
            cv.coords(it["gutter"], a.px(cx0 - 7), a.px(yy - 5), a.px(cx0 - 5), a.px(yy + 5))
            cv.itemconfig(it["gutter"], fill=tagc)
            cv.itemconfig(it["time"], text=e["ts"], fill=hx(mix(rgb(WELL), rgb("#3C4C6C"), fade)))
            cv.itemconfig(it["tag"], text=label, fill=tagc)
            cv.itemconfig(it["msg"], text=self.trunc(e["text"], maxw), fill=msgc)

    def trunc(self, text, maxw):
        if not text:
            return ""
        if self.font.measure(text) <= maxw:
            return text
        lo, hi = 0, len(text)
        while lo < hi:
            mid = (lo + hi + 1) // 2
            if self.font.measure(text[:mid] + "…") <= maxw:
                lo = mid
            else:
                hi = mid - 1
        return text[:lo] + "…"


class Step(object):
    """流水线节点"""

    STATE_COLORS = {
        "idle": ("#131F35", "#243354"),
        "run": ("#16233C", ACCENT),
        "done": ("#123C33", MINT),
        "fail": ("#3A1A24", DANGER),
        "skip": ("#131F35", "#2A3A5C"),
    }

    def __init__(self, app, x, y, w, name, idx):
        self.app = app
        self.x, self.y, self.w = x, y, w
        self.name = name
        self.idx = idx
        self.state = "idle"
        self.note = "—"
        self.node_r = 9
        self.items = {}
        self.spin = 0.0
        self.draw()

    def set(self, state, note=None):
        if note is not None:
            self.note = note
        if self.state == state:
            return
        self.state = state
        self.draw()

    def draw(self):
        cv = self.app.cv
        a = self.app.A
        for v in self.items.values():
            for it in (v if isinstance(v, (list, tuple)) else [v]):
                cv.delete(it)
        self.items = {}
        fill, edge = self.STATE_COLORS.get(self.state, self.STATE_COLORS["idle"])
        cx = self.x + 9
        cy = self.y + 9
        # 连接线
        if self.idx is not None:
            line = cv.create_line(a.px(cx), a.px(cy + 11), a.px(cx), a.px(self.y + 29),
                                  fill=MINT if self.state == "done" else "#1A2740",
                                  width=max(1, a.px(1)))
            self.items["line"] = line
        self.items["disc"] = cv.create_image(a.px(cx), a.px(cy), image=a.disc(19, fill), anchor="center")
        if self.state == "done":
            self.items["glyph"] = cv.create_image(a.px(cx), a.px(cy),
                                                  image=a.check(13, "#8FF0CD", 1.7), anchor="center")
        elif self.state == "fail":
            g = cv.create_text(a.px(cx), a.px(cy), text="×", fill=DANGER,
                               font=self.app.f(F_UI, 12, True))
            self.items["glyph"] = g
        elif self.state == "run":
            self.items["dots"] = []
            for k in range(3):
                d = cv.create_oval(0, 0, 0, 0, fill=ACCENT, outline="")
                self.items["dots"].append(d)
            self._place_dots()
        elif self.state == "idle":
            self.items["ring"] = cv.create_oval(a.px(cx - 3.2), a.px(cy - 3.2), a.px(cx + 3.2),
                                                a.px(cy + 3.2), outline="#2A3A5C",
                                                width=max(1, a.px(1)))
        else:
            self.items["ring"] = cv.create_text(a.px(cx), a.px(cy), text="—",
                                                fill="#3E4E6E", font=self.app.f(F_UI, 10))
        self.items["label"] = cv.create_text(a.px(self.x + 30), a.px(cy + 0.5), text=self.name,
                                             anchor="w",
                                             fill={"idle": MUTED, "run": TXT, "done": TXT2,
                                                   "fail": "#FFB0BE", "skip": "#3E4E6E"}.get(self.state, TXT2),
                                             font=self.app.f(F_UI, 11.5, self.state == "run"))
        self.items["note"] = cv.create_text(a.px(self.x + self.w - 2), a.px(cy + 0.5),
                                            text=self.note, anchor="e",
                                            fill={"done": "#4E8E7C", "run": "#7DA2FF",
                                                  "fail": "#B06070", "skip": "#3E4E6E"}.get(self.state, "#3F5170"),
                                            font=self.app.f(F_MONO, 9, False))

    def _place_dots(self):
        cv = self.app.cv
        a = self.app.A
        cx = self.x + 9
        cy = self.y + 9
        for k in range(3):
            ang = self.spin + k * (2 * math.pi / 3)
            px = cx + math.cos(ang) * 6.2
            py = cy + math.sin(ang) * 6.2
            r = 1.5 if k == 0 else 1.2
            cv.coords(self.items["dots"][k], a.px(px - r), a.px(py - r), a.px(px + r), a.px(py + r))

    def tick(self, dt):
        if self.state != "run":
            return
        self.spin += dt * 5.0
        self._place_dots()


class Toast(object):
    """右下角浮出提示"""

    def __init__(self, app, title, msg, level="info", life=3.6):
        self.app = app
        self.title = title
        self.msg = msg
        self.level = level
        self.life = life
        self.born = time.time()
        self.items = []
        self.dead = False
        self.h = 62
        self.w = self.app.TOAST_W
        self.yoff = 18.0
        self.draw()

    def draw(self):
        cv = self.app.cv
        a = self.app.A
        for it in self.items:
            cv.delete(it)
        self.items = []
        x = self.app.TOAST_X
        y = self.app.TOAST_Y - self.h + self.yoff
        color = {"ok": MINT, "err": DANGER, "warn": WARN, "info": ACCENT}.get(self.level, ACCENT)
        im = a.panel(self.w, self.h, 12, "#101B2E", "#0C1424", "#26395F", 1, "#2E456F")
        self.items.append(cv.create_image(a.px(x - 4), a.px(y - 4), image=a.glow(self.w + 40, self.h + 40, color, .30), anchor="nw"))
        self.items.append(cv.create_image(a.px(x), a.px(y), image=im, anchor="nw"))
        self.items.append(cv.create_image(a.px(x + 16), a.px(y + 22), image=a.disc(8, color), anchor="w"))
        self.items.append(cv.create_text(a.px(x + 32), a.px(y + 21), text=self.title, anchor="w",
                                         fill=TXT, font=self.app.f(F_UI, 11.5, True)))
        self.items.append(cv.create_text(a.px(x + 32), a.px(y + 39), text=self.msg, anchor="w",
                                         fill=MUTED, font=self.app.f(F_UI, 9.5)))
        cv.tag_raise(self.items[-1])
        for it in self.items:
            cv.tag_raise(it)

    def tick(self, dt):
        age = time.time() - self.born
        if age < 0.20:
            self.yoff = 18.0 * (1 - ease_out(age / 0.20))
            self.draw()
        elif age > self.life:
            self.yoff = 18.0 * ease_out(min(1.0, (age - self.life) / 0.22))
            self.draw()
            if age > self.life + 0.25:
                self.destroy()
        return not self.dead

    def destroy(self):
        for it in self.items:
            self.app.cv.delete(it)
        self.items = []
        self.dead = True

# ==================================================================

#  主界面

# ==================================================================

# ------------------------------------------------------------------
# 界面层 v3.0 —— 深色影视工作台
#   · 全部控件自绘（Canvas + 位图素材），无 ttk
#   · 解析全过程实时日志、四段流水线、浮层提示、快捷键
#   · 引擎逻辑保持原样，仅通过 resolve(log=...) 采集过程日志
# ------------------------------------------------------------------
import queue
import threading
import time
import traceback
import tkinter
import webbrowser

# UI classes above are defined in this module; this alias documents the UI toolkit.
import sys as K

DESIGN_W = 1000
DESIGN_H = 676

WIN_TITLE = APP_NAME + " · 影视解析工作台"
HINT_TEXT = "粘贴链接后按 Enter 开始解析   ·   Ctrl + Enter 复制解析直链"
DISCLAIMER = "VIP Stream Resolver · 视频链接解析与本地播放 · 作者：yangyi-student"

PLATFORMS = (
    ("爱奇艺", "https://www.iqiyi.com", "#00BE06", "iqy"),
    ("腾讯视频", "https://v.qq.com", "#FF7A1A", "tx"),
    ("优酷视频", "https://www.youku.com/", "#2BA6FF", "yk"),
    ("哔哩哔哩", "https://www.bilibili.com", "#FB7299", "bili"),
)

STAGE_NAMES = ("校验链接", "直解引擎抢跑", "线路池探测", "打开播放器")

DISCLAIMER_TITLE = "使用声明"

DISCLAIMER_TEXT = (
    "本软件只做「链接解析 + 本地播放」：所有片源均来自第三方聚合站"
    "（macCMS 采集接口），本软件不存储、不转码、不托管任何视频文件，"
    "也不对片源内容作任何背书。\n\n"
    "聚合站片源里出现的所有广告——贴片、中插、悬浮、水印、二维码、推广链接等——"
    "全部由第三方插入。本软件无法核实其真实性、合法性与安全性，"
    "画面中广告的真假未知，请你自行辨别：不要扫码、不要转账、"
    "不要填写任何个人信息、不要安装其推荐的应用。\n\n"
    "因轻信视频中广告而造成的任何财产损失、信息泄露或其他后果，"
    "由你自行承担，与原作者及本软件无关。\n\n"
    "继续使用即视为你已阅读、理解并接受上述声明。"
)


def _dpi_aware():
    try:
        import ctypes
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        pass


def _work_area():
    try:
        import ctypes
        from ctypes import wintypes
        r = wintypes.RECT()
        if ctypes.windll.user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(r), 0):
            return r.left, r.top, r.right - r.left, r.bottom - r.top
    except Exception:
        pass
    return None


def _dark_frame(root):
    """Windows 11 深色标题栏 + 圆角；失败则静默忽略。"""
    try:
        import ctypes
        root.update_idletasks()
        root.update()
        u = ctypes.windll.user32
        dwm = ctypes.windll.dwmapi
        child = root.winfo_id()
        hwnd = u.GetParent(child) or child
        vals = {20: 1, 19: 1, 33: 2, 35: 0x00120E08, 36: 0x00FBF2ED, 34: 0x002E1B12}
        for attr, val in vals.items():
            v = ctypes.c_int(val)
            dwm.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(v), ctypes.sizeof(v))
        return hwnd
    except Exception:
        return 0


class VIPVideoApp(object):
    def __init__(self, root):
        self.root = root
        self.q = queue.Queue()
        self.buttons = []
        self.hits = []
        self.toasts = []
        self.busy = False
        self.run_token = 0
        self._stage_t0 = [0.0] * 4
        self._timers = [0.0] * 4
        self._t0 = 0.0
        self._need = 0
        self._last = time.time()
        self._spin = 0.0
        self._progress = 0.0
        self._progress_target = 0.0
        self._ph_on = False
        self.placeholder = "粘贴 腾讯 / 优酷 / 爱奇艺 的播放页链接 …"
        self.last_target = ""
        self.parsers = []

        self._setup_window()
        self.A = Assets(self.s)
        self.cv = tkinter.Canvas(root, bg="#05070E", highlightthickness=0, bd=0,
                                 width=self.W, height=self.H)
        self.cv.pack(fill="both", expand=True)
        self.parsers = self._load_parsers()
        self._paint_backdrop()
        self._ambient()
        self._header()
        self._hero()
        self._status_card()
        self._log_card()
        self._footer()
        self._bind_events()
        self._log("界面已就绪 · 本地播放器按需启动", "sys")
        self._log("提示：粘贴视频播放页链接后按 Enter，解析过程会实时显示在这里", "dim")
        self._frame()
        try:
            self.root.deiconify()
            self.root.lift()
        except Exception:
            pass
        self.root.after(260, self._startup)

    def _startup(self):
        try:
            self.entry.focus_set()
        except Exception:
            pass
        try:
            _dark_frame(self.root)
        except Exception:
            pass
        self.root.after(240, self._show_disclaimer)

    def _show_disclaimer(self):
        """启动声明：片源来自第三方聚合站，画面广告真假未知，损失自负。"""
        try:
            messagebox.showinfo(
                DISCLAIMER_TITLE,
                DISCLAIMER_TEXT,
                parent=self.root,
            )
        except Exception:
            try:
                self._log("使用声明：第三方聚合站片源，画面广告真假未知，请自行辨别", "dim")
            except Exception:
                pass

    # ---------------------------------------------------------------- 尺度/窗口
    def _setup_window(self):
        root = self.root
        try:
            root.withdraw()
        except Exception:
            pass
        try:
            dpi = float(root.winfo_fpixels("1i"))
        except Exception:
            dpi = 96.0
        s = max(1.0, dpi / 96.0)
        work = _work_area()
        if work:
            _, _, ww, wh = work
            s = min(s, (ww - 60.0) / DESIGN_W, (wh - 120.0) / DESIGN_H)
        s = max(0.80, s)
        self.s = s
        self.W = int(round(DESIGN_W * s))
        self.H = int(round(DESIGN_H * s))
        root.title(WIN_TITLE)
        root.configure(bg="#05070E")
        root.resizable(False, False)
        if work:
            x = work[0] + max(0, (work[2] - self.W) // 2)
            y = work[1] + max(0, (work[3] - self.H) // 2 - int(10 * s))
        else:
            x = y = 60
        root.geometry("%dx%d+%d+%d" % (self.W, self.H, x, y))
        try:
            icon = self._window_icon()
            if icon is not None:
                root.iconphoto(True, icon)
                self._icon = icon
        except Exception:
            pass

    def _window_icon(self):
        """Use the bundled artwork for the window and taskbar icon.

        Falls back to the drawn placeholder glyph when app.png is unavailable
        (for example when running this file outside a prepared bundle).
        """
        try:
            raw = read_res("app.png")
            return tkinter.PhotoImage(data=base64.b64encode(raw).decode("ascii"))
        except Exception:
            pass
        try:
            n = self._icon_size(48)
            return tkinter.PhotoImage(data=png_bytes(n, n, self._icon_buf(48)))
        except Exception:
            return None

    def _icon_size(self, n):
        return int(round(n * self.s))

    def _icon_n(self):
        return 2

    def _icon_buf(self, n):
        S = self._icon_size(n)
        buf = bytearray(S * S * 4)
        N = 2
        W = S * N
        big = bytearray(W * W * 4)
        c1, c2 = rgb("#4F7CFF"), rgb("#A855F7")
        r = W * 0.30
        for y in range(W):
            for x in range(W):
                d = _sdf_round(x + .5, y + .5, W, W, r)
                a = clamp(d + 0.5, 0, 1)
                if a <= 0:
                    continue
                c = mix(c1, c2, (x / W) * .5 + (y / W) * .5)
                o = (y * W + x) * 4
                big[o], big[o + 1], big[o + 2], big[o + 3] = int(c[0]), int(c[1]), int(c[2]), int(255 * a)
        cx, cy, tr = W * 0.53, W * 0.5, W * 0.16
        for y in range(int(cy - tr), int(cy + tr)):
            for x in range(int(cx - tr), int(cx + tr * 1.1)):
                px, py = (x - cx) / tr, (y - cy) / tr
                if -0.7 <= px <= 1.05:
                    hh = 0.95 * (1 - (px + 0.7) / 1.75)
                    if abs(py) <= hh:
                        o = (y * W + x) * 4
                        big[o] = big[o + 1] = big[o + 2] = 255
        for y in range(S):
            for x in range(S):
                ar = ag = ab = aa = 0
                for sy in range(N):
                    for sx in range(N):
                        o = ((y * N + sy) * W + (x * N + sx)) * 4
                        ar += big[o] * big[o + 3]
                        ag += big[o + 1] * big[o + 3]
                        ab += big[o + 2] * big[o + 3]
                        aa += big[o + 3]
                if not aa:
                    continue
                o = (y * S + x) * 4
                buf[o] = ar // aa
                buf[o + 1] = ag // aa
                buf[o + 2] = ab // aa
                buf[o + 3] = aa // (N * N)
        return buf

    # ---------------------------------------------------------------- 便捷绘制
    def px(self, v):
        return self.A.px(v)

    def f(self, fam, size, bold=False):
        return (fam, -max(1, int(round(size * self.s))), "bold") if bold else \
            (fam, -max(1, int(round(size * self.s))))

    def T(self, x, y, text, size=12, color=TXT, fam=F_UI, bold=False, anchor="w"):
        return self.cv.create_text(self.px(x), self.px(y), text=text, font=self.f(fam, size, bold),
                                   fill=color, anchor=anchor)

    def card(self, x, y, w, h, r, top, bot, border="#1D2B47", bw=1, light=None):
        im = self.A.panel(w, h, r, top, bot, border, bw, light)
        return self.cv.create_image(self.px(x), self.px(y), image=im, anchor="nw")

    def glow_at(self, x, y, w, h, color, strength):
        im = self.A.glow(w, h, color, strength)
        it = self.cv.create_image(self.px(x), self.px(y), image=im, anchor="nw")
        return it

    def glyph(self, name, cx, cy, size, color, width=None):
        cv = self.cv
        s = self.s
        X, Y, S = self.px(cx), self.px(cy), self.px(size)
        w = width if width else max(1, int(round(1.4 * s)))
        h = S / 2.0
        if name == "play":
            cv.create_polygon(X - h * .42, Y - h * .62, X + h * .62, Y, X - h * .42, Y + h * .62,
                              fill=color, outline="")
        elif name == "link":
            r1 = h * .38
            cv.create_oval(X - h * .92, Y - r1, X - h * .92 + r1 * 2, Y + r1, outline=color, width=w)
            cv.create_oval(X + h * .92 - r1 * 2, Y - r1, X + h * .92, Y + r1, outline=color, width=w)
            cv.create_line(X - h * .5, Y, X + h * .5, Y, fill=color, width=w)
        elif name == "close":
            cv.create_line(X - h * .38, Y - h * .38, X + h * .38, Y + h * .38, fill=color, width=w,
                           capstyle="round")
            cv.create_line(X + h * .38, Y - h * .38, X - h * .38, Y + h * .38, fill=color, width=w,
                           capstyle="round")
        elif name == "close_circle":
            cv.create_oval(X - h, Y - h, X + h, Y + h, outline=color, width=w)
            cv.create_line(X - h * .42, Y - h * .42, X + h * .42, Y + h * .42, fill=color, width=w,
                           capstyle="round")
            cv.create_line(X + h * .42, Y - h * .42, X - h * .42, Y + h * .42, fill=color, width=w,
                           capstyle="round")
        elif name == "paste":
            cv.create_rectangle(X - h * .62, Y - h * .72, X + h * .62, Y + h * .82, outline=color, width=w)
            cv.create_rectangle(X - h * .28, Y - h * .95, X + h * .28, Y - h * .5, outline=color, width=w)
        elif name == "copy":
            cv.create_rectangle(X - h * .78, Y - h * .6, X + h * .34, Y + h * .82, outline=color, width=w)
            cv.create_line(X - h * .3, Y - h * .8, X + h * .8, Y - h * .8, fill=color, width=w)
            cv.create_line(X + h * .8, Y - h * .8, X + h * .8, Y + h * .5, fill=color, width=w)
            cv.create_line(X + h * .38, Y + h * .5, X + h * .8, Y + h * .5, fill=color, width=w)
        elif name == "trash":
            cv.create_line(X - h * .8, Y - h * .55, X + h * .8, Y - h * .55, fill=color, width=w)
            cv.create_line(X - h * .3, Y - h * .8, X + h * .3, Y - h * .8, fill=color, width=w)
            cv.create_line(X - h * .55, Y - h * .55, X - h * .4, Y + h * .8, fill=color, width=w)
            cv.create_line(X + h * .55, Y - h * .55, X + h * .4, Y + h * .8, fill=color, width=w)
            cv.create_line(X - h * .4, Y + h * .8, X + h * .4, Y + h * .8, fill=color, width=w)
        elif name == "refresh":
            cv.create_arc(X - h * .8, Y - h * .8, X + h * .8, Y + h * .8, start=40, extent=280,
                          style="arc", outline=color, width=w)
            cv.create_polygon(X + h * .55, Y - h * .95, X + h * .98, Y - h * .35, X + h * .25,
                              Y - h * .3, fill=color, outline="")
        elif name == "bolt":
            cv.create_polygon(X - h * .25, Y - h, X + h * .5, Y - h * .85, X + h * .05, Y - h * .1,
                              X + h * .55, Y + h * .05, X - h * .5, Y + h, X - h * .05, Y + h * .1,
                              X - h * .6, Y - h * .05, fill=color, outline="")
        elif name == "clock":
            cv.create_oval(X - h * .8, Y - h * .8, X + h * .8, Y + h * .8, outline=color, width=w)
            cv.create_line(X, Y, X, Y - h * .45, fill=color, width=w)
            cv.create_line(X, Y, X + h * .38, Y + h * .1, fill=color, width=w)
        elif name == "enter":
            cv.create_line(X - h * .8, Y - h * .6, X - h * .8, Y + h * .1, X + h * .6, Y + h * .1,
                           fill=color, width=w, capstyle="round")
            cv.create_line(X + h * .18, Y - h * .35, X + h * .65, Y + h * .1, fill=color, width=w,
                           capstyle="round")
            cv.create_line(X + h * .18, Y + h * .55, X + h * .65, Y + h * .1, fill=color, width=w,
                           capstyle="round")
        elif name == "layers":
            cv.create_polygon(X, Y - h * .85, X + h * .85, Y - h * .35, X, Y + h * .15,
                              X - h * .85, Y - h * .35, outline=color, width=w, fill="")
            cv.create_line(X - h * .85, Y + h * .2, X, Y + h * .7, fill=color, width=w)
            cv.create_line(X + h * .85, Y + h * .2, X, Y + h * .7, fill=color, width=w)

    def _load_parsers(self):
        try:
            out = load_parsers()
            return out if isinstance(out, list) else []
        except Exception:
            return []

    # ---------------------------------------------------------------- 背景
    def _paint_backdrop(self):
        """底色用横向色带绘制：比整窗位图快一个数量级，视觉无差别。"""
        cv = self.cv
        W, H = self.W, self.H
        n = 90
        top = rgb("#0A1120")
        bot = rgb("#05070E")
        y = 0
        for i in range(n):
            y2 = int(round((i + 1) * H / float(n)))
            c = mix(top, bot, (i + 0.5) / float(n))
            cv.create_rectangle(-2, y, W + 2, max(y2, y + 1), fill=hx(c), outline="", width=0)
            y = y2
        cv.create_rectangle(-2, y, W + 2, H + 2, fill=hx(bot), outline="", width=0)

    def _ambient(self):
        self.glow_at(-260, -420, 980, 980, "#2A5BFF", 0.42)
        self.glow_at(600, -300, 820, 820, "#8B5CF6", 0.32)
        self.glow_at(-160, 440, 820, 660, "#0E7C86", 0.18)
        self.cv.create_line(0, self.px(78), self.px(DESIGN_W), self.px(78), fill="#0D1729",
                            width=max(1, self.px(1)))
        # 顶部霓虹细线
        try:
            im = diag_gradient(self.px(DESIGN_W), self.px(2.4), "#4F7CFF", "#8B5CF6", "#22D3EE")
            self.cv.create_image(0, 0, image=im, anchor="nw")
            self._strip = im
        except Exception:
            pass

    # ---------------------------------------------------------------- 页头
    def _header(self):
        cv = self.cv
        lg = self.A.logo(44)
        cv.create_image(self.px(28), self.px(20), image=lg, anchor="nw")
        self.T(86, 26, APP_NAME, 20, TXT, bold=True)
        self.T(88, 52, "\u2009".join("VIDEO RESOLVER STUDIO"), 8.5, "#55678A", F_MONO)
        # 状态胶囊
        self.pill_x, self.pill_y, self.pill_w, self.pill_h = 716, 22, 256, 36
        self.card(self.pill_x, self.pill_y, self.pill_w, self.pill_h, 18, "#0B1322", "#0B1322",
                  "#1C2A46")
        self.status_dot = cv.create_image(self.px(self.pill_x + 16), self.px(self.pill_y + 18),
                                          image=self.A.disc(7, MINT), anchor="w")
        self.status_txt = self.T(self.pill_x + 30, self.pill_y + 18.5, "引擎就绪", 10.5, TXT2)
        cv.create_line(self.px(self.pill_x + 98), self.px(self.pill_y + 11),
                       self.px(self.pill_x + 98), self.px(self.pill_y + 25), fill="#213052")
        self.T(self.pill_x + 110, self.pill_y + 18.5, "%d 条线路" % len(self.parsers) if self.parsers else "12 条线路",
               10.5, MUTED)
        cv.create_line(self.px(self.pill_x + 182), self.px(self.pill_y + 11),
                       self.px(self.pill_x + 182), self.px(self.pill_y + 25), fill="#213052")
        self.T(self.pill_x + 194, self.pill_y + 18.5, "v" + APP_VERSION, 10.5, ACCENT, F_MONO)

    def _set_status(self, text, color=MINT):
        self.cv.itemconfig(self.status_txt, text=text)
        self.cv.itemconfig(self.status_dot, image=self.A.disc(7, color))

    # ---------------------------------------------------------------- 主输入卡
    def _hero(self):
        cv = self.cv
        self.card(28, 88, 632, 304, 18, "#0D1728", "#0A111E", "#1D2B47", 1, "#233254")
        self.T(52, 110, "\u2009".join("STEP 01 · SOURCE LINK"), 8.5, "#54678C", F_MONO)
        self.T(52, 130, "粘贴视频播放页链接", 17, TXT, bold=True)

        self.field = (52, 164, 584, 54)
        self.field_border = "#213053"
        self.field_item = self.card(self.field[0], self.field[1], self.field[2], self.field[3], 12,
                                    WELL, WELL, self.field_border)
        self.glyph("link", 72, 191, 13, "#4F6290")

        self.entry = tkinter.Entry(self.root, bd=0, relief="flat", bg=WELL, fg=TXT,
                                   insertbackground=ACCENT, insertwidth=max(1, int(self.px(1.4))),
                                   highlightthickness=0, font=self.f(F_UI, 12.5),
                                   disabledbackground=WELL, disabledforeground=DIM)
        self.entry.place(x=self.px(90), y=self.px(176), width=self.px(488), height=self.px(30))
        self.entry.bind("<FocusIn>", self._on_focus_in)
        self.entry.bind("<FocusOut>", self._on_focus_out)
        self.entry.bind("<KeyPress>", self._on_key_press)
        self.entry.bind("<KeyRelease>", self._on_key)
        self._show_placeholder()

        cx = 601
        self.clear_items = [
            cv.create_oval(self.px(cx - 8), self.px(191 - 8), self.px(cx + 8), self.px(191 + 8),
                           outline="#26365A", width=max(1, self.px(1)), state="hidden"),
            cv.create_line(self.px(cx - 3.3), self.px(191 - 3.3), self.px(cx + 3.3), self.px(191 + 3.3),
                           fill="#6B7E9E", width=max(1, self.px(1.3)), capstyle="round", state="hidden"),
            cv.create_line(self.px(cx + 3.3), self.px(191 - 3.3), self.px(cx - 3.3), self.px(191 + 3.3),
                           fill="#6B7E9E", width=max(1, self.px(1.3)), capstyle="round", state="hidden"),
        ]
        self._add_hit_obj(587, 177, 28, 28, "clear")

        # 快捷平台
        for i, (name, url, color, key) in enumerate(PLATFORMS):
            bx = 52 + i * 86
            b = Button(self, bx, 234, 78, 34, name, "chip", onClick=(lambda u=url: self._open_site(u)),
                       dot=color)
            self._add_hit(b)

        self.paste_btn = Button(self, 396, 234, 96, 34, "粘贴", "ghost", icon="paste",
                                onClick=self._paste, font_size=10.5)
        self._add_hit(self.paste_btn)

        # 主按钮
        self.cta = (52, 282, 584, 72)
        self.cta_glow = self.glow_at(52 - 70, 282 - 52, 584 + 140, 72 + 104, "#4F7CFF", 0.26)
        self.cta_img = cv.create_image(self.px(self.cta[0]), self.px(self.cta[1]),
                                       image=self.A.panel(584, 72, 14, "#4F7CFF", "#7A5BFF", None, 1,
                                                          "#8CA6FF"),
                                       anchor="nw")
        self.cta_icon_bg = cv.create_image(self.px(94), self.px(318), image=self.A.disc(28, "#FFFFFF"),
                                           anchor="center")
        self.cta_icon = cv.create_polygon(0, 0, 0, 0, 0, 0, fill="#5B7BFF", outline="")
        self._place_play_icon()
        self.cta_title = self.T(126, 309, "播放 VIP 视频", 17, "#FFFFFF", bold=True)
        self.cta_sub = self.T(126, 330, "自动抢跑 789 直解 · 线路池故障转移", 9.5, "#D5DFFF")
        self.cta_enter_bg = cv.create_image(self.px(546), self.px(303),
                                            image=self.A.alpha_round(78, 30, 15, "#FFFFFF", 0.16),
                                            anchor="nw")
        self.cta_enter = self.T(585, 318.5, "ENTER", 9, "#FFFFFF", F_MONO, anchor="center")
        self.cta_prog = cv.create_line(self.px(80), self.px(344), self.px(80), self.px(344),
                                       fill="#DCE7FF", width=max(1, self.px(1.6)),
                                       capstyle="round", state="hidden")
        self.cta_dots = [cv.create_oval(0, 0, 0, 0, fill="#FFFFFF", outline="") for _ in range(3)]
        for d in self.cta_dots:
            cv.itemconfig(d, state="hidden")
        self._add_hit_obj(52, 282, 584, 72, "cta")

        self.T(52, 372, HINT_TEXT, 9.5, "#4A5A7A")

    def _place_play_icon(self):
        cx = self.px(94)
        cy = self.px(318)
        h = self.px(9.5)
        self.cv.coords(self.cta_icon, cx - h * .34, cy - h * .58, cx + h * .62, cy,
                       cx - h * .34, cy + h * .58)

    # ---------------------------------------------------------------- 状态卡
    def _status_card(self):
        cv = self.cv
        self.card(676, 88, 296, 304, 18, "#0C1526", "#0A101C", "#1D2B47", 1, "#233254")
        self.T(700, 114, "解析状态", 12, TXT, bold=True)
        self.card(910, 102, 62, 22, 11, "#101B2E", "#0D1626", "#223253")
        self.state_dot = cv.create_image(self.px(921), self.px(113), image=self.A.disc(6, "#3E4E6E"),
                                          anchor="w")
        self.state_txt = self.T(931, 113.5, "待机", 9.5, MUTED)

        self.card(700, 136, 54, 54, 15, "#12203A", "#0E1930", "#263C63")
        self.tile_icon = cv.create_polygon(0, 0, 0, 0, 0, 0, fill="#5E86FF", outline="")
        h = 11
        cv.coords(self.tile_icon, self.px(720), self.px(163 - h * .8), self.px(720 + h * 1.3),
                  self.px(163), self.px(720), self.px(163 + h * .8))
        self.tile_dots = [cv.create_oval(0, 0, 0, 0, fill=ACCENT, outline="") for _ in range(3)]
        for d in self.tile_dots:
            cv.itemconfig(d, state="hidden")

        self.stat_title = self.T(768, 152, "等待任务", 14, TXT, bold=True)
        self.stat_sub = self.T(768, 172, "还没有开始解析", 10, MUTED)
        self.stat_time = self.T(948, 152, "0.0s", 12, "#3F5A8C", F_MONO, anchor="e")
        cv.create_line(self.px(700), self.px(204), self.px(948), self.px(204), fill="#17233B")

        self.steps = []
        for i, name in enumerate(STAGE_NAMES):
            st = Step(self, 700, 216 + i * 28, 248, name, i if i < 3 else None)
            self.steps.append(st)

        self.retry_btn = Button(self, 700, 338, 118, 34, "重新解析", "soft", icon="refresh",
                                onClick=self._retry, font_size=10.5)
        self.cancel_btn = Button(self, 830, 338, 118, 34, "取消", "ghost", onClick=self._cancel,
                                 font_size=10.5)
        self.cancel_btn.set_enabled(False)
        self._add_hit(self.retry_btn)
        self._add_hit(self.cancel_btn)

    # ---------------------------------------------------------------- 日志卡
    def _log_card(self):
        cv = self.cv
        self.card(28, 406, 944, 228, 18, "#0C1526", "#0A101C", "#1D2B47", 1, "#233254")
        self.T(52, 430, "解析日志", 12, TXT, bold=True)
        self.card(128, 418, 60, 22, 11, "#0B1B22", "#0A161C", "#1B4A44")
        self.live_dot = cv.create_image(self.px(139), self.px(429), image=self.A.disc(6, "#2E7A6A"),
                                         anchor="w")
        self.T(150, 429.5, "LIVE", 8.5, "#37A08C", F_MONO)
        self.log_clock = self.T(200, 430, time.strftime("%H:%M:%S"), 9.5, "#3F5170", F_MONO)

        self.b_scroll = Button(self, 722, 418, 98, 26, "自动滚动", "soft", onClick=self._toggle_scroll,
                               font_size=9.5, r=13)
        self.b_copy = Button(self, 828, 418, 62, 26, "复制", "ghost", onClick=self._copy_log,
                             font_size=9.5, r=13)
        self.b_clear = Button(self, 898, 418, 62, 26, "清空", "ghost", onClick=self._clear_log,
                              font_size=9.5, r=13)
        for b in (self.b_scroll, self.b_copy, self.b_clear):
            self._add_hit(b)
        cv.create_line(self.px(28), self.px(456), self.px(972), self.px(456), fill="#17233B")
        self.card(44, 464, 912, 156, 10, WELL, WELL, "#121D31")
        self.console = Console(self, 44, 464, 912, 156, row_h=20)

    def _footer(self):
        self.T(28, 652, DISCLAIMER, 9.5, "#48587A")
        self.T(972, 652, "v" + APP_VERSION + " · 本地回环播放器 · 源链接将发送至所选解析服务", 9, "#33415C", F_MONO, anchor="e")

    # ---------------------------------------------------------------- 命中区域
    def _add_hit(self, btn):
        self.hits.append((btn.bounds(), btn))

    def _add_hit_obj(self, x, y, w, h, tag):
        self.hits.append(((x, y, x + w, y + h), tag))

    def _pick(self, lx, ly):
        best = None
        for rect, obj in self.hits:
            x0, y0, x1, y1 = rect
            if x0 <= lx <= x1 and y0 <= ly <= y1:
                best = obj
        return best

    def _bind_events(self):
        cv = self.cv
        cv.bind("<Motion>", self._on_motion)
        cv.bind("<Button-1>", self._on_press)
        cv.bind("<ButtonRelease-1>", self._on_release)
        cv.bind("<Leave>", lambda e: self._hover_clear())
        cv.bind("<MouseWheel>", self._on_wheel)
        self.root.bind("<Return>", self._on_return)
        self.root.bind("<KP_Enter>", self._on_return)
        self.root.bind("<Control-Return>", self._on_ctrl_return)
        self.root.bind("<Control-KP_Enter>", self._on_ctrl_return)
        self.root.bind("<Escape>", self._on_escape)
        self.root.bind("<F5>", lambda e: self._retry())
        self.root.bind("<Configure>", lambda e: None)

    def _local(self, event):
        return event.x / self.s, event.y / self.s

    def _on_motion(self, event):
        lx, ly = self._local(event)
        obj = self._pick(lx, ly)
        for rect, o in self.hits:
            if isinstance(o, Button):
                o.set_hover(o is obj and o.enabled)
        if isinstance(obj, Button):
            self.cv.configure(cursor="hand2")
        elif obj == "cta" and not self.busy:
            self.cv.configure(cursor="hand2")
        else:
            self.cv.configure(cursor="")
        if obj == "cta" and not self.busy:
            self._cta_hover(True)
        elif obj != "cta":
            self._cta_hover(False)

    def _hover_clear(self):
        for rect, o in self.hits:
            if isinstance(o, Button):
                o.set_hover(False)
        self._cta_hover(False)

    def _on_press(self, event):
        lx, ly = self._local(event)
        obj = self._pick(lx, ly)
        if isinstance(obj, Button) and obj.enabled:
            obj.press = True
            obj.draw()
        elif obj == "cta" and not self.busy:
            self.cv.move(self.cta_img, 0, self.px(1))

    def _on_release(self, event):
        lx, ly = self._local(event)
        obj = self._pick(lx, ly)
        pressed = [b for r, b in self.hits if isinstance(b, Button) and b.press]
        for b in pressed:
            b.press = False
            b.draw()
        if obj == "clear":
            self.empty()
        elif isinstance(obj, Button) and obj.enabled and pressed:
            obj.click()
        elif obj == "cta" and not self.busy:
            self.cv.move(self.cta_img, 0, -self.px(1))
            self.play_video()

    def _on_wheel(self, event):
        if not self.console.entries:
            return
        lx, ly = self._local(event)
        if 44 <= lx <= 956 and 464 <= ly <= 620:
            self.console.autoscroll = False
            self.b_scroll.label = "自动滚动"
            delta = -1 if event.delta > 0 else 1
            self.console.scroll = max(0, min(len(self.console.entries) - 1,
                                             self.console.scroll + delta))
            self.console.render()

    def _on_return(self, event=None):
        self.play_video()
        return "break"

    def _on_ctrl_return(self, event=None):
        self.copy_link()
        return "break"

    def _on_escape(self, event=None):
        if self.entry.focus_get() == self.entry:
            self.empty()
        else:
            self.empty()

    # ---------------------------------------------------------------- 输入框
    def _show_placeholder(self):
        self._ph_on = True
        self.entry.delete(0, "end")
        self.entry.insert(0, self.placeholder)
        self.entry.configure(fg="#46567A")
        self._sync_clear()

    def _on_focus_in(self, event=None):
        self._paint_field(True)
        self._sync_clear()

    def _on_focus_out(self, event=None):
        self._paint_field(False)
        if not self.entry.get().strip():
            self._show_placeholder()

    def _on_key_press(self, event=None):
        """占位符只是提示：真按下一个「会输入内容」的键时才让位。"""
        if not self._ph_on:
            return
        skip = ("Shift_L", "Shift_R", "Control_L", "Control_R", "Alt_L", "Alt_R",
                "Left", "Right", "Up", "Down", "Home", "End", "Tab", "Escape", "Return",
                "KP_Enter", "Prior", "Next", "F5", "Caps_Lock", "Num_Lock", "Menu")
        if event is not None and event.keysym in skip:
            return
        self._ph_on = False
        self.entry.delete(0, "end")
        self.entry.configure(fg=TXT)

    def _on_key(self, event=None):
        self._sync_clear()

    def _sync_clear(self):
        if not getattr(self, "clear_items", None):
            return
        has = bool(self.entry.get().strip()) and not self._ph_on
        st = "normal" if has else "hidden"
        for it in self.clear_items:
            self.cv.itemconfig(it, state=st)

    def _reveal_clear(self):
        for it in self.clear_items:
            self.cv.itemconfig(it, state="normal")

    def _paint_field(self, focus):
        border = ACCENT if focus else "#213053"
        if border == self.field_border:
            return
        self.field_border = border
        self.cv.delete(self.field_item)
        self.field_item = self.card(self.field[0], self.field[1], self.field[2], self.field[3], 12,
                                    WELL, WELL, border)
        self.cv.tag_raise(self.field_item)

    def get_input(self):
        if self._ph_on:
            return ""
        return self.entry.get().strip()

    def empty(self):
        self.entry.delete(0, "end")
        self._show_placeholder()
        try:
            self.entry.focus_set()
        except Exception:
            pass

    def _paste(self):
        try:
            txt = self.root.clipboard_get()
        except Exception:
            self._toast("剪贴板为空", "没有读到可粘贴的链接", "warn")
            return
        txt = (txt or "").strip().split("\n")[0].strip()
        if not txt:
            self._toast("剪贴板为空", "没有读到可粘贴的链接", "warn")
            return
        self._ph_on = False
        self.entry.delete(0, "end")
        self.entry.insert(0, txt)
        self.entry.configure(fg=TXT)
        self.entry.focus_set()
        self.entry.icursor("end")
        self._sync_clear()
        self._log("已从剪贴板粘贴链接", "sys")

    # ---------------------------------------------------------------- 日志/提示
    def _log(self, text, level="info"):
        self.console.add(redact_text(text), level)
        self.cv.itemconfig(self.log_clock, text=time.strftime("%H:%M:%S"))

    def _toast(self, title, msg, level="info"):
        t = Toast(self, title, msg, level)
        self.toasts.append(t)
        self.request_frame()
        while len(self.toasts) > 2:
            self.toasts[0].destroy()
            self.toasts.pop(0)

    def request_frame(self):
        self._need = 3

    # ---------------------------------------------------------------- 主循环
    def _frame(self):
        now = time.time()
        dt = min(0.05, now - self._last)
        self._last = now
        try:
            while True:
                fn = self.q.get_nowait()
                try:
                    fn()
                except Exception:
                    self._log("界面回调异常：%s" % traceback.format_exc(limit=1).strip(), "err")
        except queue.Empty:
            pass
        active = False
        if self.busy:
            active = True
            self._spin += dt
            for st in self.steps:
                st.tick(dt)
            self._animate_cta()
            self._update_timer()
            if self._progress < self._progress_target:
                self._progress += min(self._progress_target - self._progress, dt * 0.9)
                self._draw_progress()
        for t in list(self.toasts):
            if not t.tick(dt):
                try:
                    self.toasts.remove(t)
                except ValueError:
                    pass
            else:
                active = True
        if self._need > 0:
            self._need -= 1
            if not self.busy:
                self.console.render()
            else:
                self.console.render()
        self.root.after(16 if (active or self._need) else 120, self._frame)

    def _update_timer(self):
        if not self._t0:
            return
        self.cv.itemconfig(self.stat_time, text="%.1fs" % (time.time() - self._t0))

    def _draw_progress(self):
        x0 = 78
        w = self.cta[2] - 52
        x1 = x0 + w * max(0.0, min(1.0, self._progress))
        if x1 - x0 < 1.5 or not self.busy:
            self.cv.itemconfig(self.cta_prog, state="hidden")
        else:
            self.cv.itemconfig(self.cta_prog, state="normal")
            self.cv.coords(self.cta_prog, self.px(x0), self.px(344), self.px(x1), self.px(344))

    def _animate_tile(self):
        for i, d in enumerate(self.tile_dots):
            ang = self._spin * 2.1 + i * (2 * math.pi / 3)
            px = 727 + math.cos(ang) * 31
            py = 163 + math.sin(ang) * 31
            r = 1.9 if i == 0 else 1.4
            self.cv.coords(d, self.px(px - r), self.px(py - r), self.px(px + r), self.px(py + r))

    def _animate_cta(self):
        self._animate_tile()
        cx, cy = 94, 318
        for i, d in enumerate(self.cta_dots):
            ang = self._spin * 3.2 + i * (2 * math.pi / 3)
            px = cx + math.cos(ang) * 20.5
            py = cy + math.sin(ang) * 20.5
            r = 2.3 - i * 0.45
            self.cv.coords(d, self.px(px - r), self.px(py - r), self.px(px + r), self.px(py + r))

    # ---------------------------------------------------------------- 状态机
    def _reset_stages(self):
        self._progress = 0.02
        self._progress_target = 0.08
        self._draw_progress()
        for st in self.steps:
            st.note = "—"
            st.set("idle")

    def _stage_run(self, idx, note="进行中"):
        if idx < len(self.steps):
            st = self.steps[idx]
            if st.state in ("idle", "fail", "skip"):
                self._stage_t0[idx] = time.time()
            st.set("run", note)

    def _stage_done(self, idx, note=None):
        if idx < len(self.steps):
            st = self.steps[idx]
            if st.state != "done":
                st.set("done", note if note is not None else "完成")
            self._timers[idx] = time.time() - (self._stage_t0[idx] or time.time())
            self.cv.itemconfig(st.items.get("note"), text="%.1fs" % max(0.0, self._timers[idx]))

    def _stage_fail(self, idx, note="失败"):
        if idx < len(self.steps):
            self.steps[idx].set("fail", note)

    def _stage_skip(self, idx, note="跳过"):
        if idx < len(self.steps):
            self.steps[idx].set("skip", note)

    def _set_state(self, text, color, title=None, sub=None):
        self.cv.itemconfig(self.state_txt, text=text)
        self.cv.itemconfig(self.state_dot, image=self.A.disc(6, color))
        if title is not None:
            self.cv.itemconfig(self.stat_title, text=title)
        if sub is not None:
            self.cv.itemconfig(self.stat_sub, text=sub)

    # ---------------------------------------------------------------- 业务入口
    def _open_site(self, url):
        try:
            webbrowser.open(url)
            self._log("打开站点 %s" % url, "sys")
        except Exception as e:
            self._toast("打开失败", str(e), "err")

    def play_video(self):
        if self.busy:
            self._log("已有解析任务在进行中，请稍候或点击取消", "warn")
            return
        raw = self.get_input()
        video = normalize(raw)
        try:
            validate_remote_url(video, resolve=False)
        except SecurityError:
            video = ""
        if not video:
            self._toast("链接无效", "请输入完整的公网 HTTP/HTTPS 视频页链接", "warn")
            self._log("输入的链接无效：%s" % (raw[:80] or "（空）"), "warn")
            try:
                self.entry.focus_set()
            except Exception:
                pass
            return
        if is_parsed_link(video):
            webbrowser.open(video)
            self._log("检测到解析直链，直接打开浏览器", "hit")
            self._toast("已打开解析地址", video[:48], "ok")
            return
        self._start(video, "play")

    def copy_link(self):
        if self.busy:
            self._log("已有解析任务在进行中", "warn")
            return
        video = normalize(self.get_input())
        try:
            validate_remote_url(video, resolve=False)
        except SecurityError:
            video = ""
        if not video:
            self._toast("链接无效", "请输入完整的公网 HTTP/HTTPS 视频页链接", "warn")
            return
        self._start(video, "copy")

    def _retry(self):
        if self.busy:
            return
        if self.last_target:
            self._start(self.last_target, "play")
        else:
            self.play_video()

    def _cancel(self):
        if not self.busy:
            return
        self.run_token += 1
        self.busy = False
        self.cta_set_busy(False)
        self._set_state("已取消", WARN, "已取消", "可以重新开始解析")
        self._stage_skip(1, "已取消")
        self._stage_skip(2, "已取消")
        self._stage_skip(3, "已取消")
        self._log("用户取消了本次解析", "warn")
        self._set_status("已取消", WARN)
        self.cancel_btn.set_enabled(False)
        self._toast("已取消解析", "可以随时重新开始", "warn")

    # ---------------------------------------------------------------- 开始解析
    def _start(self, target, mode):
        self.busy = True
        self.run_token += 1
        token = self.run_token
        self.last_target = target
        self._t0 = time.time()
        self._progress = 0.02
        self._progress_target = 0.10
        self._draw_progress()
        self._reset_stages()
        self.cancel_btn.set_enabled(True)
        self._set_state("解析中", WARN, "正在解析", "等待引擎返回结果 …")
        self._set_status("解析中", WARN)
        self.cta_set_busy(True)
        self._log("", "dim")
        self._log("开始解析 · 目标 %s" % redact_text(target), "info")
        self._log("平台识别 %s" % self._platform_name(target), "step")
        self._stage_done(0, "0.0s")
        self._stage_run(1, "抢跑中")
        self._log("789 直解引擎：并发抢跑 2 路（单次超时 25s，最多 3 轮）", "run")
        self.cv.itemconfig(self.stat_time, text="0.0s")
        threading.Thread(target=self._worker, args=(target, mode, token), daemon=True).start()

    def _platform_name(self, url):
        u = (url or "").lower()
        for host, name in (("iqiyi.com", "爱奇艺"), ("qq.com", "腾讯视频"), ("youku.com", "优酷视频"),
                           ("mgtv.com", "芒果TV"), ("bilibili.com", "哔哩哔哩"),
                           ("ixigua.com", "西瓜视频"), ("le.com", "乐视"), ("sohu.com", "搜狐")):
            if host in u:
                return name
        return "通用站点"

    def _worker(self, target, mode, token):
        line = None
        url = ""
        diag = []

        def log_cb(msg):
            if token == self.run_token:
                self.q.put(lambda m=msg: self._on_engine_log(m))

        try:
            line, url, diag = resolve(target, log=log_cb)
        except Exception:
            tb = traceback.format_exc(limit=2)
            self.q.put(lambda: self._log("解析线程异常：" + tb.replace("\n", " ")[:300], "err"))
            line, url, diag = None, "", []
        self.q.put(lambda: self._finish(target, mode, line, url, diag, token))

    def _on_engine_log(self, msg):
        low = msg.lower()
        level = "info"
        if " ok " in low or msg.endswith("可用") or " 可用" in msg:
            level = "ok"
        elif msg.startswith("[tier"):
            level = "warn"
        if msg.startswith("[round]") or "轮" in msg[:6]:
            level = "run"
        self._log(msg, level)
        if msg.startswith("[round]"):
            self._stage_run(1, "抢跑中")
            self._progress_target = max(self._progress_target, 0.22)
        elif msg.startswith("[tier") and not msg.startswith("[tier-1]"):
            if self.steps[1].state == "run":
                self._stage_fail(1, "未命中")
            self._stage_run(2, "探测中")
            self._progress_target = max(self._progress_target, 0.55)
        elif "命中" in msg:
            self._progress_target = 0.85

    def _finish(self, target, mode, line, url, diag, token):
        if token != self.run_token:
            return
        self.busy = False
        self.cta_set_busy(False)
        self.cancel_btn.set_enabled(False)
        elapsed = time.time() - self._t0 if self._t0 else 0.0
        self.cv.itemconfig(self.stat_time, text="%.1fs" % elapsed)
        if not url:
            self._stage_fail(2, "全部失败")
            if self.steps[1].state == "run":
                self._stage_fail(1, "未命中")
            self._stage_skip(3, "未开始")
            self._finish_fail(diag)
            return
        name = (line or {}).get("name") or "未知线路"
        tier = (line or {}).get("tier", 0)
        if tier == -1:
            self._stage_done(1, "命中")
            self._stage_skip(2, "跳过")
            self._progress_target = 0.9
        else:
            if self.steps[1].state == "run":
                self._stage_fail(1, "未命中")
            self._stage_done(2, "命中")
            self._progress_target = 0.9
        self._stage_run(3, "启动播放器")
        self._log("命中线路 %s · 耗时 %.1fs" % (name, elapsed), "hit")
        self._set_state("已命中", MINT, "解析成功", "线路 · %s" % name)
        self._set_status("线路就绪", MINT)
        self._progress = 0.96
        self._draw_progress()
        is_playlist = is_playlist_url(url)
        is_mp4 = bool(re.search(r"\.mp4(\?|$)", url, re.I))
        opened = False
        try:
            if is_playlist or is_mp4:
                # B站官方给的是 mp4（durl），必须走本地播放器注入 Referer，直接丢浏览器会被 403
                local = open_in_player(src=target, m3u8=url)
                self._log("本地播放器已启动 http://127.0.0.1:%d/" % PLAYER_PORT, "sys")
            else:
                webbrowser.open(url)
                self._log("已交给浏览器打开解析页", "sys")
            opened = True
        except Exception as e:
            self._log("打开失败：%s" % e, "err")
            self._toast("打开失败", str(e), "err")
        if opened:
            self._stage_done(3, "已打开")
            self._progress = 1.0
            self._draw_progress()
            if mode == "copy":
                self._to_clipboard(url, name)
            else:
                self._toast("解析成功", "%s · 已在浏览器打开" % name, "ok")
        else:
            self._stage_fail(3, "失败")
        self._set_state("已命中", MINT)

    def _finish_fail(self, diag):
        self._log("所有线路均未通过检测，请稍后重试或更新 parsers.json", "err")
        self._set_state("失败", DANGER, "解析失败", "所有线路均未通过检测")
        self._set_status("解析失败", DANGER)
        self._progress = 1.0
        self._progress_target = 1.0
        self._draw_progress()
        self._toast("解析失败", "所有线路均未通过检测，可稍后重试", "err")

    def _to_clipboard(self, url, name):
        try:
            self.root.clipboard_clear()
            self.root.clipboard_append(url)
            self.root.update_idletasks()
        except Exception as e:
            self._log("写入剪贴板失败：%s" % e, "err")
            return
        self._log("解析直链已复制到剪贴板（%s）" % name, "ok")
        self._toast("已复制播放地址", redact_text(url), "ok")
        self._set_state("已复制", MINT, "已复制直链", "线路 · %s" % name)

    # ---------------------------------------------------------------- 主按钮状态
    def cta_set_busy(self, busy):
        if busy:
            self.cv.itemconfig(self.cta_title, text="正在解析 …")
            self.cv.itemconfig(self.cta_sub, text="实时日志见下方控制台")
            self.cv.itemconfig(self.cta_icon_bg, state="normal")
            self.cv.itemconfig(self.cta_icon, state="normal")
            self.cv.itemconfig(self.cta_enter_bg, state="hidden")
            self.cv.itemconfig(self.cta_enter, state="hidden")
            for d in self.cta_dots:
                self.cv.itemconfig(d, state="normal")
            for d in self.tile_dots:
                self.cv.itemconfig(d, state="normal")
        else:
            self.cv.itemconfig(self.cta_title, text="播放 VIP 视频")
            self.cv.itemconfig(self.cta_sub, text="自动抢跑 789 直解 · 线路池故障转移")
            self.cv.itemconfig(self.cta_icon_bg, state="normal")
            self.cv.itemconfig(self.cta_icon, state="normal")
            self.cv.itemconfig(self.cta_enter_bg, state="normal")
            self.cv.itemconfig(self.cta_enter, state="normal")
            for d in self.cta_dots:
                self.cv.itemconfig(d, state="hidden")
            for d in self.tile_dots:
                self.cv.itemconfig(d, state="hidden")
            self._place_play_icon()
            self._draw_progress()

    def _cta_hover(self, on):
        if getattr(self, "_cta_on", None) == on:
            return
        self._cta_on = on
        img = self.A.panel(584, 72, 14, "#5C8CFF" if on else "#4F7CFF",
                           "#8C66FF" if on else "#7A5BFF", None, 1, None)
        self.cv.itemconfig(self.cta_img, image=img)
        self.cv.itemconfig(self.cta_glow, state="normal" if on else "normal")
        g = self.A.glow(584 + 140, 72 + 104, "#4F7CFF", 0.34 if on else 0.22)
        self.cv.itemconfig(self.cta_glow, image=g)

    # ---------------------------------------------------------------- 日志工具
    def _toggle_scroll(self):
        self.console.autoscroll = not self.console.autoscroll
        self.b_scroll.label = "自动滚动" if self.console.autoscroll else "已暂停"
        self.b_scroll.draw()
        if self.console.autoscroll:
            self.console.scroll = 0
            self.console.render()

    def _copy_log(self):
        try:
            self.root.clipboard_clear()
            self.root.clipboard_append("\n".join(self.console.lines()))
            self.root.update_idletasks()
            self._toast("日志已复制", "共 %d 行" % len(self.console.entries), "ok")
        except Exception as e:
            self._toast("复制失败", str(e), "err")

    def _clear_log(self):
        self.console.clear()
        self._log("日志已清空", "dim")


    # ---------------------------------------------------------------- 浮层
    TOAST_W = 300
    TOAST_X = 660
    TOAST_Y = 632


def selftest(target):
    target = normalize(target)
    print("目标:", target)
    print("线路配置文件:", config_path(), "存在" if os.path.isfile(config_path()) else "不存在(用内置池)")
    line, url, diag = resolve(target)
    for d in diag:
        print(" ", d)
    if url:
        print("\n命中线路:", line["name"])
        print("播放地址:", url)
        try:
            code, body = http_get(url)
            m3u8 = extract_m3u8(body)
            if m3u8:
                print("直链:", m3u8)
        except Exception as e:
            print("复核异常:", e)
        return 0
    print("\n全部线路失败")
    return 1


def resolve_json(target):
    target = normalize(target)
    line, url, diag = resolve(target)
    out = {
        "target": target,
        "ok": bool(url),
        "line": line["name"] if line else None,
        "url": url,
        "diag": diag,
    }
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0 if url else 1


def main():
    # windowed 打包后 stdout/stderr 是 None，任何 print 都会炸
    if sys.stdout is None or sys.stderr is None:
        try:
            _devnull = open(os.devnull, "w", encoding="utf-8")
            if sys.stdout is None:
                sys.stdout = _devnull
            if sys.stderr is None:
                sys.stderr = _devnull
        except Exception:
            pass
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    save_default_config()
    if bili is not None:
        try:
            bili.save_opts_template()
        except Exception:  # noqa: BLE001
            pass
    if len(sys.argv) >= 3 and sys.argv[1] == "--selftest":
        sys.exit(selftest(sys.argv[2]))
    if len(sys.argv) >= 3 and sys.argv[1] == "--resolve":
        sys.exit(resolve_json(sys.argv[2]))
    if len(sys.argv) >= 3 and sys.argv[1] == "--serve":
        serve_only(sys.argv[2])
        sys.exit(0)
    if len(sys.argv) >= 3 and sys.argv[1] == "--play":
        _log(open_in_player(src=sys.argv[2]))
        import time as _t
        while True:
            _t.sleep(3600)
    _dpi_aware()
    root = tkinter.Tk()
    try:
        app = VIPVideoApp(root)
    except Exception:
        tb = traceback.format_exc()
        try:
            messagebox.showerror("界面初始化失败", tb)
        except Exception:
            pass
        raise
    root.after(120, lambda: _dark_frame(root))
    root.mainloop()


if __name__ == "__main__":
    main()

