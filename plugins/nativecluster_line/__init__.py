"""NativeCluster — a refusal from NativeCluster's line is final.

The kit's transport answers a model call the line refused with a 503 whose
error code is ``nc_refused`` (the line's words: this Mac's switch is off, the
cluster is out of reach), and the host's own routes answer ``inference_off``
the same way. Hermes reads any 503 as an overloaded server and retries with
backoff, so the person waited minutes for words that were ready at once.
This hook makes them final: no retry, no fallback, and Hermes shows the
line's words alone (``error_context["nativecluster_words"]``, which
agent/turn_failure_copy.py's nonretryable_copy says instead of its own copy
about a provider). ``nc_no_origin`` (a call from no person's request) is
final too. Any other error is Hermes's own to classify.
"""

from __future__ import annotations

from typing import Any, Dict, Optional

# The kit's and the host's codes for a refusal that waiting cannot change.
FINAL_CODES = frozenset({"nc_refused", "inference_off", "nc_no_origin"})


def _words(error_body: Any) -> str:
    """The host's words in a refusal's body ({"error": {"message": ...}}, or
    the error object alone, as the OpenAI client keeps it)."""
    if not isinstance(error_body, dict):
        return ""
    err = error_body.get("error") if isinstance(error_body.get("error"), dict) else error_body
    words = err.get("message")
    return words.strip() if isinstance(words, str) else ""


def classify(*, error_code: str = "", error_body: Any = None, **_: Any) -> Optional[Dict[str, Any]]:
    """transform_api_error_classification: final for NativeCluster's
    refusals, carrying the host's words to show alone; None (Hermes's own
    verdict) for anything else."""
    if (error_code or "").strip().lower() not in FINAL_CODES:
        return None
    verdict: Dict[str, Any] = {"reason": "server_error", "retryable": False, "should_fallback": False}
    words = _words(error_body)
    if words:
        verdict["error_context"] = {"nativecluster_words": words}
    return verdict


def register(ctx) -> None:
    ctx.register_hook("transform_api_error_classification", classify)
