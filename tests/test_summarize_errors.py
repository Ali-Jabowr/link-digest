from pathlib import Path

import pytest

from link_digest.citations import Segment
from link_digest.pipeline import Source
from link_digest.summarize import summarize


def test_failure_reason_printed_on_stdout_is_in_the_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A signed-out claude prints its reason on stdout and leaves stderr empty.
    fake_claude = tmp_path / "claude"
    fake_claude.write_text(
        "#!/bin/sh\ncat >/dev/null\necho 'Not logged in · Please run /login'\nexit 1\n",
        encoding="utf-8",
    )
    fake_claude.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path}:/usr/bin:/bin")
    source = Source("https://example.com/v", "video", "", [Segment(1, "hi")])

    with pytest.raises(RuntimeError) as error:
        summarize(source)

    assert "Not logged in · Please run /login" in str(error.value)
