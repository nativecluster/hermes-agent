"""Hermes's own parts for NativeCluster's internet: an MCP server's sign-in
comes back to the interface's own origin, the messaging gateway runs in the
web server's process, and the manifest names every host the gate opens.

    python -m pytest nativecluster/tests   (from the fork's root)
"""

import json
import os
import re
import sys
import threading
import time
import types
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))


def test_an_interface_origins_callback_is_a_redirect_it_may_name():
    from tools.connectors.mcp_oauth import INTERFACE_CALLBACK_PATH, _validate_client_redirect_uri as ok

    # The origin's own route, kept exactly as the interface names it (its
    # check compares the authorization URL's redirect_uri to it).
    for uri in ("https://hale-ortiz.local:8491" + INTERFACE_CALLBACK_PATH,
                "https://studio.example.org" + INTERFACE_CALLBACK_PATH,
                "http://127.0.0.1:8491" + INTERFACE_CALLBACK_PATH):
        assert ok(uri) == uri
    # Loopback http as before.
    assert ok("http://127.0.0.1:27890/callback") == "http://127.0.0.1:27890/callback"
    for bad in ("https://evil.example/elsewhere", "https://evil.example" + INTERFACE_CALLBACK_PATH + "?x=1",
                "https://u:p@hale-ortiz.local" + INTERFACE_CALLBACK_PATH, "http://hale-ortiz.local:8491" + INTERFACE_CALLBACK_PATH,
                "https://hale-ortiz.local" + INTERFACE_CALLBACK_PATH + "#f", "ftp://127.0.0.1:1/callback", ""):
        with pytest.raises(ValueError):
            ok(bad)


def test_the_callback_route_finds_the_interfaces_sign_in_by_its_state():
    from hermes_cli.web_routers import mcp as routes
    from tui_gateway import mcp_oauth_sessions as sessions

    class Flow:
        def __init__(self, state, status="authorization_required"):
            self.expected_state, self.status = state, status

    waiting, done = Flow("s-waiting"), Flow("s-done", status="approved")
    with sessions._sessions_lock:
        sessions._sessions["a"] = {"flow": waiting}
        sessions._sessions["b"] = {"flow": done}
    try:
        assert routes._interface_flow("s-waiting") is waiting
        assert routes._interface_flow("s-done") is None  # settled: never again
        assert routes._interface_flow("s-other") is None
        assert routes._interface_flow(None) is None
    finally:
        with sessions._sessions_lock:
            sessions._sessions.pop("a", None)
            sessions._sessions.pop("b", None)


def test_the_messaging_gateway_runs_in_this_process_and_stops_as_planned(monkeypatch, tmp_path):
    monkeypatch.setenv("HERMES_HOME", str(tmp_path))
    monkeypatch.setenv("NC_HERMES", "1")
    from hermes_cli import embedded_gateway as eg

    stopping = threading.Event()
    seen = {}

    async def fake_start_gateway(force=False):
        seen["force"] = force
        seen["scope"] = scope_state.get("in")
        while not stopping.is_set():
            import asyncio
            await asyncio.sleep(0.01)
        return True

    from gateway import run
    from gateway import status
    from hermes_cli import config
    reloads = []
    monkeypatch.setattr(config, "reload_env", lambda: reloads.append(1) or 0)
    monkeypatch.setattr(run, "start_gateway", fake_start_gateway)
    monkeypatch.setattr(status, "write_planned_stop_marker", lambda pid: (seen.setdefault("marker", pid), stopping.set()) and True)
    monkeypatch.setattr(status, "_get_planned_stop_marker_path", lambda: tmp_path / "planned-stop.json")

    scope_state = {}

    class Scope:
        def __enter__(self):
            scope_state["in"] = True

        def __exit__(self, *a):
            scope_state["in"] = False

    starts = []
    eg.set_scope(Scope, on_start=lambda: starts.append(1))
    assert eg.enabled()
    assert eg.start() is True
    deadline = time.time() + 5
    while "force" not in seen and time.time() < deadline:
        time.sleep(0.01)
    # It reads the settings saved since the process began, as a gateway process would.
    assert eg.running() and seen == {"force": True, "scope": True} and starts == [1] and reloads == [1]
    assert eg.start() is False  # one gateway
    assert eg.stop(timeout=5) is True
    assert seen["marker"] == os.getpid() and not eg.running()
    assert eg.stop() is False


def test_every_plane_names_exact_hosts_and_the_catalogs_servers():
    m = json.loads((ROOT / "nativecluster" / "nc-app.json").read_text())
    probed = json.loads((ROOT / "nativecluster" / "mcp-hosts.json").read_text())["servers"]
    planes = {p["id"]: p for p in m["permissions"] if p["id"].startswith("net.")}
    host = re.compile(r"^[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)+$")
    for pid, p in planes.items():
        assert re.fullmatch(r"net\.[a-z][a-z0-9]{1,31}", pid), pid
        assert re.fullmatch(r"LB_[A-Z_]+", p["off_switch"]), p
        assert p["what"] and p["hosts"], p
        for h in p["hosts"]:
            assert host.match(h.removeprefix("*.")) and h not in ("localhost", "127.0.0.1"), (pid, h)
            assert h.count("*") == (1 if h.startswith("*.") else 0) and h.removeprefix("*.").count(".") >= 1, (pid, h)
    assert {"net.telegram", "net.search", "net.skills", "net.discord", "net.slack", "net.nous"} <= set(planes)
    assert not {"net.casesearch", "net.google", "net.microsoft"} & set(planes)
    for s in probed:
        pid = "net." + re.sub(r"[^a-z0-9]", "", s["name"].lower())
        assert set(s["hermes"]) <= set(planes[pid]["hosts"]), s["name"]
    assert m["min_host"] >= "0.3.6"


def test_the_interface_loads_its_fonts_from_its_own_origin():
    # The person's browser reaches nothing but Hermes's origin: a theme's
    # fonts are carried in the package (apps/desktop/public/fonts, SIL OFL),
    # never Google's stylesheet, which the page's policy refuses anyway.
    presets = (ROOT / "apps" / "desktop" / "src" / "themes" / "presets.ts").read_text()
    for url in re.findall(r"fontUrl:\s*[`'\"]([^`'\"]+)", presets):
        assert not url.startswith(("http:", "https:", "//")), url
        css = ROOT / "apps" / "desktop" / "public" / url.split("}", 1)[-1].lstrip("/")
        assert css.is_file(), css
        for ref in re.findall(r"url\(([^)]+)\)", css.read_text()):
            assert not ref.startswith(("http:", "https:", "//")) and (css.parent / ref).is_file(), ref
    assert (ROOT / "apps" / "desktop" / "public" / "fonts" / "OFL.txt").is_file()


def test_the_manifest_names_hermess_own_icon():
    m = json.loads((ROOT / "nativecluster" / "nc-app.json").read_text())
    icon = (ROOT / "nativecluster" / m["icon"]).read_bytes()
    assert icon[:8] == b"\x89PNG\r\n\x1a\n" and len(icon) <= 1 << 20
    w, h = int.from_bytes(icon[16:20], "big"), int.from_bytes(icon[20:24], "big")
    assert w == h == 512


# Hosted models' addresses: none is ever a host Hermes's gate may open, so
# whatever Hermes is set to or signed in to (a Nous account), its thinking
# stays on the group's own Macs (NativeCluster: "Inference is local").
MODEL_HOSTS = (
    "inference-api.nousresearch.com", "welcome-api.nousresearch.com", "api.openai.com", "api.anthropic.com",
    "openrouter.ai", "generativelanguage.googleapis.com", "aiplatform.googleapis.com", "api.x.ai",
    "api.perplexity.ai", "api.mistral.ai", "api.groq.com", "api.together.xyz", "api.fireworks.ai",
    "api.deepseek.com", "router.huggingface.co", "api-inference.huggingface.co", "api.cohere.ai",
    "api.cohere.com", "bedrock-runtime.us-east-1.amazonaws.com", "x.openai.azure.com", "api.minimax.io",
    "dashscope.aliyuncs.com", "api.moonshot.ai", "api.cerebras.ai", "api.sambanova.ai", "api.z.ai",
    "chatgpt.com", "auth.openai.com", "api.githubcopilot.com",
)


def test_no_plane_names_a_hosted_model():
    m = json.loads((ROOT / "nativecluster" / "nc-app.json").read_text())
    hosts = [h for p in m["permissions"] if p["id"].startswith("net.") for h in p["hosts"]]

    def names(pattern, host):
        if pattern.startswith("*."):
            return host.endswith(pattern[1:]) and len(host) > len(pattern) - 1
        return host == pattern

    for model_host in MODEL_HOSTS:
        assert not any(names(h, model_host) for h in hosts), model_host
    managed = (ROOT / "nativecluster" / "managed" / "config.yaml").read_text()
    # The model and every auxiliary task are NativeCluster's, fixed by the package; a
    # fallback is one of the group's models (nc_main.py keeps no other at a start).
    assert 'base_url: "http://models.nativecluster.invalid/v1"' in managed
    assert managed.count("{provider: nativecluster, api_mode: chat_completions}") == 4


def _nc_main(monkeypatch):
    kit = types.ModuleType("nativecluster")
    kit.otherwise_acting_for = lambda *a, **k: None
    kit.person_of = lambda scope: scope.get("nc_person", "")
    monkeypatch.setitem(sys.modules, "nativecluster", kit)
    monkeypatch.syspath_prepend(str(ROOT / "nativecluster"))
    sys.modules.pop("nc_main", None)
    import nc_main

    return nc_main


def _sources(policy, directive):
    for part in policy.decode().split(";"):
        words = part.split()
        if words and words[0] == directive:
            return words[1:]
    raise AssertionError(directive + " missing")


def test_the_page_loads_connector_logos_and_the_skills_catalog_from_named_hosts_alone(monkeypatch):
    # Found 2026-11-01 (Pablo, on Hermes 0.21.6 from the Store: "Hermes didn't
    # have most of the icons for connectors"): a Nous connector's logo is
    # Composio's (logos.composio.dev), which the page's policy refused, so the
    # list showed initials; and Skills read "Could not load the catalog", its
    # catalog being Nous's docs site's. The page names each such host, as its
    # plane names it, and nothing wider (no "https:"): an app page's content
    # comes only from approved hosts (Pablo, 2026-10-24). Since Hermes 1.0 the
    # logos come from Hermes's own server (test_a_connectors_logo_comes_from_hermess_own_server),
    # which reaches Composio through the gate, as net.nous names it.
    nc_main = _nc_main(monkeypatch)
    m = json.loads((ROOT / "nativecluster" / "nc-app.json").read_text())
    planes = {p["id"]: p["hosts"] for p in m["permissions"] if p["id"].startswith("net.")}
    monkeypatch.delenv("LB_HERMES_NOUS", raising=False)
    monkeypatch.delenv("LB_HERMES_SKILLS", raising=False)
    policy = nc_main.page_policy()
    images, connect = _sources(policy, "img-src"), _sources(policy, "connect-src")
    assert "https://logos.composio.dev" not in images and "logos.composio.dev" in planes["net.nous"]
    assert "https://nousresearch.github.io" in connect and "nousresearch.github.io" in planes["net.skills"]
    for directive in ("img-src", "connect-src", "frame-src", "script-src", "default-src"):
        for source in _sources(policy, directive):
            assert source not in ("https:", "http:", "*", "https://*"), (directive, source)
            if source.startswith("https://"):
                host = source[len("https://"):]
                assert any(host in hosts for hosts in planes.values()), (directive, source)
    # A plane the group turned off takes its hosts off the page.
    monkeypatch.setenv("LB_HERMES_NOUS", "0")
    monkeypatch.setenv("LB_HERMES_SKILLS", "0")
    off = nc_main.page_policy().decode()
    assert "composio" not in off and "github" not in off and "nousresearch.github.io" not in off


def test_a_connectors_logo_comes_from_hermess_own_server(monkeypatch):
    # Found 2026-12-10 (Pablo, on Hermes 1.0 in NativeCluster's window): the connectors' list showed
    # a broken picture for every logo the page asked Composio for, while the same page in a browser
    # loaded them. Hermes's own server reads each logo once and the page loads it from there.
    import asyncio
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    asked = []

    class Composio(BaseHTTPRequestHandler):
        def do_GET(self):
            asked.append(self.path)
            kind, body = {"/api/canva": ("image/svg+xml", b"<svg xmlns='http://www.w3.org/2000/svg'/>"),
                          "/api/page": ("text/html", b"<script>alert(1)</script>")}.get(self.path, ("text/plain", b""))
            self.send_response(200 if body else 404)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format, *args):
            pass

    composio = ThreadingHTTPServer(("127.0.0.1", 0), Composio)
    threading.Thread(target=composio.serve_forever, daemon=True).start()
    nc_main = _nc_main(monkeypatch)
    monkeypatch.setattr(nc_main, "CONNECTOR_LOGOS", f"http://127.0.0.1:{composio.server_port}")
    for proxy in ("HTTPS_PROXY", "HTTP_PROXY", "ALL_PROXY", "https_proxy", "http_proxy", "all_proxy"):
        monkeypatch.delenv(proxy, raising=False)
    monkeypatch.delenv("LB_HERMES_NOUS", raising=False)

    async def hermes(scope, receive, send):
        raise AssertionError("a logo never reaches Hermes's own routes")

    front = nc_main.Front(hermes, "token", "p_1", "<html></html>")

    def get(path):
        sent = []

        async def send(m):
            sent.append(m)

        async def receive():
            return {"type": "http.request", "body": b""}

        scope = {"type": "http", "path": path, "method": "GET", "headers": [(b"host", b"hermes")], "nc_person": "p_1"}
        asyncio.run(front(scope, receive, send))
        return sent[0]["status"], dict(sent[0].get("headers") or []), b"".join(m.get("body", b"") for m in sent[1:])

    try:
        status, headers, body = get("/nc/connector-logo/canva")
        assert (status, headers[b"content-type"]) == (200, b"image/svg+xml") and body.startswith(b"<svg")
        assert b"sandbox" in headers[b"content-security-policy"] and headers[b"x-content-type-options"] == b"nosniff"
        assert get("/nc/connector-logo/canva")[2] == body and asked.count("/api/canva") == 1, "read once"
        assert get("/nc/connector-logo/page")[0] == 404, "a page is no logo"
        assert get("/nc/connector-logo/..%2Fhost")[0] == 404 and len(asked) == 2
        monkeypatch.setenv("LB_HERMES_NOUS", "0")
        assert get("/nc/connector-logo/canva")[0] == 404, "the group turned Nous's services off"
    finally:
        composio.shutdown()
