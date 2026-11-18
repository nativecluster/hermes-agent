"""A scheduled job whose skill has a hosted-connector route is not blocked for want of the skill's
own setup while the connectors are on.

The Morning briefing blueprint loads ``google-workspace``, whose own route needs a Google Cloud
client (``google_client_secret.json``) and a token (``google_token.json``). Pre-dispatch validation
blocked the job on those two files for every person without them, even one signed in to Nous whose
Gmail and Google Calendar reach Hermes through the hosted connectors, and even though the
blueprint's own prompt says what to do when nothing is connected (seen on NativeCluster,
2026-11-17: "BLOCKED by pre-dispatch config validation — attached skill 'google-workspace' is not
ready: missing credential file google_token.json, credential file google_client_secret.json").

These run the real bundled skill, the real blueprint and the real connector gate in an isolated
home; only the model, the provider resolution and the agent are stood in for.
"""

import base64
import json
import shutil
import time
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

import cron.jobs as cron_jobs
from cron.blueprint_catalog import fill_blueprint, get_blueprint
from cron.scheduler import run_job
from hermes_constants import get_hermes_home

pytestmark = pytest.mark.usefixtures("cron_owner")

REPO = Path(__file__).resolve().parents[2]

_RUNTIME = {
    "api_key": "test-key",
    "base_url": "https://example.invalid/v1",
    "provider": "openrouter",
    "api_mode": "chat_completions",
}


@pytest.fixture
def home():
    """A home with the bundled google-workspace skill as a sync leaves it, no Google files, and Nous
    guests off (NativeCluster's managed setting): connectors come only from a signed-in account."""
    home = get_hermes_home()
    shutil.copytree(REPO / "skills/productivity/google-workspace",
                    home / "skills/productivity/google-workspace")
    (home / "config.yaml").write_text("nous: {guest: false}\n", encoding="utf-8")
    return home


def _sign_in_to_nous(home: Path, *, connectors_enabled: bool) -> None:
    """A Nous account signed in by device code, its token carrying the portal's ``managed_tools``
    claim. The token is read locally and never sent: nothing here reaches the network."""
    def part(obj):
        return base64.urlsafe_b64encode(json.dumps(obj).encode()).rstrip(b"=").decode()

    expires = int(time.time()) + 3600
    token = ".".join((part({"alg": "none"}),
                      part({"sub": "user-1", "exp": expires, "client_id": "hermes-cli",
                            "managed_tools": connectors_enabled}),
                      "signature"))
    state = {"access_token": token, "auth_method": "oauth_device_code", "client_id": "hermes-cli",
             "portal_base_url": "https://portal.example.invalid",
             "expires_at": time.strftime("%Y-%m-%dT%H:%M:%S+00:00", time.gmtime(expires))}
    (home / "auth.json").write_text(json.dumps(
        {"version": 1, "active_provider": "nous", "providers": {"nous": state}}), encoding="utf-8")


def _morning_briefing_job() -> dict:
    spec = fill_blueprint(get_blueprint("morning-brief"), {"time": "08:00", "deliver": "local"})
    assert spec["skills"] == ["google-workspace"]
    return {
        "id": "a60fb3e5144a",
        "name": "Morning briefing",
        "prompt": spec["prompt"],
        "skills": list(spec["skills"]),
        "skill": spec["skills"][0],
        "enabled": True,
        "state": "scheduled",
        "schedule": {"kind": "cron", "expr": "0 8 * * *", "display": "0 8 * * *"},
        "deliver": "local",
        "model": "test-model",
        "provider": None,
        "base_url": None,
    }


def _run(job: dict, home: Path):
    """``run_job`` in *home* with the model side stood in for. Returns (success, error, the prompt the
    agent was given, or None when no agent was made)."""
    patches = (
        patch("cron.scheduler._hermes_home", home),
        patch("cron.scheduler_delivery._resolve_origin", return_value=None),
        patch("hermes_cli.env_loader.load_hermes_dotenv"),
        patch("hermes_cli.env_loader.reset_secret_source_cache"),
        patch("tools.mcp_tool_discovery.discover_mcp_tools", return_value=[]),
        patch("hermes_cli.runtime_provider.resolve_runtime_provider", return_value=dict(_RUNTIME)),
    )
    with cron_jobs.use_cron_store(home), patch("run_agent.AIAgent") as agent_cls:
        cron_jobs.save_jobs([job])
        agent = MagicMock()
        agent.run_conversation.return_value = {"final_response": "Good morning."}
        agent_cls.return_value = agent
        with ExitStack() as stack:
            for p in patches:
                stack.enter_context(p)
            success, _output, _final, error = run_job(job)
        calls = agent.run_conversation.call_args_list
        return success, error, (calls[0].args[0] if agent_cls.called and calls else None)


def test_morning_briefing_runs_on_nous_connectors_without_google_files(home):
    _sign_in_to_nous(home, connectors_enabled=True)

    success, error, prompt = _run(_morning_briefing_job(), home)

    assert error is None or "blocked_config" not in error, error
    assert success is True
    # It runs with its skill loaded, not with the skill skipped as missing.
    assert prompt is not None and 'invoked the "google-workspace" skill' in prompt


@pytest.mark.parametrize("signed_in", [False, True], ids=["no-nous-account", "connectors-not-enabled"])
def test_morning_briefing_is_still_blocked_with_no_way_to_connectors(home, signed_in):
    if signed_in:
        _sign_in_to_nous(home, connectors_enabled=False)

    success, error, prompt = _run(_morning_briefing_job(), home)

    assert prompt is None
    assert success is False
    assert error is not None and "[blocked_config]" in error
    assert "google_token.json" in error and "google_client_secret.json" in error
