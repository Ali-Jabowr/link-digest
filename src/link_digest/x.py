"""Read X articles, text posts and Threads through the public FxTwitter API."""

import dataclasses
import http.client
import json
import logging
import re
import urllib.error
import urllib.request
from typing import Any
from urllib.parse import urlsplit

from link_digest.citations import Segment
from link_digest.pipeline import Source
from link_digest.video import fetch_video

log = logging.getLogger(__name__)

_API = "https://api.fxtwitter.com/i/status/"
_THREAD_API = "https://api.fxtwitter.com/2/thread/"
_NO_THREAD = "Only this post was read: its Thread could not be looked up."
_TIMEOUT_SECONDS = 30
_MAX_WRAPPER = 280  # characters, counting a link as X does, by its t.co form
_SITES = ("x.com", "twitter.com")
_HOSTS = {f"{prefix}{site}" for prefix in ("", "www.", "mobile.") for site in _SITES}
_STATUS_PATH = re.compile(r"/(?:\w+|i/web)/status/([0-9]+)(?:/.*)?")


def status_id(url: str) -> str | None:
    """Return the post id of an X status URL, or None for any other URL."""
    try:
        parts = urlsplit(url)
    except ValueError:
        return None
    if parts.scheme not in ("http", "https") or parts.hostname not in _HOSTS:
        return None
    match = _STATUS_PATH.fullmatch(parts.path)
    return match[1] if match else None


def _paragraphs(texts: list[str]) -> list[Segment]:
    return [
        Segment(number, text.strip())
        for number, text in enumerate((t for t in texts if t.strip()), start=1)
    ]


def source_from_status(url: str, payload: dict[str, Any]) -> Source | None:
    """Turn a FxTwitter response into a text Source, or None for a video post."""
    tweet = payload.get("tweet")
    if payload.get("code") != 200 or not tweet:
        raise ValueError(
            f"FxTwitter returned code {payload.get('code')}: {payload.get('message')}"
        )
    article = tweet.get("article")
    if article:
        blocks = article["content"]["blocks"]
        texts = [b["text"] for b in blocks if b["type"] != "atomic"]
        return Source(url, "article", article.get("title") or "", _paragraphs(texts))
    if (tweet.get("media") or {}).get("videos"):
        return None
    text = tweet.get("text") or ""
    if not text.strip():
        raise ValueError(
            f"FxTwitter returned code {payload['code']} "
            f"with no text: {payload.get('message')}"
        )
    return Source(url, "article", "", _paragraphs(_split(text)))


def _split(text: str) -> list[str]:
    return re.split(r"\n\s*\n", text)


def _author_posts(payload: dict[str, Any]) -> list[dict[str, Any]]:
    author = payload["status"]["author"]["screen_name"]
    return [p for p in payload["thread"] if p["author"]["screen_name"] == author]


def _thread_texts(posts: list[dict[str, Any]]) -> list[str]:
    """Return the paragraphs of a Thread's posts, in order."""
    texts: list[str] = []
    for post in posts:
        texts += _split(post["text"])
        quote = post.get("quote")
        if quote:
            words = " ".join(quote["text"].split())
            quoted = quote["author"]["screen_name"]
            texts.append(f"Quoted post by @{quoted}: {words}")
    return texts


def _read_json(api_url: str, post_id: str) -> dict[str, Any]:
    request = urllib.request.Request(  # noqa: S310 - constant https base, digits-only id
        api_url, headers={"User-Agent": "link-digest"}
    )
    try:
        with urllib.request.urlopen(request, timeout=_TIMEOUT_SECONDS) as response:  # noqa: S310 - same constant https URL
            payload: dict[str, Any] = json.load(response)
    except (OSError, json.JSONDecodeError, http.client.HTTPException) as err:
        raise RuntimeError(f"could not read X post {post_id}: {err}") from err
    return payload


def _fetch_single_post(url: str, post_id: str) -> Source:
    payload = _read_json(_API + post_id, post_id)
    return source_from_status(url, payload) or fetch_video(url)


def _links(posts: list[dict[str, Any]]) -> tuple[str, ...]:
    """Return the real URLs the posts link to, without duplicates or quoted posts."""
    links: dict[str, None] = {}  # a dict keeps insertion order
    for post in posts:
        quoted_id = (post.get("quote") or {}).get("id")
        for facet in (post.get("raw_text") or {}).get("facets") or []:
            if facet["type"] != "url":
                continue
            link = facet["replacement"]
            if quoted_id is None or status_id(link) != quoted_id:
                links[link] = None
    return tuple(links)


def _is_wrapper(posts: list[dict[str, Any]], links: tuple[str, ...]) -> bool:
    if len(posts) != 1 or len(links) != 1:
        return False
    return len(posts[0]["raw_text"]["text"]) <= _MAX_WRAPPER


def _follow(link: str, post_text: str) -> Source:
    # Imported here because cli imports this module.
    from link_digest.cli import choose_fetch

    # One hop only: a linked X post is read without following its own Link.
    page = (
        _read_post(link, follow=False) if status_id(link) else choose_fetch(link)(link)
    )
    return dataclasses.replace(
        page,
        post_text=f"{post_text}\n\n{page.post_text}".strip(),
        note=f"The post only points to {link}, so that was read. {page.note}".strip(),
    )


def fetch_x(url: str) -> Source:
    return _read_post(url, follow=True)


def _read_post(url: str, follow: bool) -> Source:
    post_id = status_id(url)
    if post_id is None:
        raise ValueError(f"not an X post URL: {url}")
    # /2/thread looks undocumented, so any surprise in it falls back to the post.
    try:
        payload = _read_json(_THREAD_API + post_id, post_id)
        status = payload["status"]
        posts = _author_posts(payload)
        texts = _thread_texts(posts)
        paragraphs = _paragraphs(texts)
        links = _links(posts)
        if not paragraphs:
            raise ValueError("the Thread has no text")
    except (RuntimeError, ValueError, KeyError, TypeError) as err:
        log.warning("could not read the Thread of X post %s: %r", post_id, err)
        source = _fetch_single_post(url, post_id)
        return dataclasses.replace(source, note=_NO_THREAD)
    if status.get("article"):
        return _fetch_single_post(url, post_id)
    if (status.get("media") or {}).get("videos"):
        thread_text = "\n\n".join(text.strip() for text in texts)
        return dataclasses.replace(fetch_video(url), post_text=thread_text, links=links)
    if follow and _is_wrapper(posts, links):
        return _follow(links[0], texts[0].strip())
    return Source(url, "article", "", paragraphs, links=links)
