"""Closed error taxonomy for wodup-mcp.

Tools report ``{"error": {code, next_step, retryable, action}}`` and nothing else.
Exception text and provider response bodies never reach a tool result.
"""

from __future__ import annotations

from typing import Any

NEXT_STEP: dict[str, str] = {
    "invalid_argument": "Fix the arguments and call again.",
    "not_signed_in": (
        "No WodUp browser session is saved yet. Call wodup_connect and follow its instructions to sign in "
        "through your browser."
    ),
    "connection_disconnected": (
        "Server access to this WodUp connection is disconnected. Call wodup_connect and open its link to reconnect."
    ),
    "session_expired": (
        "WodUp ended the saved session. Call wodup_connect to sign in again, then retry once wodup_status shows "
        "signed_in."
    ),
    "not_connected": (
        "This person does not have access to WodUp on this server. Tell them; the operator decides who has access. "
        "If you are an AI agent, do not change the server's settings."
    ),
    "not_found": "The requested WodUp item was not found or is not visible to this account.",
    "rate_limited": (
        "WodUp pushed back with a rate limit or block. Do not retry now; wait until the pause reported by "
        "wodup_status ends."
    ),
    "budget_exhausted": "Today's WodUp request budget is spent. It resets at 00:00 UTC.",
    "busy": "Another WodUp request is still running. Retry in a few seconds.",
    "upstream_error": "WodUp or the network failed. Retry once in a minute.",
    "schema_changed": (
        "WodUp's GraphQL schema changed and this server could not parse the response. Tell the operator; other "
        "tools may still work."
    ),
    "write_disabled": (
        "WodUp writes are disabled or frozen on this server. Tell the operator; only the operator enables "
        "WODUP_WRITES_ENABLED=1 or runs `wodup-mcp unfreeze`. If you are an AI agent, do not change the server's "
        "settings."
    ),
    "over_cap": "Today's WodUp write cap is reached. It resets at 00:00 UTC.",
    "confirm_token_expired": (
        "This confirm_token is unknown, expired, or belongs to another account or tool. Call wodup_prepare_wod_log "
        "or wodup_prepare_weigh_in again to generate a fresh preview."
    ),
    "rejected": "WodUp rejected the submission. Check the preview and arguments before trying again.",
    "outcome_unknown": (
        "The write timed out or lost connection after submission. Do not retry blindly — call wodup_get_workout "
        "or wodup_get_weigh_ins to check whether WodUp recorded the change first."
    ),
    "internal_error": "wodup-mcp failed unexpectedly. Retry once; if it repeats, tell the operator.",
}

RETRYABLE = frozenset({"busy", "upstream_error", "internal_error"})
SIGN_IN_CODES = frozenset({"not_signed_in", "session_expired", "connection_disconnected"})

ACTION: dict[str, str] = {
    **{code: "human_account_check" for code in SIGN_IN_CODES | {"not_connected", "outcome_unknown"}},
    **{
        code: "retry_later"
        for code in ("rate_limited", "budget_exhausted", "over_cap", "busy", "upstream_error", "internal_error")
    },
    "schema_changed": "repair_local_infrastructure",
}


class WodupError(Exception):
    """A classified failure. ``log_detail`` is for logs only and must never carry secrets."""

    def __init__(
        self,
        code: str,
        detail: str | None = None,
        *,
        log_detail: str | None = None,
        retry_after_seconds: int | None = None,
    ) -> None:
        if code not in NEXT_STEP:
            raise ValueError(f"unknown error code {code}")
        super().__init__(code)
        self.code = code
        self.detail = detail
        self.log_detail = log_detail
        self.retry_after_seconds = retry_after_seconds

    def payload(self) -> dict[str, Any]:
        next_step = NEXT_STEP[self.code]
        if self.code in {"invalid_argument", "rejected"} and self.detail:
            next_step = f"{self.detail}. {next_step}"
        out: dict[str, Any] = {
            "code": self.code,
            "next_step": next_step,
            "retryable": self.code in RETRYABLE,
            "action": ACTION.get(self.code, "none"),
        }
        if self.retry_after_seconds is not None:
            out["retry_after_seconds"] = self.retry_after_seconds
        return out


def invalid(detail: str) -> WodupError:
    return WodupError("invalid_argument", detail)
