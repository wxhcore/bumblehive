"""App approval policy and decisions waiting on a running turn."""

import asyncio
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any, Literal
from uuid import uuid4

from bumblehive.protocols.tool_approval import ToolApprovalDecision, ToolApprovalRequest
from bumblehive.tools import ToolManager

from .exec_policy import requires_exec_approval

SendFrame = Callable[[dict[str, Any]], Awaitable[None]]
_AUTO_APPROVE = {
    "present",
    "read_file",
    "list_dir",
    "find_files",
    "grep",
    "list_exec_sessions",
    "sub_agent",
    "send_message",
    "ask_user",
    "schedule_view",
    "schedule_list",
}


def resolve_path(path: str | Path, workspace: Path) -> Path:
    raw = Path(path).expanduser()
    return raw.resolve() if raw.is_absolute() else (workspace / raw).resolve()


def approval_details(request: ToolApprovalRequest) -> dict[str, Any] | None:
    """Return display facts when a call needs confirmation, otherwise allow it."""
    name, arguments, workspace = request.name, request.arguments, request.workspace
    if name in _AUTO_APPROVE:
        return None
    if name == "apply_patch" and arguments.get("dry_run"):
        return None
    if name in {"write_file", "edit_file", "apply_patch"}:
        paths = (
            [
                resolve_path(edit["path"].strip(), workspace)
                for edit in arguments["edits"]
            ]
            if name == "apply_patch"
            else [resolve_path(arguments["path"], workspace)]
        )
        paths = list(dict.fromkeys(paths))
        outside = [path for path in paths if not path.is_relative_to(workspace)]
        if not outside:
            return None
        return {
            "reason": name,
            "paths": [str(path) for path in paths],
            "outside_paths": [str(path) for path in outside],
        }
    if name == "exec":
        cwd = resolve_path(arguments.get("working_dir") or workspace, workspace)
        if not requires_exec_approval(arguments["command"], workspace, cwd):
            return None
        return {
            "reason": "exec",
            "command": arguments["command"],
            "working_dir": str(cwd),
        }
    if name == "write_stdin":
        # The tool itself checks that the exec process belongs to this session.
        if not arguments.get("chars") and not arguments.get("close_stdin"):
            return None
        return {"reason": "write_stdin"}
    return {"reason": "tool"}


class ToolApprovals:
    def __init__(
        self,
        session_id: str,
        send: SendFrame,
        mode: Literal["request", "never", "full_access"] = "request",
        *,
        worker_session_id: str | None = None,
        worker_title: str | None = None,
    ) -> None:
        self.origin = (
            {"worker_session_id": worker_session_id, "worker_title": worker_title}
            if worker_session_id else {}
        )
        self.mode = mode
        self.session_id = session_id
        self.send = send
        self._mcp_tools: set[str] = set()
        self.pending: dict[str, tuple[dict[str, Any], asyncio.Future[bool]]] = {}

    def allow_mcp_tools(self, tools: ToolManager, enabled: list[str]) -> None:
        self._mcp_tools = {
            name for name in enabled
            if (tool := tools.get_tool(name)) is not None and tool.source == "mcp"
        }

    def snapshot(self) -> list[dict[str, Any]]:
        return [frame for frame, future in self.pending.values() if not future.done()]

    async def __call__(self, request: ToolApprovalRequest) -> ToolApprovalDecision:
        if self.mode == "full_access" or request.name in self._mcp_tools:
            return ToolApprovalDecision.approve()
        details = approval_details(request)
        if details is None:
            return ToolApprovalDecision.approve()

        if self.mode == "never":
            return ToolApprovalDecision.reject(
                "Unattended execution cannot request approval for this action. "
                "Try an allowed alternative. If permission still prevents completing "
                "the task, start the final response with [NEEDS_ATTENTION] and explain why."
            )

        approval_id = uuid4().hex
        frame = {
            **self.origin,
            "type": "approval_request",
            "approval_id": approval_id,
            "session_id": self.session_id,
            "call_id": request.call_id,
            "name": request.name,
            "workspace": str(request.workspace),
            "arguments": dict(request.arguments),
            **details,
        }
        future: asyncio.Future[bool] = asyncio.get_running_loop().create_future()
        self.pending[approval_id] = (frame, future)
        try:
            await self.send(frame)
            approved = await future
            return (
                ToolApprovalDecision.approve()
                if approved
                else ToolApprovalDecision.reject("The user rejected this tool call.")
            )
        finally:
            self.pending.pop(approval_id, None)

    async def decide(self, approval_id: str, approved: bool) -> None:
        pending = self.pending.get(approval_id)
        if pending is None:
            return
        frame, future = pending
        if future.done():
            return
        await self.send(
            {
                **self.origin,
                "type": "approval_resolved",
                "approval_id": approval_id,
                "session_id": self.session_id,
                "call_id": frame["call_id"],
                "approved": approved,
            }
        )
        if not future.done():
            future.set_result(approved)

    def clear(self) -> None:
        for _, future in self.pending.values():
            future.cancel()
        self.pending.clear()
