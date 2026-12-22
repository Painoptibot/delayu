"""Reverse proxy helpers for Odysseus (M87)."""
from __future__ import annotations

from urllib.parse import urljoin

import httpx
from django.http import HttpResponse

from delayu.models_odysseus import OdysseusSettings

HOP_BY_HOP = {
    "connection",
    "keep-alive",
    "proxy-authenticate",
    "proxy-authorization",
    "te",
    "trailers",
    "transfer-encoding",
    "upgrade",
    "content-encoding",
    "content-length",
}

# Odysseus sends X-Frame-Options: DENY + CSP frame-ancestors 'none'.
# Drop them so Delayu shell/iframe can embed the proxied UI.
STRIP_RESPONSE_HEADERS = HOP_BY_HOP | {
    "content-type",
    "x-frame-options",
    "content-security-policy",
}

# The browser already talks to Delayu. Forwarding these headers makes the
# loopback workspace treat that visit as an external proxy and mark the
# session cookie Secure, so the HTTP shell cannot keep the login.
FORWARDED_CLIENT_HEADERS = {
    "cf-connecting-ip",
    "cf-ray",
    "cf-visitor",
    "forwarded",
    "x-forwarded-for",
    "x-forwarded-host",
    "x-forwarded-proto",
    "x-real-ip",
}

PROXY_MOUNT = "/ai/odysseus/proxy"


def mount_location(location: str, upstream_base: str) -> str:
    """Keep Odysseus redirects inside the Delayu shell."""
    target = location or ""
    base = (upstream_base or "").rstrip("/")
    if base and target.startswith(base):
        target = target[len(base):] or "/"
    if target.startswith("/") and target != PROXY_MOUNT and not target.startswith(PROXY_MOUNT + "/"):
        return PROXY_MOUNT + target
    return location


def path_allowed(cfg: OdysseusSettings, path: str) -> bool:
    normalized = "/" + (path or "").lstrip("/")
    if normalized != "/" and normalized.endswith("/"):
        normalized = normalized.rstrip("/") or "/"
    prefixes = cfg.get_allowed_path_prefixes()
    for prefix in prefixes:
        p = prefix if prefix.startswith("/") else f"/{prefix}"
        if p == "/":
            return True
        p_clean = p.rstrip("/") or "/"
        if normalized == p_clean or normalized.startswith(p_clean + "/"):
            return True
        if p.endswith("/") and normalized.startswith(p):
            return True
    return False


def build_upstream_url(cfg: OdysseusSettings, path: str, query: str = "") -> str:
    base = cfg.base_url.rstrip("/") + "/"
    rel = (path or "").lstrip("/")
    url = urljoin(base, rel)
    if query:
        url = f"{url}?{query}"
    return url


def proxy_request(request, *, cfg: OdysseusSettings, path: str):
    if not path_allowed(cfg, path):
        raise PermissionError("path not allowlisted")

    upstream = build_upstream_url(cfg, path, request.META.get("QUERY_STRING", ""))
    headers = {}
    for key, value in request.headers.items():
        lk = key.lower()
        if lk in HOP_BY_HOP or lk in FORWARDED_CLIENT_HEADERS or lk == "host":
            continue
        headers[key] = value
    if cfg.auth_mode == OdysseusSettings.AuthMode.HEADER_BRIDGE:
        headers["X-Delayu-User"] = request.user.get_username()
        headers["X-Delayu-Subsystem"] = str(cfg.subsystem_id)
    if cfg.auth_mode == OdysseusSettings.AuthMode.SHARED_SECRET and cfg.shared_secret:
        headers["X-Delayu-Secret"] = cfg.shared_secret

    method = request.method.upper()
    body = request.body if method in {"POST", "PUT", "PATCH"} else None
    timeout = cfg.timeout_s or 30

    with httpx.Client(timeout=timeout, follow_redirects=False) as client:
        upstream_resp = client.request(method, upstream, headers=headers, content=body)

    excluded = {h.lower() for h in STRIP_RESPONSE_HEADERS}
    response_headers = {
        k: v for k, v in upstream_resp.headers.items() if k.lower() not in excluded
    }
    location = response_headers.get("location")
    if location:
        response_headers["location"] = mount_location(location, cfg.base_url)
    content_type = upstream_resp.headers.get("content-type", "application/octet-stream")
    return HttpResponse(
        upstream_resp.content,
        status=upstream_resp.status_code,
        content_type=content_type,
        headers=response_headers,
    )
