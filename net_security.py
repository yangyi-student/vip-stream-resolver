# -*- coding: utf-8 -*-
# Copyright (c) 2026 yangyi-student
# SPDX-License-Identifier: MIT
"""Network boundaries for the local player. Standard library only."""
import ipaddress
import re
import socket
import ssl
import time
import urllib.parse
import urllib.request

LOOPBACK_HOSTS = frozenset(("127.0.0.1", "localhost"))
RESERVED_SUFFIXES = (".localhost", ".test", ".invalid", ".local", ".internal", ".example", ".home.arpa")
RESERVED_DOMAINS = frozenset(("example", "test", "invalid", "local", "internal", "home.arpa"))
MAX_REDIRECTS = 5
_CONTROL_CHARS = re.compile(r"[\x00-\x20\x7f]")
_HOST_HEADER = re.compile(r"(?i)(?:127\.0\.0\.1|localhost):([0-9]{1,5})")
_URL_IN_TEXT = re.compile(r"https?://[^\s<>\"']+")


class SecurityError(ValueError):
    """An outbound URL or local HTTP request failed a security check."""


def create_ssl_context():
    """Use the platform trust store, hostname checks and certificate validation."""
    return ssl.create_default_context()


def _parsed_http_url(url):
    value = (url or "").strip()
    if not value or len(value) > 8192 or _CONTROL_CHARS.search(value):
        raise SecurityError("URL 为空、过长或含有控制字符")
    try:
        parsed = urllib.parse.urlsplit(value)
        port = parsed.port
    except ValueError as exc:
        raise SecurityError("URL 格式或端口无效") from exc
    if parsed.scheme.lower() not in ("http", "https"):
        raise SecurityError("仅支持 HTTP/HTTPS URL")
    if parsed.fragment and "#" in value:
        raise SecurityError("URL 包含片段标识")
    if not parsed.hostname or parsed.username is not None or parsed.password is not None:
        raise SecurityError("URL 主机缺失或含有用户信息")
    if port is not None and not 1 <= port <= 65535:
        raise SecurityError("URL 端口无效")
    return value, parsed, parsed.hostname, port or (443 if parsed.scheme.lower() == "https" else 80)


def validate_remote_url(url, resolve=True):
    """Require a public HTTP(S) address, including after DNS resolution.

    Every redirect is checked again by SafeRedirectHandler. The check is repeated
    for every connection so cached manifests cannot bypass URL validation.
    """
    value, parsed, host, port = _parsed_http_url(url)
    if "%" in host:
        raise SecurityError("不支持带区域标识的目标地址")
    try:
        ascii_host = host.encode("idna").decode("ascii").rstrip(".")
        address = ipaddress.ip_address(ascii_host)
    except ValueError:
        address = None
    except UnicodeError as exc:
        raise SecurityError("URL 主机名无效") from exc
    if address is not None:
        if not address.is_global or address.is_multicast:
            raise SecurityError("目标地址不是单播公网地址")
        return value
    lower_host = ascii_host.lower()
    if (not ascii_host or len(ascii_host) > 253 or lower_host == "localhost"
            or lower_host in RESERVED_DOMAINS or lower_host.endswith(RESERVED_SUFFIXES)):
        raise SecurityError("URL 主机名为回环、保留或本地名称")
    if not all(re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label) for label in ascii_host.lower().split(".")):
        raise SecurityError("URL 主机名包含无效标签")
    if resolve:
        try:
            answers = socket.getaddrinfo(ascii_host, port, type=socket.SOCK_STREAM)
        except OSError as exc:
            raise SecurityError("目标主机解析失败") from exc
        if not answers:
            raise SecurityError("目标主机没有可用地址")
        for answer in answers:
            try:
                resolved = ipaddress.ip_address(answer[4][0])
            except ValueError as exc:
                raise SecurityError("目标主机返回了无效地址") from exc
            if not resolved.is_global or resolved.is_multicast:
                raise SecurityError("目标主机解析到非公网或组播地址")
    return value


class SafeRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Apply the same protocol, credential and address checks to redirects."""

    max_redirections = MAX_REDIRECTS
    max_repeats = MAX_REDIRECTS

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        validate_remote_url(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def open_remote(request, timeout=30):
    """Open an HTTP(S) request with TLS verification and guarded redirects."""
    validate_remote_url(request.full_url)
    opener = urllib.request.build_opener(
        SafeRedirectHandler(),
        urllib.request.HTTPSHandler(context=create_ssl_context()),
    )
    return opener.open(request, timeout=timeout)


def read_limited(response, limit, chunk_size=65536):
    """Read at most limit bytes; reject oversized upstream responses."""
    if limit < 1:
        raise ValueError("读取上限必须大于零")
    chunks = []
    size = 0
    while True:
        chunk = response.read(min(chunk_size, max(1, limit + 1 - size)))
        if not chunk:
            return b"".join(chunks)
        chunks.append(chunk)
        size += len(chunk)
        if size > limit:
            raise ValueError("上游响应超过大小限制")


def read_with_deadline(response, limit, stall=6.0):
    """Read a bounded response and abort when no bytes arrive within stall."""
    if limit < 1:
        raise ValueError("读取上限必须大于零")
    chunks = []
    size = 0
    deadline = time.monotonic() + stall
    while True:
        if time.monotonic() > deadline:
            raise TimeoutError("upstream read stalled")
        chunk = response.read(min(65536, max(1, limit + 1 - size)))
        if not chunk:
            return b"".join(chunks)
        chunks.append(chunk)
        size += len(chunk)
        if size > limit:
            raise ValueError("分片超过大小限制")
        deadline = time.monotonic() + stall


def valid_local_host(header, port):
    """Reject DNS-rebinding Host values; only the explicit listener is valid."""
    match = _HOST_HEADER.fullmatch((header or "").strip())
    return bool(match and int(match.group(1)) == int(port))


def valid_local_origin(origin, port):
    """Accept only this player's exact HTTP origin; absent Origin is handled by caller."""
    if not origin:
        return True
    try:
        value, parsed, host, origin_port = _parsed_http_url(origin)
    except SecurityError:
        return False
    return (parsed.scheme == "http" and host.lower() in LOOPBACK_HOSTS
            and origin_port == int(port) and parsed.path in ("", "/")
            and not parsed.query and not parsed.fragment)


def redact_text(value):
    """Remove URL query strings before displaying or persisting diagnostic text."""
    def replace(match):
        raw = match.group(0)
        suffix = ""
        while raw and raw[-1] in ".,;)]}，。；":
            suffix = raw[-1] + suffix
            raw = raw[:-1]
        try:
            parsed = urllib.parse.urlsplit(raw)
            return urllib.parse.urlunsplit((parsed.scheme, parsed.netloc, parsed.path, "", "")) + suffix
        except ValueError:
            return "[URL]" + suffix
    return _URL_IN_TEXT.sub(replace, str(value))
