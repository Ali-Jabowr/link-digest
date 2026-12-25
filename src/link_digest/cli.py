"""Command line entry point."""

import argparse
import sys
from collections.abc import Callable
from datetime import date
from pathlib import Path
from urllib.parse import urlsplit

from link_digest.article import fetch_article
from link_digest.pipeline import DigestError, Source, digest
from link_digest.summarize import summarize
from link_digest.video import fetch_file, fetch_video
from link_digest.x import fetch_x, status_id

_DEFAULT_NOTES = Path("~/Documents/Obsidian Vaults/Second Brain/Link Digests")
_DEFAULT_HTML = Path("~/.local/share/link-digest/reports")

# Their pages hold a player, not an article.
_VIDEO_HOSTS = (
    "youtube.com",
    "youtu.be",
    "vimeo.com",
    "tiktok.com",
    "twitch.tv",
    "dailymotion.com",
)


def choose_fetch(target: str) -> Callable[[str], Source]:
    path = Path(target)
    if path.is_file():
        return lambda _target: fetch_file(path)
    if status_id(target):
        return fetch_x
    if _is_video_host(target):
        return fetch_video
    return _fetch_page


def _is_video_host(url: str) -> bool:
    host = urlsplit(url).hostname or ""
    return any(host == site or host.endswith(f".{site}") for site in _VIDEO_HOSTS)


def _fetch_page(url: str) -> Source:
    """Read a page as an article, or as a video if it has no article."""
    try:
        return fetch_article(url)
    except RuntimeError as article_err:
        try:
            return fetch_video(url)
        except (RuntimeError, OSError) as video_err:
            raise RuntimeError(
                f"{video_err}; as an article: {article_err}"
            ) from video_err


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="link-digest")
    parser.add_argument(
        "target", help="an article, video or X post URL, or an existing local file"
    )
    parser.add_argument("--notes-dir", type=Path, default=_DEFAULT_NOTES)
    parser.add_argument("--html-dir", type=Path, default=_DEFAULT_HTML)
    args = parser.parse_args(argv)

    try:
        result = digest(
            args.target,
            choose_fetch(args.target),
            summarize,
            args.notes_dir.expanduser(),
            args.html_dir.expanduser(),
            date.today(),
        )
    except DigestError as err:
        print(err, file=sys.stderr)
        return 1

    print(f"report: {result.markdown_path}")
    print(f"html: {result.html_path}")
    print(f"citations: {result.citations}, unverified: {result.unverified}")
    return 0
