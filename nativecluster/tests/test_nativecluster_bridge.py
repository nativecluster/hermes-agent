"""nc-bridge.js, Hermes's desktop bridge in a browser on NativeCluster, calls
Hermes's server as the desktop app's main process does.

    python -m pytest nativecluster/tests   (from the fork's root)
"""

import json
import shutil
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

# The bridge in node, with a page's globals: each fetch's address is printed.
RUN = r"""
const window = globalThis
globalThis.location = { origin: 'http://hermes.test' }
const asked = []
globalThis.fetch = url => { asked.push(url); return Promise.resolve({ ok: true, text: () => Promise.resolve('{}') }) }
require(process.argv[1])
const calls = JSON.parse(process.argv[2])
Promise.all(calls.map(c => window.hermesDesktop.api(c))).then(() => console.log(JSON.stringify(asked)))
"""


def _asked(calls):
    node = shutil.which("node")
    assert node, "node runs this test"
    out = subprocess.run([node, "-e", RUN, str(ROOT / "nativecluster" / "nc-bridge.js"), json.dumps(calls)],
                         capture_output=True, text=True, check=True, timeout=30)
    return json.loads(out.stdout)


def test_a_jobs_calls_name_the_persons_profile():
    # Hermes's gateway takes a job's routes only with a named profile; the
    # desktop app's main process adds it, and so does the bridge.
    asked = _asked([
        {"path": "/api/cron/jobs/58bbd93709ff/runs?limit=20"},
        {"path": "/api/cron/jobs/58bbd93709ff/pause", "method": "POST"},
        {"path": "/api/cron/jobs/58bbd93709ff", "profile": "default", "method": "DELETE"},
        {"path": "/api/cron/jobs?profile=default"},
        {"path": "/api/cron/jobsx"},
        {"path": "/api/sessions?limit=5"},
    ])
    assert asked == [
        "/api/cron/jobs/58bbd93709ff/runs?limit=20&profile=default",
        "/api/cron/jobs/58bbd93709ff/pause?profile=default",
        "/api/cron/jobs/58bbd93709ff?profile=default",
        "/api/cron/jobs?profile=default",
        "/api/cron/jobsx",
        "/api/sessions?limit=5",
    ]


def test_the_routines_of_every_profile_are_the_persons_own():
    # Found 2026-12-10 on a 0.4.51 test host: Hermes 1.0's Routines said "Failed to load routines:
    # profile_scope_mismatch" over a routine Hermes had just made, its list asking for profile=all.
    asked = _asked([
        {"path": "/api/cron/jobs?profile=all"},
        {"path": "/api/cron/jobs?profile=__all__"},
        {"path": "/api/cron/jobs/58bbd93709ff/runs?limit=20&profile=all"},
        {"path": "/api/cron/jobs?profile=work"},
    ])
    assert asked == [
        "/api/cron/jobs?profile=default",
        "/api/cron/jobs?profile=default",
        "/api/cron/jobs/58bbd93709ff/runs?limit=20&profile=default",
        "/api/cron/jobs?profile=work",
    ]


def test_a_list_of_every_profile_is_the_persons_own():
    # Found 2026-11-01 on a 0.4.6 test host: Artifacts showed "Artifacts
    # failed to load: profile_scope_mismatch", its list of conversations
    # asking for profile=all, which the gateway refuses to one profile's
    # ticket. Hermes here has one profile, the person's own.
    asked = _asked([
        {"path": "/api/profiles/sessions?limit=30&offset=0&min_messages=1&archived=exclude&order=recent&profile=all"},
        {"path": "/api/profiles/sessions?limit=200&profile=all&source=cron"},
        {"path": "/api/profiles/sessions/sidebar?recents_profile=all&limit=5"},
        {"path": "/api/profiles/sessions?limit=5&profile=work"},
        {"path": "/api/profiles/allthings?profile=all"},
    ])
    assert asked == [
        "/api/profiles/sessions?limit=30&offset=0&min_messages=1&archived=exclude&order=recent&profile=default",
        "/api/profiles/sessions?limit=200&profile=default&source=cron",
        "/api/profiles/sessions/sidebar?recents_profile=default&limit=5",
        "/api/profiles/sessions?limit=5&profile=work",
        "/api/profiles/allthings?profile=all",
    ]


# The bridge with a page's WebSocket and fetch, each recorded in the order it
# happened; /nc/turn answers when the script says so.
SOCKET_RUN = r"""
const window = globalThis
globalThis.location = new URL('http://hermes.test/')
const seen = []
let answerTurn = []
class Native {
  constructor(url) { this.url = url; this.readyState = 1 }
  addEventListener() {}
  send(data) { seen.push(['frame', this.url.split('?')[0], JSON.parse(data).method]) }
}
globalThis.WebSocket = Native
globalThis.fetch = (url, init) => {
  seen.push(['fetch', url, init && init.body])
  return new Promise(resolve => answerTurn.push(() => resolve({ ok: true, status: 204, text: () => Promise.resolve('') })))
}
require(process.argv[1])
const frame = (id, method, params) => JSON.stringify({ jsonrpc: '2.0', id, method, params: params || {} })
;(async () => {
  const { wsUrl } = await window.hermesDesktop.getGatewayWsUrl()
  const chat = new window.WebSocket(wsUrl, ['hermes-gateway-v1'])
  const other = new window.WebSocket('ws://hermes.test/nc/terminal')
  chat.send(frame(1, 'session.resume', { session_id: 'local-a' }))
  chat.send(frame(2, 'prompt.submit', { session_id: 'local-a', text: 'hi' }))
  chat.send(frame(3, 'session.interrupt', { session_id: 'local-a' }))
  other.send(JSON.stringify({ type: 'input', data: 'ls' }))
  await new Promise(r => setTimeout(r, 20))
  seen.push(['turn answered'])
  answerTurn.shift()()
  await new Promise(r => setTimeout(r, 20))
  console.log(JSON.stringify({ seen, instance: chat instanceof window.WebSocket }))
})()
"""


def test_each_message_starts_its_own_turn_before_it_goes():
    # H1, 2026-11-17: the chat's socket is one request the host lets act for its person
    # for twenty minutes; each message must be a request of its own (POST /nc/turn,
    # naming its conversation) and go on the socket after it, every frame in order.
    node = shutil.which("node")
    assert node, "node runs this test"
    out = subprocess.run([node, "-e", SOCKET_RUN, str(ROOT / "nativecluster" / "nc-bridge.js")],
                         capture_output=True, text=True, check=True, timeout=30)
    got = json.loads(out.stdout)
    assert got["instance"] is True
    assert got["seen"] == [
        ["frame", "ws://hermes.test/api/ws", "session.resume"],
        ["fetch", "/nc/turn", json.dumps({"conversation": "local-a"}, separators=(",", ":"))],
        # Another socket of the page's (a terminal's) is not held for the chat's turn.
        ["frame", "ws://hermes.test/nc/terminal", None],
        ["turn answered"],
        ["frame", "ws://hermes.test/api/ws", "prompt.submit"],
        ["frame", "ws://hermes.test/api/ws", "session.interrupt"],
    ]


def test_a_connectors_logo_is_asked_of_hermess_own_server():
    # The page in NativeCluster's window loads no picture from elsewhere (nc_main.py's /nc/connector-logo/).
    node = shutil.which("node")
    assert node, "node runs this test"
    run = ("globalThis.window = globalThis; globalThis.location = { origin: 'http://hermes.test' };"
           "window.__NC_BASE__ = '/apps/private.hermes/'; require(process.argv[1]);"
           "console.log(JSON.stringify([window.hermesDesktop.connectorLogoUrl('canva'), window.hermesDesktop.connectorLogoUrl('a b')]))")
    out = subprocess.run([node, "-e", run, str(ROOT / "nativecluster" / "nc-bridge.js")],
                         capture_output=True, text=True, check=True, timeout=30)
    assert json.loads(out.stdout.strip().splitlines()[-1]) == [
        "/apps/private.hermes/nc/connector-logo/canva", "/apps/private.hermes/nc/connector-logo/a%20b"]
