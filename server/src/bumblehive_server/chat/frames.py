import json
import re
from collections.abc import Mapping
from dataclasses import asdict, replace
from typing import Any

from bumblehive import BumblehiveRuntime
from bumblehive.agent import AgentRunResult
from bumblehive.observability.events import (
    MODEL_RESPONSE_FINISHED,
    MODEL_STREAM_CONTENT_DELTA,
    MODEL_STREAM_REASONING_DELTA,
    MODEL_STREAM_REFUSAL_DELTA,
    MODEL_STREAM_TOOL_CALL_DELTA,
    TOOL_CALL_FINISHED,
    TOOL_CALL_STARTED,
    AgentEvent,
)

from .tool_details import tool_detail


_DIRECT_UI_EVENT_KINDS = frozenset(
    {
        MODEL_STREAM_CONTENT_DELTA,
        MODEL_STREAM_REASONING_DELTA,
        MODEL_STREAM_REFUSAL_DELTA,
        MODEL_STREAM_TOOL_CALL_DELTA,
        TOOL_CALL_STARTED,
    }
)


_CREDENTIAL = re.compile(
    r"""(\bbearer\s+|\b(?:api[_-]?key|access_token|refresh_token|password|token|authorization)"""
    r"""["']?\s*[:=]\s*["']?(?:(?:bearer|basic)\s+)?)[^\s,;&'"<>}]+""",
    re.IGNORECASE,
)


def redact_model_error(
    result: AgentRunResult, runtime: BumblehiveRuntime, config: dict[str, Any] | None,
) -> AgentRunResult:
    """Mask credentials before sending, saving or forwarding a worker's failure."""
    if result.error is None or getattr(result, "stop_reason", None) != "model_error":
        return result
    provider = getattr(runtime.config, "provider", None)
    override = (config or {}).get("provider") or {}
    keys = (getattr(provider, "api_key", None), override.get("api_key"))

    def redact(text: str) -> str:
        for key in keys:
            if isinstance(key, str) and key.strip():
                text = text.replace(key.strip(), "[REDACTED]")
        text = _CREDENTIAL.sub(r"\1[REDACTED]", text)
        return re.sub(r"\bsk-[\w-]{8,}", "[REDACTED]", text)

    message = redact(result.error.message)
    content = redact(result.final_content) if result.final_content else result.final_content
    if message == result.error.message and content == result.final_content:
        return result
    return replace(
        result,
        error=replace(result.error, message=message),
        final_content=content,
    )


def result_frame(
    session_id: str,
    result: AgentRunResult,
    duration_s: float,
) -> dict[str, Any]:
    error = asdict(result.error) if result.error is not None else None
    return {
        "type": "result",
        "session_id": session_id,
        "final_content": result.final_content,
        "tools_used": result.tools_used,
        "usage": result.usage,
        "stop_reason": result.stop_reason,
        "duration_s": round(duration_s, 3),
        "error": error,
    }


def ui_event_frame(event: AgentEvent) -> dict[str, Any] | None:
    payload: Mapping[str, Any]
    if event.kind in _DIRECT_UI_EVENT_KINDS:
        payload = event.payload
    elif event.kind == TOOL_CALL_FINISHED:
        tool_result = event.payload.get("tool_result")
        if not isinstance(tool_result, Mapping):
            return None
        name = tool_result.get("name")
        result_document = _tool_result_document(tool_result.get("content"))
        payload = {
            "ok": event.payload.get("ok"),
            "tool_result": {
                key: tool_result[key]
                for key in ("tool_call_id", "name")
                if key in tool_result
            },
        }
        if isinstance(name, str):
            if (
                result_document.get("status") == "pending"
                and isinstance(result_document.get("task_id"), str)
            ):
                payload["tool_result"].update(
                    status="pending", task_id=result_document["task_id"],
                )
            detail = tool_detail(
                name,
                result_document,
                file_changes=event.payload.get("file_changes"),
            )
            if detail is not None:
                payload["tool_result"]["detail"] = detail
        result_error = _tool_result_error(result_document)
        if result_error is not None:
            payload["ok"] = False
            payload["error"] = {
                "code": "tool_result_error",
                "message": result_error,
                "recoverable": True,
            }
        for key in ("duration_s", "error"):
            if key in event.payload:
                payload[key] = event.payload[key]
    elif event.kind == MODEL_RESPONSE_FINISHED:
        message = event.payload.get("message")
        if not isinstance(message, Mapping):
            return None
        reasoning = message.get("reasoning_content")
        if not isinstance(reasoning, str) or not reasoning:
            return None
        payload = {"message": {"reasoning_content": reasoning}}
    else:
        return None

    return {
        "type": "event",
        "kind": event.kind,
        "run_id": event.run_id,
        "payload": dict(payload),
        "iteration": event.iteration,
        "session_id": event.session_id,
        "timestamp": event.timestamp,
    }


def _tool_result_document(value: Any) -> Mapping[str, Any]:
    if isinstance(value, Mapping):
        return value
    if not isinstance(value, str) or not value:
        return {}
    try:
        parsed = json.loads(value)
    except (json.JSONDecodeError, TypeError):
        return {}
    return parsed if isinstance(parsed, Mapping) else {}


def _tool_result_error(document: Mapping[str, Any]) -> str | None:
    error = document.get("error")
    if isinstance(error, str) and error:
        return error
    if isinstance(error, Mapping):
        message = error.get("message")
        if isinstance(message, str) and message:
            return message
    return None
