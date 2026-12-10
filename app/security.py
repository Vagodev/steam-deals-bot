from urllib.parse import urlsplit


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
