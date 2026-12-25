import io
import json
from collections.abc import Callable
from datetime import date
from pathlib import Path
from typing import Any

import pytest
from test_pipeline import REPORT
from test_pipeline import SOURCE as PIPELINE_SOURCE

from link_digest.citations import Segment
from link_digest.pipeline import (
    Digest,
    DigestError,
    Source,
    digest,
    digest_reusing_source,
)
from link_digest.x import fetch_x

URL = "https://x.com/author/status/1"
PAGE_URL = "https://news.example/story"
PAGE = Source(PAGE_URL, "article", "The story", [Segment(1, "The page itself.")])
TODAY = date(2026, 11, 5)


def _post(text: str, *links: str, **fields: Any) -> dict[str, Any]:
    """A post as FxTwitter returns it: real URLs in text, t.co ones in raw_text."""
    facets = [
        {"type": "url", "original": "https://t.co/sHDm57g3Kr", "replacement": link}
        for link in links
    ]
    return {
        "id": "1",
        "text": text,
        "raw_text": {"text": text, "facets": facets},
        "author": {"screen_name": "author"},
        **fields,
    }


def _thread(*posts: dict[str, Any]) -> dict[str, Any]:
    return {"code": 200, "status": posts[0], "thread": list(posts)}


def _serve(*responses: dict[str, Any]) -> Callable[..., io.BytesIO]:
    remaining = iter(responses)

    def urlopen(request: Any, timeout: float) -> io.BytesIO:
        return io.BytesIO(json.dumps(next(remaining)).encode())

    return urlopen


@pytest.fixture(autouse=True)
def page(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("link_digest.cli.fetch_article", lambda url: PAGE)


def _fetch(monkeypatch: pytest.MonkeyPatch, *responses: dict[str, Any]) -> Source:
    monkeypatch.setattr("link_digest.x.urllib.request.urlopen", _serve(*responses))
    return fetch_x(URL)


def test_a_short_post_with_one_link_is_read_from_the_linked_page(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = _fetch(monkeypatch, _thread(_post(f"Worth reading {PAGE_URL}", PAGE_URL)))

    assert source == Source(
        PAGE_URL,
        "article",
        "Worth reading https://news.example/story\n\nThe story",
        [Segment(1, "The page itself.")],
        note="The post only points to https://news.example/story, so that was read.",
    )


def test_following_stops_after_one_hop(monkeypatch: pytest.MonkeyPatch) -> None:
    second = "https://x.com/other/status/2"
    source = _fetch(
        monkeypatch,
        _thread(_post(f"See {second}", second)),
        _thread(_post(f"And see {PAGE_URL}", PAGE_URL)),
    )

    assert source.segments == [Segment(1, "And see https://news.example/story")]
    assert source.links == ("https://news.example/story",)


@pytest.mark.parametrize(
    ("text", "links"),
    [
        pytest.param("a" * 281, (PAGE_URL,), id="over_280_characters"),
        pytest.param(
            "Two pages", (PAGE_URL, "https://b.example/2"), id="more_than_one_link"
        ),
    ],
)
def test_other_posts_are_read_themselves_and_keep_their_links(
    monkeypatch: pytest.MonkeyPatch, text: str, links: tuple[str, ...]
) -> None:
    source = _fetch(monkeypatch, _thread(_post(text, *links)))

    assert source.segments == [Segment(1, text)]
    assert source.links == links


def test_a_thread_is_never_a_wrapper_post(monkeypatch: pytest.MonkeyPatch) -> None:
    source = _fetch(
        monkeypatch, _thread(_post("First", PAGE_URL), _post("Second", PAGE_URL))
    )

    assert source.segments == [Segment(1, "First"), Segment(2, "Second")]
    assert source.links == ("https://news.example/story",)


def test_a_quoted_post_is_not_counted_as_a_link(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    quoted = "https://x.com/other/status/2"
    quote = {"id": "2", "text": "Quoted.", "author": {"screen_name": "other"}}
    source = _fetch(monkeypatch, _thread(_post("I agree", quoted, quote=quote)))

    assert source.segments == [
        Segment(1, "I agree"),
        Segment(2, "Quoted post by @other: Quoted."),
    ]
    assert source.links == ()


def test_the_report_ends_with_the_links_of_the_post(tmp_path: Path) -> None:
    source = Source(
        PIPELINE_SOURCE.url,
        PIPELINE_SOURCE.kind,
        "",
        PIPELINE_SOURCE.segments,
        links=("https://a.example/1", "https://b.example/2"),
    )

    result = digest(
        URL, lambda url: source, lambda s: REPORT, tmp_path, tmp_path, TODAY
    )

    assert result.markdown_path.read_text("utf-8").endswith(
        "\n\n## Links in this post\n\n"
        "- [https://a.example/1](https://a.example/1)\n"
        "- [https://b.example/2](https://b.example/2)\n"
    )
    assert '<a href="https://b.example/2">' in result.html_path.read_text("utf-8")


def test_a_retry_keeps_the_note_and_the_links(tmp_path: Path) -> None:
    source = Source(
        PIPELINE_SOURCE.url,
        PIPELINE_SOURCE.kind,
        "",
        PIPELINE_SOURCE.segments,
        note="Only this post was read.",
        links=("https://a.example/1",),
    )

    def signed_out(_source: Source) -> str:
        raise RuntimeError("claude failed")

    def run(summarize: Callable[[Source], str]) -> Digest:
        return digest_reusing_source(
            URL,
            lambda url: source,
            summarize,
            tmp_path,
            tmp_path,
            tmp_path / "sources",
            TODAY,
        )

    with pytest.raises(DigestError):
        run(signed_out)
    result = run(lambda s: REPORT)

    assert result.summary.startswith("Only this post was read.\n\n")
    assert "https://a.example/1" in result.markdown_path.read_text("utf-8")
