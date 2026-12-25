"""Read an article from any web page."""

import http.client
import urllib.request

import trafilatura

from link_digest.citations import Segment
from link_digest.pipeline import Source

_TIMEOUT_SECONDS = 30
_MAX_BYTES = 10_000_000
_MIN_CHARS = 500  # less text than this is a teaser, a caption or a script-only page
_HTML_TYPES = ("text/html", "application/xhtml+xml")


def fetch_article(url: str) -> Source:
    """Return the page's article. Raise RuntimeError if it has none to read."""
    document = trafilatura.bare_extraction(
        _read_page(url), url=url, include_comments=False, with_metadata=True
    )
    text = (getattr(document, "text", None) or "").strip()
    if len(text) < _MIN_CHARS:
        raise RuntimeError(
            f"no article text found at {url}: it may be paywalled or need JavaScript"
        )
    paragraphs = [line.strip() for line in text.splitlines() if line.strip()]
    segments = [Segment(number, p) for number, p in enumerate(paragraphs, start=1)]
    return Source(url, "article", getattr(document, "title", None) or "", segments)


def _read_page(url: str) -> bytes:
    if not url.startswith(("http://", "https://")):
        raise RuntimeError(f"not a web page: {url}")
    request = urllib.request.Request(  # noqa: S310 - http(s) only, checked above
        url, headers={"User-Agent": "Mozilla/5.0 (compatible; link-digest)"}
    )
    try:
        with urllib.request.urlopen(request, timeout=_TIMEOUT_SECONDS) as response:  # noqa: S310 - same checked URL
            content_type = response.headers.get_content_type()
            if content_type not in _HTML_TYPES:
                raise RuntimeError(f"{url} is {content_type}, not a web page")
            page: bytes = response.read(_MAX_BYTES)
    except (OSError, http.client.HTTPException, ValueError) as err:
        raise RuntimeError(f"could not read {url}: {err}") from err
    return page
