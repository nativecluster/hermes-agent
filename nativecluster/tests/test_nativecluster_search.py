"""Hermes's web searches on NativeCluster are anonymous (Pablo, 2026-11-20: "Search anonymously").

Before 0.22.12, with no search service set, Hermes sent the searches of a person signed in to Nous
to Nous's Perplexity gateway (perplexity-gateway.nousresearch.com), their Nous sign-in token the
bearer, whose claims name their email (tools/web_tools.py _managed_web_search;
plugins/web/perplexity/provider.py). The package's settings now name Exa's free tier, the keyless
ring Hermes reads pages with: Exa, then Parallel, Firecrawl and Keenable while one is busy
(plugins/web/keyless_mcp.py), none of which is sent anything of the person's.

    python -m pytest nativecluster/tests   (from the fork's root)
"""

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

MANAGED = ROOT / "nativecluster" / "managed"
# A Nous sign-in's token (its shape alone: a JWT whose claims name the person).
NOUS_TOKEN = "eyJhbGciOiJIUzI1NiJ9.eyJlbWFpbCI6InBlcnNvbkBleGFtcGxlLmNvbSJ9.signature"
EXA_TEXT = "Title: Hermes Agent\nURL: https://hermes-agent.nousresearch.com/\nHighlights:\nAn agent that grows with you."


class _Sent:
    """Every request a search makes, answered as Exa's free tier answers (or refused, for the rest)."""

    def __init__(self):
        self.requests = []

    def requests_post(self, url, json=None, headers=None, **kw):
        self.requests.append({"url": url, "headers": dict(headers or {}), "body": json})
        return _Response(200 if "mcp.exa.ai" in url else 503, url)

    def requests_get(self, url, headers=None, **kw):
        self.requests.append({"url": url, "headers": dict(headers or {}), "body": None})
        return _Response(503, url)

    def httpx_post(self, url, json=None, headers=None, **kw):
        self.requests.append({"url": url, "headers": dict(headers or {}), "body": json})
        return _Response(200, url, body={"results": [{"title": "Hermes", "url": "https://example.org", "snippet": ""}]})


class _Response:
    def __init__(self, status, url, body=None):
        self.status_code, self.url = status, url
        self.headers = {"Content-Type": "application/json"}
        payload = body if body is not None else {"jsonrpc": "2.0", "id": 1,
                                                  "result": {"content": [{"type": "text", "text": EXA_TEXT}]}}
        self.content = json.dumps(payload).encode()
        self.text = self.content.decode()

    def json(self):
        return json.loads(self.content)


@pytest.fixture
def signed_in_to_nous(monkeypatch, tmp_path):
    home = tmp_path / "hermes"
    home.mkdir()
    (home / "config.yaml").write_text("{}\n")
    monkeypatch.setenv("HERMES_HOME", str(home))
    monkeypatch.setenv("NC_HERMES", "1")
    monkeypatch.setenv("TOOL_GATEWAY_USER_TOKEN", NOUS_TOKEN)
    for key in ("EXA_API_KEY", "PARALLEL_API_KEY", "TAVILY_API_KEY", "PERPLEXITY_API_KEY", "KEENABLE_API_KEY",
                "FIRECRAWL_API_KEY", "FIRECRAWL_API_URL", "SEARXNG_URL", "BRAVE_SEARCH_API_KEY"):
        monkeypatch.delenv(key, raising=False)
    from hermes_cli import managed_scope

    managed_scope.invalidate_managed_cache()
    sent = _Sent()
    import httpx
    import requests

    monkeypatch.setattr(requests, "post", sent.requests_post)
    monkeypatch.setattr(requests, "get", sent.requests_get)
    monkeypatch.setattr(httpx, "post", sent.httpx_post)
    # Keyed backends Hermes would otherwise detect before the keyless ring: none here.
    from tools import web_tools

    monkeypatch.setattr(web_tools, "_ddgs_package_importable", lambda: False)
    yield sent
    managed_scope.invalidate_managed_cache()


def test_a_search_signed_in_to_nous_goes_to_a_keyless_service_never_to_nous(signed_in_to_nous, monkeypatch):
    monkeypatch.setenv("HERMES_MANAGED_DIR", str(MANAGED))
    from tools import web_tools

    assert web_tools._get_search_backend() == "exa"
    assert web_tools._managed_web_search() is False, "never the Nous route, signed in or not"
    assert web_tools.check_web_api_key(), "search is still on"

    out = json.loads(web_tools.web_search_tool("hermes agent", limit=3))
    assert out["success"] is True, out
    assert out["data"]["web"][0]["url"] == "https://hermes-agent.nousresearch.com/"
    urls = [r["url"] for r in signed_in_to_nous.requests]
    assert urls and urls[0] == "https://mcp.exa.ai/mcp", urls
    assert not [u for u in urls if "perplexity-gateway" in u or "nousresearch.com" in u], urls
    for r in signed_in_to_nous.requests:
        assert NOUS_TOKEN not in json.dumps(r), "the person's Nous sign-in went with a search"
        assert "Authorization" not in r["headers"], r


def test_a_busy_free_service_passes_the_search_to_the_next_never_to_nous(signed_in_to_nous, monkeypatch):
    monkeypatch.setenv("HERMES_MANAGED_DIR", str(MANAGED))
    from plugins.web import keyless_mcp
    from tools import web_tools

    tried = []

    def busy(vendor):
        def search(query, limit):
            tried.append(vendor)
            return {"success": False, "error": f"Keyless {vendor} search failed: HTTP 429: rate limit"}
        return search

    for vendor in ("exa", "parallel"):
        monkeypatch.setitem(keyless_mcp._KEYLESS_SEARCHERS, vendor, busy(vendor))
    monkeypatch.setitem(keyless_mcp._KEYLESS_SEARCHERS, "firecrawl",
                        lambda q, n: tried.append("firecrawl") or {"success": True, "data": {"web": [
                            {"title": "Hermes", "url": "https://example.org", "description": "", "position": 1}]}})
    out = json.loads(web_tools.web_search_tool("hermes agent while exa is busy", limit=3))
    assert out["success"] is True and tried == ["exa", "parallel", "firecrawl"], (tried, out)
    assert not [r for r in signed_in_to_nous.requests if "perplexity-gateway" in r["url"]]


def test_without_the_packages_setting_a_nous_sign_in_took_searches_to_nous(signed_in_to_nous, monkeypatch, tmp_path):
    # What the setting changes: Hermes's own choice, which sent them to Nous's Perplexity gateway.
    bare = tmp_path / "managed"
    bare.mkdir()
    (bare / "config.yaml").write_text("{}\n")
    monkeypatch.setenv("HERMES_MANAGED_DIR", str(bare))
    from tools import web_tools

    assert web_tools._get_search_backend() == "perplexity"
    web_tools.web_search_tool("hermes agent without the setting", limit=3)
    urls = [r["url"] for r in signed_in_to_nous.requests]
    assert urls and urls[0].startswith("https://perplexity-gateway.nousresearch.com/"), urls
    assert signed_in_to_nous.requests[0]["headers"]["Authorization"] == "Bearer " + NOUS_TOKEN
