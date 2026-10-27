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
