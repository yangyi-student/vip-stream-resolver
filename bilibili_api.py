# -*- coding: utf-8 -*-
"""
bilibili_api.py —— VIP Stream Resolver 的 B 站（哔哩哔哩）原生引擎

设计目标：让 B 站链接和腾讯/爱奇艺一样，粘进去就能在本地播放器里出片。

两条腿走路：
  1) 官方管线：pgc/player/web/playurl  →  durl(mp4) / dash
     - 无大会员 Cookie：只能拿 180 秒试看（is_preview=1，qn=32）
     - 有大会员 Cookie：拿整集，1080P/4K 都行
  2) 聚合兜底：识别出「剧名 + 第几集」后，去 macCMS 采集站捞同名同集的 m3u8
     - 走的是项目原有的 HLS 管线（hls.js + 本地反代），效果与腾讯/爱奇艺完全一致

对外只暴露两个函数：
  resolve(target, opts=None) -> dict      # 解析（含兜底）
  describe(target) -> dict                # 只取元数据，不取流
"""

from __future__ import annotations

import gzip
import json
import os
import queue
import re
import ssl
import struct
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import zlib

# ----------------------------------------------------------------------------
# 复用主程序的安全网络层（SSRF 防护 / 受限读取 / SSL 上下文）
# 单独跑测试时允许降级
# ----------------------------------------------------------------------------
try:  # pragma: no cover
    from net_security import (  # type: ignore
        SecurityError,
        create_ssl_context,
        open_remote,
        read_limited,
        validate_remote_url,
    )
except Exception:  # pragma: no cover
    class SecurityError(ValueError):
        pass

    def create_ssl_context():
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        return ctx

    def validate_remote_url(url, resolve=True):
        p = urllib.parse.urlsplit(url)
        if p.scheme not in ("http", "https") or not p.hostname:
            raise SecurityError("bad url")
        return url

    def open_remote(req, timeout=30):
        return urllib.request.urlopen(req, timeout=timeout, context=create_ssl_context())

    def read_limited(resp, limit, chunk_size=65536):
        return resp.read(limit)

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")

BILI_REFERER = "https://www.bilibili.com/"
API_PGC_SEASON = "https://api.bilibili.com/pgc/view/web/season"
API_PGC_PLAYURL = "https://api.bilibili.com/pgc/player/web/playurl"
API_PGC_PLAYURL_V2 = "https://api.bilibili.com/pgc/player/web/v2/playurl"
API_UGC_VIEW = "https://api.bilibili.com/x/web-interface/view"
API_UGC_PLAYURL = "https://api.bilibili.com/x/player/playurl"

QN_LABEL = {
    127: "8K", 126: "杜比视界", 125: "HDR 真彩", 120: "4K 超清",
    116: "1080P60", 112: "1080P 高码率", 80: "1080P 高清",
    74: "720P60", 64: "720P 准高清", 32: "480P 清晰", 16: "360P 流畅",
    6: "240P",
}

CONFIG_NAME = "bili.json"

# 顺序即优先级：把提供 vod_down_url（原始 mp4、无切片广告）的站排在最前，
# 这样早退时第一个能出片的往往就是「无广告站」。
DEFAULT_AGG_SOURCES = [
    {"name": "量子资源", "api": "https://lzizy1.com/api.php/provide/vod/", "down_capable": True},
    {"name": "非凡资源", "api": "http://ffzy5.tv/api.php/provide/vod", "down_capable": False},
    {"name": "360资源", "api": "https://360zy.com/api.php/provide/vod/", "down_capable": False},
    {"name": "魔都资源", "api": "https://www.mdzyapi.com/api.php/provide/vod/", "down_capable": False},
    {"name": "百度资源", "api": "https://api.apibdzy.com/api.php/provide/vod/", "down_capable": False},
    {"name": "火狐资源", "api": "https://hhzyapi.com/api.php/provide/vod/", "down_capable": False},
]

DEFAULT_OPTS = {
    "sessdata": "",
    "qn": 112,               # 1080P 高码率；大会员才生效
    "fourk": 1,
    "prefer": "durl",        # durl（单/多段 mp4，播放器直接吃）| dash（音视频分离）
    "prefer_original": True,  # 聚合兜底时优先用采集站的原始上传 mp4（无切片广告）
    "aggregate_fallback": True,
    "aggregate_sources": DEFAULT_AGG_SOURCES,
    "timeout": 12,
    "send_referer": True,
}


# ----------------------------------------------------------------------------
# 配置
# ----------------------------------------------------------------------------
def app_dir() -> str:
    if getattr(sys, "frozen", False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.abspath(__file__))


def config_path() -> str:
    return os.path.join(app_dir(), CONFIG_NAME)


def load_opts(overrides: dict | None = None) -> dict:
    """读取 bili.json，环境变量 BILI_SESSDATA 优先级最高。"""
    opts = dict(DEFAULT_OPTS)
    p = config_path()
    if os.path.isfile(p):
        try:
            with open(p, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                for k in ("sessdata", "qn", "fourk", "prefer", "prefer_original",
                          "aggregate_fallback", "aggregate_sources", "timeout",
                          "send_referer"):
                    if k in data:
                        opts[k] = data[k]
        except (OSError, ValueError):
            pass
    env = os.environ.get("BILI_SESSDATA", "").strip()
    if env:
        opts["sessdata"] = env
    if overrides:
        opts.update(overrides)
    return opts


def save_opts_template(path: str | None = None) -> str:
    """首次运行时落地一份 bili.json 模板（不覆盖已存在的）。"""
    p = path or config_path()
    if os.path.isfile(p):
        return p
    data = {
        "_comment": "大会员 SESSDATA 填在 sessdata；留空则 B 站会员集只能拿 180 秒试看，会自动走聚合兜底",
        "sessdata": "",
        "qn": 112,
        "fourk": 1,
        "prefer": "durl",
        "prefer_original": true,
        "aggregate_fallback": True,
        "aggregate_sources": DEFAULT_AGG_SOURCES,
        "timeout": 12,
    }
    try:
        with open(p, "x", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
            f.write("\n")
    except OSError:
        pass
    return p


# ----------------------------------------------------------------------------
# HTTP
# ----------------------------------------------------------------------------
def _headers(opts: dict, referer: str = BILI_REFERER) -> dict:
    h = {"User-Agent": UA, "Accept": "*/*", "Accept-Language": "zh-CN,zh;q=0.9"}
    if opts.get("send_referer", True):
        h["Referer"] = referer
    cookie = (opts.get("sessdata") or "").strip()
    if cookie:
        h["Cookie"] = cookie if "=" in cookie else "SESSDATA=" + cookie
    return h


def _get_text(url: str, opts: dict, timeout: float | None = None,
              referer: str = BILI_REFERER, limit: int = 8 * 1024 * 1024) -> str:
    validate_remote_url(url)
    headers = _headers(opts, referer)
    # 采集站的整季 JSON 有 130KB+，gzip 后只剩 28KB，冷启动能省 2 秒
    headers["Accept-Encoding"] = "gzip, deflate"
    req = urllib.request.Request(url, headers=headers)
    with open_remote(req, timeout=timeout or opts.get("timeout", 12)) as resp:
        raw = read_limited(resp, limit)
        enc = (resp.headers.get("Content-Encoding") or "").lower()
    if enc == "gzip":
        raw = gzip.decompress(raw)
    elif enc == "deflate":
        raw = zlib.decompress(raw)
    return raw.decode("utf-8", "ignore")


def _get_json(url: str, opts: dict, **kw) -> dict:
    txt = _get_text(url, opts, **kw)
    try:
        data = json.loads(txt)
    except ValueError:
        raise ValueError("接口返回非 JSON：%s" % txt[:120])
    if not isinstance(data, dict):
        raise ValueError("接口返回结构异常")
    return data


# ----------------------------------------------------------------------------
# 链接识别
# ----------------------------------------------------------------------------
BILI_HOSTS = ("bilibili.com", "b23.tv", "bili2233.cn", "bilibili.tv")

_RE_EP = re.compile(r"/bangumi/play/ep(\d+)", re.I)
_RE_SS = re.compile(r"/bangumi/play/ss(\d+)", re.I)
_RE_BV = re.compile(r"(BV[0-9A-Za-z]{8,12})")
_RE_AV = re.compile(r"/video/av(\d+)", re.I)


def is_bili_url(url: str) -> bool:
    try:
        host = (urllib.parse.urlsplit(url).netloc or "").lower().split(":")[0]
    except ValueError:
        return False
    if host.startswith("www."):
        host = host[4:]
    return any(host == h or host.endswith("." + h) for h in BILI_HOSTS)


def _short_link_target(url: str, opts: dict) -> str:
    """b23.tv 短链：跟一次跳转拿真实地址。"""
    try:
        req = urllib.request.Request(url, headers=_headers(opts))
        with open_remote(req, timeout=opts.get("timeout", 12)) as resp:
            final = getattr(resp, "geturl", lambda: url)()
        return final or url
    except Exception:
        return url


def parse_target(url: str, opts: dict | None = None) -> dict:
    """返回 {'kind': 'ep'|'ss'|'bv'|'av', 'id': str, 'url': 真实地址}"""
    opts = opts or load_config_once()
    u = (url or "").strip()
    if not u:
        raise ValueError("空链接")
    if "://" not in u:
        u = "https://" + u
    if is_bili_url(u) and ("b23.tv" in u or "bili2233" in u):
        u = _short_link_target(u, opts)

    m = _RE_EP.search(u)
    if m:
        return {"kind": "ep", "id": m.group(1), "url": u}
    m = _RE_SS.search(u)
    if m:
        return {"kind": "ss", "id": m.group(1), "url": u}
    m = _RE_BV.search(u)
    if m:
        return {"kind": "bv", "id": m.group(1), "url": u}
    m = _RE_AV.search(u)
    if m:
        return {"kind": "av", "id": m.group(1), "url": u}
    raise ValueError("不是可识别的 B 站视频/番剧链接")


_CFG_CACHE: dict = {}

# ----------------------------------------------------------------------------
# 解析缓存：同一部剧切下一集、或重复点同一条链接，都不该再打一遍接口
# ----------------------------------------------------------------------------
SEASON_TTL = 1800          # 元数据 30 分钟
AGG_TTL = 600              # 聚合整季结构 10 分钟
_SEASON_CACHE: dict = {}
_AGG_CACHE: dict = {}
_SEL_CACHE: dict = {}
_CACHE_LOCK = threading.Lock()


def _cache_get(store: dict, key: str, ttl: float):
    now = time.time()
    with _CACHE_LOCK:
        hit = store.get(key)
        if not hit:
            return None
        if now - hit[0] >= ttl:
            store.pop(key, None)
            return None
        return hit[1]


def _cache_put(store: dict, key: str, value, limit: int = 64) -> None:
    with _CACHE_LOCK:
        store[key] = (time.time(), value)
        if len(store) > limit:
            for k, _ in sorted(store.items(), key=lambda kv: kv[1][0])[:len(store) - limit]:
                store.pop(k, None)


def clear_caches() -> None:
    """切换大会员账号/换源后手动清缓存用。"""
    with _CACHE_LOCK:
        _SEASON_CACHE.clear()
        _AGG_CACHE.clear()
        _SEL_CACHE.clear()


def load_config_once() -> dict:
    if not _CFG_CACHE:
        _CFG_CACHE.update(load_opts())
    return _CFG_CACHE


# ----------------------------------------------------------------------------
# 元数据
# ----------------------------------------------------------------------------
def fetch_season(kind: str, sid: str, opts: dict) -> dict:
    if kind == "ep":
        url = "%s?ep_id=%s" % (API_PGC_SEASON, sid)
    else:
        url = "%s?season_id=%s" % (API_PGC_SEASON, sid)
    data = _get_json(url, opts)
    if data.get("code") != 0:
        raise ValueError("season 接口 code=%s" % data.get("code"))
    return data.get("result") or {}


def fetch_ugc(bvid: str, opts: dict) -> dict:
    data = _get_json("%s?bvid=%s" % (API_UGC_VIEW, bvid), opts)
    if data.get("code") != 0:
        raise ValueError("view 接口 code=%s" % data.get("code"))
    return data.get("result") or {}


def _ep_number(ep: dict) -> int | None:
    """从 title(如 "202") / long_title / share_copy 里抠出集号。"""
    t = str(ep.get("title") or "").strip()
    if t.isdigit():
        return int(t)
    for src in (t, str(ep.get("long_title") or ""), str(ep.get("share_copy") or "")):
        m = re.search(r"第\s*(\d+)\s*[话話集]", src)
        if m:
            return int(m.group(1))
    return None


def describe(target: str, opts: dict | None = None) -> dict:
    """只取元数据：剧名、集号、时长、是否需要大会员。（带 30 分钟缓存）"""
    opts = opts or load_config_once()
    key = (target or "").strip().lower()
    hit = _cache_get(_SEASON_CACHE, key, SEASON_TTL)
    if hit is not None:
        return dict(hit)
    meta = _describe_uncached(target, opts)
    _cache_put(_SEASON_CACHE, key, dict(meta))
    return meta


def _describe_uncached(target: str, opts: dict) -> dict:
    t = parse_target(target, opts)
    if t["kind"] in ("bv", "av"):
        ugc = fetch_ugc(t["id"], opts) if t["kind"] == "bv" else None
        if ugc is None:
            raise ValueError("av 号请先转 BV 再解析")
        pages = ugc.get("pages") or []
        return {
            "kind": "ugc", "title": ugc.get("title"), "season_title": ugc.get("title"),
            "ep_label": "P1", "ep_number": None,
            "bvid": t["id"], "aid": ugc.get("aid"),
            "cid": (pages[0].get("cid") if pages else None),
            "duration": (pages[0].get("duration") if pages else 0),
            "badge": "", "cover": ugc.get("pic"), "ep_id": None, "season_id": None,
        }
    season = fetch_season(t["kind"], t["id"], opts)
    eps = season.get("episodes") or []
    ep = None
    if t["kind"] == "ep":
        for e in eps:
            if str(e.get("ep_id")) == str(t["id"]):
                ep = e
                break
    if ep is None and eps:
        ep = eps[0]
    if ep is None:
        raise ValueError("season 内没有分集数据")
    return {
        "kind": "pgc",
        "title": "%s %s" % (season.get("season_title") or season.get("title") or "",
                            ep.get("share_copy") or ep.get("long_title") or ""),
        "season_title": season.get("season_title") or season.get("title") or "",
        "ep_label": ep.get("share_copy") or ep.get("long_title") or "",
        "ep_number": _ep_number(ep),
        "ep_id": ep.get("ep_id"), "bvid": ep.get("bvid"), "aid": ep.get("aid"),
        "cid": ep.get("cid"), "duration": (ep.get("duration") or 0) / 1000.0,
        "badge": ep.get("badge") or "", "cover": ep.get("cover") or season.get("cover"),
        "season_id": season.get("season_id"),
        "total": len(eps),
    }


# ----------------------------------------------------------------------------
# 取流
# ----------------------------------------------------------------------------
def _pick_dash(dash: dict) -> dict:
    vids = dash.get("video") or []
    auds = dash.get("audio") or []
    if not vids:
        return {}
    vids.sort(key=lambda v: (v.get("id") or 0, v.get("bandwidth") or 0), reverse=True)
    auds.sort(key=lambda a: (a.get("id") or 0, a.get("bandwidth") or 0), reverse=True)
    v = vids[0]
    a = auds[0] if auds else None
    return {
        "video": v.get("base_url") or v.get("baseUrl"),
        "video_backup": (v.get("backup_url") or v.get("backupUrl") or [])[:2],
        "audio": (a.get("base_url") or a.get("baseUrl")) if a else "",
        "audio_backup": ((a.get("backup_url") or a.get("backupUrl") or [])[:2]) if a else [],
        "width": v.get("width"), "height": v.get("height"),
        "codecs": v.get("codecs"), "quality": v.get("id"),
    }


def fetch_playurl(meta: dict, opts: dict, fnval: int, qn: int | None = None) -> dict:
    qn = qn if qn is not None else int(opts.get("qn") or 80)
    if meta["kind"] == "pgc":
        url = ("%s?ep_id=%s&cid=%s&qn=%d&fnval=%d&fourk=%d&from_client=BROWSER"
               % (API_PGC_PLAYURL, meta["ep_id"], meta["cid"], qn, fnval,
                  int(opts.get("fourk") or 0)))
    else:
        url = ("%s?bvid=%s&cid=%s&qn=%d&fnval=%d&fourk=%d"
               % (API_UGC_PLAYURL, meta["bvid"], meta["cid"], qn, fnval,
                  int(opts.get("fourk") or 0)))
    data = _get_json(url, opts)
    if data.get("code") != 0:
        raise ValueError("playurl code=%s msg=%s" % (data.get("code"), data.get("message")))
    return data.get("result") or {}


def _durl_segments(res: dict) -> list:
    out = []
    for d in res.get("durl") or []:
        u = d.get("url")
        if u:
            out.append({
                "url": u,
                "backup": (d.get("backup_url") or [])[:2],
                "length": (d.get("length") or 0) / 1000.0,
                "size": d.get("size") or 0,
                "order": d.get("order"),
            })
    out.sort(key=lambda x: x.get("order") or 0)
    return out


def probe_mp4(url: str, opts: dict, referer: str = BILI_REFERER) -> dict:
    """Range 取前 1KB，确认是 ftyp 容器、状态 200/206。"""
    info = {"ok": False, "status": None, "ctype": "", "size": 0, "error": None}
    try:
        validate_remote_url(url)
        h = _headers(opts, referer)
        h["Range"] = "bytes=0-1023"
        req = urllib.request.Request(url, headers=h)
        with open_remote(req, timeout=opts.get("timeout", 12)) as resp:
            info["status"] = getattr(resp, "status", 200)
            info["ctype"] = resp.headers.get("Content-Type") or ""
            head = resp.read(64)
            info["ok"] = b"ftyp" in head
    except Exception as e:  # noqa: BLE001
        info["error"] = "%s: %s" % (type(e).__name__, e)
    return info


def _qn_label(res: dict) -> str:
    q = res.get("quality")
    labels = res.get("support_formats") or []
    for f in labels:
        if f.get("quality") == q:
            return f.get("new_description") or f.get("description") or QN_LABEL.get(q, str(q))
    return QN_LABEL.get(q, "qn%s" % q)


# ----------------------------------------------------------------------------
# 聚合兜底（同名同集的 macCMS m3u8）
# ----------------------------------------------------------------------------
_RE_EP_NAME = re.compile(r"第\s*0*(\d+)\s*[集话話]")


def _norm_title(s: str) -> str:
    s = re.sub(r"[《》\[\]【】()（）\s·:：\-—_]", "", s or "")
    s = re.sub(r"第[0-9一二三四五六七八九十]+[季期部]$", "", s)
    return s


def _pick_episode_index(names: list, ep_num: int | None, ep_label: str) -> int:
    if ep_num:
        for i, n in enumerate(names):
            m = _RE_EP_NAME.search(n)
            if m and int(m.group(1)) == ep_num:
                return i
        if 1 <= ep_num <= len(names):
            return ep_num - 1
    if ep_label:
        key = _norm_title(ep_label)[-6:]
        for i, n in enumerate(names):
            if key and key in _norm_title(n):
                return i
    return 0


def _parse_eps(play_url: str, play_from: str) -> list:
    """返回 [(线路名, [(集名, url)])]，按线路优先级排序（裸 m3u8 在前）。"""
    froms = [x.strip() for x in (play_from or "").split("$$$")]
    lines = []
    for idx, raw in enumerate((play_url or "").split("$$$")):
        name = froms[idx] if idx < len(froms) and froms[idx] else "line%d" % idx
        eps = []
        for chunk in raw.split("#"):
            chunk = chunk.strip()
            if not chunk:
                continue
            if "$" in chunk:
                n, _, u = chunk.partition("$")
            else:
                n, u = "", chunk
            u = u.strip()
            if u and not u.startswith("$"):
                eps.append((n.strip() or "第%d集" % (len(eps) + 1), u))
        if eps:
            lines.append((name, eps))
    lines.sort(key=lambda kv: 0 if ".m3u8" in kv[1][0][1].lower() else 1)
    return lines


def _agg_search_one_once(src: dict, keyword: str, opts: dict) -> dict:
    """单站搜索，返回 {'src','items'} 或 {'err'}"""
    api = src["api"]
    q = "ac=videolist&wd=%s&pagesize=50" % urllib.parse.quote(keyword)
    url = api + ("&" if "?" in api else "?") + q
    try:
        data = _get_json(url, opts, referer=BILI_REFERER, limit=512 * 1024)
    except Exception as e:  # noqa: BLE001
        return {"src": src, "err": "%s" % type(e).__name__}
    return {"src": src, "items": data.get("list") or []}


def _agg_search_one(src: dict, keyword: str, opts: dict) -> dict:
    """
    无广告站（带 vod_down_url）做「对冲双发」：同一请求开两条连接，
    谁的边缘节点先回用谁。该站偶发 4~5 秒慢响应，双发能把它压到 1 秒级。
    """
    if not src.get("down_capable"):
        return _agg_search_one_once(src, keyword, opts)

    q = queue.Queue()

    def shot():
        q.put(_agg_search_one_once(src, keyword, opts))

    for _ in range(2):
        threading.Thread(target=shot, daemon=True).start()

    first = None
    for _ in range(2):
        try:
            r = q.get(timeout=max(2.0, float(opts.get("timeout", 12))))
        except queue.Empty:
            break
        if first is None:
            first = r
        if not r.get("err") and r.get("items"):
            return r          # 先到且有效，直接收工
    return first or {"src": src, "err": "TimeoutError"}


def _safe_url(u: str) -> str:
    """中文文件名的直链必须转义，否则 urllib 直接抛 UnicodeEncodeError。"""
    if not u or not any(ord(c) > 127 for c in u):
        return u
    p = urllib.parse.urlsplit(u)
    return urllib.parse.urlunsplit((
        p.scheme, p.netloc,
        urllib.parse.quote(p.path, safe="/%:@&=+$,~"),
        p.query, p.fragment,
    ))


_RE_EXTINF = re.compile(r"#EXTINF:\s*([0-9.]+)")


def _select_from_items(results, target_norm, ep_num, ep_label, opts, diag):
    """
    在已拿到的各站结果里挑一集（纯本地计算，不发请求）。
    只做「能播」判定：`prefer_original` 为真时优先上传原片 mp4，否则优先裸 m3u8。
    不再做任何广告判定。
    """
    cands = []
    for r in results:
        name = r["src"]["name"]
        if r.get("err"):
            diag.append("[%s] %s" % (name, r["err"]))
            continue
        items = r.get("items") or []
        if not items:
            diag.append("[%s] 无结果" % name)
            continue

        pool = []
        for order, it in enumerate(items):
            nt = _norm_title(it.get("vod_name"))
            if nt == target_norm:
                score = 0
            elif target_norm and target_norm in nt:
                score = 1
            elif nt and nt in target_norm:
                score = 2
            else:
                score = 3
            lines_it = _parse_eps(it.get("vod_play_url") or "", it.get("vod_play_from") or "")
            if not lines_it:
                continue
            n_eps = len(lines_it[0][1])
            if ep_num and n_eps < ep_num:
                continue
            pool.append((score, order, it, lines_it, n_eps))
        if not pool:
            diag.append("[%s] 结果集数不足以匹配第%s集" % (name, ep_num))
            continue
        pool.sort(key=lambda x: (x[0], -x[4], x[1]))
        _score, _order, chosen, lines, _n = pool[0]
        line_name, eps = lines[0]
        idx = _pick_episode_index([e[0] for e in eps], ep_num, ep_label)
        ep_name, ep_url = eps[idx]
        diag.append("[%s] %s -> %s 第%d/%d 条"
                    % (name, chosen.get("vod_name"), ep_name, idx + 1, len(eps)))

        m3u8 = ep_url if ".m3u8" in ep_url.lower() else ""
        down_url = ""
        if chosen.get("vod_down_url"):
            dlines = _parse_eps(chosen.get("vod_down_url") or "",
                                chosen.get("vod_down_from") or "")
            if dlines:
                deps = dlines[0][1]
                didx = _pick_episode_index([e[0] for e in deps], ep_num, ep_name)
                dname, durl = deps[didx]
                low = durl.lower()
                if low.endswith(".mp4") or ".mp4?" in low:
                    down_url = _safe_url(durl)
                    diag.append("[%s] 原始文件: %s（第%d/%d 条）"
                                % (name, dname, didx + 1, len(deps)))

        if m3u8 or down_url:
            cands.append({"source": name, "ep": ep_name, "total": len(eps),
                          "url": m3u8, "down": down_url})

    if not cands:
        return None

    if opts.get("prefer_original", True):
        ordered = ([c for c in cands if c["down"]]
                   or [c for c in cands if c["url"]] or cands)
    else:
        ordered = ([c for c in cands if c["url"]]
                   or [c for c in cands if c["down"]] or cands)
    pick = ordered[0]

    if opts.get("prefer_original", True) and pick["down"]:
        diag.append("选源：%s / %s（原始 mp4）" % (pick["source"], pick["ep"]))
        return {"ok": True, "url": "", "down": pick["down"], "source": pick["source"],
                "ep": pick["ep"], "total": pick.get("total"), "from": "down",
                "diag": list(diag)}
    if pick["url"]:
        diag.append("选源：%s / %s（m3u8）" % (pick["source"], pick["ep"]))
        return {"ok": True, "url": pick["url"], "down": "", "source": pick["source"],
                "ep": pick["ep"], "total": pick.get("total"), "from": "m3u8",
                "diag": list(diag)}
    diag.append("选源：%s / %s（原始 mp4）" % (pick["source"], pick["ep"]))
    return {"ok": True, "url": "", "down": pick["down"], "source": pick["source"],
            "ep": pick["ep"], "total": pick.get("total"), "from": "down",
            "diag": list(diag)}
def _agg_search_parallel(sources, keyword, opts, target_norm, ep_num, ep_label, deadline):
    """
    并发查询 + 早退：谁能出片就用谁，不等最慢的那个站。
    实测 6 站里最慢的常拖 4~5 秒，而第一个可用的往往 1 秒内就回来了。
    """
    q = queue.Queue()
    got = []

    def run(s):
        q.put(_agg_search_one(s, keyword, opts))

    # 无广告站（带 vod_down_url）排在前面先发，早退时先命中它
    ordered = sorted(sources, key=lambda s: 0 if s.get("down_capable") else 1)
    for s in ordered:
        threading.Thread(target=run, args=(s,), daemon=True).start()

    prefer_original = opts.get("prefer_original", True)
    end = time.time() + max(2.0, float(deadline))
    while len(got) < len(sources):
        remain = end - time.time()
        if remain <= 0:
            break
        try:
            got.append(q.get(timeout=min(remain, 1.0)))
        except queue.Empty:
            continue
        sel = _select_from_items(got, target_norm, ep_num, ep_label, opts, [])
        if sel and (sel.get("down") if prefer_original else sel.get("url")):
            break
    return got


def aggregate_lookup(season_title: str, ep_num: int | None, ep_label: str,
                     opts: dict) -> dict:
    """
    并发在所有采集站里找「同剧名 + 同集号」的资源。
    返回 {'ok': True, 'url': m3u8, 'down': 原始 mp4, 'source': 站名, 'ep': 集名, 'diag': [...]}

    vod_down_url 是采集站保存的**原始上传文件**（mp4），没有切片插播广告；
    有它就优先给播放器，省得在 m3u8 里被塞广告段。

    省时三板斧：
      1. 整季结构缓存（10 分钟）——同剧切下一集 0 次网络请求；
      2. 并发查询 + 早退——第一个能出片的站回来就收工；
      3. 缓存里没有该集时才回查网络。
    """
    target_norm = _norm_title(season_title)
    if not target_norm:
        return {"ok": False, "diag": ["剧名为空，跳过聚合兜底"]}

    diag = []
    sel_key = "%s#%s#po=%s" % (
        target_norm, ep_num if ep_num is not None else ep_label,
        bool(opts.get("prefer_original", True)))
    sel_hit = _cache_get(_SEL_CACHE, sel_key, AGG_TTL)
    if sel_hit:
        out = dict(sel_hit)
        out["diag"] = ["选中结果缓存命中（0 次网络请求）"] + list(sel_hit.get("diag") or [])
        return out

    cached = _cache_get(_AGG_CACHE, target_norm, AGG_TTL)
    if cached:
        diag.append("聚合缓存命中（%d 站整季结构，0 次网络请求）" % len(cached))
        sel = _select_from_items(cached, target_norm, ep_num, ep_label, opts, diag)
        if sel:
            sel["diag"] = diag
            _cache_put(_SEL_CACHE, sel_key, dict(sel))
            return sel
        diag.append("缓存里没有第%s集，改查网络" % ep_num)

    sources = opts.get("aggregate_sources") or DEFAULT_AGG_SOURCES
    # 搜索只给 2.5s：慢站等不起，反正后面还有缓存与兜底
    deadline = min(1.8, float(opts.get("timeout", 12)))
    results = _agg_search_parallel(sources, season_title, opts, target_norm,
                                   ep_num, ep_label, deadline)
    if results:
        _cache_put(_AGG_CACHE, target_norm, results, limit=32)
    sel = _select_from_items(results, target_norm, ep_num, ep_label, opts, diag)
    if sel:
        sel["diag"] = diag
        _cache_put(_SEL_CACHE, sel_key, dict(sel))
        return sel
    return {"ok": False, "diag": diag}
# ----------------------------------------------------------------------------
# 总入口
# ----------------------------------------------------------------------------
def resolve(target: str, opts: dict | None = None) -> dict:
    """
    返回结构：
      ok          是否成功
      mode        'durl' | 'dash' | 'aggregate'
      play_url    首个播放地址（mp4 或 m3u8）
      segments    mp4 分段列表（durl 多段时逐段播）
      dash        音视频分离信息（mode='dash' 时有）
      is_preview  是否只有试看
      need_vip    是否会员集
      title/ep_label/quality/duration/cover
      headers     播放时必须带的头（通常就是 Referer）
      diag        诊断行
    """
    opts = opts or load_config_once()
    diag = []
    out = {
        "ok": False, "mode": "", "play_url": "", "segments": [], "dash": {},
        "is_preview": False, "need_vip": False, "title": "", "season_title": "",
        "ep_label": "", "quality": "", "duration": 0.0, "cover": "",
        "headers": {"Referer": BILI_REFERER} if opts.get("send_referer", True) else {},
        "direct_capable": False,
        "diag": diag,
    }

    try:
        meta = describe(target, opts)
    except Exception as e:  # noqa: BLE001
        diag.append("元数据失败：%s: %s" % (type(e).__name__, e))
        out["diag"] = diag
        return out

    out.update({
        "title": meta["title"], "season_title": meta["season_title"],
        "ep_label": meta["ep_label"], "duration": meta["duration"],
        "cover": meta["cover"],
    })
    need_vip = "会员" in (meta.get("badge") or "")
    out["need_vip"] = need_vip
    diag.append("元数据：%s｜%s｜%.0fs%s" % (
        meta["season_title"], meta["ep_label"], meta["duration"],
        "｜会员" if need_vip else ""))

    # 会员集 + 没有大会员 Cookie：官方必然只给 180 秒试看，这一趟请求直接省掉
    fast_skip = (need_vip and not (opts.get("sessdata") or "").strip()
                 and opts.get("aggregate_fallback", True))
    if fast_skip:
        diag.append("会员集且无 Cookie，跳过官方取流，直接找无广告站")

    # ---- 1) 官方取流：先 dash（能覆盖 4K/HDR），prefer=durl 时补一次 durl ----
    res = None
    if not fast_skip:
        try:
            res = fetch_playurl(meta, opts, fnval=4048)
            diag.append("playurl(4048) ok：quality=%s is_preview=%s" % (
                res.get("quality"), res.get("is_preview")))
        except Exception as e:  # noqa: BLE001
            diag.append("playurl(4048) 失败：%s" % type(e).__name__)

    if res and res.get("is_preview"):
        out["is_preview"] = True

    if res and (opts.get("prefer") == "durl" or not (res.get("dash") or {}).get("video")):
        try:
            res2 = fetch_playurl(meta, opts, fnval=0)
            if _durl_segments(res2):
                res = res2
                diag.append("换成 durl 管线：%d 段" % len(_durl_segments(res2)))
        except Exception as e:  # noqa: BLE001
            diag.append("durl 请求失败：%s" % type(e).__name__)

    if res:
        out["quality"] = _qn_label(res)
        segs = _durl_segments(res)
        if segs:
            out["mode"] = "durl"
            out["segments"] = segs
            out["play_url"] = segs[0]["url"]
            total = sum(s.get("length") or 0 for s in segs)
            diag.append("durl：%d 段，合计 %.0fs，%s" % (len(segs), total, out["quality"]))
        else:
            dash = _pick_dash(res.get("dash") or {})
            if dash.get("video"):
                out["mode"] = "dash"
                out["dash"] = dash
                out["play_url"] = dash["video"]
                diag.append("dash：%sx%s %s（音视频分离）" % (
                    dash.get("width"), dash.get("height"), dash.get("codecs")))

    # ---- 2) 官方拿不到整集（试看 / 会员墙 / 无流）→ 聚合兜底 ----
    official_ok = bool(out["play_url"]) and not out["is_preview"]
    if not official_ok and opts.get("aggregate_fallback", True):
        if out["is_preview"]:
            diag.append("官方只给试看（未配置大会员 Cookie），转聚合兜底")
        elif need_vip:
            diag.append("会员集无 Cookie，转聚合兜底")
        agg_opts = dict(opts)
        agg = aggregate_lookup(meta["season_title"], meta.get("ep_number"),
                              meta["ep_label"], agg_opts)
        diag.extend(agg.get("diag") or [])
        if agg.get("ok"):
            # 选择器已经按「无广告」筛过：它给 down 就用 mp4，给 m3u8 就用 m3u8
            from_down = agg.get("from")
            use_original = bool(agg.get("down")) and (
                from_down == "down" if from_down
                else opts.get("prefer_original", True))
            if use_original:
                down = agg["down"]
                out.update({
                    "ok": True, "mode": "original", "play_url": down,
                    # 与 durl 保持同构：列表元素都是 {url, length, size, order}
                    "segments": [{"url": down, "backup": [], "length": 0,
                                  "size": 0, "order": 1}],
                    "dash": {}, "quality": "原始文件",
                    "source": agg.get("source"), "ep_label": agg.get("ep"),
                    "is_preview": False,
                    # 这类 PCDN 直链实测不带 Referer 也返回 206，浏览器可以直连
                    "direct_capable": True,
                })
                diag.append("原片直取：%s / %s" % (agg.get("source"), agg.get("ep")))
            else:
                out.update({
                    "ok": True, "mode": "aggregate", "play_url": agg["url"],
                    "segments": [], "dash": {}, "quality": "聚合源",
                    "source": agg.get("source"), "ep_label": agg.get("ep"),
                    "is_preview": False,
                })
                diag.append("聚合命中：%s / %s" % (agg.get("source"), agg.get("ep")))
            out["ad_free"] = bool(agg.get("ad_free"))
            out["source_duration"] = agg.get("duration")
            out["duration_delta"] = agg.get("delta")
            out["diag"] = diag
            return out

    if fast_skip and not out["play_url"]:
        # 无广告站也没命中：回退官方 180 秒试看，至少能播一点
        try:
            res = fetch_playurl(meta, opts, fnval=0)
            segs = _durl_segments(res)
            if segs:
                out.update({
                    "mode": "durl", "segments": segs, "play_url": segs[0]["url"],
                    "is_preview": bool(res.get("is_preview")),
                    "quality": _qn_label(res),
                })
                diag.append("聚合未命中，回退官方试看片段")
        except Exception as e:  # noqa: BLE001
            diag.append("试看回退失败：%s" % type(e).__name__)

    if official_ok:
        out["ok"] = True
    elif out["play_url"] and out["is_preview"]:
        # 兜底失败但至少有试看：仍然给播，标明 preview
        out["ok"] = True
        diag.append("兜底失败，降级为 180 秒试看片段")

    out["diag"] = diag
    return out


if __name__ == "__main__":  # 手工调试：python bilibili_api.py <url>
    import pprint
    arg = sys.argv[1] if len(sys.argv) > 1 else \
        "https://www.bilibili.com/bangumi/play/ep3854826"
    pprint.pprint(resolve(arg))
