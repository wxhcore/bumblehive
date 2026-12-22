"""Workspace files explicitly handed to the user by the desktop agent."""

import json
import os
from pathlib import Path

from bumblehive import BumblehiveRuntime
from bumblehive.tools.scope import current_tool_workspace

from .schemas import SessionDetail


def workspace_file(workspace: Path, path: str) -> Path:
    target = (workspace / path).resolve()
    if not target.is_relative_to(workspace):
        raise ValueError("文件必须位于当前工作区内")
    if not target.is_file():
        raise FileNotFoundError("找不到原文件")
    return target


def register_present_tool(runtime: BumblehiveRuntime) -> None:
    @runtime.tools.tool(
        name="present",
        description=(
            "Show existing workspace files as cards in this conversation. "
            "Call after verifying the results and before your final reply. "
            "Group all completed deliverables in one call. Each card points to the current "
            "file at its path. If delivery remains blocked, tell the user where the files were saved."
        ),
        parameters={
            "type": "object",
            "properties": {
                "files": {
                    "type": "array",
                    "description": "Files the user should receive, in display order.",
                    "minItems": 1,
                    "items": {
                        "type": "object",
                        "properties": {
                            "path": {
                                "type": "string",
                                "minLength": 1,
                                "description": (
                                    "Path to an existing file inside the workspace. "
                                    "Relative paths start at the workspace root."
                                ),
                            },
                            "description": {
                                "type": "string",
                                "description": "Optional short description to help the user distinguish this file.",
                            },
                        },
                        "required": ["path"],
                        "additionalProperties": False,
                    },
                }
            },
            "required": ["files"],
            "additionalProperties": False,
        },
    )
    def present(files: list[dict[str, str]]) -> dict:
        workspace = current_tool_workspace()
        if workspace is None:
            return {"error": "当前会话没有工作区"}
        results = []
        for item in files:
            try:
                path = workspace_file(workspace, item["path"])
                with path.open("rb") as source:
                    size = os.fstat(source.fileno()).st_size
            except (OSError, ValueError, RuntimeError) as exc:
                return {"error": f"{item['path']}: {exc}"}
            results.append({**item, "path": path.relative_to(workspace).as_posix(), "size": size})
        return {"files": results}


def delivered_path(session: SessionDetail, call_id: str, index: int) -> Path:
    """Resolve only the original entry of a successful, recorded present call."""
    for message in session.messages:
        if (message.get("role") != "tool" or message.get("name") != "present"
                or message.get("tool_call_id") != call_id):
            continue
        result = message.get("content")
        if isinstance(result, str):
            result = json.loads(result)
        if not isinstance(result, dict) or result.get("error"):
            break
        files = result.get("files")
        if not isinstance(files, list) or not 0 <= index < len(files):
            break
        item = files[index]
        if isinstance(item, dict) and isinstance(item.get("path"), str):
            return workspace_file(Path(session.workspace), item["path"])
        break
    raise FileNotFoundError("找不到交付记录")
