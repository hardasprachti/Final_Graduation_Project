import time
from urllib.parse import urljoin

import httpx

from backend.sources.allowlist import Source, is_allowed

MAX_BYTES = 20_000_000
ATTEMPTS = 3


class NotAllowed(Exception):
    pass


def _get(client: httpx.Client, url: str) -> httpx.Response:
    """One GET, tried again when the connection drops. A page that answered, even with an error, is not."""
    for attempt in range(ATTEMPTS):
        try:
            return client.get(url, follow_redirects=False)
        except httpx.TransportError:
            if attempt == ATTEMPTS - 1:
                raise
            time.sleep(2 * (attempt + 1))
    raise AssertionError("unreachable")  # pragma: no cover


def fetch(source: Source) -> bytes:
    """GET one allowlisted page. Every redirect hop must be allowlisted too."""
    url = source.url
    with httpx.Client(timeout=30, headers={"User-Agent": "groww-loop-fetcher/0.1"}) as client:
        for _ in range(5):
            if not is_allowed(url):
                raise NotAllowed(url)
            response = _get(client, url)
            if response.is_redirect:
                url = urljoin(url, response.headers["location"])
                continue
            response.raise_for_status()
            if len(response.content) > MAX_BYTES:
                raise NotAllowed(f"{url} is larger than {MAX_BYTES} bytes")
            return response.content
    raise NotAllowed(f"too many redirects from {source.url}")
