from urllib.parse import urljoin

import httpx

from backend.sources.allowlist import Source, is_allowed

MAX_BYTES = 20_000_000


class NotAllowed(Exception):
    pass


def fetch(source: Source) -> bytes:
    """GET one allowlisted page. Every redirect hop must be allowlisted too."""
    url = source.url
    with httpx.Client(timeout=30, headers={"User-Agent": "groww-loop-fetcher/0.1"}) as client:
        for _ in range(5):
            if not is_allowed(url):
                raise NotAllowed(url)
            response = client.get(url, follow_redirects=False)
            if response.is_redirect:
                url = urljoin(url, response.headers["location"])
                continue
            response.raise_for_status()
            if len(response.content) > MAX_BYTES:
                raise NotAllowed(f"{url} is larger than {MAX_BYTES} bytes")
            return response.content
    raise NotAllowed(f"too many redirects from {source.url}")
