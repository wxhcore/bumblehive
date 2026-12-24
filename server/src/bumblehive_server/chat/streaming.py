from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable, Mapping
from time import perf_counter
from typing import Any

from fastapi import WebSocketDisconnect

from bumblehive.agent import AgentRunResult, AgentRunStream
from bumblehive.observability import AgentEvent

from ..agent_roles import AgentRole, role_config
from ..logging_utils import elapsed_since, format_token_usage, safe_log_value
from ..schemas import ChatRequest
from ..subagents import RuntimeLease, SubagentRunObserver, observe_subagents
from ..tool_context import capture_tool_call
from .approval import SendFrame, ToolApprovals
from .frames import redact_model_error, result_frame, ui_event_frame

logger = logging.getLogger("uvicorn.error.bumblehive")


class RunEventForwarder(SubagentRunObserver):
    def __init__(self, send: SendFrame, runtime: Any) -> None:
        self._send = send
        self._runtime = runtime

    async def on_created(
        self,
        *,
        session_id: str,
        workspace: str,
        title: str,
        content: str,
    ) -> None:
        await self._send(
            {
                "type": "session_created",
                "session_id": session_id,
                "workspace": workspace,
                "title": title,
                "content": content,
            }
        )

    async def on_followup(self, *, session_id: str, message_id: str, content: str) -> None:
        await self._send({
            "type": "message_status", "status": "started", "session_id": session_id,
            "message_id": message_id, "content": content,
        })

    async def on_event(self, event: AgentEvent) -> None:
        frame = ui_event_frame(event)
        if frame is not None:
            await self._send(frame)

    async def on_result(
        self,
        *,
        session_id: str,
        result: AgentRunResult,
        duration_s: float,
    ) -> None:
        frame = result_frame(session_id, result, duration_s)
        await persist_run_metadata(
            self._runtime, session_id, duration_s,
            model_error=frame["error"] if result.stop_reason == "model_error" else None,
        )
        await self._send(frame)

    async def on_error(self, *, session_id: str, message: str) -> None:
        await self._send(
            {
                "type": "error",
                "session_id": session_id,
                "code": "runtime_error",
                "message": message,
            }
        )

    async def on_cancelled(self, *, session_id: str) -> None:
        await self._send({"type": "cancelled", "session_id": session_id})


async def stream_turn(
    send: SendFrame,
    lease: RuntimeLease,
    session_id: str,
    request: ChatRequest,
    approvals: ToolApprovals,
    *,
    role: AgentRole,
    on_stream_ready: Callable[[AgentRunStream], Awaitable[None]] | None = None,
) -> AgentRunResult:
    started_at = perf_counter()
    session_label = safe_log_value(session_id)
    logger.info("[agent] started | session_id=%s", session_label)
    try:
        async with lease() as runtime:
            observer = RunEventForwarder(send, runtime)
            with observe_subagents(observer):
                config = role_config(runtime, request.config, "scheduled" if request._scheduled else role)
                approvals.allow_mcp_tools(runtime.tools, config["agent"]["tool_names"])
                stream = runtime.stream(
                    request.content,
                    session_id=session_id,
                    config=config,
                    approval_handler=approvals,
                    hooks=capture_tool_call,
                )
                try:
                    if on_stream_ready is not None:
                        await on_stream_ready(stream)
                    async for event in stream:
                        await observer.on_event(event)
                    result = redact_model_error(await stream.result(), runtime, request.config)
                finally:
                    approvals.clear()
                    await stream.aclose()
    except asyncio.CancelledError:
        logger.info(
            "[agent] cancelled | session_id=%s | duration=%s",
            session_label,
            elapsed_since(started_at),
        )
        raise
    except WebSocketDisconnect:
        logger.info(
            "[agent] cancelled | session_id=%s | reason=websocket_disconnect | "
            "duration=%s",
            session_label,
            elapsed_since(started_at),
        )
        raise
    except Exception:
        logger.exception(
            "[agent] failed | session_id=%s | duration=%s",
            session_label,
            elapsed_since(started_at),
        )
        raise

    duration_s = max(0.0, perf_counter() - started_at)
    if result.error is None:
        logger.info(
            "[agent] completed | session_id=%s | duration=%s | "
            "stop_reason=%s | tokens=%s",
            session_label,
            elapsed_since(started_at),
            safe_log_value(result.stop_reason),
            format_token_usage(result.usage),
        )
    else:
        logger.warning(
            "[agent] failed | session_id=%s | duration=%s | stop_reason=%s | "
            "error_code=%s | tokens=%s",
            session_label,
            elapsed_since(started_at),
            safe_log_value(result.stop_reason),
            safe_log_value(result.error.code),
            format_token_usage(result.usage),
        )

    await observer.on_result(session_id=session_id, result=result, duration_s=duration_s)
    return result


async def persist_run_metadata(
    runtime: Any,
    session_id: str,
    duration_s: float,
    *,
    model_error: dict[str, Any] | None = None,
) -> None:
    """Store timing and error details outside provider-visible message content."""
    if not hasattr(runtime, "sessions"):
        return
    try:
        session = await runtime.sessions.get(session_id)
        async with session.lock:
            messages = runtime.sessions.get_history(session)
            for index in range(len(messages) - 1, -1, -1):
                message = messages[index]
                if message.get("role") != "assistant":
                    continue
                updated = dict(message)
                metadata = updated.get("_bumblehive_ui")
                ui_metadata = dict(metadata) if isinstance(metadata, Mapping) else {}
                ui_metadata["duration_s"] = round(duration_s, 3)
                if model_error is not None:
                    ui_metadata["model_error"] = model_error
                updated["_bumblehive_ui"] = ui_metadata
                messages[index] = updated
                await runtime.sessions.replace_and_save(session, messages)
                return
    except Exception:
        logger.warning(
            "[session] failed to persist run metadata | session_id=%s",
            safe_log_value(session_id),
            exc_info=True,
        )
