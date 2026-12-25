import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from link_digest.citations import Segment
from link_digest.cli import choose_fetch
from link_digest.pipeline import Source
from link_digest.video import fetch_video

FIRST = (
    "The factory line stopped twice in March because the camera could not see the "
    "seal on the lid, and nobody noticed for almost forty minutes each time."
)
SECOND = (
    "The team moved the light to a low angle, which threw a shadow along every "
    "broken seal and made the fault visible without changing the camera at all."
)
THIRD = (
    "They then kept every rejected image for a month, sorted them by hand on "
    "Fridays, and used the sorted set to decide which faults deserved a rule."
)
FOURTH = (
    "The final lesson was to measure how long a stop lasts, because the number of "
    "stops alone hid the two that had cost the most."
)
ARTICLE = f"""<!DOCTYPE html>
<html><head><title>Light before lenses</title></head><body>
<nav><a href="/">Home</a> <a href="/about">About</a></nav>
<article><h1>Light before lenses</h1>
<p>{FIRST}</p><p>{SECOND}</p><p>{THIRD}</p><p>{FOURTH}</p></article>
<footer>Copyright 2026</footer>
</body></html>"""
TEASER = """<!DOCTYPE html>
<html><head><title>Members only</title></head><body>
<article><h1>Members only</h1><p>Subscribe to keep reading this story.</p></article>
</body></html>"""
VIDEO = Source("v", "video", "", [Segment(1, "spoken words")])


class PageServer(HTTPServer):
    """A real local HTTP server that sends one canned page."""

    def __init__(self) -> None:
        super().__init__(("127.0.0.1", 0), _Handler)
        self.status = 200
        self.content_type = "text/html; charset=utf-8"
        self.page = ""

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.server_port}/story"


class _Handler(BaseHTTPRequestHandler):
    server: PageServer

    def do_GET(self) -> None:
        body = self.server.page.encode()
        self.send_response(self.server.status)
        self.send_header("Content-Type", self.server.content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args: object) -> None:
        return None


@pytest.fixture
def server() -> Iterator[PageServer]:
    fake = PageServer()
    thread = threading.Thread(target=fake.serve_forever, daemon=True)
    thread.start()
    yield fake
    fake.shutdown()
    fake.server_close()
    thread.join()


@pytest.fixture
def video_works(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("link_digest.cli.fetch_video", lambda url: VIDEO)


@pytest.fixture
def no_video(monkeypatch: pytest.MonkeyPatch) -> None:
    def fail(url: str) -> Source:
        raise RuntimeError("yt-dlp failed: Unsupported URL")

    monkeypatch.setattr("link_digest.cli.fetch_video", fail)


@pytest.mark.usefixtures("video_works")
def test_an_article_is_read_as_numbered_paragraphs(server: PageServer) -> None:
    server.page = ARTICLE

    source = choose_fetch(server.url)(server.url)

    assert source == Source(
        server.url,
        "article",
        "Light before lenses",
        [
            Segment(1, "Light before lenses"),
            Segment(2, FIRST),
            Segment(3, SECOND),
            Segment(4, THIRD),
            Segment(5, FOURTH),
        ],
    )


@pytest.mark.usefixtures("video_works")
def test_a_page_with_too_little_text_is_read_as_a_video(server: PageServer) -> None:
    server.page = TEASER

    assert choose_fetch(server.url)(server.url) == VIDEO


@pytest.mark.usefixtures("video_works")
def test_a_link_that_is_not_a_page_is_read_as_a_video(server: PageServer) -> None:
    server.page = ARTICLE
    server.content_type = "video/mp4"

    assert choose_fetch(server.url)(server.url) == VIDEO


@pytest.mark.usefixtures("no_video")
def test_a_page_with_no_article_and_no_video_says_why(server: PageServer) -> None:
    server.page = TEASER

    with pytest.raises(RuntimeError) as error:
        choose_fetch(server.url)(server.url)

    assert "may be paywalled or need JavaScript" in str(error.value)
    assert "yt-dlp failed: Unsupported URL" in str(error.value)


@pytest.mark.usefixtures("no_video")
def test_a_refused_page_gives_the_http_status(server: PageServer) -> None:
    server.status = 403
    server.page = ARTICLE

    with pytest.raises(RuntimeError) as error:
        choose_fetch(server.url)(server.url)

    assert "HTTP Error 403" in str(error.value)


@pytest.mark.parametrize(
    "url",
    [
        pytest.param("https://youtu.be/abc", id="youtu.be"),
        pytest.param("https://www.youtube.com/watch?v=abc", id="youtube"),
        pytest.param("https://m.youtube.com/watch?v=abc", id="youtube_mobile"),
        pytest.param("https://vimeo.com/123", id="vimeo"),
        pytest.param("https://www.tiktok.com/@a/video/1", id="tiktok"),
        pytest.param("https://www.twitch.tv/videos/1", id="twitch"),
    ],
)
def test_known_video_hosts_go_straight_to_the_video_path(url: str) -> None:
    assert choose_fetch(url) is fetch_video


def test_a_host_that_only_ends_like_a_video_host_is_a_page() -> None:
    assert choose_fetch("https://notvimeo.com/123") is not fetch_video
