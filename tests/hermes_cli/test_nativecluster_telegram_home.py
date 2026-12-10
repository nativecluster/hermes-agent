"""On NativeCluster, Telegram's Quick setup makes its owner's chat the home channel, so a scheduled
report to Telegram reaches them without /sethome (Pablo, 2026-11-18: "I had to do /sethome after
initiating which the agent didn't know but it seems to work"). Elsewhere, as upstream.
"""

import pytest

import hermes_cli.web_server_gateway as _web_server_gateway
import hermes_cli.web_server_messaging as _web_server_messaging

OWNER = 123456789


class TestQuickSetupHome:
    @pytest.fixture(autouse=True)
    def _client(self, monkeypatch, _isolate_hermes_home):
        from starlette.testclient import TestClient

        import hermes_state
        from hermes_constants import get_hermes_home
        from hermes_cli.web_server import _SESSION_HEADER_NAME, _SESSION_TOKEN, app

        monkeypatch.setattr(hermes_state, "DEFAULT_DB_PATH", get_hermes_home() / "state.db")
        self.client = TestClient(app)
        self.client.headers[_SESSION_HEADER_NAME] = _SESSION_TOKEN
        with _web_server_messaging._telegram_onboarding_lock:
            _web_server_messaging._telegram_onboarding_pairings.clear()

        def fake_request(method, path, *, body=None, bearer_token=None):
            if method == "POST":
                return {"pairing_id": "pair-home", "poll_token": "poll", "suggested_username": "hermes_home_bot",
                        "deep_link": "https://t.me/newbot/HermesSetupBot/hermes_home_bot",
                        "expires_at": "2027-05-18T00:00:00.000Z"}
            return {"status": "ready", "bot_username": "hermes_home_bot", "owner_user_id": OWNER, "token": "123456:SECRET"}

        monkeypatch.setattr(_web_server_messaging, "_telegram_onboarding_request_sync", fake_request)

        def no_restart(subcommand, name):
            raise RuntimeError("no supervisor in this test")

        monkeypatch.setattr(_web_server_gateway, "_spawn_hermes_action", no_restart)
        _web_server_gateway._ACTION_PROCS.pop("gateway-restart", None)

    def _quick_setup(self, allowed=(str(OWNER),)):
        assert self.client.post("/api/messaging/telegram/onboarding/start", json={}).status_code == 200
        assert self.client.get("/api/messaging/telegram/onboarding/pair-home").json()["status"] == "ready"
        applied = self.client.post("/api/messaging/telegram/onboarding/pair-home/apply",
                                   json={"allowed_user_ids": list(allowed)})
        assert applied.status_code == 200 and applied.json()["ok"] is True

    def test_on_nativecluster_the_owners_chat_is_the_home_channel(self, monkeypatch):
        from hermes_cli.config import load_config, load_env

        monkeypatch.setenv("NC_HERMES", "1")
        self._quick_setup()
        home = load_config()["platforms"]["telegram"]["home_channel"]
        assert (home["chat_id"], home["user_id"]) == (str(OWNER), str(OWNER))
        assert load_env()["TELEGRAM_HOME_CHANNEL"] == str(OWNER)

    def test_a_home_channel_set_before_is_kept(self, monkeypatch):
        from hermes_cli.config import load_config, save_env_value

        monkeypatch.setenv("NC_HERMES", "1")
        save_env_value("TELEGRAM_HOME_CHANNEL", "-100777")
        self._quick_setup()
        assert "home_channel" not in (load_config().get("platforms") or {}).get("telegram", {})

    def test_an_owner_who_is_not_allowed_is_not_the_home(self, monkeypatch):
        from hermes_cli.config import load_config

        monkeypatch.setenv("NC_HERMES", "1")
        self._quick_setup(allowed=("555",))
        assert "home_channel" not in (load_config().get("platforms") or {}).get("telegram", {})

    def test_elsewhere_quick_setup_sets_no_home(self, monkeypatch):
        from hermes_cli.config import load_config, load_env

        monkeypatch.delenv("NC_HERMES", raising=False)
        self._quick_setup()
        assert "home_channel" not in (load_config().get("platforms") or {}).get("telegram", {})
        assert "TELEGRAM_HOME_CHANNEL" not in load_env()
