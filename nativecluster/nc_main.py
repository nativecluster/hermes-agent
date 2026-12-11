"""Hermes on NativeCluster: the program the host starts.

NativeCluster starts this on its own socket (LB_APP_SOCKET), inside the app
sandbox, with the person's signed ticket on every request. It runs Hermes's
own web server (hermes_cli.web_server, the backend Hermes's desktop app
speaks to) in this one process, behind the NativeCluster kit's ticket check,
and serves Hermes's own desktop interface (apps/desktop, built, in desktop/)
with a browser bridge in place of Electron's (nc-bridge.js); chat.html, a
plain page on the same protocol, stays at /simple. Every model call goes
through the kit's transport to the host's one waiting line; nothing reaches
the internet.

Hermes is made for each person (nc-app.json's per_person): NativeCluster
runs one process of it for each person who uses it, each in that person's
own data folder and told whom it is for (NC_APP_PERSON), so one person's
Hermes, its agent's shell included, never reaches another person's
conversations, memory or accounts. This process answers its person alone.
"""

import asyncio
import functools
import hashlib
import json
import mimetypes
import os
import re
import secrets
import sys
import threading
from pathlib import Path
from urllib.parse import parse_qsl, urlsplit

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [os.path.join(HERE, "src"), os.path.join(HERE, "vendor")]

import nativecluster as nc

MANIFEST = os.path.join(HERE, "nc-app.json")
PAGE_PATHS = ("/", "/index.html")
SIMPLE_PATH = "/simple"
BRIDGE_PATH = "/nc-bridge.js"
DESKTOP = os.path.join(HERE, "desktop")
# The interface's page loads and reaches nothing but this origin, and one
# frame: the Skills Hub's picker, Nous's own page, which the Skills Hub's
# permission (net.skills) names, and only while it is on.
SKILLS_HUB = "https://hermes-agent.nousresearch.com"


# What the page loads from elsewhere: only hosts the manifest names, each while
# its plane is on (Pablo, 2026-10-24: an app page's content comes only from
# approved hosts). A Nous connector's logo is Composio's (net.nous), which this
# process reads and the page loads from this origin (CONNECTOR_LOGO_PATH). The
# Skills Hub's catalogs and their cards' pictures are Nous's docs site and
# GitHub's (net.skills; app/capabilities/catalog/catalog-data.ts): Skills read
# "Could not load the catalog" while connections were this origin's alone. An
# MCP catalog server's mark is Hermes's own glyph for it, else its initial, as
# in Hermes's desktop app. Scripts stay this origin's own.
CONNECTOR_LOGOS = "https://logos.composio.dev"
SKILLS_CATALOG = "https://nousresearch.github.io"
SKILLS_IMAGES = "https://github.com https://raw.githubusercontent.com https://*.githubusercontent.com"


# A connector's logo, read here from Composio through NativeCluster's gate and served from this
# origin. Hermes 1.0's connectors list in NativeCluster's window showed a broken picture for every
# logo the page asked Composio for (Pablo, 2026-12-10), while the same page in a browser loaded
# them. The page now loads no logo from elsewhere, and the logo is a picture alone: its policy runs
# nothing, should someone open its address.
CONNECTOR_LOGO_PATH = "/nc/connector-logo/"
CONNECTOR_SLUG = re.compile(r"[a-z0-9][a-z0-9_-]{0,63}")
LOGO_MAX = 512 * 1024
LOGO_TYPES = ("image/svg+xml", "image/png", "image/jpeg", "image/webp", "image/gif")
LOGO_POLICY = b"default-src 'none'; style-src 'unsafe-inline'; sandbox"
_logos: dict = {}


@functools.cache
def _logo_client():
    import httpx

    # Its proxy is the gate's (HTTPS_PROXY); kept alive, as a list asks for dozens at once.
    return httpx.Client(timeout=10, limits=httpx.Limits(max_connections=8))


def connector_logo(slug):
    """A connector's logo as (content type, bytes), or None: kept from the first read."""
    if slug in _logos:
        return _logos[slug]
    import httpx

    try:
        with _logo_client().stream("GET", f"{CONNECTOR_LOGOS}/api/{slug}") as r:
            ctype = r.headers.get("content-type", "").split(";")[0].strip().lower()
            if r.status_code != 200 or ctype not in LOGO_TYPES:
                return None
            body = b""
            for chunk in r.iter_bytes():
                body += chunk
                if len(body) > LOGO_MAX:
                    return None
    except httpx.HTTPError:
        return None
    _logos[slug] = (ctype.encode("latin-1"), body)
    return _logos[slug]


def page_policy():
    skills = os.environ.get("LB_HERMES_SKILLS") != "0"
    frames = "'self' blob: data:" + (" " + SKILLS_HUB if skills else "")
    images = "'self' data: blob:" + (" " + SKILLS_IMAGES if skills else "")
    # data: reaches no host: an attached image's thumbnail is decoded from its
    # own data URL (apps/desktop's lib/image-resize.ts fetches it), which
    # connect-src 'self' refused, leaving the chip blank (2026-11-23).
    connect = "'self' data:" + (" " + SKILLS_CATALOG if skills else "")
    return ("default-src 'self'; script-src 'self' 'unsafe-inline' 'wasm-unsafe-eval' blob:; "
            "style-src 'self' 'unsafe-inline'; img-src " + images + "; font-src 'self' data:; "
            "media-src 'self' data: blob:; connect-src " + connect + "; frame-src " + frames + "; "
            "worker-src 'self' blob:; object-src 'none'; base-uri 'self'; form-action 'self'").encode()
TURN_PATH = "/nc/turn"
# The terminal panel's own terminals (nc-bridge.js's terminal), each a shell
# in a terminal of this process's own, which NativeCluster's sandbox allows
# only to an app the group let in with the terminal item (nc-app.json).
TERMINAL_PATH = "/nc/terminal"
# What the person attaches in the window (Files…, Folder…, Images…, Paste
# image, a file dropped on the message box, a long paste): its bytes, saved
# in their Files folder where Hermes can read them
# (hermes_cli/nativecluster_attach.py), since a path elsewhere on the Mac is
# one the sandbox keeps Hermes from opening.
ATTACH_PATH = "/nc/attach"
# A job handed to this computer as the main by its person's own computer
# (NativeCluster's host, POST /nc/v1/hand; docs/plans/jobs-on-the-main.md).
HAND_PATH = "/nc/v1/hand"
HAND_MAX = 256 * 1024
# The window's own preferences (layout, accent, density, the order of its agents, and which of
# Hermes's welcome and tips the person has seen): Hermes keeps them in its machine's preferences
# file, which native Desktop reaches through its preload and a browser through Hermes's Webapp. The
# web view NativeCluster opens Hermes in keeps nothing between opens, and the surface Hermes serves
# here offers no such route, so nc-bridge.js reaches the person's own file (the root of their
# HERMES_HOME, hermes_cli/ui_preferences.py) here, and the page is served with it (_desktop).
PREFERENCES_PATH = "/nc/ui-preferences"
PREFERENCES_MAX = 4 * 1024 * 1024
CONVERSATION_ID = re.compile(r"[A-Za-z0-9_.:-]{1,80}")
LOOPBACK = b"127.0.0.1"


def _setup(launched):
    """Hermes's environment, before any of Hermes is imported: its home in
    the app's data folder, its settings fixed by the package, its sockets in
    the folder the host gives for them, and a session token only this
    process knows (the gate adds it; the page never holds it)."""
    data = launched.data_dir
    home = os.path.join(data, "hermes")
    os.makedirs(home, exist_ok=True)
    token = secrets.token_urlsafe(32)
    os.environ.update({
        "NC_HERMES": "1",
        "HERMES_HOME": home,
        "HERMES_REAL_HOME": data,
        "HERMES_WRITE_SAFE_ROOT": data,
        "HERMES_MANAGED_DIR": os.path.join(HERE, "managed"),
        "HERMES_DASHBOARD_SESSION_TOKEN": token,
        "HERMES_GATEWAY_LOCK_DIR": os.path.join(home, "locks"),
        "HERMES_SKIP_NODE_BOOTSTRAP": "1",
        "HERMES_DISABLE_LAZY_INSTALLS": "1",
        "HERMES_STARTUP_WATCHDOG": "0",
        "TIRITH_ENABLED": "false",
        "HERMES_SERVE_HEADLESS": "1",
        "HERMES_NC_SOCKETS": nc.sockets_dir() or os.path.join(data, ".tmp"),
        # Hermes's MCP catalog and optional skills, from inside the package.
        "HERMES_OPTIONAL_MCPS": os.path.join(HERE, "src", "optional-mcps"),
        "HERMES_OPTIONAL_SKILLS": os.path.join(HERE, "src", "optional-skills"),
        # Its internet is NativeCluster's gate (HTTPS_PROXY): Telegram is
        # reached by name through it, never by addresses Hermes would look
        # up itself over DNS-over-HTTPS (dns.google, which no plane names).
        "HERMES_TELEGRAM_DISABLE_FALLBACK_IPS": "1",
    })
    # No Nous guest identity: Nous's portal asks a guest for a proof of work
    # this Hermes does not do (2026-10-24), so its connectors take a Nous
    # account's sign-in (a device code, in the interface).
    for name in ("HERMES_TUI_TOOLSETS", "HERMES_REVISION", "HERMES_GUEST_ONBOARDING",
                 "HERMES_CA_BUNDLE", "REQUESTS_CA_BUNDLE", "CURL_CA_BUNDLE"):
        os.environ.pop(name, None)
    # Certificates from inside the package: Hermes otherwise names the
    # system's (/etc/ssl/cert.pem), which the sandbox does not let it read,
    # and every client it builds fails before it sends a byte.
    import certifi

    os.environ["SSL_CERT_FILE"] = certifi.where()
    # `hermes` in the agent's terminal and the terminal panel's: Hermes's own command line
    # (bin/hermes), first on the PATH they get. Without it the agent reached for
    # `PYTHONPATH=... python3 -m hermes_cli.main`, which ran from Files, where a folder it had
    # made named `nativecluster` stood in for the kit (2026-11-17).
    os.environ["PATH"] = os.pathsep.join([os.path.join(HERE, "bin")] + [
        p for p in os.environ.get("PATH", "").split(os.pathsep) if p and p != os.path.join(HERE, "bin")])
    _person_config(home)
    _work_folder(data)
    return token


# Where Hermes works for its person: a folder of their own in their data
# folder, as Hermes's desktop app works in its person's home folder (its
# backend started there, TERMINAL_CWD naming it: electron/main.ts), never
# the data folder itself, whose name is the host's id for them (p_<hex>),
# which the interface would show as the folder it works in. Its tools, its
# terminal and each new conversation start there; Hermes's home (its
# conversations, memory and settings) and everything else in the data
# folder stay where they are, and a conversation keeps the folder it began
# in.
WORK_FOLDER = "Files"


def _work_folder(data):
    work = os.path.join(data, WORK_FOLDER)
    os.makedirs(work, exist_ok=True)
    os.environ["TERMINAL_CWD"] = work
    os.chdir(work)
    return work


# Hermes needs a window of at least 64,000 tokens. The host says the
# window each of the group's models runs in; Hermes is given the one of the
# model its person picked (hermes_cli/nativecluster_models.py's
# context_length, what Settings → Model shows), the hardware's measure
# rather than a number of the package's (Pablo, 2026-10-29: "Our system
# ideally is smart enough to know what the capacity of the system is"). Each
# turn's start asks the host for it again, as Macs join or leave the cluster
# (hermes_cli/nativecluster_models.py follow_window), and a conversation is
# condensed as it nears 75% of it (FIRST_SETTINGS' compression.threshold).
WINDOW_MIN = 64000


# Where a person's Hermes starts, as Hermes's own settings they may change
# (the package fixes only models and the internet: managed/config.yaml):
# a conversation's title is the instant one from its first message (a
# model's would take the engine's warm place for the conversation, and its
# second message would read everything again); no background review between
# turns (each is a model call at the person's place in the line); code runs
# with the Python Hermes carries (a project's own is not in the sandbox).
FIRST_SETTINGS = (
    # Usage stats stay off (managed/config.yaml), so their question is answered
    # (hermes_cli/observability/shared_metrics_consent.py: an answer and its
    # offer_version settle it) and never asked.
    (("telemetry", "shared_metrics", "enabled"), False),
    (("telemetry", "shared_metrics", "send"), False),
    (("telemetry", "shared_metrics", "offer_version"), 2),
    (("auxiliary", "title_generation", "model_upgrade_enabled"), False),
    (("auxiliary", "background_review", "enabled"), False),
    # Hermes's helper tasks on NativeCluster's tasks (nc-app.json): the agent's
    # best reads images and condenses conversations, assist's names them and
    # judges a command's risk. Their provider is fixed to the group's models
    # (managed/config.yaml); the model is the person's to change in Settings →
    # Model → Auxiliary models, among the group's models alone.
    (("auxiliary", "vision", "model"), "agent"),
    (("auxiliary", "compression", "model"), "agent"),
    (("auxiliary", "approval", "model"), "assist"),
    # A command's risk is judged by a call that waits in NativeCluster's line
    # like any other: Hermes's 30 s gave up while the group's Macs were busy
    # (six times on 2026-11-13), and the command then waited for its person
    # and was refused. Five minutes, the person's to change.
    (("auxiliary", "approval", "timeout"), 300),
    (("auxiliary", "title_generation", "model"), "assist"),
    (("code_execution", "mode"), "strict"),
    # A model picked with /model, the CLI's or a messaging chat's, is the person's from then on, as a
    # pick in the window's menu is (Pablo, 2026-11-18: "whenever I open Hermes' it switches the
    # model that I had been using. It doesn't remember when I switch models"). Hermes keeps a plain
    # pick to its session unless this is on (hermes_cli/model_switch.py resolve_persist_behavior,
    # #86414); --session and --once still keep one to its session. The person's to turn off.
    (("model", "persist_switch_by_default"), True),
    # A conversation is condensed as it nears 75% of the window NativeCluster gives its model, read
    # from the host at each turn's start (Pablo, 2026-11-23: "When it approaches 75% of context
    # window, as given by nativecluster, since on every computer the context window is dynamic").
    # Hermes's own 50% is raised to 75% only below 512K tokens (agent/context_compressor.py); this
    # holds at every window. The person's to change in Settings.
    (("compression", "threshold"), 0.75),
)


# The plugin that makes a refusal from NativeCluster's line final
# (plugins/nativecluster_line): on in the person's own list of plugins at
# every start, beside any they turn on, since the package's managed scope
# would replace that whole list.
LINE_PLUGIN = "nativecluster_line"


def _person_config(home):
    """The person-level config Hermes reads beside the package's: its
    first settings where the person set none, the agent's model (the
    group's best for its task until the person picks another of the
    group's, hermes_cli/nativecluster_models.py), model.context_length
    the window the host names for that model, and the line's plugin on at
    every start; the rest is theirs, kept."""
    import hermes_yaml as yaml  # Hermes's own YAML (ruamel underneath): the package carries no PyYAML
    from hermes_cli import nativecluster_models as ncm

    offered = ncm.offered()
    path = os.path.join(home, "config.yaml")
    try:
        with open(path, encoding="utf-8") as f:
            config = yaml.safe_load(f) or {}
    except (OSError, yaml.YAMLError):
        config = {}
    if not isinstance(config, dict):
        config = {}
    changed = False
    for keys, value in FIRST_SETTINGS:
        node = config
        for k in keys[:-1]:
            if not isinstance(node.get(k), dict):
                node[k] = {}
            node = node[k]
        if keys[-1] not in node:
            node[keys[-1]] = value
            changed = True
    if not isinstance(config.get("model"), dict):
        config["model"] = {}
    model = config["model"]
    picked, before = model.get(ncm.PICK_KEY), model.get("default")
    agent = _agent_model(before if before == picked else None, offered, before)
    if agent != model.get("default"):
        model["default"] = agent
        changed = True
    if ncm.PICK_KEY in model and picked != agent:
        # Not the person's pick (any more): the group's best, followed at each start.
        del model[ncm.PICK_KEY]
        changed = True
    for key in ("fallback_providers", "fallback_model"):
        # A fallback is one of the group's models, as Settings → Model offers
        # them; one a hand wrote for another provider is dropped.
        chain = config.get(key)
        if key not in config or chain in (None, []):
            continue
        entries = chain if isinstance(chain, list) else [chain]
        kept = [e for e in entries if isinstance(e, dict) and ncm.is_ours(str(e.get("provider") or ""), str(e.get("base_url") or ""))]
        if kept != entries:
            config[key] = kept if isinstance(chain, list) else (kept[0] if kept else None)
            changed = True
    length = _start_window(agent, before, model.get("context_length"))
    if model.get("context_length") != length:
        model["context_length"] = length
        changed = True
    if not isinstance(config.get("plugins"), dict):
        config["plugins"] = {}
    if not isinstance(config["plugins"].get("enabled"), list):
        config["plugins"]["enabled"] = []
    if LINE_PLUGIN not in config["plugins"]["enabled"]:
        config["plugins"]["enabled"].append(LINE_PLUGIN)
        changed = True
    if not changed:
        return
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        yaml.safe_dump(config, f, sort_keys=False)
    os.replace(tmp, path)


def _start_window(agent, before, kept):
    """The window the agent starts in (model.context_length): the one the host names for its model;
    while the host names none (it cannot be asked, or the model is not on any Mac yet), the last one
    it named, kept in config.yaml, when the model is still the one it was named for; else a window
    that holds Hermes's. Each turn's start then follows the host (follow_window)."""
    from hermes_cli import nativecluster_models as ncm

    length = ncm.window_for(agent)
    if not length:
        last = agent == before and isinstance(kept, int) and not isinstance(kept, bool) and kept > 0
        length = kept if last else ncm.WINDOW_UNKNOWN
    if length < WINDOW_MIN:
        print(f"hermes: the agent's model holds {length} tokens here; Hermes needs {WINDOW_MIN}", file=sys.stderr)
    return length


def _agent_model(picked, offered, current=None):
    """The agent's model at a start: the person's pick (model.default while
    model.nativecluster_pick names it, hermes_cli/nativecluster_models.py)
    while the group offers it, else the group's best, the first the host
    names, so a person who never picked follows the cluster's default as it
    changes (Pablo, 2026-11-13: "it also doesn't seem to remember our
    default model": before 0.22.10 the best a first start wrote was kept as
    if picked). A pick is kept while the host names no model at all (it
    cannot be asked, or this computer is away from the office): it is the
    person's, and the kit calls the best in its place meanwhile; so is the
    last best (current), and the task alone when there is none."""
    from hermes_cli import nativecluster_models as ncm

    task = ncm.TASK
    if not ncm.picks_supported():
        return task  # a kit that calls no pick: the task alone, NativeCluster's best
    if isinstance(picked, str) and picked.startswith(task + "/"):
        if not offered or picked[len(task) + 1:] in offered:
            return picked
    if offered:
        return ncm.pick(offered[0])
    # A model of some other provider's is never this package's.
    return current if isinstance(current, str) and current.startswith(task + "/") else task


async def _conversation_of(receive):
    """The conversation a turn's body names ({"conversation": "<Hermes's
    session id>"}), "" for none: an opaque id, never a word anyone wrote."""
    body = b""
    while len(body) < 4096:
        m = await receive()
        body += m.get("body", b"")
        if not m.get("more_body"):
            break
    try:
        c = json.loads(body or b"{}").get("conversation", "")
    except (ValueError, AttributeError):
        return ""
    return c if isinstance(c, str) and CONVERSATION_ID.fullmatch(c) else ""


def _desktop_file(path):
    """The file of the desktop interface a path names, None for none (or one
    outside its folder)."""
    rel = path.lstrip("/")
    if not rel or "\x00" in rel:
        return None
    full = os.path.normpath(os.path.join(DESKTOP, rel))
    if not full.startswith(DESKTOP + os.sep) or not os.path.isfile(full):
        return None
    return full


# The subprotocol a chat socket names its gateway ticket by (Hermes 0.22's client.ts).
GATEWAY_TICKET_PROTOCOL = "hermes-gateway-ticket."


def _native_ticket(purpose, scope="profile"):
    """A one-use ticket of the gateway's own for this Mac's user, as the desktop app
    mints on the gateway's private socket (gateway/control_socket.py's session-ticket):
    "interactive" for a chat socket, "native-http" for a request. None before the
    gateway's session authority is up (it answers 503 meanwhile)."""
    try:
        from gateway import run_api

        runner = run_api._ACTIVE_RUNNER
        authority = getattr(runner, "session_authority", None)
        store = getattr(runner, "session_ticket_store", None)
        if authority is None or store is None:
            return None
        return store.mint(profile_id=authority.profile_id, subject=f"uid:{os.getuid()}",
                          purpose=purpose, scope=scope)
    except Exception as e:
        print(f"hermes: a gateway ticket ({purpose}): {e}", file=sys.stderr)
        return None


# What a terminal's shell does not inherit: this process's own credentials.
TERMINAL_HIDDEN = ("HERMES_DASHBOARD_SESSION_TOKEN",)


def _terminal_env():
    env = {k: v for k, v in os.environ.items()
           if k not in TERMINAL_HIDDEN and not k.startswith(("LB_", "NC_APP_CRED"))}
    env["TERM"] = "xterm-256color"
    env.setdefault("LANG", "en_US.UTF-8")
    return env


async def _terminal(scope, receive, send):
    """One terminal for the panel over its socket, as the desktop app's own
    (node-pty) gives it: {"type": "started", id, cwd, shell} first, then
    {"type": "data"} out and {"type": "input"} / {"type": "resize"} in, and
    {"type": "exit"} when the shell ends. Its shell starts in the folder the
    panel names (Files by default), runs inside this process's sandbox, and
    ends when the socket closes."""
    import asyncio
    import codecs
    import fcntl
    import pty
    import signal
    import struct
    import termios

    if (await receive()).get("type") != "websocket.connect":
        return
    q = dict(parse_qsl((scope.get("query_string") or b"").decode("latin-1")))
    home = os.environ.get("TERMINAL_CWD") or os.getcwd()
    cwd = q.get("cwd") if q.get("cwd") and os.path.isdir(q.get("cwd")) else home
    shell = os.environ.get("SHELL") or "/bin/zsh"
    if not os.path.exists(shell):
        shell = "/bin/zsh"

    def size(cols, rows):
        return struct.pack("HHHH", max(1, int(rows or 24)), max(1, int(cols or 80)), 0, 0)

    await send({"type": "websocket.accept"})
    try:
        pid, fd = pty.fork()
    except OSError as e:
        # The sandbox this process started in decides, for as long as it
        # runs: an administrator's OK given since then counts from its next
        # start (NativeCluster 0.4.6 starts a running app again only for an
        # update or a stop of its own).
        why = e.strerror or str(e)
        await send({"type": "websocket.send", "text": json.dumps({"type": "error", "message": (
            "This Hermes may not open a terminal here: NativeCluster lets an app open one only "
            "when the group allows it%s. If an administrator allowed it after Hermes started, "
            "terminals open once Hermes starts again." % (f" ({why})" if why else ""))})})
        return await send({"type": "websocket.close", "code": 1011})
    if pid == 0:  # the shell, in the terminal
        try:
            os.chdir(cwd)
            os.execve(shell, [shell, "-l"], _terminal_env())
        finally:
            os._exit(127)
    fcntl.ioctl(fd, termios.TIOCSWINSZ, size(q.get("cols"), q.get("rows")))
    loop = asyncio.get_running_loop()
    decode = codecs.getincrementaldecoder("utf-8")(errors="replace")
    out: asyncio.Queue = asyncio.Queue()

    def readable():
        try:
            chunk = os.read(fd, 65536)
        except OSError:
            chunk = b""
        if not chunk:
            loop.remove_reader(fd)
        out.put_nowait(chunk)

    loop.add_reader(fd, readable)

    async def pump():
        while True:
            chunk = await out.get()
            if not chunk:
                break
            text = decode.decode(chunk)
            if text:
                await send({"type": "websocket.send", "text": json.dumps({"type": "data", "data": text})})
        _, status = await asyncio.to_thread(os.waitpid, pid, 0)
        code = os.waitstatus_to_exitcode(status)
        await send({"type": "websocket.send", "text": json.dumps({
            "type": "exit", "code": code if code >= 0 else None,
            "signal": signal.Signals(-code).name if code < 0 else None})})
        await send({"type": "websocket.close", "code": 1000})

    await send({"type": "websocket.send", "text": json.dumps({
        "type": "started", "id": f"nc-{pid}", "cwd": cwd, "shell": os.path.basename(shell)})})
    pumping = asyncio.ensure_future(pump())
    try:
        while True:
            msg = await receive()
            if msg.get("type") == "websocket.disconnect":
                break
            try:
                m = json.loads(msg.get("text") or "{}")
            except ValueError:
                continue
            if m.get("type") == "input" and isinstance(m.get("data"), str):
                os.write(fd, m["data"].encode("utf-8"))
            elif m.get("type") == "resize":
                fcntl.ioctl(fd, termios.TIOCSWINSZ, size(m.get("cols"), m.get("rows")))
    except OSError:
        pass
    finally:
        if not pumping.done():
            try:
                os.kill(pid, signal.SIGHUP)
            except ProcessLookupError:
                pass
            await asyncio.wait([pumping], timeout=5)
            pumping.cancel()
        loop.remove_reader(fd)
        os.close(fd)


def _header(scope, name):
    for k, v in scope.get("headers") or []:
        if k == name:
            return v
    return b""


class Front:
    """What stands between NativeCluster's gate and Hermes's server: the chat
    page; this process's person alone (the host passes it no one else's
    request, and this holds it to that); and the request as Hermes's own
    checks expect a local one (a loopback peer, Host and Origin 127.0.0.1,
    its session token).
    The gate has already proven the request came from the host for a
    signed-in person; a page from another site is refused here, before the
    Origin is rewritten.

    Whom Hermes's model calls are for: Hermes runs a turn on threads of its
    own, which carry no request's origin. The page asks POST /nc/turn just
    before each message it sends, naming the conversation (nc-bridge.js for
    Hermes's interface, chat.html for /simple), and that request's ticket is
    the turn's: every model call that conversation's turn makes is a job of
    it that its person waits for (gateway/nativecluster_turns.py), in the
    people's lane while the host lets that request's turn last (twenty
    minutes), then behind people, in that conversation (which keeps its
    reading warm on the engine). A model call no conversation's turn covers
    acts for the last turn begun (otherwise_acting_for). Opening the chat's
    socket starts a turn too, but the socket stays open for hours: each
    message must start its own."""

    def __init__(self, app, token, person, page, files=""):
        self.app, self.token, self.person, self.page = app, token.encode(), person, page
        self.files = files  # the person's Files folder, where what they attach is saved
        self.turn, self.conversation = None, ""
        nc.otherwise_acting_for(lambda: self.turn, lambda: self.conversation)

    def _starts_turn(self, scope, conversation=None):
        t = nc.ticket_of(scope)
        if t is not None and t.person and t.id:
            self.turn = nc.for_job(t.person, request=t.id, waits=True)
            if conversation:
                from gateway import nativecluster_turns

                nativecluster_turns.note(conversation, self.turn)
        if conversation is not None:
            self.conversation = conversation

    async def __call__(self, scope, receive, send):
        kind = scope["type"]
        if kind not in ("http", "websocket"):
            return await self.app(scope, receive, send)
        if kind == "http" and scope.get("path") == HAND_PATH and scope.get("method") == "POST":
            return await self._hand(scope, receive, send)
        if not self.person or nc.person_of(scope) != self.person:
            return await self._refuse(scope, send, "This Hermes is another person's.")
        origin = _header(scope, b"origin")
        if origin and urlsplit(origin.decode("latin-1")).netloc.encode("latin-1") != _header(scope, b"host"):
            return await self._refuse(scope, send, "Hermes answers only its own page.")
        path = scope.get("path") or "/"
        if kind == "http" and path in PAGE_PATHS:
            return await self._desktop(send)
        if kind == "http" and path == SIMPLE_PATH:
            return await self._page(send)
        if kind == "http" and path == BRIDGE_PATH:
            return await self._file(send, os.path.join(HERE, "nc-bridge.js"))
        if kind == "http" and not path.startswith("/api/") and scope.get("method") in ("GET", "HEAD"):
            asset = _desktop_file(path)
            if asset:
                return await self._file(send, asset)
        if kind == "http" and scope.get("path") == TURN_PATH and scope.get("method") == "POST":
            self._starts_turn(scope, await _conversation_of(receive))
            await send({"type": "http.response.start", "status": 204, "headers": []})
            return await send({"type": "http.response.body", "body": b""})
        if kind == "http":
            own = self._own_route(scope, receive, send, path)
            if own is not None:
                return await own
        if kind == "websocket" and path == TERMINAL_PATH:
            return await _terminal(scope, receive, send)
        if kind == "websocket":
            self._starts_turn(scope)
        # As Hermes's desktop app reaches its own gateway (Hermes 0.22): from this
        # Mac, no Origin, and a one-use ticket of the gateway's own for each socket and
        # each request, which the app mints on the gateway's private socket and this
        # mints in process (_native_ticket). The page's own, if it sends one, is none.
        headers = [(k, v) for k, v in scope.get("headers") or []
                   if k not in (b"host", b"origin", b"x-hermes-session-token", b"authorization",
                                b"x-hermes-gateway-ticket", b"sec-websocket-protocol")]
        headers.append((b"host", LOOPBACK))
        headers.append((b"x-hermes-session-token", self.token))
        inner = dict(scope, headers=headers, client=("127.0.0.1", 0), server=("127.0.0.1", 80), scheme="http" if kind == "http" else "ws")
        if kind == "websocket":
            protocols = [p for p in scope.get("subprotocols") or [] if not p.startswith(GATEWAY_TICKET_PROTOCOL)]
            ticket = _native_ticket("interactive", scope="host")
            if ticket:
                protocols.append(GATEWAY_TICKET_PROTOCOL + ticket)
            inner["subprotocols"] = protocols
            if protocols:
                headers.append((b"sec-websocket-protocol", ", ".join(protocols).encode("latin-1")))
            # The chat's socket stays open for hours: what it starts acts for
            # the turn the page last began, not for the socket's own request.
            with nc.acting_for(None):
                return await self.app(inner, receive, send)
        if path.startswith("/api/"):
            ticket = _native_ticket("native-http")
            if ticket:
                headers.append((b"x-hermes-gateway-ticket", ticket.encode("latin-1")))
        return await self.app(inner, receive, send)

    def _own_route(self, scope, receive, send, path):
        """This process's own HTTP routes beside Hermes's: the answer to one, else None."""
        if path == PREFERENCES_PATH:
            return self._preferences(scope, receive, send)
        if path.startswith(CONNECTOR_LOGO_PATH):
            return self._connector_logo(send, path[len(CONNECTOR_LOGO_PATH):])
        if path == ATTACH_PATH and self.files:
            from hermes_cli import nativecluster_attach

            return nativecluster_attach.answer(scope, receive, send, self.files)
        return None

    async def _preferences(self, scope, receive, send):
        """The person's window preferences (PREFERENCES_PATH): GET reads them, PATCH changes them as
        Hermes's own /api/ui-preferences does ({"values", "bases", "seed"})."""
        from hermes_cli import ui_preferences

        method = scope.get("method")
        try:
            if method == "GET":
                return await self._json(send, 200, await asyncio.to_thread(ui_preferences.read_preferences))
            if method != "PATCH":
                return await self._json(send, 405, {"detail": "GET or PATCH"})
            body, more = b"", True
            while more:
                msg = await receive()
                body += msg.get("body", b"")
                more = msg.get("more_body", False)
                if len(body) > PREFERENCES_MAX:
                    return await self._json(send, 413, {"detail": "Too large"})
            patch = json.loads(body or b"{}")
            values, bases = patch.get("values") or {}, patch.get("bases") or None
            if not isinstance(values, dict) or not (bases is None or isinstance(bases, dict)):
                return await self._json(send, 400, {"detail": "values and bases are objects"})
            out = await asyncio.to_thread(ui_preferences.write_preferences, values,
                                          seed=patch.get("seed") is True, bases=bases)
            return await self._json(send, 200, out)
        except (ValueError, AttributeError, ui_preferences.PreferencesError) as exc:
            return await self._json(send, 400, {"detail": str(exc)})
        except ui_preferences.PreferencesBusy as exc:
            return await self._json(send, 503, {"detail": str(exc)})

    async def _connector_logo(self, send, slug):
        """A connector's logo (CONNECTOR_LOGO_PATH), while the group lets Hermes reach Nous's services."""
        logo = None
        if CONNECTOR_SLUG.fullmatch(slug) and os.environ.get("LB_HERMES_NOUS") != "0":
            logo = await asyncio.to_thread(connector_logo, slug)
        if logo is None:
            return await self._json(send, 404, {"detail": "No logo"})
        await send({"type": "http.response.start", "status": 200, "headers": [
            (b"content-type", logo[0]), (b"cache-control", b"private, max-age=86400"),
            (b"content-security-policy", LOGO_POLICY), (b"x-content-type-options", b"nosniff")]})
        await send({"type": "http.response.body", "body": logo[1]})

    async def _desktop(self, send):
        """Hermes's desktop interface, its bridge loaded first, with the person's window preferences
        (PREFERENCES_PATH) as native Desktop's preload hands them over: before the page's first read."""
        from hermes_cli import ui_preferences

        page = await asyncio.to_thread(Path(DESKTOP, "index.html").read_text, encoding="utf-8")
        try:
            preferences = await asyncio.to_thread(ui_preferences.read_preferences)
        except ui_preferences.PreferencesBusy:
            preferences = None  # the window then reads them itself once it runs
        boot = ("<script>window.__NC_BASE__ = {}; window.__NC_UI_PREFERENCES__ = {}</script>"
                "<script src=\"./nc-bridge.js\"></script>").format(
                    *(json.dumps(v).replace("<", "\\u003c") for v in (nc.base_path(), preferences)))
        page = page.replace("<head>", "<head>" + boot, 1)
        await send({"type": "http.response.start", "status": 200, "headers": [
            (b"content-type", b"text/html; charset=utf-8"), (b"cache-control", b"no-store"),
            (b"content-security-policy", page_policy())]})
        await send({"type": "http.response.body", "body": page.encode("utf-8")})

    async def _file(self, send, path):
        ctype = mimetypes.guess_type(path)[0] or "application/octet-stream"
        if ctype.startswith("text/") or ctype in ("application/javascript", "application/json"):
            ctype += "; charset=utf-8"
        body = await asyncio.to_thread(Path(path).read_bytes)
        await send({"type": "http.response.start", "status": 200, "headers": [
            (b"content-type", ctype.encode("latin-1")), (b"cache-control", b"no-cache")]})
        await send({"type": "http.response.body", "body": body})

    async def _page(self, send):
        body = self.page.replace("__BASE__", json.dumps(nc.base_path())).encode("utf-8")
        await send({"type": "http.response.start", "status": 200, "headers": [
            (b"content-type", b"text/html; charset=utf-8"), (b"cache-control", b"no-store")]})
        await send({"type": "http.response.body", "body": body})

    async def _hand(self, scope, receive, send):
        """A job handed to this Hermes, as the main, by its person's own
        computer: only from the host (its own ticket) or for this process's
        person; the body at most HAND_MAX; answered as JSON."""
        t = nc.ticket_of(scope)
        if not self.person or t is None or not (getattr(t, "host", False) or t.person == self.person):
            return await self._refuse(scope, send, "This Hermes is another person's.")
        body, more = b"", True
        while more:
            msg = await receive()
            body += msg.get("body", b"")
            more = msg.get("more_body", False)
            if len(body) > HAND_MAX:
                return await self._json(send, 413, {"ok": False, "error": "A hand-over is at most 256 KiB."})
        try:
            payload = json.loads(body or b"{}")
        except ValueError:
            return await self._json(send, 400, {"ok": False, "error": "A hand-over is JSON."})
        import asyncio

        out = await asyncio.get_running_loop().run_in_executor(None, answer_hand, self.person, payload)
        return await self._json(send, 200, out)

    async def _json(self, send, status, out):
        await send({"type": "http.response.start", "status": status,
                    "headers": [(b"content-type", b"application/json"), (b"cache-control", b"no-store")]})
        await send({"type": "http.response.body", "body": json.dumps(out).encode("utf-8")})

    async def _refuse(self, scope, send, words):
        if scope["type"] == "websocket":
            return await send({"type": "websocket.close", "code": 1008})
        await send({"type": "http.response.start", "status": 403, "headers": [(b"content-type", b"text/plain; charset=utf-8")]})
        await send({"type": "http.response.body", "body": (words + "\n").encode("utf-8")})


# A scheduled job's firing is answered "running" and renewed while it runs.
JOB_LEASE_SECS = 600
JOB = re.compile(r"job:([0-9a-f]{1,64})")
HANDOVER_ROW = "job:0"  # plugins/cron_providers/nativecluster's HANDOVER_ROW
_jobs_lock = threading.Lock()
_jobs_running = set()  # firings this process is working on


def on_wake(f):
    """NativeCluster's clock says a job is due (its schedule `job:<job id>`,
    armed by plugins/cron_providers/nativecluster): Hermes runs it the way
    its own server's "run now" does, as a firing of the person's, behind
    people, in a conversation of the job's own. The same firing handed over
    again starts nothing new."""
    if (f.trigger_id or "").startswith(MESSAGING + ":"):
        # The clock bringing Hermes back for its messaging: starting the
        # process was the work (main starts the gateway).
        return nc.WakeAnswer(jobs=[], outcome="done")
    if f.trigger_id == HANDOVER_ROW:
        # A job waits for the main: starting the process (and its provider)
        # was most of the work; hand it over now as well.
        threading.Thread(target=_reconcile_jobs, name="nc-handover", daemon=True).start()
        return nc.WakeAnswer(jobs=[], outcome="done")
    m = JOB.fullmatch(f.trigger_id or "")
    if not m:
        return nc.WakeAnswer(jobs=[], outcome="done")
    job_id = m.group(1)
    with _jobs_lock:
        if f.id in _jobs_running:
            return nc.WakeAnswer(jobs=[job_id], running=True, lease_secs=JOB_LEASE_SECS)
        _jobs_running.add(f.id)

    def work(stop):
        try:
            from cron.scheduler_provider import resolve_cron_scheduler
            from hermes_cli.web_routers.cron import _job_owner_profile
            from hermes_cli.web_server_cron import _cron_profile_home, _cron_store_scope

            profile = _job_owner_profile(job_id, None)
            if not profile:
                return "done"  # the job is gone: its one-shot goes as this firing settles
            _name, home = _cron_profile_home(profile)
            from hermes_cli import embedded_gateway

            # Delivered as the gateway's own ticker would: through its live
            # adapters (the desktop chat it came from, a bot), on its loop.
            adapters, loop = embedded_gateway.delivery()
            with _cron_store_scope(home), nc.conversation("job:" + job_id):
                resolve_cron_scheduler().fire_due(job_id, adapters=adapters, loop=loop)
            return "done"
        finally:
            with _jobs_lock:
                _jobs_running.discard(f.id)

    nc.run_firing(nc.host(), f, work, lease_secs=JOB_LEASE_SECS)
    return nc.WakeAnswer(jobs=[job_id], running=True, lease_secs=JOB_LEASE_SECS)


def _default_scope():
    """This person's default Hermes profile's job store."""
    from hermes_cli.web_server_cron import _cron_profile_home, _cron_store_scope

    _name, home = _cron_profile_home(None)
    return _cron_store_scope(home)


def _reconcile_jobs():
    try:
        from cron.scheduler_provider import resolve_cron_scheduler

        with _default_scope():
            resolve_cron_scheduler().reconcile()
    except Exception as e:
        print(f"hermes: handing jobs to the main: {e}", file=sys.stderr)


def answer_hand(person, payload):
    """A job handed to this main (Front._hand): list, put and remove are the
    provider's (answer_hand), on this person's default profile, each change
    armed on this main's clock; run starts the job now, as its person's
    work, behind people."""
    from cron.scheduler_provider import resolve_cron_scheduler
    from plugins.cron_providers.nativecluster import _JOB_ID
    from plugins.cron_providers.nativecluster import answer_hand as answer

    if isinstance(payload, dict) and payload.get("op") == "run":
        job_id = str(payload.get("id") or "")
        if not _JOB_ID.fullmatch(job_id):
            return {"ok": False, "error": "A job's id is hex digits."}

        def run():
            try:
                from hermes_cli import embedded_gateway

                adapters, loop = embedded_gateway.delivery()
                with _default_scope(), nc.acting_for(nc.for_job(person)), nc.conversation("job:" + job_id):
                    resolve_cron_scheduler().fire_due(job_id, adapters=adapters, loop=loop, manual=True)
            except Exception as e:
                print(f"hermes: running a handed job now: {e}", file=sys.stderr)

        threading.Thread(target=run, name="nc-hand-run", daemon=True).start()
        return {"ok": True}
    try:
        with _default_scope():
            return answer(payload, jobs_changed=lambda: resolve_cron_scheduler().on_jobs_changed())
    except Exception as e:
        return {"ok": False, "error": str(e)}


# Hermes's messaging gateway (Telegram) runs in this process
# (hermes_cli/embedded_gateway.py). Its work is the person this Hermes is
# for: a message from Telegram is that person's job, behind people. While a
# platform is set up, Hermes keeps one schedule on NativeCluster's clock,
# its person's messaging_id every MESSAGING_EVERY seconds, so the clock
# starts this process again after NativeCluster restarts or stops it: the
# bot answers on its own, from the main, which never sleeps. Its open
# connection to Telegram keeps it from being stopped as idle (the host
# counts a tunnel through the gate).
MESSAGING, MESSAGING_EVERY = "messaging", 600


def messaging_id(person):
    """The messaging schedule's id for person: one of their own, since every
    person's Hermes keeps its schedules in the app's one table, where no two
    people's rows may share an id."""
    return f"{MESSAGING}:{hashlib.sha256(person.encode()).hexdigest()[:16]}"


def _messaging(person):
    """Sets up the gateway's scope for person, and keeps (or, with no
    messaging platform set up, removes) the schedule that brings the process
    back for its messages. The gateway itself starts in main, platforms or
    none: it holds Hermes's chats (Hermes 0.22)."""
    from hermes_cli import embedded_gateway

    host = nc.host()

    def keep_schedule():
        # The gateway starts with every launch (it holds the chats), so its start
        # keeps the messaging schedule only while a platform is set up.
        if not embedded_gateway.connected():
            return
        host.put_schedule(person, nc.schedule(messaging_id(person), MESSAGING, nc.every(MESSAGING_EVERY)))

    # Away from the office, a message's turn waits for the office's
    # computers; its chat is told so at once, in the host's words, and the
    # answer comes when they are back (Pablo, 2026-10-25: "then we just
    # explain that it can't reply yet"). A kit from before has no when_away.
    away = getattr(nc, "when_away", None)
    embedded_gateway.set_scope(lambda: nc.acting_for(nc.for_job(person)), on_start=keep_schedule,
                               per_message=(lambda say: away(say)) if away else None)
    if not embedded_gateway.connected():
        # Only one the host lists as the person's: it refuses removing a row
        # it does not hold for them (404, not_its_persons, an audited refusal
        # at every start of a Hermes that never kept one, 2026-11-09 to 11-13).
        try:
            if any(str(row.get("ID") or row.get("id") or "") == messaging_id(person) for row in host.schedules(person) or []):
                host.remove_schedule(messaging_id(person))
        except Exception as e:
            print(f"hermes: the messaging schedule: {e}", file=sys.stderr)


def main():
    nc.answer_manifest(MANIFEST)
    # Hermes makes its model calls on threads and pools of its own: each
    # carries whom its work is for (a person's turn, a job's firing).
    nc.carry_origin_into_threads()
    # Python's own table of file types, never the system's files
    # (/etc/apache2/mime.types), which the sandbox does not let it read: set
    # up once here, before Hermes or this file asks.
    mimetypes.knownfiles = []
    mimetypes.init()
    for ext, ctype in ((".woff2", "font/woff2"), (".woff", "font/woff"), (".mjs", "text/javascript")):
        mimetypes.add_type(ctype, ext)
    launched = nc.launch()
    token = _setup(launched)
    try:
        from tui_gateway.server import install_exit_flush_signal_handlers

        install_exit_flush_signal_handlers()
    except Exception as e:
        print(f"hermes: exit-flush handlers not installed: {e}", file=sys.stderr)

    # Hermes's own skills, where it keeps a person's (HERMES_HOME/skills), as
    # its installer does on the first run.
    try:
        from tools.skills_sync import sync_skills

        sync_skills(quiet=True)
    except Exception as e:
        print(f"hermes: Hermes's own skills were not set up: {e}", file=sys.stderr)

    with open(os.path.join(HERE, "chat.html"), encoding="utf-8") as f:
        page = f.read()
    person = nc.process_person()
    if not person:
        print("hermes: NativeCluster named no person for this process; it answers no one", file=sys.stderr)
    # Hermes's jobs on NativeCluster's clock (cron.provider: nativecluster,
    # managed/config.yaml) are armed by the gateway as it starts its provider
    # (gateway/run_bootstrap.py), with its live adapters for their delivery.
    try:
        if person:
            _messaging(person)
    except Exception as e:
        print(f"hermes: the messaging schedule: {e}", file=sys.stderr)
    _preload_jobs()
    _serve(launched, token, person, page)


def _preload_jobs():
    """Hermes's job modules, imported on this thread before the socket
    answers. A hand-over or a wake can be what starts this process, and is
    answered on a worker thread while the gateway's own start imports the
    same modules: two threads importing cron at once deadlock
    (_DeadlockError on cron.scheduler, found live 2026-11-04, the first
    hand-over to a main whose Hermes it had just started)."""
    import cron.jobs
    import cron.scheduler_provider
    import plugins.cron_providers.nativecluster


def _serve(launched, token, person, page):
    """Hermes 0.22 runs its chats in its gateway's session authority, which also
    serves its API and the web server's routes (gateway/run_api.py), as its desktop
    app starts it (`hermes gateway run`): here in this process, on the app's own
    socket behind the kit's ticket check and Front, with or without a messaging
    platform (it stays up), until the host stops the app or leaves."""
    import signal

    from hermes_cli import embedded_gateway

    os.environ.setdefault("GATEWAY_ON_ALL_ADAPTERS_DOWN", "stay_alive")
    sock = nc.listen(launched.app_socket)
    files = os.path.join(launched.data_dir, WORK_FOLDER)
    embedded_gateway.set_listener(
        sock, lambda api: nc.Gate(Front(api, token, person, page, files), launched.ticket_key, on_wake=on_wake))
    done = threading.Event()
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: done.set())
    nc.watch_parent(done.set)
    embedded_gateway.start()
    try:
        while not done.wait(1.0):
            if not embedded_gateway.running():
                print("hermes: the gateway stopped", file=sys.stderr)
                break
    finally:
        embedded_gateway.stop(timeout=20.0)
        sock.close()
        try:
            os.remove(launched.app_socket)
        except OSError:
            pass


if __name__ == "__main__":
    main()
