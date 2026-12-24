import asyncio
import json
import logging
import threading
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from zipfile import ZipFile

import pytest
from fastapi.testclient import TestClient

from bumblehive.observability.events import make_event
from bumblehive.protocols.errors import AgentError
from bumblehive_server.app import create_app
from bumblehive_server.chat.frames import (
    result_frame as _result_frame,
    ui_event_frame as _ui_event_frame,
)
from bumblehive_server.chat.streaming import (
    RunEventForwarder as _RunEventForwarder,
    persist_run_metadata as _persist_run_metadata,
)
from bumblehive_server.routes.chat import chat
from bumblehive_server.chat.session import SessionController
from bumblehive_server.subagents import SubagentTasks


def _receive_frame(websocket):
    """Existing stream tests ignore the newly added delivery receipts."""
    while True:
        frame = websocket.receive_json()
        if frame["type"] != "message_status":
            return frame


@dataclass
class FakeResult:
    final_content: str = "Hello"
    tools_used: list[str] = field(default_factory=list)
    usage: dict[str, int] = field(
        default_factory=lambda: {"completion_tokens": 1}
    )
    stop_reason: str = "completed"
    error: Any = None


class FakeStream:
    def __init__(self) -> None:
        self._events = [
            make_event(
                "model.request.started",
                run_id="run-1",
                session_id="session-1",
                request={
                    "messages": [{"role": "user", "content": "internal prompt"}]
                },
            ),
            make_event(
                "model.stream.content_delta",
                run_id="run-1",
                session_id="session-1",
                delta="Hello",
            ),
            make_event(
                "model.response.finished",
                run_id="run-1",
                session_id="session-1",
                message={"role": "assistant", "content": "Hello"},
            ),
        ]

    def __aiter__(self) -> AsyncIterator[Any]:
        return self._iterate()

    async def _iterate(self) -> AsyncIterator[Any]:
        for event in self._events:
            yield event

    async def result(self) -> FakeResult:
        return FakeResult()

    async def aclose(self) -> None:
        return None


class FakeRuntime:
    config = SimpleNamespace(agent=SimpleNamespace(tool_names=None))
    tools = SimpleNamespace(tool_names=[])

    def stream(self, *_args: Any, **_kwargs: Any) -> FakeStream:
        return FakeStream()


class RecordingWebSocket:
    def __init__(self) -> None:
        self.frames: list[dict[str, Any]] = []

    async def send_json(self, frame: dict[str, Any]) -> None:
        self.frames.append(frame)


@pytest.mark.asyncio
async def test_run_event_forwarder_reuses_existing_websocket_frames() -> None:
    websocket = RecordingWebSocket()
    observer = _RunEventForwarder(
        websocket.send_json,
        SimpleNamespace(),
    )

    await observer.on_created(
        session_id="child-session",
        workspace="/tmp/workspace",
        title="Inspect project",
        content="Inspect the project",
    )
    await observer.on_event(
        make_event(
            "model.stream.content_delta",
            run_id="child-run",
            session_id="child-session",
            delta="Partial",
        )
    )
    await observer.on_result(
        session_id="child-session",
        result=FakeResult(final_content="Complete"),  # type: ignore[arg-type]
        duration_s=1.25,
    )

    assert websocket.frames[0] == {
        "type": "session_created",
        "session_id": "child-session",
        "workspace": "/tmp/workspace",
        "title": "Inspect project",
        "content": "Inspect the project",
    }
    assert websocket.frames[1]["type"] == "event"
    assert websocket.frames[1]["session_id"] == "child-session"
    assert websocket.frames[1]["payload"] == {"delta": "Partial"}
    assert websocket.frames[2] == _result_frame(
        "child-session",
        FakeResult(final_content="Complete"),  # type: ignore[arg-type]
        1.25,
    )


@pytest.mark.parametrize("name", ["sub_agent", "ask_user"])
@pytest.mark.parametrize("encoded", [False, True])
def test_pending_tool_frame_preserves_task_id(name, encoded) -> None:
    content = {"status": "pending", "task_id": "delegate-1"}
    frame = _ui_event_frame(make_event(
        "tool.call.finished",
        run_id="run-1",
        ok=True,
        tool_result={
            "tool_call_id": "delegate-1",
            "name": name,
            "content": json.dumps(content) if encoded else content,
        },
    ))
    assert frame["payload"]["tool_result"] == {
        "tool_call_id": "delegate-1", "name": name, **content,
    }


def test_ui_event_filter_removes_unused_and_large_payloads() -> None:
    internal = make_event(
        "model.request.started",
        run_id="run-1",
        request={"messages": [{"role": "user", "content": "private prompt"}]},
    )
    assert _ui_event_frame(internal) is None

    tool_finished = make_event(
        "tool.call.finished",
        run_id="run-1",
        ok=True,
        tool_result={
            "role": "tool",
            "tool_call_id": "call-1",
            "name": "read_file",
            "content": "large tool output",
        },
        duration_s=0.25,
    )
    tool_frame = _ui_event_frame(tool_finished)
    assert tool_frame is not None
    assert tool_frame["payload"] == {
        "ok": True,
        "tool_result": {
            "tool_call_id": "call-1",
            "name": "read_file",
            "detail": {"kind": "read"},
        },
        "duration_s": 0.25,
    }

    response_without_reasoning = make_event(
        "model.response.finished",
        run_id="run-1",
        message={"role": "assistant", "content": "answer"},
    )
    assert _ui_event_frame(response_without_reasoning) is None

    response_with_reasoning = make_event(
        "model.response.finished",
        run_id="run-1",
        message={
            "role": "assistant",
            "content": "answer",
            "reasoning_content": "reasoning",
        },
    )
    reasoning_frame = _ui_event_frame(response_with_reasoning)
    assert reasoning_frame is not None
    assert reasoning_frame["payload"] == {
        "message": {"reasoning_content": "reasoning"}
    }


def test_ui_event_filter_builds_bounded_tool_details() -> None:
    shell_finished = make_event(
        "tool.call.finished",
        run_id="run-1",
        ok=True,
        tool_result={
            "role": "tool",
            "tool_call_id": "call-shell",
            "name": "exec",
            "content": json.dumps(
                {
                    "command": "pnpm run build",
                    "working_dir": "/tmp/workspace",
                    "exit_code": 0,
                    "stdout": "x" * 20_000,
                    "stderr": "",
                    "stdout_truncated_chars": 12,
                }
            ),
        },
        duration_s=1.25,
    )

    shell_frame = _ui_event_frame(shell_finished)

    assert shell_frame is not None
    shell_result = shell_frame["payload"]["tool_result"]
    assert shell_result["name"] == "exec"
    assert shell_result["detail"]["kind"] == "shell"
    assert shell_result["detail"]["command"] == "pnpm run build"
    assert "已省略" in shell_result["detail"]["stdout"]
    assert shell_result["detail"]["truncatedCharacters"] == 4_012
    assert "x" * 20_000 not in str(shell_frame)

    mutation_finished = make_event(
        "tool.call.finished",
        run_id="run-1",
        ok=True,
        file_changes=[
            {
                "path": "webui/src/App.tsx",
                "added": 8,
                "deleted": 6,
                "unified_diff": (
                    "--- webui/src/App.tsx\n"
                    "+++ webui/src/App.tsx\n"
                    "@@ -117,7 +117,9 @@\n"
                    " context\n"
                    "-old\n"
                    "+new"
                ),
            }
        ],
        tool_result={
            "role": "tool",
            "tool_call_id": "call-patch",
            "name": "apply_patch",
            "content": json.dumps(
                {
                    "success": True,
                    "dry_run": False,
                    "edits": [
                        {
                            "action": "replace",
                            "path": "webui/src/App.tsx",
                            "added": 8,
                            "deleted": 6,
                        }
                    ],
                }
            ),
        },
    )

    mutation_frame = _ui_event_frame(mutation_finished)

    assert mutation_frame is not None
    assert mutation_frame["payload"]["tool_result"]["detail"] == {
        "kind": "mutation",
        "dryRun": False,
        "fileChanges": [
            {
                "path": "webui/src/App.tsx",
                "added": 8,
                "deleted": 6,
                "unifiedDiff": (
                    "--- webui/src/App.tsx\n"
                    "+++ webui/src/App.tsx\n"
                    "@@ -117,7 +117,9 @@\n"
                    " context\n"
                    "-old\n"
                    "+new"
                ),
            }
        ],
    }

    read_finished = make_event(
        "tool.call.finished",
        run_id="run-1",
        ok=True,
        tool_result={
            "role": "tool",
            "tool_call_id": "call-grep",
            "name": "grep",
            "content": json.dumps(
                {
                    "total_matches": 7,
                    "files": [
                        "webui/src/App.tsx",
                        "webui/src/components/ChatView.tsx",
                    ],
                    "truncated": False,
                    "matches": [
                        {
                            "path": "webui/src/App.tsx",
                            "line": 10,
                            "text": "private matching content",
                        }
                    ],
                }
            ),
        },
    )

    read_frame = _ui_event_frame(read_finished)

    assert read_frame is not None
    assert read_frame["payload"]["tool_result"]["detail"] == {
        "kind": "read",
        "totalMatches": 7,
        "truncated": False,
        "items": [
            "webui/src/App.tsx",
            "webui/src/components/ChatView.tsx",
        ],
    }
    assert "private matching content" not in str(read_frame)


def test_ui_event_filter_promotes_builtin_result_errors() -> None:
    tool_finished = make_event(
        "tool.call.finished",
        run_id="run-1",
        ok=True,
        tool_result={
            "role": "tool",
            "tool_call_id": "call-1",
            "name": "read_file",
            "content": json.dumps({"error": "path does not exist"}),
        },
    )

    tool_frame = _ui_event_frame(tool_finished)

    assert tool_frame is not None
    assert tool_frame["payload"]["ok"] is False
    assert tool_frame["payload"]["error"]["message"] == "path does not exist"


def test_ui_event_filter_builds_bounded_exec_session_details() -> None:
    sessions = [
        {
            "session_id": f"session-{index}-" + "s" * 400,
            "command": "python task.py " + "x" * 5_000,
            "working_dir": "/tmp/" + "workspace/" * 200,
            "running": True,
            "exit_code": None,
            "elapsed_seconds": 12.5,
            "idle_seconds": 1.25,
            "remaining_seconds": None,
        }
        for index in range(25)
    ]
    tool_finished = make_event(
        "tool.call.finished",
        run_id="run-1",
        ok=True,
        tool_result={
            "role": "tool",
            "tool_call_id": "call-sessions",
            "name": "list_exec_sessions",
            "content": json.dumps({"sessions": sessions}),
        },
    )

    tool_frame = _ui_event_frame(tool_finished)

    assert tool_frame is not None
    detail = tool_frame["payload"]["tool_result"]["detail"]
    assert detail["kind"] == "shellSessions"
    assert len(detail["sessions"]) == 20
    first = detail["sessions"][0]
    assert len(first["sessionId"]) == 300
    assert len(first["command"]) == 4_000
    assert len(first["workingDirectory"]) == 1_000
    assert first["running"] is True
    assert first["exitCode"] is None
    assert first["elapsedSeconds"] == 12.5
    assert first["idleSeconds"] == 1.25
    assert first["remainingSeconds"] is None


@pytest.mark.asyncio
async def test_run_duration_is_persisted_on_the_final_assistant_message() -> None:
    class FakeSessions:
        def __init__(self) -> None:
            self.messages = [
                {"role": "user", "content": "task"},
                {"role": "assistant", "content": None, "tool_calls": []},
                {"role": "assistant", "content": "done"},
            ]
            self.session = SimpleNamespace(lock=asyncio.Lock())

        async def get(self, _session_id: str) -> Any:
            return self.session

        def get_history(self, _session: Any) -> list[dict[str, Any]]:
            return [dict(message) for message in self.messages]

        async def replace_and_save(
            self,
            _session: Any,
            messages: list[dict[str, Any]],
        ) -> None:
            self.messages = messages

    sessions = FakeSessions()
    runtime = SimpleNamespace(sessions=sessions)

    await _persist_run_metadata(runtime, "session-1", 12.3456)

    assert "_bumblehive_ui" not in sessions.messages[1]
    assert sessions.messages[2]["_bumblehive_ui"] == {
        "duration_s": 12.346
    }


class BlockingFakeStream:
    def __init__(self, session_id: str = "session-1") -> None:
        self.closed = False
        self.session_id = session_id

    def __aiter__(self) -> AsyncIterator[Any]:
        return self._iterate()

    async def _iterate(self) -> AsyncIterator[Any]:
        yield make_event(
            "model.stream.content_delta",
            run_id="run-cancel",
            session_id=self.session_id,
            delta="Partial",
        )
        await asyncio.Event().wait()

    async def result(self) -> FakeResult:
        raise AssertionError("cancelled stream must not produce a result")

    async def aclose(self) -> None:
        self.closed = True


class CancellableFakeRuntime(FakeRuntime):
    def __init__(self) -> None:
        self.blocking_stream = BlockingFakeStream()
        self.calls = 0

    def stream(self, *_args: Any, **_kwargs: Any) -> FakeStream | BlockingFakeStream:
        self.calls += 1
        if self.calls == 1:
            return self.blocking_stream
        return FakeStream()


class ParallelFakeRuntime(FakeRuntime):
    def __init__(self) -> None:
        self.streams: dict[str, BlockingFakeStream] = {}

    def stream(
        self,
        *_args: Any,
        session_id: str,
        **_kwargs: Any,
    ) -> BlockingFakeStream:
        stream = BlockingFakeStream(session_id)
        self.streams[session_id] = stream
        return stream


class FailingFakeStream:
    def __aiter__(self) -> AsyncIterator[Any]:
        return self._iterate()

    async def _iterate(self) -> AsyncIterator[Any]:
        raise RuntimeError("simulated agent failure")
        yield

    async def result(self) -> FakeResult:
        raise AssertionError("failed stream must not produce a result")

    async def aclose(self) -> None:
        return None


class FailingFakeRuntime(FakeRuntime):
    def stream(self, *_args: Any, **_kwargs: Any) -> FailingFakeStream:
        return FailingFakeStream()


class ErrorResultFakeStream(FakeStream):
    async def result(self) -> FakeResult:
        return FakeResult(
            stop_reason="model_error",
            error=AgentError(
                code="model_error",
                message="do-not-log-this-error-message",
            ),
        )


class ErrorResultFakeRuntime(FakeRuntime):
    def stream(self, *_args: Any, **_kwargs: Any) -> ErrorResultFakeStream:
        return ErrorResultFakeStream()


class DisconnectingWebSocket:
    def __init__(self) -> None:
        self.app = SimpleNamespace(
            state=SimpleNamespace(runtime_service=FakeService())
        )

    async def accept(self) -> None:
        return None

    async def send_json(self, _payload: Any) -> None:
        return None

    async def receive_json(self) -> Any:
        from fastapi import WebSocketDisconnect

        raise WebSocketDisconnect(code=1000)


class FakeService:
    ready = True

    def __init__(self) -> None:
        self.runtime = FakeRuntime()
        self.controllers = {}
        self.subagents = SubagentTasks(self.lease, self.notify_session, self.get_session_controller)
        self.workspace = Path("/tmp/workspace")
        self.model_requests: list[Any] = []
        self.mcp_test_requests: list[Any] = []
        self.mcp_refresh_requests: list[str | None] = []
        self.skill_import_requests: list[Any] = []
        self.skill_remove_requests: list[str] = []
        self.skill_refresh_requests = 0
        self.deleted_sessions: list[str] = []
        self.settings = {
            "provider": {
                "type": "openai_chat_completions",
                "model": "test-model",
                "api_key_configured": False,
            }
        }

    async def startup(self) -> None:
        return None

    async def shutdown(self) -> None:
        await asyncio.gather(*(item.close() for item in self.controllers.values()))
        await self.subagents.cancel()

    async def notify_session(self, session_id, message_id, content):
        controller = self.controllers.get(session_id)
        if controller is None:
            return False
        return await controller.notify(message_id, content)

    async def close_session(self, session_id):
        controller = self.controllers.get(session_id)
        if controller is not None:
            await controller.close()

    def get_session_controller(self, session_id):
        if session_id not in self.controllers:
            self.controllers[session_id] = SessionController(self.lease, session_id)
        return self.controllers[session_id]

    def public_config(self) -> dict[str, Any]:
        return self.settings

    def settings_options(self) -> dict[str, Any]:
        return {
            "skills": [
                {"name": "review", "description": "Review project changes"}
            ],
            "skill_errors": [],
            "tools": [
                {
                    "name": "read_file",
                    "description": "Read a file",
                    "source": "local",
                    "parallel_safe": True,
                }
            ],
            "mcp_statuses": [],
        }

    async def update_config(self, update: dict[str, Any]) -> None:
        self.settings.update(update)

    async def list_models(
        self,
        *,
        base_url: str,
        api_key: str | None = None,
    ) -> list[str]:
        self.model_requests.append({"base_url": base_url, "api_key": api_key})
        return ["test-model", "other-model"]

    async def test_mcp_server(
        self,
        server: dict[str, Any],
        *,
        original_name: str | None = None,
    ) -> list[str]:
        self.mcp_test_requests.append(
            {"server": server, "original_name": original_name}
        )
        return ["mcp_docs_search", "mcp_docs_open"]

    async def reload_mcp_servers(
        self,
        server_name: str | None = None,
    ) -> list[str]:
        self.mcp_refresh_requests.append(server_name)
        return ["mcp_docs_search"]

    async def install_skills(
        self,
        sources: list[Path],
        *,
        replace: bool = False,
    ) -> None:
        self.skill_import_requests.append({
            "replace": replace,
            "skills": [
                (source / "SKILL.md").read_text(encoding="utf-8")
                for source in sources
            ],
        })

    async def remove_skill(self, name: str) -> None:
        self.skill_remove_requests.append(name)

    async def reload_skills(self) -> None:
        self.skill_refresh_requests += 1

    async def delete_session(self, session_id: str) -> bool:
        self.deleted_sessions.append(session_id)
        return True

    @asynccontextmanager
    async def lease(self) -> AsyncIterator[FakeRuntime]:
        yield self.runtime


class FakeSessionReader:
    def __init__(self) -> None:
        self.created_workspaces: list[Any] = []
        self.migrated_workspaces: list[Any] = []
        self.deleted_metadata: list[str] = []
        self.descendants: dict[str, list[str]] = {}

    async def create(
        self,
        workspace: Any,
    ) -> str:
        self.created_workspaces.append(workspace)
        return "created-session"

    async def migrate_missing_workspace(self, workspace: Any) -> int:
        self.migrated_workspaces.append(workspace)
        return 0

    async def delete_metadata(self, session_id: str) -> bool:
        self.deleted_metadata.append(session_id)
        return True

    async def descendant_ids(self, session_id: str) -> list[str]:
        return self.descendants.get(session_id, [])

    async def list(self) -> list[Any]:
        return []

    async def get(self, session_id: str) -> Any:
        return SimpleNamespace(
            session_id=session_id,
            workspace="/tmp/workspace",
            messages=[],
            created_at=0.0,
            updated_at=0.0,
        )


def test_create_session_uses_current_workspace() -> None:
    service = FakeService()
    reader = FakeSessionReader()
    app = create_app(
        runtime_service=service,  # type: ignore[arg-type]
        session_reader=reader,  # type: ignore[arg-type]
    )

    with TestClient(app) as client:
        response = client.post("/api/v1/sessions")
        selected_workspace_response = client.post(
            "/api/v1/sessions",
            json={"workspace": "/tmp/selected-workspace"},
        )
        blank_workspace_response = client.post(
            "/api/v1/sessions",
            json={"workspace": "   "},
        )
        deleted = client.delete("/api/v1/sessions/created-session")

    assert response.status_code == 200
    assert response.json() == {
        "session_id": "created-session",
        "workspace": str(service.workspace),
    }
    assert selected_workspace_response.status_code == 200
    assert selected_workspace_response.json() == {
        "session_id": "created-session",
        "workspace": str(Path("/tmp/selected-workspace").resolve()),
    }
    assert blank_workspace_response.status_code == 422
    assert reader.created_workspaces == [
        service.workspace,
        Path("/tmp/selected-workspace").resolve(),
    ]
    assert reader.migrated_workspaces == [service.workspace]
    assert deleted.json() == {
        "deleted": True,
        "deleted_session_ids": ["created-session"],
    }
    assert service.deleted_sessions == ["created-session"]
    assert reader.deleted_metadata == ["created-session"]


def test_delete_session_cascades_to_descendants() -> None:
    service = FakeService()
    reader = FakeSessionReader()
    reader.descendants["parent-session"] = [
        "child-session",
        "grandchild-session",
    ]
    app = create_app(
        runtime_service=service,  # type: ignore[arg-type]
        session_reader=reader,  # type: ignore[arg-type]
    )

    with TestClient(app) as client:
        deleted = client.delete("/api/v1/sessions/parent-session")

    assert deleted.status_code == 200
    assert deleted.json() == {
        "deleted": True,
        "deleted_session_ids": [
            "grandchild-session",
            "child-session",
            "parent-session",
        ],
    }
    assert service.deleted_sessions == [
        "grandchild-session",
        "child-session",
        "parent-session",
    ]
    assert reader.deleted_metadata == service.deleted_sessions


def test_schedules_without_scheduler_prompt_user_to_open_desktop() -> None:
    app = create_app(
        runtime_service=FakeService(),  # type: ignore[arg-type]
        session_reader=FakeSessionReader(),  # type: ignore[arg-type]
    )
    with TestClient(app) as client:
        response = client.get("/api/v1/schedules")

    assert response.status_code == 503
    assert response.json()["detail"] == "请打开桌面应用以使用定时任务"


def test_health_and_websocket_stream(caplog: Any) -> None:
    app = create_app(
        runtime_service=FakeService(),  # type: ignore[arg-type]
        session_reader=FakeSessionReader(),  # type: ignore[arg-type]
    )

    with caplog.at_level(logging.INFO, logger="uvicorn.error.bumblehive"):
        with TestClient(app) as client:
            health = client.get(
                "/api/v1/health",
                headers={"Origin": "http://127.0.0.1:1420"},
            )
            assert health.json() == {
                "status": "ok",
                "runtime": "ready",
            }
            assert health.headers["access-control-allow-origin"] == (
                "http://127.0.0.1:1420"
            )

            preflight = client.options(
                "/api/v1/settings",
                headers={
                    "Origin": "http://127.0.0.1:1420",
                    "Access-Control-Request-Method": "PUT",
                    "Access-Control-Request-Headers": "content-type",
                },
            )
            assert preflight.status_code == 200
            assert preflight.headers["access-control-allow-origin"] == (
                "http://127.0.0.1:1420"
            )

            with client.websocket_connect("/ws/v1/chat/session-1") as websocket:
                assert _receive_frame(websocket)["type"] == "ready"
                websocket.send_json({"type": "message", "content": "Hi"})
                event = _receive_frame(websocket)
                result = _receive_frame(websocket)

            deleted = client.delete("/api/v1/sessions/session-1")

    assert event["kind"] == "model.stream.content_delta"
    assert event["payload"]["delta"] == "Hello"
    assert result["type"] == "result"
    assert result["session_id"] == "session-1"
    assert result["final_content"] == "Hello"
    assert deleted.status_code == 200
    assert deleted.json() == {
        "deleted": True,
        "deleted_session_ids": ["session-1"],
    }
    assert "[lifecycle] startup completed | duration=" in caplog.text
    assert "[websocket] connected | session_id=session-1" in caplog.text
    assert "[agent] started | session_id=session-1" in caplog.text
    assert "stop_reason=completed | tokens=completion:1" in caplog.text
    assert "[lifecycle] shutdown completed | duration=" in caplog.text


def test_model_list_endpoint_accepts_flat_request() -> None:
    service = FakeService()
    app = create_app(
        runtime_service=service,  # type: ignore[arg-type]
        session_reader=FakeSessionReader(),  # type: ignore[arg-type]
    )

    with TestClient(app) as client:
        response = client.post(
            "/api/v1/models",
            json={
                "api_key": "temporary-secret",
                "base_url": "https://draft.example/v1",
            },
        )

    assert response.status_code == 200
    assert response.json() == {"models": ["test-model", "other-model"]}
    assert service.model_requests == [
        {
            "api_key": "temporary-secret",
            "base_url": "https://draft.example/v1",
        }
    ]


def test_settings_options_endpoint_returns_runtime_choices() -> None:
    service = FakeService()
    app = create_app(
        runtime_service=service,  # type: ignore[arg-type]
        session_reader=FakeSessionReader(),  # type: ignore[arg-type]
    )

    with TestClient(app) as client:
        response = client.get("/api/v1/settings/options")

    assert response.status_code == 200
    assert response.json() == service.settings_options()


def test_mcp_test_and_refresh_endpoints() -> None:
    service = FakeService()
    app = create_app(
        runtime_service=service,  # type: ignore[arg-type]
        session_reader=FakeSessionReader(),  # type: ignore[arg-type]
    )

    with TestClient(app) as client:
        tested = client.post(
            "/api/v1/mcp/test",
            json={
                "server": {
                    "name": "docs",
                    "url": "https://docs.example.test/mcp",
                    "headers": {"Authorization": ""},
                },
                "original_name": "old-docs",
            },
        )
        refreshed_one = client.post("/api/v1/mcp/docs/refresh")
        refreshed_all = client.post("/api/v1/mcp/refresh")

    assert tested.status_code == 200
    assert tested.json() == {
        "name": "docs",
        "registered_tools": ["mcp_docs_search", "mcp_docs_open"],
    }
    assert service.mcp_test_requests == [
        {
            "server": {
                "name": "docs",
                "url": "https://docs.example.test/mcp",
                "headers": {"Authorization": ""},
            },
            "original_name": "old-docs",
        }
    ]
    assert refreshed_one.status_code == 200
    assert refreshed_all.status_code == 200
    assert refreshed_one.json() == service.settings_options()
    assert service.mcp_refresh_requests == ["docs", None]


def test_skill_import_remove_and_refresh_endpoints() -> None:
    service = FakeService()
    app = create_app(
        runtime_service=service,  # type: ignore[arg-type]
        session_reader=FakeSessionReader(),  # type: ignore[arg-type]
    )
    archive = BytesIO()
    with ZipFile(archive, "w") as output:
        output.writestr(
            "review/SKILL.md",
            "---\nname: review\ndescription: Review changes.\n---\n",
        )

    with TestClient(app) as client:
        imported = client.post(
            "/api/v1/skills/import?replace=true",
            files={
                "files": (
                    "review.zip",
                    archive.getvalue(),
                    "application/zip",
                )
            },
        )
        refreshed = client.post("/api/v1/skills/refresh")
        removed = client.delete("/api/v1/skills/review")

    assert imported.status_code == 200
    assert refreshed.status_code == 200
    assert removed.status_code == 200
    assert service.skill_import_requests == [{
        "replace": True,
        "skills": [
            "---\nname: review\ndescription: Review changes.\n---\n"
        ],
    }]
    assert service.skill_refresh_requests == 1
    assert service.skill_remove_requests == ["review"]


def test_skill_import_rejects_unsafe_archives() -> None:
    service = FakeService()
    app = create_app(
        runtime_service=service,  # type: ignore[arg-type]
        session_reader=FakeSessionReader(),  # type: ignore[arg-type]
    )
    archive = BytesIO()
    with ZipFile(archive, "w") as output:
        output.writestr("../SKILL.md", "unsafe")

    with TestClient(app) as client:
        response = client.post(
            "/api/v1/skills/import",
            files={
                "files": (
                    "unsafe.zip",
                    archive.getvalue(),
                    "application/zip",
                )
            },
        )

    assert response.status_code == 422
    assert "不安全路径" in response.json()["detail"]
    assert service.skill_import_requests == []


def test_model_list_endpoint_maps_validation_and_provider_errors() -> None:
    from bumblehive_server.runtime_service import ModelListError

    service = FakeService()
    app = create_app(
        runtime_service=service,  # type: ignore[arg-type]
        session_reader=FakeSessionReader(),  # type: ignore[arg-type]
    )

    async def reject_new_url(**_kwargs: Any) -> list[str]:
        raise ValueError("API Key is required when querying a different Base URL")

    service.list_models = reject_new_url  # type: ignore[method-assign]
    with TestClient(app) as client:
        response = client.post(
            "/api/v1/models",
            json={"base_url": "https://new.example/v1"},
        )
    assert response.status_code == 422

    async def fail_provider(**_kwargs: Any) -> list[str]:
        raise ModelListError("third-party model query failed")

    service.list_models = fail_provider  # type: ignore[method-assign]
    with TestClient(app) as client:
        response = client.post(
            "/api/v1/models",
            json={
                "base_url": "https://new.example/v1",
                "api_key": "temporary-secret",
            },
        )
    assert response.status_code == 502


def test_websocket_can_cancel_a_run_and_continue_on_the_same_connection(
    caplog: Any,
) -> None:
    service = FakeService()
    runtime = CancellableFakeRuntime()
    service.runtime = runtime  # type: ignore[assignment]
    app = create_app(
        runtime_service=service,  # type: ignore[arg-type]
        session_reader=FakeSessionReader(),  # type: ignore[arg-type]
    )

    with caplog.at_level(logging.INFO, logger="uvicorn.error.bumblehive"):
        with TestClient(app) as client:
            with client.websocket_connect("/ws/v1/chat/session-1") as websocket:
                assert _receive_frame(websocket)["type"] == "ready"
                websocket.send_json({"type": "message", "content": "Start"})
                assert _receive_frame(websocket)["payload"]["delta"] == "Partial"

                websocket.send_json({"type": "cancel"})
                cancelled = _receive_frame(websocket)
                assert cancelled == {
                    "type": "cancelled",
                    "session_id": "session-1",
                }

                websocket.send_json({"type": "message", "content": "Continue"})
                assert _receive_frame(websocket)["payload"]["delta"] == "Hello"
                assert _receive_frame(websocket)["type"] == "result"

    assert runtime.blocking_stream.closed is True
    assert "[agent] cancelled | session_id=session-1 | duration=" in caplog.text


def test_different_sessions_can_stream_in_parallel() -> None:
    service = FakeService()
    runtime = ParallelFakeRuntime()
    service.runtime = runtime  # type: ignore[assignment]
    app = create_app(
        runtime_service=service,  # type: ignore[arg-type]
        session_reader=FakeSessionReader(),  # type: ignore[arg-type]
    )

    with TestClient(app) as client:
        with client.websocket_connect("/ws/v1/chat/session-1") as first:
            assert _receive_frame(first)["type"] == "ready"
            first.send_json({"type": "message", "content": "First"})
            assert _receive_frame(first)["payload"]["delta"] == "Partial"

            with client.websocket_connect("/ws/v1/chat/session-2") as second:
                assert _receive_frame(second)["type"] == "ready"
                second.send_json({"type": "message", "content": "Second"})
                assert _receive_frame(second)["payload"]["delta"] == "Partial"

                first.send_json({"type": "cancel"})
                second.send_json({"type": "cancel"})
                assert _receive_frame(first)["type"] == "cancelled"
                assert _receive_frame(second)["type"] == "cancelled"

    assert set(runtime.streams) == {"session-1", "session-2"}
    assert all(stream.closed for stream in runtime.streams.values())


def test_agent_failure_logs_traceback_without_prompt(caplog: Any) -> None:
    service = FakeService()
    service.runtime = FailingFakeRuntime()  # type: ignore[assignment]
    app = create_app(
        runtime_service=service,  # type: ignore[arg-type]
        session_reader=FakeSessionReader(),  # type: ignore[arg-type]
    )

    with caplog.at_level(logging.INFO, logger="uvicorn.error.bumblehive"):
        with TestClient(app) as client:
            with client.websocket_connect("/ws/v1/chat/session-1") as websocket:
                assert _receive_frame(websocket)["type"] == "ready"
                websocket.send_json(
                    {
                        "type": "message",
                        "content": "do-not-log-this-prompt",
                    }
                )
                error = _receive_frame(websocket)

    assert error["type"] == "error"
    assert error["code"] == "runtime_error"
    failure_records = [
        record
        for record in caplog.records
        if record.getMessage().startswith("[agent] failed")
    ]
    assert len(failure_records) == 1
    assert failure_records[0].exc_info is not None
    assert "do-not-log-this-prompt" not in caplog.text


def test_websocket_disconnect_logs_duration(caplog: Any) -> None:
    websocket = DisconnectingWebSocket()

    with caplog.at_level(logging.INFO, logger="uvicorn.error.bumblehive"):
        asyncio.run(chat(websocket, "session-1"))  # type: ignore[arg-type]

    assert "[websocket] connected | session_id=session-1" in caplog.text
    assert "[websocket] disconnected | session_id=session-1 | duration=" in caplog.text


def test_agent_error_result_logs_code_without_error_message(caplog: Any) -> None:
    service = FakeService()
    service.runtime = ErrorResultFakeRuntime()  # type: ignore[assignment]
    app = create_app(
        runtime_service=service,  # type: ignore[arg-type]
        session_reader=FakeSessionReader(),  # type: ignore[arg-type]
    )

    with caplog.at_level(logging.INFO, logger="uvicorn.error.bumblehive"):
        with TestClient(app) as client:
            with client.websocket_connect("/ws/v1/chat/session-1") as websocket:
                assert _receive_frame(websocket)["type"] == "ready"
                websocket.send_json({"type": "message", "content": "Hi"})
                assert _receive_frame(websocket)["type"] == "event"
                result = _receive_frame(websocket)

    assert result["type"] == "result"
    assert result["error"]["code"] == "model_error"
    assert "[agent] failed | session_id=session-1" in caplog.text
    assert "stop_reason=model_error | error_code=model_error" in caplog.text
    assert "do-not-log-this-error-message" not in caplog.text


class ApprovalFakeStream(FakeStream):
    def __init__(self, handler, workspace, target):
        super().__init__()
        self.handler = handler
        self.workspace = workspace
        self.target = target
        self.closed = False
        self.outcome = None

    async def _iterate(self):
        from bumblehive.protocols import ToolCall
        from bumblehive.tools import ToolManager

        async with ToolManager() as tools:
            tools.register_builtin_tools()
            self.outcome = await tools.execute_call(
                ToolCall(
                    "write-1",
                    "write_file",
                    {"path": str(self.target), "content": "approved"},
                ),
                workspace=self.workspace,
                approval_handler=self.handler,
            )
        yield make_event(
            "model.stream.content_delta",
            run_id="run-1",
            session_id="session-1",
            delta="Done",
        )

    async def aclose(self):
        # Exercise disconnects while asynchronous cleanup is still in progress.
        await asyncio.sleep(0.01)
        self.closed = True


class ApprovalFakeRuntime(FakeRuntime):
    def __init__(self, workspace, target):
        self.workspace = workspace
        self.target = target
        self.streams = []

    def stream(self, *_args, approval_handler, **_kwargs):
        stream = ApprovalFakeStream(approval_handler, self.workspace, self.target)
        self.streams.append(stream)
        return stream


@pytest.mark.parametrize("approved", [False, True])
def test_websocket_approval_controls_actual_file_write(tmp_path, approved):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    target = tmp_path / "outside.txt"
    service = FakeService()
    runtime = ApprovalFakeRuntime(workspace, target)
    service.runtime = runtime
    app = create_app(runtime_service=service, session_reader=FakeSessionReader())
    with (
        TestClient(app) as client,
        client.websocket_connect("/ws/v1/chat/session-1") as websocket,
    ):
        assert _receive_frame(websocket)["type"] == "ready"
        websocket.send_json({"type": "message", "content": "Write"})
        approval = _receive_frame(websocket)
        assert approval["type"] == "approval_request"
        assert not target.exists()
        websocket.send_json(
            {
                "type": "approval_decision",
                "approval_id": approval["approval_id"],
                "approved": approved,
            }
        )
        assert _receive_frame(websocket)["type"] == "approval_resolved"
        assert _receive_frame(websocket)["type"] == "event"
        assert _receive_frame(websocket)["type"] == "result"
        assert target.exists() is approved
    if not approved:
        assert runtime.streams[0].outcome.error.code == "tool_approval_denied"


def test_websocket_cancel_clears_and_disconnect_preserves_approval(tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    target = tmp_path / "outside.txt"
    service = FakeService()
    runtime = ApprovalFakeRuntime(workspace, target)
    service.runtime = runtime
    app = create_app(runtime_service=service, session_reader=FakeSessionReader())
    disconnected = threading.Event()

    async def observed_app(scope, receive, send):
        try:
            await app(scope, receive, send)
        finally:
            if scope["type"] == "websocket":
                disconnected.set()

    with TestClient(observed_app) as client:
        with client.websocket_connect("/ws/v1/chat/session-1") as websocket:
            _receive_frame(websocket)
            websocket.send_json({"type": "message", "content": "Write"})
            approval = _receive_frame(websocket)
            websocket.send_json({"type": "cancel"})
            assert _receive_frame(websocket)["type"] == "cancelled"
            assert not target.exists() and runtime.streams[0].closed
            websocket.send_json(
                {
                    "type": "approval_decision",
                    "approval_id": approval["approval_id"],
                    "approved": True,
                }
            )
            websocket.send_json({"type": "message", "content": "Write again"})
            assert _receive_frame(websocket)["type"] == "approval_request"
            # Let disconnect cleanup finish before TestClient cancels its scope.
            websocket.close()
            assert disconnected.wait(timeout=5)
        assert not target.exists()
        assert not runtime.streams[1].closed
        assert runtime.streams[1].handler.pending
        with client.websocket_connect("/ws/v1/chat/session-1") as reconnected:
            ready = _receive_frame(reconnected)
            assert ready["running"] is True
            approval = ready["approvals"][0]
            reconnected.send_json(
                {
                    "type": "approval_decision",
                    "approval_id": approval["approval_id"],
                    "approved": False,
                }
            )
            assert _receive_frame(reconnected)["type"] == "approval_resolved"
            assert _receive_frame(reconnected)["type"] == "event"
            assert _receive_frame(reconnected)["type"] == "result"


def test_websocket_full_access_is_scoped_to_one_run(tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    target = tmp_path / "outside.txt"
    service = FakeService()
    runtime = ApprovalFakeRuntime(workspace, target)
    service.runtime = runtime
    app = create_app(runtime_service=service, session_reader=FakeSessionReader())
    with (
        TestClient(app) as client,
        client.websocket_connect("/ws/v1/chat/session-1") as websocket,
    ):
        _receive_frame(websocket)
        websocket.send_json(
            {"type": "message", "content": "Write", "approval_mode": "full_access"}
        )
        assert _receive_frame(websocket)["type"] == "event"
        assert _receive_frame(websocket)["type"] == "result"
        assert target.read_text() == "approved"
        target.unlink()
        websocket.send_json(
            {"type": "message", "content": "Write again", "approval_mode": "request"}
        )
        approval = _receive_frame(websocket)
        assert approval["type"] == "approval_request"
        assert not target.exists()
        websocket.send_json(
            {
                "type": "approval_decision",
                "approval_id": approval["approval_id"],
                "approved": False,
            }
        )
        assert _receive_frame(websocket)["type"] == "approval_resolved"
        assert _receive_frame(websocket)["type"] == "event"
        assert _receive_frame(websocket)["type"] == "result"
        assert not target.exists()


def test_real_sdk_stream_recovers_steer_after_approval_cancel_and_reconnect(tmp_path):
    from bumblehive import AgentRunResult, AgentRunStream
    from bumblehive.agent.control import _RunControl
    from bumblehive.protocols.tool_approval import ToolApprovalRequest

    class Runtime(FakeRuntime):
        def __init__(self):
            self.requests = []

        def stream(self, content, *, config, approval_handler, **kwargs):
            control = _RunControl()
            first_turn = not self.requests
            self.requests.append((content, config, approval_handler.mode))

            async def execute(hook):
                if first_turn:
                    await approval_handler(
                        ToolApprovalRequest(
                            call_id="approval-tool",
                            name="exec",
                            arguments={"command": "printf test > ../outside.txt"},
                            workspace=tmp_path,
                        )
                    )
                return AgentRunResult(
                    content,
                    [{"role": "user", "content": content}] + control._drain_all(),
                )

            return AgentRunStream(execute, control)

    service = FakeService()
    service.runtime = runtime = Runtime()
    app = create_app(runtime_service=service, session_reader=FakeSessionReader())
    config = {"generation": {"temperature": 0.2}}
    with TestClient(app) as client:
        with client.websocket_connect("/ws/v1/chat/session-1") as websocket:
            assert websocket.receive_json()["type"] == "ready"
            websocket.send_json({"type": "message", "message_id": "A", "content": "A"})
            assert _receive_frame(websocket)["type"] == "approval_request"
            websocket.send_json(
                {
                    "type": "message",
                    "message_id": "B",
                    "content": "same",
                    "config": config,
                    "approval_mode": "full_access",
                }
            )
            assert websocket.receive_json()["status"] == "queued"
            websocket.send_json(
                {"type": "message", "message_id": "C", "content": "same"}
            )
            assert websocket.receive_json()["status"] == "queued"
            websocket.send_json({"type": "steer", "message_id": "B"})
            assert websocket.receive_json()["status"] == "steered"
            websocket.send_json({"type": "cancel"})
            restored = websocket.receive_json()
            assert restored["status"] == "queued" and restored["message_id"] == "B"
            assert restored["position"] == 0
            assert websocket.receive_json()["type"] == "cancelled"
            assert len(runtime.requests) == 1
            with client.websocket_connect("/ws/v1/chat/session-1") as reconnected:
                snapshot = reconnected.receive_json()
                assert snapshot["running"] is False and snapshot["approvals"] == []
                assert [item["message_id"] for item in snapshot["pending"]] == [
                    "B",
                    "C",
                ]
                reconnected.send_json({"type": "steer", "message_id": "B"})
                assert _receive_frame(reconnected)["type"] == "result"
                assert _receive_frame(reconnected)["type"] == "result"
            assert runtime.requests == [
                ("A", {"agent": {"tool_names": []}}, "request"),
                ("same", {**config, "agent": {"tool_names": []}}, "full_access"),
                ("same", {"agent": {"tool_names": []}}, "request"),
            ]


def test_super_mode_api_and_websocket_approval_survive_reconnect(tmp_path):
    from bumblehive import BumblehiveRuntime
    from bumblehive.protocols import ToolCall
    from bumblehive.providers.base import ModelResponse
    from bumblehive.session.manager import SessionManager
    from bumblehive_server.runtime_service import RuntimeService
    from bumblehive_server.session_reader import SessionReader
    from test_background_subagents import DelegationProvider

    workspace = tmp_path / "workspace"
    workspace.mkdir()
    target = tmp_path / "worker-output"
    reader = SessionReader(tmp_path / "sessions")
    provider = DelegationProvider()

    async def generate(request):
        last = request.messages[-1]
        if last["role"] == "user" and last["content"].startswith("Delegate"):
            return ModelResponse(None, [ToolCall("delegate", "sub_agent", {"title": "Writer", "task": "Write"})], "tool_calls")
        if last["role"] == "user" and last["content"].startswith("Write"):
            return ModelResponse(None, [ToolCall("write", "write_file", {"path": str(target), "content": "approved"})], "tool_calls")
        return ModelResponse(content="Done")

    provider.generate = generate

    def factory(config):
        runtime = BumblehiveRuntime(config)
        runtime.sessions = SessionManager(reader.directory)

        async def get_provider(_):
            return provider

        runtime._get_provider = get_provider
        return runtime

    service = RuntimeService(tmp_path / "config.json", session_reader=reader, runtime_factory=factory)
    with TestClient(create_app(runtime_service=service, session_reader=reader)) as client:
        sessions = "/api/v1/sessions"
        root = client.post(sessions, json={"workspace": str(workspace)}).json()["session_id"]
        endpoint = f"{sessions}/{root}/super-mode"
        assert client.get(sessions).json()["sessions"][0]["super_mode"] is False
        assert client.put(endpoint, json={"enabled": True}).json() == {"super_mode": True}
        socket_url = f"/ws/v1/chat/{root}"
        with client.websocket_connect(socket_url) as socket:
            assert socket.receive_json()["type"] == "ready"
            socket.send_json({"content": "Delegate", "config": {"runtime": {"workspace": str(workspace)}}})
            idle = False
            approval = None
            while not idle or approval is None:
                frame = socket.receive_json()
                if frame["type"] == "approval_request":
                    approval = frame
                if frame["type"] == "result" and frame["session_id"] == root:
                    idle = True
        assert approval["worker_title"] == "Writer" and not target.exists()
        assert client.put(endpoint, json={"enabled": False}).status_code == 409
        with client.websocket_connect(socket_url) as socket:
            snapshot = socket.receive_json()
            assert not snapshot["running"] and snapshot["approvals"] == [approval]
            socket.send_json({"type": "approval_decision", "approval_id": approval["approval_id"], "approved": True})
            while True:
                frame = socket.receive_json()
                if frame["type"] == "result" and frame["session_id"] == root:
                    break
        assert target.read_text() == "approved"
        assert client.put(endpoint, json={"enabled": False}).json() == {"super_mode": False}
        child = approval["worker_session_id"]
        assert client.put(f"{sessions}/{child}/super-mode", json={"enabled": True}).status_code == 400
        assert client.put(f"{sessions}/absent/super-mode", json={"enabled": True}).status_code == 404
