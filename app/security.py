from urllib.parse import urlsplit


SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "strict-origin-when-cross-origin",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
}


def apply_security_headers(response):
    """Apply a conservative baseline to HTML and API responses."""
    for name, value in SECURITY_HEADERS.items():
        response.headers[name] = value
    return response


def is_same_origin_request(origin: str | None, referer: str | None, host: str | None) -> bool:
    """Validate browser Origin/Referer against the request Host for unsafe methods."""
    candidate = origin or referer
    if not candidate or not host:
        return False
    try:
        parsed = urlsplit(candidate)
        return parsed.scheme in {"http", "https"} and parsed.netloc.lower() == host.lower()
    except ValueError:
        return False
