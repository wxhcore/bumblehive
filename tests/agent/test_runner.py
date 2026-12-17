import asyncio
import threading
from pathlib import Path
from typing import Any

import pytest

from bumblehive.agent import ToolCallingRunner
from bumblehive.agent.control import _RunControl
from bumblehive.observability.emitter import EventEmitter
from bumblehive.protocols import GenerationConfig, ToolCall
from bumblehive.protocols.errors import AgentError
from bumblehive.providers import ModelProvider, ModelRequest, ModelResponse
from bumblehive.tools import CallableTool, ToolApprovalDecision, ToolManager


class SequenceProvider(ModelProvider):
    def __init__(self, responses: list[ModelResponse]) -> None:
        self.responses = list(responses)
        self.requests: list[ModelRequest] = []

    async def generate(self, request: ModelRequest) -> ModelResponse:
        self.requests.append(request)
        return self.responses.pop(0)


def _call(name: str, arguments: dict[str, Any] | None = None) -> ToolCall:
    return ToolCall(id=f"call_{name}", name=name, arguments=arguments or {})


def _tools() -> ToolManager:
    tools = ToolManager()

    @tools.tool
    def add(a: int, b: int) -> int:
        """Add two integers."""
        return a + b

    @tools.tool
    def explode() -> None:
        """Raise an execution error."""
        raise RuntimeError("boom")

    return tools


@pytest.mark.asyncio
async def test_prompt_counting_runs_off_loop_and_generation_stays_on_loop() -> None:
    loop = asyncio.get_running_loop()
    loop_thread = threading.get_ident()
    counter_threads = []

    class Provider(ModelProvider):
        def estimate_prompt_tokens(self, messages, tools, model):
            counter_threads.append(threading.get_ident())
            return 42, "custom"

        async def generate(self, request):
            assert asyncio.get_running_loop() is loop
            return ModelResponse(content="done")

    result = await ToolCallingRunner().run(
        provider=Provider(),
        tools=ToolManager(),
        messages=[{"role": "user", "content": "hello"}],
        model="test-model",
    )

    assert result.final_content == "done"
    assert counter_threads and loop_thread not in counter_threads


@pytest.mark.asyncio
@pytest.mark.parametrize("boundary", ["iteration.started", "checkpoint", "model.request.started", "model.response.finished"])
async def test_steering_consumes_one_snapshot_and_continues_after_text(
    boundary,
) -> None:
    control = _RunControl()
    control.steer("before")
    original = [{"role": "user", "content": "original"}]
    provider = SequenceProvider(
        [
            ModelResponse(content="first answer", usage={"completion_tokens": 2}),
            ModelResponse(content="second answer", usage={"completion_tokens": 3}),
        ]
    )
    events = []
    checkpoints = []
    injected = False

    def inject():
        nonlocal injected
        if not injected:
            control.steer("extra")
            injected = True

    async def hook(event):
        events.append(event)
        if event.kind == boundary:
            inject()
        if event.kind in {"final_result", "run.finished"}:
            with pytest.raises(RuntimeError):
                control.steer("too late")

    async def checkpoint(messages):
        checkpoints.append(messages)
        if boundary == "checkpoint":
            inject()

    result = await ToolCallingRunner().run(
        provider=provider,
        tools=ToolManager(),
        messages=original,
        model="test-model",
        control=control,
        emitter=EventEmitter.from_hooks(hook),
        checkpoint_callback=checkpoint,
    )
    first_contents = [m["content"] for m in provider.requests[0].messages]
    # Existing context governance merges adjacent user messages for the provider.
    assert first_contents == (
        ["original\n\nbefore\n\nextra"]
        if boundary == "iteration.started"
        else ["original\n\nbefore"]
    )
    if boundary == "iteration.started":
        assert len(provider.requests) == 1
        assert result.final_content == "first answer"
    else:
        assert [m["content"] for m in provider.requests[1].messages] == [
            "original\n\nbefore",
            "first answer",
            "extra",
        ]
        assert result.final_content == "second answer"
        assert result.usage == {"completion_tokens": 5}
    assert checkpoints[-1] == result.messages
    assert [m["content"] for m in result.messages[:2]] == ["original", "before"]
    assert [e.kind for e in events].count("final_result") == 1
    assert [e.kind for e in events].count("run.finished") == 1
    assert [e.kind for e in events].count("iteration.finished") == len(
        provider.requests
    )
    assert (
        next(e for e in events if e.kind == "iteration.started").payload[
            "message_count"
        ]
        == 1
    )
    assert original == [{"role": "user", "content": "original"}]
    assert control.take_pending() == []


@pytest.mark.asyncio
@pytest.mark.parametrize("parallel", [False, True])
async def test_steering_waits_for_approval_and_complete_tool_batch(parallel) -> None:
    control = _RunControl()
    tools = ToolManager()
    approved = asyncio.Event()
    approve_release = asyncio.Event()
    entered = asyncio.Queue()
    releases = [asyncio.Event(), asyncio.Event()]

    @tools.tool(parallel_safe=parallel)
    async def work(index: int) -> str:
        """Run controlled work."""
        entered.put_nowait(index)
        await releases[index].wait()
        return f"result-{index}"

    async def approve(_request):
        approved.set()
        await approve_release.wait()
        return ToolApprovalDecision.approve()

    provider = SequenceProvider(
        [
            ModelResponse(
                content="",
                tool_calls=[
                    ToolCall(id="a", name="work", arguments={"index": 0}),
                    ToolCall(id="b", name="work", arguments={"index": 1}),
                ],
                finish_reason="tool_calls",
            ),
            ModelResponse(content="done"),
        ]
    )
    task = asyncio.create_task(
        ToolCallingRunner().run(
            provider=provider,
            tools=tools,
            messages=[{"role": "user", "content": "start"}],
            model="test-model",
            control=control,
            approval_handler=approve,
        )
    )
    try:
        await asyncio.wait_for(approved.wait(), timeout=1)
        control.steer("during approval")
        approve_release.set()
        await asyncio.wait_for(entered.get(), timeout=1)
        control.steer("during tools")
        assert len(provider.requests) == 1
        if parallel:
            await asyncio.wait_for(entered.get(), timeout=1)
            releases[1].set()
            releases[0].set()
        else:
            releases[0].set()
            await asyncio.wait_for(entered.get(), timeout=1)
            assert len(provider.requests) == 1
            releases[1].set()
        result = await asyncio.wait_for(task, timeout=1)
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
    assert [m["role"] for m in provider.requests[1].messages] == [
        "user",
        "assistant",
        "tool",
        "tool",
        "user",
    ]
    assert [m["content"] for m in result.messages[2:6]] == [
        "result-0",
        "result-1",
        "during approval",
        "during tools",
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize("ending", ["model_error", "exception", "max_iterations"])
async def test_steering_closes_before_terminal_events_and_keeps_pending(ending) -> None:
    control = _RunControl()
    observed = []

    class Provider(SequenceProvider):
        async def generate(self, request):
            control.steer("unconsumed")
            if ending == "exception":
                raise ValueError("provider failed")
            return await super().generate(request)

    provider = Provider(
        [
            ModelResponse(
                content="answer",
                error=(
                    AgentError(code="bad", message="failed", recoverable=False)
                    if ending == "model_error"
                    else None
                ),
            )
        ]
    )

    async def hook(event):
        if event.kind in {"final_result", "run.finished", "run.error"}:
            with pytest.raises(RuntimeError):
                control.steer("late")
            observed.append(event.kind)

    async def checkpoint(_messages):
        if ending == "model_error" or (
            ending == "max_iterations" and len(_messages) == 3
        ):
            with pytest.raises(RuntimeError):
                control.steer("late checkpoint")

    execution = ToolCallingRunner().run(
        provider=provider,
        tools=ToolManager(),
        messages=[{"role": "user", "content": "start"}],
        model="test-model",
        max_iterations=1,
        control=control,
        emitter=EventEmitter.from_hooks(hook),
        checkpoint_callback=checkpoint,
    )
    if ending == "exception":
        with pytest.raises(ValueError, match="provider failed"):
            await execution
        assert observed == ["run.error"]
    else:
        result = await execution
        assert result.stop_reason == ending
        assert observed == ["final_result", "run.finished"]
        assert len(provider.requests) == 1
    assert control.take_pending() == [{"role": "user", "content": "unconsumed"}]


@pytest.mark.asyncio
async def test_steering_checkpoint_failure_does_not_requeue_consumed_input() -> None:
    control = _RunControl()
    control.steer("consumed")
    provider = SequenceProvider([])

    async def checkpoint(messages):
        assert messages[-1]["content"] == "consumed"
        control.steer("unconsumed")
        raise OSError("save failed")

    with pytest.raises(OSError, match="save failed"):
        await ToolCallingRunner().run(
            provider=provider,
            tools=ToolManager(),
            messages=[],
            model="test-model",
            control=control,
            checkpoint_callback=checkpoint,
        )
    assert not provider.requests
    assert control.take_pending() == [{"role": "user", "content": "unconsumed"}]


@pytest.mark.asyncio
async def test_steering_is_not_drained_again_during_provider_retry() -> None:
    from bumblehive.providers import RetryConfig

    control = _RunControl()
    control.steer("before")

    class RetryProvider(SequenceProvider):
        async def generate(self, request):
            if not self.requests:
                control.steer("during retry")
            return await super().generate(request)

        async def generate_with_retry(self, request, *, retry=None):
            return await super().generate_with_retry(
                request,
                retry=RetryConfig(max_retries=1, retry_delays=(0,)),
            )

    provider = RetryProvider(
        [
            ModelResponse(
                content=None,
                error=AgentError(code="retry", message="retry", recoverable=True),
            ),
            ModelResponse(content="first answer"),
            ModelResponse(content="done"),
        ]
    )
    result = await ToolCallingRunner().run(
        provider=provider,
        tools=ToolManager(),
        messages=[{"role": "user", "content": "start"}],
        model="test-model",
        control=control,
    )
    assert provider.requests[0] is provider.requests[1]
    assert [m["content"] for m in provider.requests[0].messages] == ["start\n\nbefore"]
    assert [m["content"] for m in provider.requests[2].messages] == [
        "start\n\nbefore",
        "first answer",
        "during retry",
    ]
    assert result.final_content == "done"


@pytest.mark.asyncio
async def test_control_without_steering_preserves_requests_results_and_events() -> None:
    outputs = []
    for control in (None, _RunControl()):
        provider = SequenceProvider(
            [
                ModelResponse(
                    content="",
                    tool_calls=[_call("add", {"a": 1, "b": 2})],
                    finish_reason="tool_calls",
                ),
                ModelResponse(content="done", usage={"completion_tokens": 4}),
            ]
        )
        events = []

        async def hook(event):
            payload = dict(event.payload)
            if event.kind == "tool.call.finished":
                # Wall-clock duration varies between otherwise identical runs.
                assert payload.pop("duration_s") >= 0
            events.append((event.kind, event.iteration, payload))

        result = await ToolCallingRunner().run(
            provider=provider,
            tools=_tools(),
            messages=[{"role": "user", "content": "start"}],
            model="test-model",
            control=control,
            emitter=EventEmitter.from_hooks(hook),
        )
        outputs.append((provider.requests, result, events))
    assert outputs[0] == outputs[1]


@pytest.mark.asyncio
async def test_run_returns_a_final_response_and_checkpoints(tmp_path) -> None:
    provider = SequenceProvider(
        [ModelResponse(content="hello", usage={"prompt_tokens": 3, "completion_tokens": 2})]
    )
    generation = GenerationConfig(max_completion_tokens=123, temperature=0.1)
    checkpoints: list[list[dict[str, Any]]] = []

    async def checkpoint(messages):
        checkpoints.append(messages)

    original = [{"role": "user", "content": "say hello"}]
    result = await ToolCallingRunner().run(
        provider=provider,
        tools=_tools(),
        messages=original,
        model="test-model",
        generation=generation,
        tool_names=[],
        workspace=tmp_path,
        checkpoint_callback=checkpoint,
    )

    assert result.final_content == "hello"
    assert result.stop_reason == "completed"
    assert result.usage == {"prompt_tokens": 3, "completion_tokens": 2}
    assert result.messages[-1] == {"role": "assistant", "content": "hello"}
    assert provider.requests[0].generation == generation
    assert provider.requests[0].tools == []
    assert checkpoints == [result.messages]
    assert original == [{"role": "user", "content": "say hello"}]


@pytest.mark.asyncio
async def test_run_executes_multiple_tool_iterations_and_returns_errors_to_model(tmp_path) -> None:
    provider = SequenceProvider(
        [
            ModelResponse(
                content="",
                finish_reason="tool_calls",
                tool_calls=[_call("add", {"a": "2", "b": 5})],
                usage={"prompt_tokens": 10},
            ),
            ModelResponse(
                content="",
                finish_reason="tool_calls",
                tool_calls=[_call("explode")],
                usage={"prompt_tokens": 4},
            ),
            ModelResponse(content="handled", usage={"completion_tokens": 8}),
        ]
    )

    result = await ToolCallingRunner().run(
        provider=provider,
        tools=_tools(),
        messages=[{"role": "user", "content": "run both"}],
        model="test-model",
        workspace=tmp_path,
    )

    tool_messages = [message for message in result.messages if message["role"] == "tool"]
    assert tool_messages[0]["content"] == "7"
    assert '"code": "tool_execution_error"' in tool_messages[1]["content"]
    assert "boom" in tool_messages[1]["content"]
    assert result.final_content == "handled"
    assert result.tools_used == ["add"]
    assert result.usage == {"prompt_tokens": 14, "completion_tokens": 8}
    assert provider.requests[-1].messages[-1] == tool_messages[-1]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("approval_outcome", "error_code"),
    [
        ("denied", "tool_approval_denied"),
        ("error", "tool_approval_error"),
    ],
)
async def test_run_returns_approval_failures_to_the_model_and_continues(
    tmp_path,
    approval_outcome,
    error_code,
) -> None:
    provider = SequenceProvider(
        [
            ModelResponse(
                content="",
                finish_reason="tool_calls",
                tool_calls=[_call("add", {"a": 2, "b": 5})],
            ),
            ModelResponse(content="handled"),
        ]
    )

    async def approve(_request):
        if approval_outcome == "denied":
            return ToolApprovalDecision.reject("not approved")
        raise RuntimeError("approval unavailable")

    result = await ToolCallingRunner().run(
        provider=provider,
        tools=_tools(),
        messages=[{"role": "user", "content": "run it"}],
        model="test-model",
        workspace=tmp_path,
        approval_handler=approve,
    )

    tool_message = next(
        message for message in result.messages if message["role"] == "tool"
    )
    assert f'"code": "{error_code}"' in tool_message["content"]
    assert provider.requests[1].messages[-1] == tool_message
    assert result.final_content == "handled"
    assert result.tools_used == []


@pytest.mark.asyncio
async def test_one_model_turn_runs_safe_tools_concurrently_and_checkpoints_ordered_results(
    tmp_path,
) -> None:
    tools = ToolManager()
    both_started = asyncio.Event()
    started: list[str] = []

    async def concurrent_read(*, value: str) -> str:
        started.append(value)
        if len(started) == 2:
            both_started.set()
        await asyncio.wait_for(both_started.wait(), timeout=1)
        return value

    parameters = {
        "type": "object",
        "properties": {"value": {"type": "string"}},
        "required": ["value"],
        "additionalProperties": False,
    }
    for name in ("read_first", "read_second"):
        tools.register(
            CallableTool(
                name=name,
                description=name,
                parameters=parameters,
                handler=concurrent_read,
                parallel_safe=True,
            )
        )

    @tools.tool
    def fail_after_reads() -> None:
        """Fail after the concurrent read batch."""
        raise RuntimeError("expected failure")

    calls = [
        ToolCall("call-1", "read_first", {"value": "first"}),
        ToolCall("call-2", "read_second", {"value": "second"}),
        ToolCall("call-3", "fail_after_reads", {}),
    ]
    provider = SequenceProvider(
        [
            ModelResponse(content="", finish_reason="tool_calls", tool_calls=calls),
            ModelResponse(content="done"),
        ]
    )
    checkpoints: list[list[dict[str, Any]]] = []

    async def checkpoint(messages):
        checkpoints.append(messages)

    result = await ToolCallingRunner().run(
        provider=provider,
        tools=tools,
        messages=[{"role": "user", "content": "run all"}],
        model="test-model",
        workspace=tmp_path,
        checkpoint_callback=checkpoint,
    )

    tool_messages = [
        message for message in provider.requests[1].messages
        if message["role"] == "tool"
    ]
    assert started == ["first", "second"]
    assert [message["tool_call_id"] for message in tool_messages] == [
        "call-1",
        "call-2",
        "call-3",
    ]
    assert [message["content"] for message in tool_messages[:2]] == [
        "first",
        "second",
    ]
    assert '"code": "tool_execution_error"' in tool_messages[2]["content"]
    assert [message["role"] for message in checkpoints[0]] == ["user", "assistant"]
    assert [message["role"] for message in checkpoints[1][-3:]] == ["tool"] * 3
    assert checkpoints[-1] == result.messages
    assert result.tools_used == ["read_first", "read_second"]


@pytest.mark.asyncio
async def test_run_uses_tool_names_for_discovery_and_execution(tmp_path) -> None:
    provider = SequenceProvider(
        [
            ModelResponse(
                content="",
                finish_reason="tool_calls",
                tool_calls=[_call("explode")],
            ),
            ModelResponse(content="done"),
        ]
    )

    result = await ToolCallingRunner().run(
        provider=provider,
        tools=_tools(),
        messages=[{"role": "user", "content": "run it"}],
        model="test-model",
        tool_names=["add"],
        workspace=tmp_path,
    )

    assert [tool["function"]["name"] for tool in provider.requests[0].tools] == ["add"]
    tool_message = next(message for message in result.messages if message["role"] == "tool")
    assert '"code": "tool_not_allowed"' in tool_message["content"]


@pytest.mark.asyncio
async def test_run_returns_a_structured_model_error(tmp_path) -> None:
    error = AgentError(code="model_error", message="provider failed", recoverable=False)
    provider = SequenceProvider(
        [ModelResponse(content="provider failed", finish_reason="error", error=error)]
    )

    result = await ToolCallingRunner().run(
        provider=provider,
        tools=_tools(),
        messages=[{"role": "user", "content": "hello"}],
        model="test-model",
        tool_names=[],
        workspace=tmp_path,
    )

    assert result.final_content == "provider failed"
    assert result.stop_reason == "model_error"
    assert result.error == error
    assert result.messages[-1]["role"] == "assistant"
    assert "model error" in result.messages[-1]["content"].lower()


@pytest.mark.asyncio
async def test_run_stops_at_the_configured_iteration_limit(tmp_path) -> None:
    provider = SequenceProvider(
        [
            ModelResponse(
                content="",
                finish_reason="tool_calls",
                tool_calls=[_call("add", {"a": 1, "b": 1})],
            )
            for _ in range(2)
        ]
    )

    result = await ToolCallingRunner().run(
        provider=provider,
        tools=_tools(),
        messages=[{"role": "user", "content": "keep going"}],
        model="test-model",
        workspace=Path(tmp_path),
        max_iterations=2,
    )

    assert result.stop_reason == "max_iterations"
    assert result.error is not None and result.error.code == "max_iterations"
    assert len(provider.requests) == 2
    assert result.messages[-1] == {"role": "assistant", "content": result.final_content}
