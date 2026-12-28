from collections.abc import Callable
from pathlib import Path

import pytest

from link_digest.bot import process_next
from link_digest.botmain import _work
from link_digest.pipeline import Digest, DigestError
from link_digest.queue import JobQueue
from link_digest.summarize import claude_available
from link_digest.telegram import TelegramError

URL = "https://a.example/1"
DIGEST = Digest("Title", "Short.", Path("/n/1.md"), Path("/h/1.html"), 3, 0)
PAUSED = (
    "Claude is unavailable, so the queue is paused. No Link is lost, and it "
    "resumes on its own.\nsummarize: claude failed: limit reached"
)


class Stop(BaseException):
    """Ends the endless worker loop: no handler in the bot catches it."""


class FakeSender:
    def __init__(self) -> None:
        self.replies: list[tuple[int, int, str]] = []

    def reply(self, chat_id: int, message_id: int, text: str) -> None:
        self.replies.append((chat_id, message_id, text))

    def reply_file(self, chat_id: int, message_id: int, path: Path) -> None:
        return None


class DownSender(FakeSender):
    def reply(self, chat_id: int, message_id: int, text: str) -> None:
        raise TelegramError("sendMessage failed: HTTP 502")


def _limited(url: str) -> Digest:
    raise DigestError("summarize", "claude failed: limit reached")


def _unreadable(url: str) -> Digest:
    raise DigestError("fetch", "boom")


def _answers(*values: bool) -> Callable[[], bool]:
    remaining = iter(values)
    return lambda: next(remaining)


@pytest.fixture
def queue(tmp_path: Path) -> JobQueue:
    queue = JobQueue(tmp_path / "queue.db")
    queue.add(URL, -100, 7)
    return queue


def test_a_pause_counts_no_attempt_and_keeps_the_job(queue: JobQueue) -> None:
    process_next(queue, _limited, FakeSender(), available=_answers(False, True))

    job = queue.next_job()
    assert job is not None
    assert (job.url, job.attempts) == (URL, 0)


def test_a_pause_checks_every_15_minutes_and_tells_the_group_once(
    queue: JobQueue,
) -> None:
    sender = FakeSender()
    waits: list[float] = []

    process_next(
        queue,
        _limited,
        sender,
        waits.append,
        available=_answers(False, False, False, True),
    )

    assert waits == [900, 900, 900]
    assert sender.replies == [(-100, 7, PAUSED)]


def test_a_pause_still_happens_when_the_group_cannot_be_told(queue: JobQueue) -> None:
    waits: list[float] = []

    process_next(
        queue, _limited, DownSender(), waits.append, available=_answers(False, True)
    )

    assert waits == [900]


def test_a_failure_while_claude_is_healthy_counts_an_attempt(queue: JobQueue) -> None:
    sender = FakeSender()

    process_next(queue, _limited, sender, available=_answers(True))

    job = queue.next_job()
    assert job is not None
    assert job.attempts == 1
    assert sender.replies == []


def test_a_failed_fetch_does_not_ask_claude(queue: JobQueue) -> None:
    process_next(queue, _unreadable, FakeSender(), available=_answers())

    job = queue.next_job()
    assert job is not None
    assert job.attempts == 1


def test_the_worker_loop_resumes_the_same_link_after_a_pause(
    queue: JobQueue, monkeypatch: pytest.MonkeyPatch
) -> None:
    waits: list[float] = []
    monkeypatch.setattr("link_digest.botmain.time.sleep", waits.append)
    outcomes = iter([DigestError("summarize", "claude failed: limit reached"), Stop()])

    def run(url: str) -> Digest:
        raise next(outcomes)

    with pytest.raises(Stop):
        _work(queue, run, FakeSender(), available=_answers(False, True))

    assert waits == [900]


@pytest.mark.parametrize(
    ("script", "expected"),
    [
        pytest.param("echo OK", True, id="answers"),
        pytest.param("echo 'Not logged in'; exit 1", False, id="fails"),
        pytest.param("exit 0", False, id="says_nothing"),
    ],
)
def test_the_check_runs_claude(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, script: str, expected: bool
) -> None:
    fake_claude = tmp_path / "claude"
    fake_claude.write_text(f"#!/bin/sh\ncat >/dev/null\n{script}\n", encoding="utf-8")
    fake_claude.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path}:/usr/bin:/bin")

    assert claude_available() is expected


def test_the_check_says_no_when_claude_is_not_installed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PATH", str(tmp_path))

    assert claude_available() is False
