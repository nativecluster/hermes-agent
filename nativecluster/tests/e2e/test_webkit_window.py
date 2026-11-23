"""A long message sent in a new tab of Hermes's window, in WebKit, reaches Hermes once (2026-11-23).

On Pablo's Studio a new tab's first message, a pasted cron job's prompt, showed a spinner for
minutes and never reached Hermes (no admission, no inbound message), while "hello?" in the same
tab was admitted at once: WebKit, the engine of the WKWebView NativeCluster opens Hermes in,
refuses a Web Lock name longer than 1024 characters, and the window named the lock it holds
before a send by a key holding the whole message, then waited on the refusal forever. Chromium
has no such limit, so only a window in WebKit shows it. Here Hermes's built window
(apps/desktop/dist) and bridge run in Playwright's WebKit against Hermes as NativeCluster runs it:
a new tab (⌘T), the long message pasted and sent, admitted once and answered.

    NC_E2E_WEBKIT=1 PLAYWRIGHT_BROWSERS_PATH=<where `npx playwright install webkit` put it> \\
        nativecluster/run-tests.sh nativecluster/tests/e2e/test_webkit_window.py

It needs the built window (`npx vite build` in apps/desktop), the fork's node_modules
(playwright-core) and that WebKit; without NC_E2E_WEBKIT=1 it is skipped.
"""

import json
import os
import shutil
import sqlite3
import subprocess
from pathlib import Path

import pytest

from .fakehost import TcpFront
from .harness import FORK, Hermes

pytestmark = pytest.mark.skipif(
    os.environ.get("NC_E2E_WEBKIT") != "1",
    reason="drives Hermes's window in Playwright's WebKit: set NC_E2E_WEBKIT=1 (see the module's doc)")


def long_message() -> str:
    """The kind Pablo sent: a request wrapping a cron job's own prompt, with its control tokens."""
    from cron.scheduler_prompt import _CRON_HINT

    return ("Can you please create the following cron job: " + _CRON_HINT
            + "Outreach: search check\n\nEvery weekday at 9:00, search for people asking how to run private AI "
              "for a team on their own Macs, compare with Files/outreach/seen.md and write the new ones to "
              "Files/outreach/new.md. If the search fails twice, put [CRON_FAILURE] on the first line by itself.\n")


def admissions(h: Hermes, session_id: str) -> list[dict]:
    db = sqlite3.connect(f"file:{h.data / 'hermes' / 'state.db'}?mode=ro", uri=True)
    db.row_factory = sqlite3.Row
    with db:
        rows = db.execute("SELECT request_id, status FROM session_admissions WHERE target_session_id=?",
                          (session_id,)).fetchall()
    db.close()
    return [dict(r) for r in rows]


def test_a_long_message_in_a_new_tab_is_admitted_once_in_webkit(tmp_path):
    assert (FORK / "apps" / "desktop" / "dist" / "index.html").is_file(), \
        "build Hermes's window first: npx vite build in apps/desktop"
    node = shutil.which("node")
    assert node, "node drives the window"
    message = long_message()
    assert len(message) > 1024
    (tmp_path / "message.txt").write_text(message, encoding="utf-8")

    h = Hermes(tmp_path / "h")
    try:
        # A person who has been through Hermes's guided setup, as on the Studio.
        (h.data / "hermes").mkdir(parents=True)
        (h.data / "hermes" / "config.yaml").write_text("onboarding:\n  run: false\n", encoding="utf-8")
        h.start()
        h.tcp_front = TcpFront(h.front, h.app_socket)
        run = subprocess.run(
            [node, str(Path(__file__).with_name("webkit_window.cjs")), str(FORK), h.tcp_front.origin,
             str(tmp_path / "message.txt")],
            capture_output=True, text=True, timeout=240, check=False)
        got = json.loads((run.stdout.strip().splitlines() or ["{}"])[-1])
        assert "driverError" not in got, got
        assert got["pageErrors"] == [], got["pageErrors"]
        assert got["submits"], "the window never sent the message"
        # Every word as pasted (the window trims the message's ends, as it trims every message).
        assert {s["text"] for s in got["submits"]} == {message.strip()}
        assert len({s["submission_id"] for s in got["submits"]}) == 1
        assert got["answers"] and all("admission_id" in a for a in got["answers"]), got["answers"]
        assert got["replied"], "no answer came"
        rows = admissions(h, got["submits"][0]["session_id"])
        assert [r["request_id"] for r in rows] == [got["submits"][0]["submission_id"]]
    finally:
        h.stop()
