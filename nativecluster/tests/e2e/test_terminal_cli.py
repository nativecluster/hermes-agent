"""`hermes` in the agent's terminal is Hermes's own command line, and `hermes cron` says plainly
what changes a job there (H5, 2026-11-17).

The agent had no `hermes` command: the package's `hermes` is NativeCluster's program. It ran
`PYTHONPATH="$APP/src" python3 -m hermes_cli.main cron create ...` from Files, where a folder it had
made named `nativecluster` stood in for the kit ("module 'nativecluster' has no attribute 'host'").
A job changed from a terminal cannot reach NativeCluster's clock (the host's credential arrives on
Hermes's own stdin alone): it was saved, never armed, and listed as active though it would never run.
The in-process cronjob_manage tool arms it.

    python -m pytest nativecluster/tests/e2e   (from the fork's root)
"""

import re


def _run(h, command):
    out = h.terminal(command + '; echo "rc=$?"')["output"]
    rc = re.findall(r"rc=(\d+)", out)
    return out, int(rc[-1]) if rc else None


def test_the_terminals_hermes_is_hermess_own_command_line(start_hermes):
    h = start_hermes()
    # The folder the agent had made in Files never stands in for the kit.
    out, rc = _run(h, "mkdir -p nativecluster && command -v hermes && hermes cron list")
    assert rc == 0, out
    assert str(h.pkg / "bin" / "hermes") in out
    assert "No scheduled jobs" in out


def test_a_terminals_hermes_cron_change_says_to_ask_hermes_and_changes_nothing(start_hermes):
    h = start_hermes()
    out, rc = _run(h, "hermes cron create 'every 1h' 'Say good morning'")
    assert rc == 2, out
    assert "cronjob_manage" in out and "Nothing was changed" in out
    listed, _ = _run(h, "hermes cron list")
    assert "No scheduled jobs" in listed, listed
    assert not [k for k in h.host.schedules if k.startswith("job:")]


def test_the_agents_cron_tool_arms_the_job_on_nativeclusters_clock(start_hermes):
    h = start_hermes()
    made = h.ctl("cron_tool", schedule="every 1h", prompt="Say good morning")["result"]
    assert made.get("success"), made
    assert "job:" + made["job_id"] in h.host.schedules
