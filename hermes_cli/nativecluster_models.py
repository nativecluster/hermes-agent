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
"""

from __future__ import annotations

import logging
import os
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
LABEL = "NativeCluster"
# Hermes needs a window of at least this many tokens (nc_main.py).
WINDOW_MIN = 64000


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
    except Exception:  # noqa: BLE001
        return False


def pick(model: str) -> str:
    """The agent's model value for one of the group's models."""
    return "%s/%s" % (TASK, model)


def offered() -> List[str]:
    """The group's models Hermes may use for its agent, best first: those the
    host names for the task whose window here holds Hermes's (a model with no
    window named is not yet on this Mac, and is offered). Empty when the host
    names none or cannot be asked."""
    if not picks_supported():
        return []
    try:
        from nativecluster import models

        answer = models().answer(TASK)
    except Exception as e:  # noqa: BLE001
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


def window(names: Optional[List[str]] = None) -> int:
    """The smallest window, in tokens, among the offered models (0 when the
    host names none), so a conversation fits whichever one is picked."""
    try:
        from nativecluster import models

        windows = models().answer(TASK).get("windows") or {}
    except Exception:  # noqa: BLE001
        return 0
    sizes = [windows[n] for n in (offered() if names is None else names) if isinstance(windows.get(n), int) and windows[n] > 0]
    return min(sizes) if sizes else 0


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


def rows(current_provider: str = "", current_model: str = "") -> List[dict[str, Any]]:
    return [provider_row(current_provider, current_model)]
