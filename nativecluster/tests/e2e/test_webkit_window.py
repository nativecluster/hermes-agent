"""A long message sent in a new tab of Hermes's window, in WebKit, reaches Hermes once (2026-11-23).

On Pablo's Studio a new tab's first message, a pasted cron job's prompt, showed a spinner for
minutes and never reached Hermes (no admission, no inbound message), while "hello?" in the same
tab was admitted at once: WebKit, the engine of the WKWebView NativeCluster opens Hermes in,
refuses a Web Lock name longer than 1024 characters, and the window named the lock it holds
before a send by a key holding the whole message, then waited on the refusal forever. Chromium
has no such limit, so only a window in WebKit shows it. Here Hermes's built window
(apps/desktop/dist) and bridge run in Playwright's WebKit against Hermes as NativeCluster runs it:
a new tab (⌘T), the long message pasted and sent, admitted once and answered.

    NC_E2E_WEBKIT=1 PLAYWRIGHT_BROWSERS_PATH=<where `pnpm exec playwright install webkit` put it> \\
        nativecluster/run-tests.sh nativecluster/tests/e2e/test_webkit_window.py

It needs the built window (`pnpm exec vite build --configLoader runner` in apps/desktop), the
desktop workspace's Playwright (`pnpm install` at the fork's root) and that WebKit; without
NC_E2E_WEBKIT=1 it is skipped. NC_WINDOW_SHOT=<file.png> keeps a picture of the window as the
driver left it.
"""

import contextlib
import json
import os
import shutil
import sqlite3
import subprocess
import time
from pathlib import Path

import pytest

from hermes_cli import ui_preferences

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


@contextlib.contextmanager
def window_hermes(tmp_path: Path):
    """Hermes as NativeCluster runs it, its person through Hermes's guided setup (as on the Studio),
    and the front a browser reaches it at."""
    assert (FORK / "apps" / "desktop" / "dist" / "index.html").is_file(), \
        "build Hermes's window first: pnpm exec vite build --configLoader runner in apps/desktop"
    h = Hermes(tmp_path / "h")
    try:
        (h.data / "hermes").mkdir(parents=True)
        (h.data / "hermes" / "config.yaml").write_text("onboarding:\n  run: false\n", encoding="utf-8")
        # A person who has seen Hermes's welcome, in the window preferences nc_main.py keeps for them.
        ui_preferences.write_preferences(
            {"hermes.desktop.guidance.v1": json.dumps({"renameSplash": "seen", "firstTimeSplash": "seen"})},
            path=h.data / "hermes" / ui_preferences.STORE_NAME)
        h.start()
        h.tcp_front = TcpFront(h.front, h.app_socket)
        yield h
    finally:
        h.stop()


def send_in_new_tab(h: Hermes, tmp_path: Path, message: str, *, before_send=None, after_send=None,
                    wait_ms: int = 30000, watch: tuple[str, ...] = (), linger_ms: int = 0) -> dict:
    """webkit_window.cjs: a new tab, message pasted and sent; before_send() runs just before Enter,
    after_send(say) just after it (say("press <label>"), say("reload"), say("enter")); the words in watch,
    the window's notices seen while the message was on its way and left after; linger_ms, the window
    then left open and idle that long (socketsWhileIdle: the sockets it opened meanwhile)."""
    node = shutil.which("node")
    assert node, "node drives the window"
    (tmp_path / "message.txt").write_text(message, encoding="utf-8")
    env = dict(os.environ, NC_WINDOW_HOLD="1" if before_send else "0", NC_WINDOW_WATCH=json.dumps(list(watch)),
               NC_WINDOW_LINGER_MS=str(linger_ms))
    proc = subprocess.Popen(
        [node, str(Path(__file__).with_name("webkit_window.cjs")), str(FORK), h.tcp_front.origin,
         str(tmp_path / "message.txt"), str(wait_ms)],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env)
    assert proc.stdin is not None and proc.stdout is not None
    if before_send:
        line = proc.stdout.readline()
        assert json.loads(line or "{}").get("event") == "ready", line + (proc.stderr.read() if proc.stderr else "")
        before_send()
        proc.stdin.write("go\n")
        proc.stdin.flush()
    if after_send:
        def say(line: str) -> None:
            proc.stdin.write(line + "\n")
            proc.stdin.flush()

        after_send(say)
    out, _ = proc.communicate(timeout=wait_ms / 1000 + 180)
    got = json.loads((out.strip().splitlines() or ["{}"])[-1])
    assert "driverError" not in got, got
    return got


def admitted_once(h: Hermes, got: dict, message: str, *, offline: bool = False) -> None:
    # While Hermes is out of reach, the window's own polls fail as WebKit's fetch does ("Load failed").
    errors = [e for e in got["pageErrors"] if not (offline and e.endswith("TypeError: Load failed"))]
    assert errors == [], got["pageErrors"]
    assert got["submits"], "the window never sent the message"
    # Every word as pasted (the window trims the message's ends, as it trims every message).
    assert {s["text"] for s in got["submits"]} == {message.strip()}
    assert len({s["submission_id"] for s in got["submits"]}) == 1, "a resend is the same message under the same id"
    assert got["replied"], "no answer came"
    rows = admissions(h, got["submits"][0]["session_id"])
    assert [r["request_id"] for r in rows] == [got["submits"][0]["submission_id"]], "taken once"


def test_a_long_message_in_a_new_tab_is_admitted_once_in_webkit(tmp_path):
    message = long_message()
    assert len(message) > 1024
    with window_hermes(tmp_path) as h:
        got = send_in_new_tab(h, tmp_path, message)
        admitted_once(h, got, message)
        assert got["answers"] and all("admission_id" in a for a in got["answers"]), got["answers"]


def test_an_open_window_keeps_to_its_one_socket_to_hermes(tmp_path):
    # Hermes 1.0's window asks its agent's backend for groups and projects in the background. Told
    # (nc-bridge.js) that its one source's backend is the one its socket reaches, it asks there;
    # else it dialed a second socket to the same Hermes for each ask, every ten seconds, closed at once.
    with window_hermes(tmp_path) as h:
        got = send_in_new_tab(h, tmp_path, "Hello", linger_ms=25000)
        assert got["replied"], got
        assert got["socketsWhileIdle"] == 0, got


SENDING = "Sending…"
RECONNECTING = "Reconnecting to NativeCluster… (retrying)"


def test_a_message_sent_on_a_socket_gone_stale_goes_again_on_a_new_one_and_is_taken_once(tmp_path):
    # The window's socket stays open, but what it sends reaches no one (its other end stopped
    # reading). The message goes, unanswered; its acknowledgement is waited for, the socket asked
    # whether it still answers (it does not), dropped, the window reconnects, and the same message
    # goes again on the new socket: admitted once, answered. The window says so all along. From
    # Hermes 1.0 a new chat's first message makes its session first: that create is what goes
    # unanswered and goes again, the same request (its request_id, one session), then the message.
    message = long_message()
    with window_hermes(tmp_path) as h:
        got = send_in_new_tab(h, tmp_path, message, before_send=h.tcp_front.stale, wait_ms=90000,
                              watch=(SENDING, RECONNECTING))
        admitted_once(h, got, message)
        firsts = got["creates"] or got["submits"]
        first, last = firsts[0], firsts[-1]
        assert len(firsts) >= 2 and got["sockets"] >= 2, got
        assert len({f.get("request_id") or f.get("submission_id") for f in firsts}) == 1, "the same request each time"
        assert got["pings"] >= 1, "the window never asked whether its socket answered"
        # Waited for its acknowledgement (10 s), then the ping (5 s), not for the heartbeat's 45 s.
        assert 10000 <= last["at"] - first["at"] < 30000, (first["at"], last["at"])
        assert got["seen"] == [SENDING, RECONNECTING], got["seen"]
        assert got["left"] == [], "the window still says the message is on its way"


def test_retry_now_sends_a_message_waiting_for_hermes_at_once(tmp_path):
    # Hermes out of reach: the message goes nowhere, the window cannot reconnect, and it waits ever
    # longer to send again (1, 2, 4, then 8 s). Hermes back, Retry now sends it at once, where the
    # window would have waited out its 8 s.
    message = long_message()
    with window_hermes(tmp_path) as h:
        def out_of_reach():
            h.tcp_front.stale()
            h.tcp_front.down()

        def back_and_retry(say):
            time.sleep(25)  # 10 s for the receipt, 5 for the ping, then the waits of 1, 2 and 4 s
            h.tcp_front.up()
            say("press Retry now")

        got = send_in_new_tab(h, tmp_path, message, before_send=out_of_reach, after_send=back_and_retry,
                              wait_ms=90000, watch=(RECONNECTING, "Retry now"))
        admitted_once(h, got, message, offline=True)
        assert got["seen"] == [RECONNECTING, "Retry now"], got["seen"]
        assert "pressedAt" in got, "Retry now was not there to press"
        assert 0 <= got["submits"][-1]["at"] - got["pressedAt"] < 3000, (got["pressedAt"], got["submits"][-1]["at"])
        assert got["left"] == []


def test_a_message_not_yet_taken_is_kept_through_a_reload_and_sent_once(tmp_path):
    # The message goes nowhere (its socket stale, Hermes out of reach), and the window reloads before
    # Hermes has it. The reloaded window offers it back, its words and its identity; sent, it is
    # admitted once, under the submission_id it first went with. From Hermes 1.0 a new chat's first
    # message waits on its session's create first: no submission went, and the reloaded window
    # holds the message in its composer, which Enter sends, once.
    message = long_message()
    with window_hermes(tmp_path) as h:
        def out_of_reach():
            h.tcp_front.stale()
            h.tcp_front.down()

        def reload_restore_and_send(say):
            time.sleep(4)
            h.tcp_front.up()
            say("reload")
            say("press-if-offered Restore unsent message")
            say("enter")

        got = send_in_new_tab(h, tmp_path, message, before_send=out_of_reach, after_send=reload_restore_and_send,
                              wait_ms=90000, watch=("Restore unsent message",))
        admitted_once(h, got, message, offline=True)
        assert "reloadedAt" in got and "enteredAt" in got, got
        assert ("pressedAt" in got) != ("notOffered" in got), got
        assert got["entered"].strip() == message.strip(), "the restored composer did not hold the message"
        assert got["submits"][-1]["at"] >= got["enteredAt"] - 1000, "the message went before it was restored"
        assert got["left"] == []
