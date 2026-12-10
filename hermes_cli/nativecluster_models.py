"""The models Hermes's model menu offers on NativeCluster: the group's own.

On NativeCluster (NC_HERMES=1) every model call waits in the host's one line
(agent/process_bootstrap.py), and the agent's model names its task in the
app's manifest, ``agent``, for NativeCluster to pick the model. The menu (the
composer's model pill, the guided setup's model step, Settings → Model) lists
the models the host names for that task on the group's Macs, best first, each
as ``agent/<model>``, the kit's form for a person's pick (nativecluster.transport):
picking one sends the agent's calls to that model while the host offers it,
and to the task's best when it no longer does. The menu holds that one row:
the hosted providers Hermes knows are not the group's, and a pick of theirs
would reach no model here.

Settings → Model finds that row under every name a config gives the
provider (``model.provider: nativecluster`` in the package's settings, the
menu's ``custom:nativecluster``, a 0.21 config's ``custom``), so it shows
"NativeCluster" with the group's models (Pablo, 2026-11-02: "currently
hermes doesn't show our models in the model selection menu"). The agent's
window is the one the host names for the model picked (``context_length``):
a pick sets it, Hermes reads it for any of the group's models, nc_main.py
sets it at each start, and each turn starts by asking the host for it again
(``follow_window``), so the window follows the cluster as it changes.
"""

from __future__ import annotations

import logging
import os
import re
import threading
import time
from typing import Any, List, Optional

logger = logging.getLogger(__name__)

TASK = "agent"
# The address the package's settings give the agent's model (managed/config.yaml).
# Nothing is sent to it: the kit's transport carries every call to the host.
BASE_URL = "http://models.nativecluster.invalid/v1"
# The provider the package's settings name the group's models by (managed/config.yaml's
# providers.nativecluster), by its stable id; the others are what a config may read as.
PROVIDER = "custom:nativecluster"
PROVIDER_NAMES = ("", "nativecluster", PROVIDER, "custom")
# The names the row also answers to in Hermes's settings pages (lib/model-options.ts's
# catalogProviderMatches): the package's settings' key and a 0.21 config's provider.
ALIASES = ("nativecluster", "custom")
# The package's settings' key for the group's provider (managed/config.yaml's providers.nativecluster).
KEY = "nativecluster"
# Every spelling Hermes produces for the group's provider: the package's key, the menu's id,
# and bare ``custom``, the class Hermes's runtime resolves a named entry to (agent.provider).
# The gateway reports that class as a session's provider, the window's composer keeps it, and
# a new session after a person's pick named it: the gateway took it for another provider,
# dropped the endpoint, key and window, and the session failed before any call ("The AI service
# rejected your sign-in", Hermes 0.22.9 on a member's MacBook, 2026-11-13). The same class read
# no providers.nativecluster setting, so a call waiting in the line was killed as a stalled
# stream at 180 s, never the package's 86,400. On NativeCluster there is no other provider:
# the kit's transport sends every call to the host, whatever a route names.
SPELLINGS = (KEY, PROVIDER, "custom")
# model.<this> names the model a person picked (Settings → Model, the composer's model menu,
# the guided setup): model.default is theirs while the two agree. Anything else in
# model.default (nc_main.py's own start value, a hand's edit, an earlier version's) is the
# group's best, which nc_main.py follows at each start.
PICK_KEY = "nativecluster_pick"
LABEL = "NativeCluster"
# Hermes needs a window of at least this many tokens (nc_main.py).
WINDOW_MIN = 64000
# The window Hermes is given for a model the host names none for (one not yet on
# this Mac, or a host that cannot be asked): one that holds Hermes's.
WINDOW_UNKNOWN = 65536


def enabled() -> bool:
    return os.environ.get("NC_HERMES") == "1"


def picks_supported() -> bool:
    """Whether the kit this package carries calls a person's pick (its
    Models.model_for takes ``want``, NativeCluster's kit after 0.3.8): an
    older kit would read ``agent/<model>`` as a task it does not know, so with
    it the menu offers no pick and the agent names its task alone."""
    try:
        import inspect

        from nativecluster import Models

        return "want" in inspect.signature(Models.model_for).parameters
    except Exception:
        return False


def pick(model: str) -> str:
    """The agent's model value for one of the group's models."""
    return f"{TASK}/{model}"


# A host that cannot be asked now (it waits on another of the group's Macs; the kit gives up after
# 15 s) is not asked again for ASK_AGAIN seconds: the model menu, a new chat and each start use the
# last answer it gave meanwhile, never another 15 s per lookup while the person waits (a new chat's
# model menu held the window's next message 15 s per lookup, H7, 2026-11-18).
ASK_AGAIN = 30.0
_last_lock = threading.Lock()
_last: dict = {"kit": None, "answer": None, "failed_at": 0.0}


def _answer() -> dict:
    """The host's answer for the agent's task (models route: models, windows), the last good one
    while the host cannot be asked; raises when there is none."""
    import sys

    kit = sys.modules.get("nativecluster")
    with _last_lock:
        if _last["kit"] is not kit:
            _last.update(kit=kit, answer=None, failed_at=0.0)
        last, failed_at = _last["answer"], _last["failed_at"]
    if failed_at and time.monotonic() - failed_at < ASK_AGAIN:
        if last is not None:
            return last
        raise RuntimeError("NativeCluster's host could not say just now which models the group offers")
    from nativecluster import models

    try:
        answer = models().answer(TASK)
    except Exception:
        with _last_lock:
            _last["failed_at"] = time.monotonic()
        if last is not None:
            return last
        raise
    with _last_lock:
        _last.update(answer=answer, failed_at=0.0)
    return answer


def offered() -> list[str]:
    """The group's models Hermes may use for its agent, best first: those the
    host names for the task whose window here holds Hermes's (a model with no
    window named is not yet on this Mac, and is offered). Empty when the host
    names none or cannot be asked."""
    if not picks_supported():
        return []
    try:
        answer = _answer()
    except Exception as e:
        logger.warning("nativecluster: the models for %s: %s", TASK, e)
        return []
    windows = answer.get("windows") or {}
    out = []
    for name in answer.get("models") or []:
        if not isinstance(name, str) or not name:
            continue
        window = windows.get(name)
        if isinstance(window, int) and 0 < window < WINDOW_MIN:
            continue
        out.append(name)
    return out


def is_ours(provider: str = "", base_url: str = "") -> bool:
    """Whether a model route is the group's: the package's provider by its
    key or its menu id, or its address."""
    named = (provider or "").strip().lower() in ("nativecluster", PROVIDER)
    return named or (base_url or "").strip().rstrip("/") == BASE_URL


def refuse_other_route(provider: object, base_url: object, api_mode: object = "") -> None:
    """On NativeCluster, raise for a model route that is not the group's. Every model call there is
    the group's own (nc-app.json): the kit's transport takes an OpenAI client to the host whatever
    its URL, but a client of another SDK (Anthropic's, boto3's, Vertex's), an app-server or ACP
    process, or MoA's virtual route would reach its vendor around it, for a `/model --provider`,
    delegation, a cron job's own provider or a fallback edited while running. ValueError, as for a
    provider disabled in config, so a fallback chain advances. Elsewhere, nothing."""
    if not enabled():
        return
    if str(base_url or "").strip().rstrip("/") == BASE_URL and str(api_mode or "") in ("", "chat_completions"):
        return
    raise ValueError(f"provider {provider!r} is not offered on NativeCluster, where Hermes's models are the group's own")


def offers_aux_route(provider: str, base_url: object = None) -> bool:
    """On NativeCluster, whether a helper task's route (auxiliary_client's provider name, already
    normalised: the group's own reads ``nativecluster``) is the group's: its own name, ``auto``
    (the main route first, which is the group's), or the group's address. Elsewhere, every route."""
    if not enabled():
        return True
    if base_url:
        return str(base_url).strip().rstrip("/") == BASE_URL
    return provider in ("auto", KEY)


def names_ours(provider: object) -> bool:
    """On NativeCluster, whether a provider name is one of SPELLINGS: the group's own route,
    never a route change. Elsewhere, never."""
    return enabled() and isinstance(provider, str) and provider.strip().lower() in SPELLINGS


def _window_in(answer: Any, value: str) -> int:
    """The window an answer of the host's names for the model a menu value names, 0 for none."""
    if not isinstance(answer, dict):
        return 0
    value = (value or "").strip()
    name = value[len(TASK) + 1:] if value.startswith(TASK + "/") else value
    if name in ("", TASK):
        names = [n for n in answer.get("models") or [] if isinstance(n, str) and n]
        name = names[0] if names else ""
    window = (answer.get("windows") or {}).get(name)
    return window if isinstance(window, int) and window > 0 else 0


def window_for(value: str) -> int:
    """The window, in tokens, the host runs the model a menu value names in
    (``agent/<model>``, or the model's name; the task alone is the task's
    best), 0 when the host names none or cannot be asked."""
    try:
        answer = _answer()
    except Exception:
        return 0
    return _window_in(answer, value)


def known_window(value: str) -> int:
    """The window the host last named for the model a value names, without asking it again; 0 when
    it has named none to this process."""
    import sys

    with _last_lock:
        last = _last["answer"] if _last["kit"] is sys.modules.get("nativecluster") else None
    return _window_in(last, value)


def group_window(model: str, provider: str = "", base_url: str = "", pinned: Any = None) -> int:
    """The window Hermes resolves for one of the group's models (agent/model_metadata.py's
    get_model_context_length): the one the host last named, over a model.context_length pin, which
    on NativeCluster is only the last window the host named (nc_main.py, follow_window), never a
    window of the person's own. While the host has named none the pin stands (0: the caller's pin
    wins), and with no pin the host is asked. 0 for a model that is not the group's."""
    if not enabled() or not is_ours(provider, base_url):
        return 0
    window = known_window(model)
    if window or (isinstance(pinned, int) and not isinstance(pinned, bool) and pinned > 0):
        return window
    return window_for(model)


# The window is NativeCluster's, and it changes: a Mac joining the cluster or leaving it, or a person
# picking another model, gives the agent another (Pablo, 2026-11-23: condense a conversation "When it
# approaches 75% of context window, as given by nativecluster, since on every computer the context
# window is dynamic"). Each turn starts by asking the host for it (follow_window); the kit keeps the
# host's answer a minute, so the host is asked at most once a minute. A turn never waits on the host
# longer than LIVE_WAIT: a host slow to answer leaves the last window it named in place for that turn,
# and its answer, once it comes, is the next turn's.
LIVE_WAIT = 2.0
_asking_lock = threading.Lock()
_asking: dict = {"thread": None}


def _ask_quietly() -> None:
    try:
        _answer()
    except Exception:  # an ask in the background: the last answer stands, and the next turn asks again
        logger.debug("nativecluster: the host did not say the windows for %s", TASK, exc_info=True)


def live_window(value: str, wait: float | None = None) -> int:
    """The window the host names now for the model a value names, asked for at most ``wait``
    seconds (LIVE_WAIT; one ask at a time); the last one it named when it does not say in time or
    cannot be asked; 0 when it has named none."""
    wait = LIVE_WAIT if wait is None else wait
    with _asking_lock:
        asking = _asking["thread"]
        if asking is None or not asking.is_alive():
            from agent.memory_provider import spawn_context_thread

            asking = spawn_context_thread(_ask_quietly, name="nativecluster-window")
            _asking["thread"] = asking
            asking.start()
    asking.join(wait)
    return known_window(value)


def follow_window(agent: Any) -> int:
    """At a turn's start, the agent's window becomes the one the host names now for its model: its
    compressor's, and with it the share of the window that condenses a conversation; the agent's
    model.context_length pin, which every surface shows; and the person's config.yaml, which
    Settings → Model shows. The last window known stands while the host names none. Returns the
    window in force, 0 for an agent that is not on the group's models."""
    if not enabled() or not is_ours(str(getattr(agent, "provider", "") or ""), str(getattr(agent, "base_url", "") or "")):
        return 0
    try:
        return _follow_window(agent)
    except Exception:  # the turn starts whatever reading the window did, in the window it had
        logger.warning("nativecluster: the window for %s could not be followed at a turn's start",
                       getattr(agent, "model", ""), exc_info=True)
        return 0


def _follow_window(agent: Any) -> int:
    compressor = getattr(agent, "context_compressor", None)
    if compressor is None:
        return 0
    model = str(getattr(agent, "model", "") or "")
    window = live_window(model)
    if not window:
        return compressor.context_length
    if compressor.context_length != window:
        logger.info("nativecluster: %s runs in a window of %s tokens now (it was %s)",
                    model, f"{window:,}", f"{compressor.context_length:,}")
        compressor.update_model(model=agent.model, context_length=window, base_url=agent.base_url,
                                api_key=getattr(agent, "api_key", ""), provider=agent.provider,
                                api_mode=getattr(agent, "api_mode", ""))
    from agent.agent_init import set_config_context_length

    set_config_context_length(agent, window)
    keep_window_in_config(model, window)
    return window


def keep_window_in_config(model: str, window: int) -> bool:
    """model.context_length in the person's config.yaml (Settings → Model's context window) is the
    window the host names for their model: written when it differs, and only while model.default is
    that model (a model picked for one conversation alone leaves it as it is)."""
    from hermes_cli.config import (
        _CONFIG_LOCK, atomic_config_write, get_config_path, load_config_readonly, read_user_config_raw,
    )

    seen = load_config_readonly().get("model")
    if not isinstance(seen, dict) or seen.get("default") != model or seen.get("context_length") == window:
        return False
    try:
        path = get_config_path()
        with _CONFIG_LOCK:
            config = read_user_config_raw(path)
            section = config.get("model")
            if not isinstance(section, dict) or section.get("default") != model or section.get("context_length") == window:
                return False
            section["context_length"] = window
            atomic_config_write(path, config)
        return True
    except Exception:  # config.yaml unreadable or unwritable: the agent's window is followed all the same
        logger.warning("nativecluster: could not write the window %s for %s to config.yaml", window, model,
                       exc_info=True)
        return False


# A prompt longer than the window of the computer a call would run on is refused in one of two shapes:
#  - from NativeCluster 0.4.23 the host's own words (host/host/line.go pastWindowWords), a 400 with
#    OpenAI's code: "This call's prompt is 300,000 tokens, more than the 262,144 tokens <model> holds on
#    <computer>: shorten it to the window NativeCluster's models route names for its task.";
#  - from 0.4.15 to 0.4.22 the engine's, passed through with no code (the kit may add the code and
#    "context length exceeded: " before them): "prompt is N tokens but the context holds M; raise
#    num_ctx (up to the model's trained context) or shorten the prompt". The host sets num_ctx: what
#    Hermes does is shorten the conversation, never raise anything.
# Either is condensed and sent again once (agent/turn_overflow.py, plugins/nativecluster_line).
PAST_WINDOW = re.compile(r"more than the ([\d,]+) tokens")
CONTEXT_HOLDS = re.compile(r"prompt is (\d+) tokens but the context holds (\d+)")


def is_window_refusal(message: str) -> bool:
    """Whether an error's words are a refusal of a prompt past the window, in either shape (lower case
    or not), whatever code came with them."""
    text = (message or "").lower()
    return bool(CONTEXT_HOLDS.search(text)) or ("this call's prompt is" in text and bool(PAST_WINDOW.search(text)))


def window_in_words(message: str) -> int:
    """The window a refusal's words name (its thousands separators dropped), 0 for none."""
    text = (message or "").lower()
    past, holds = PAST_WINDOW.search(text), CONTEXT_HOLDS.search(text)
    number = (past.group(1) if past else holds.group(2) if holds else "").replace(",", "")
    return int(number) if number.isdigit() else 0


def on_group_route(agent: Any) -> bool:
    """Whether an agent's model is one of the group's, on NativeCluster."""
    return enabled() and is_ours(str(getattr(agent, "provider", "") or ""), str(getattr(agent, "base_url", "") or ""))


def _forget_kept_answer() -> None:
    """Drops the kit's kept answer for the agent's task, so the next ask reaches the host: Models.answer
    keeps the host's answer a minute, and offers no way to drop it, so this clears the entry it keeps
    (its own dict, under its own lock)."""
    import sys

    kit = sys.modules.get("nativecluster")
    if not hasattr(kit, "models"):
        return
    models = kit.models()
    kept, lock = getattr(models, "_answers", None), getattr(models, "_lock", None)
    if not isinstance(kept, dict) or lock is None:
        return
    with lock:
        for key in [k for k in kept if isinstance(k, tuple) and k[:1] == (TASK,)]:
            del kept[key]


def window_after_refusal(agent: Any, message: str, current: int) -> Optional[int]:
    """The window to condense a refused conversation to, when it is below the one the agent has: the
    models route's for its model, read afresh (the window the host means, from 0.4.22 the smallest of
    every Mac that may run the call), and the one the words name (on a host before 0.4.22 the route
    names the main's, where a lent Mac holds less); the smaller of the two. None when neither is below."""
    try:
        _forget_kept_answer()
        fresh = live_window(str(getattr(agent, "model", "") or ""))
    except Exception:  # the words' window stands whatever the read did
        logger.warning("nativecluster: could not read the window afresh after a refusal", exc_info=True)
        fresh = 0
    below = [w for w in (fresh, window_in_words(message)) if 0 < w < current]
    return min(below) if below else None


# The call a refusal was condensed for: its id (the turn's and its call's), so that call refused again
# ends the turn instead of condensing again.
CONDENSED_FOR = "_nativecluster_condensed_for"


def note_condensed(agent: Any) -> None:
    setattr(agent, CONDENSED_FOR, getattr(agent, "_current_api_request_id", None))


def refused_again(agent: Any) -> bool:
    """Whether this refusal is of the call Hermes already condensed and sent again for a refusal."""
    marker = getattr(agent, CONDENSED_FOR, None)
    return marker is not None and marker == getattr(agent, "_current_api_request_id", None)


def still_too_long(agent: Any) -> str:
    """What the person is told when the conversation, condensed once, is still refused."""
    model = str(getattr(agent, "model", "") or "the model")
    window = int(getattr(getattr(agent, "context_compressor", None), "context_length", 0) or 0)
    holds = f"the {window:,} tokens {model} holds" if window else f"what {model} holds"
    return (f"This conversation is still longer than {holds} on your group's computers, even after Hermes "
            "condensed it. Start a new session with /new (your history is kept), or pick a model with a "
            "larger window.")


def context_length(value: str) -> int:
    """The window Hermes is given for the agent's model (model.context_length,
    Settings → Model's context window): the one the host names for the model
    picked, else WINDOW_UNKNOWN."""
    return window_for(value) or WINDOW_UNKNOWN


def provider_row(current_provider: str = "", current_model: str = "") -> dict:
    """The model menu's one row, in the shape hermes_cli.inventory's rows have."""
    # With a kit that calls no pick, the task alone, as before picks.
    names = [pick(n) for n in offered()] if picks_supported() else [TASK]
    current = (current_provider or "").strip().lower() in PROVIDER_NAMES
    if current and current_model and current_model not in names and current_model != TASK:
        # A pick the host no longer offers stays shown as the person's, as
        # Hermes keeps a saved model its provider's list lacks.
        names.append(current_model)
    return {
        "slug": PROVIDER,
        "name": LABEL,
        "aliases": list(ALIASES),
        "is_current": current,
        "is_user_defined": False,
        "models": names,
        "total_models": len(names),
        "source": "nativecluster",
        "api_url": BASE_URL,
        "authenticated": True,
        "auth_type": "nativecluster",
        "warning": None,
    }


def rows(current_provider: str = "", current_model: str = "") -> list[dict[str, Any]]:
    return [provider_row(current_provider, current_model)]
