import asyncio
import os
import shlex
import subprocess
import sys
from pathlib import Path

import pytest

from bumblehive.protocols import ToolCall
from bumblehive.tools import ToolApprovalDecision, ToolManager
from bumblehive.tools.builtins.shell import (
    ExecSession,
    _build_env,
    _kill_process,
    _resolve_shell,
    _spawn,
)
from bumblehive.tools.scope import bind_tool_session, reset_tool_session


def _manager(*, timeout=30):
    manager = ToolManager(builtin_config={"exec": {"timeout": timeout}})
    manager.register_builtin_tools()
    return manager


def _long_command(seconds):
    if sys.platform == "win32":
        return (
            "powershell -NoProfile -Command "
            f'"Write-Output ready; Start-Sleep -Seconds {seconds}"'
        )
    return f"printf 'ready\\n'; sleep {seconds}"


def _delayed_command():
    if sys.platform == "win32":
        code = (
            "import time; "
            "print('ready', flush=True); "
            "time.sleep(0.2); "
            "print('done', flush=True)"
        )
        return subprocess.list2cmdline(["python", "-u", "-c", code])
    return "printf 'ready\n'; sleep 0.2; printf 'done\n'"


def _interactive_command():
    return (
        "printf 'ready\\n'; "
        "IFS= read line; printf 'got:%s\\n' \"$line\"; "
        "cat >/dev/null; printf 'eof\\n'"
    )


def _shell_command(args):
    if sys.platform == "win32":
        return subprocess.list2cmdline(args)
    return shlex.join(args)


async def _execute(
    manager,
    workspace,
    name,
    arguments=None,
    *,
    session_id=None,
):
    token = bind_tool_session(session_id)
    try:
        return await manager.execute_call(
            ToolCall(f"call-{name}", name, arguments or {}),
            workspace=workspace,
        )
    finally:
        reset_tool_session(token)


@pytest.mark.parametrize(
    "arguments",
    [{}, {"command": "echo hello", "unexpected": True}],
)
def test_exec_schema_requires_the_current_explicit_interface(arguments) -> None:
    prepared = _manager().registry.prepare_call("exec", arguments)
    assert prepared.error_code == "invalid_tool_arguments"


@pytest.mark.asyncio
@pytest.mark.parametrize("approved", [None, True, False])
@pytest.mark.parametrize("justification", [None, "创建测试文件，以验证命令执行。"])
async def test_exec_justification_reaches_approval_without_changing_execution(
    tmp_path, approved, justification,
):
    marker = tmp_path / "executed.txt"
    command = _shell_command([
        sys.executable,
        "-c",
        "from pathlib import Path; Path('executed.txt').write_text('done')",
    ])
    arguments = {"command": command}
    if justification is not None:
        arguments["justification"] = justification
    requests = []

    async def approve(request):
        assert not marker.exists()
        requests.append(request)
        return (
            ToolApprovalDecision.approve()
            if approved
            else ToolApprovalDecision.reject("User declined.")
        )

    async with _manager(timeout=10) as manager:
        result = await manager.execute_call(
            ToolCall("exec-justification", "exec", arguments),
            workspace=tmp_path,
            approval_handler=approve if approved is not None else None,
        )

    if approved is not None:
        assert len(requests) == 1
        assert dict(requests[0].arguments) == arguments
    if approved is False:
        assert result.error.code == "tool_approval_denied"
        assert not marker.exists()
    else:
        assert result.error is None
        assert result.content["command"] == command
        assert result.content["exit_code"] == 0
        assert marker.read_text() == "done"


@pytest.mark.asyncio
async def test_session_poll_waits_for_early_process_completion() -> None:
    class CompletingProcess:
        returncode = None
        stdin = None
        stdout = None
        stderr = None

        def __init__(self) -> None:
            self.wait_calls = 0

        async def wait(self) -> int:
            self.wait_calls += 1
            self.returncode = 0
            return 0

    process = CompletingProcess()
    session = ExecSession(
        session_id="test-session",
        process=process,
        command="complete",
        cwd=".",
        timeout=None,
        owner_session_id=None,
    )
    try:
        poll = await session.poll(yield_time_ms=50, max_output_chars=1_000)

        assert process.wait_calls == 1
        assert poll.done is True
        assert poll.exit_code == 0
    finally:
        await asyncio.gather(
            session._stdout_task,
            session._stderr_task,
            return_exceptions=True,
        )


@pytest.mark.asyncio
async def test_windows_kill_terminates_the_process_tree(monkeypatch) -> None:
    class TargetProcess:
        pid = 1234
        returncode = None

        def __init__(self) -> None:
            self.kill_calls = 0

        def kill(self) -> None:
            self.kill_calls += 1
            self.returncode = -1

        async def wait(self) -> int:
            return self.returncode or 0

    target = TargetProcess()
    taskkill_args = ()
    taskkill_kwargs = {}

    class TaskkillProcess:
        returncode = None

        async def wait(self) -> int:
            self.returncode = 0
            target.returncode = 1
            return 0

    async def create_subprocess_exec(*args, **kwargs):
        nonlocal taskkill_args, taskkill_kwargs
        taskkill_args = args
        taskkill_kwargs = kwargs
        return TaskkillProcess()

    monkeypatch.setattr("bumblehive.tools.builtins.shell._IS_WINDOWS", True)
    monkeypatch.setattr(asyncio, "create_subprocess_exec", create_subprocess_exec)

    await _kill_process(target)

    assert taskkill_args == ("taskkill", "/PID", "1234", "/T", "/F")
    assert taskkill_kwargs == {
        "stdout": asyncio.subprocess.DEVNULL,
        "stderr": asyncio.subprocess.DEVNULL,
    }
    assert target.kill_calls == 0


@pytest.mark.asyncio
async def test_windows_spawn_uses_prepared_shell_programs(monkeypatch, tmp_path) -> None:
    calls = {}
    powershell = r"C:\Tools\powershell.exe"
    comspec = r"C:\Windows\System32\cmd.exe"
    env = {"PATH": r"C:\Tools", "COMSPEC": comspec}

    def which(program, *, path):
        calls["which"] = (program, path)
        return powershell

    async def create_subprocess_exec(*args, **kwargs):
        calls["exec"] = (args, kwargs)
        return object()

    async def create_subprocess_shell(command, **kwargs):
        calls["shell"] = (command, kwargs)
        return object()

    monkeypatch.setattr("bumblehive.tools.builtins.shell._IS_WINDOWS", True)
    monkeypatch.setattr("bumblehive.tools.builtins.shell.shutil.which", which)
    monkeypatch.setattr(asyncio, "create_subprocess_exec", create_subprocess_exec)
    monkeypatch.setattr(asyncio, "create_subprocess_shell", create_subprocess_shell)

    await _spawn("line one\nline two", str(tmp_path), env)
    await _spawn("echo ready", str(tmp_path), env)

    assert calls["which"] == ("powershell.exe", env["PATH"])
    assert calls["exec"][0][:3] == (powershell, "-NoProfile", "-Command")
    assert calls["shell"][0] == "echo ready"
    assert calls["shell"][1]["executable"] == comspec
    assert calls["shell"][1]["env"] is env


@pytest.mark.asyncio
@pytest.mark.parametrize("working_dir", [None, "../outside", "absolute"])
async def test_exec_resolves_default_and_external_working_directories(tmp_path, working_dir):
    workspace = tmp_path / "workspace"
    outside = tmp_path / "outside"
    workspace.mkdir()
    outside.mkdir()
    arguments = {
        "command": _shell_command([sys.executable, "-c", "import os; print(os.getcwd())"]),
    }
    if working_dir is not None:
        arguments["working_dir"] = str(outside) if working_dir == "absolute" else working_dir
    async with _manager(timeout=10) as manager:
        result = await _execute(manager, workspace, "exec", arguments)

    assert result.content["exit_code"] == 0, result.content
    expected = workspace if working_dir is None else outside
    assert Path(result.content["stdout"].strip()).resolve() == expected.resolve()


@pytest.mark.asyncio
@pytest.mark.parametrize("relative", [True, False])
async def test_exec_accepts_parent_and_external_absolute_paths(tmp_path, relative):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    script = tmp_path / "outside.py"
    script.write_text("print('outside workspace')\n", encoding="utf-8")
    command = _shell_command([sys.executable, "../outside.py" if relative else str(script)])
    async with _manager(timeout=10) as manager:
        result = await _execute(
            manager, workspace, "exec", {"command": command}
        )
    assert result.content["exit_code"] == 0, result.content
    assert result.content["stdout"].strip() == "outside workspace"


@pytest.mark.asyncio
@pytest.mark.parametrize("with_approval", [True, False])
async def test_exec_rejects_denied_commands_with_or_without_approval(tmp_path, monkeypatch, with_approval):
    spawned = False
    approvals = []

    async def unexpected_spawn(*args, **kwargs):
        nonlocal spawned
        spawned = True
        raise AssertionError("blocked command must not be started")

    async def approve(request):
        approvals.append(request.call_id)
        return ToolApprovalDecision.approve()

    monkeypatch.setattr("bumblehive.tools.builtins.shell._spawn", unexpected_spawn)
    async with _manager(timeout=10) as manager:
        result = await manager.execute_call(
            ToolCall("blocked", "exec", {"command": "sudo ls", "working_dir": str(tmp_path)}),
            workspace=tmp_path / "workspace",
            approval_handler=approve if with_approval else None,
        )

    assert result.content == {"error": "command blocked by safety policy"}
    assert approvals == (["blocked"] if with_approval else [])
    assert spawned is False


@pytest.mark.skipif(sys.platform == "win32", reason="uses POSIX PATH semantics")
def test_posix_environment_prepends_python_bin_and_sanitizes_parent_path(
    monkeypatch,
    tmp_path,
) -> None:
    first = tmp_path / "first"
    second = tmp_path / "second"
    parent_path = os.pathsep.join(
        [str(first), "", "relative", str(second), str(first)]
    )
    monkeypatch.setenv("PATH", parent_path)

    env = _build_env()

    assert env["PATH"].split(os.pathsep) == [
        str(Path(sys.executable).parent),
        str(first),
        str(second),
    ]


@pytest.mark.skipif(sys.platform == "win32", reason="uses POSIX executables")
@pytest.mark.parametrize("shell", [None, "bash"])
def test_resolve_shell_uses_prepared_environment_path(tmp_path, shell) -> None:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    bash = bin_dir / "bash"
    bash.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    bash.chmod(0o700)

    resolved, error = _resolve_shell(shell, {"PATH": str(bin_dir)})

    assert error is None
    assert resolved == str(bash)


@pytest.mark.skipif(sys.platform == "win32", reason="uses POSIX stdin commands")
@pytest.mark.asyncio
async def test_concurrent_sessions_support_input_wait_timeout_and_eof(tmp_path) -> None:
    manager = _manager(timeout=0)
    try:
        first, second = await asyncio.gather(
            *(
                _execute(
                    manager,
                    tmp_path,
                    "exec",
                    {"command": _interactive_command(), "yield_time_ms": 50},
                )
                for _ in range(2)
            )
        )
        session_ids = [first.content["session_id"], second.content["session_id"]]
        assert len(set(session_ids)) == 2
        assert first.content["running"] is second.content["running"] is True

        received = await asyncio.gather(
            *(
                _execute(
                    manager,
                    tmp_path,
                    "write_stdin",
                    {
                        "session_id": session_id,
                        "chars": f"{label}\n",
                        "wait_for": f"got:{label}",
                        "wait_timeout_ms": 1_000,
                    },
                )
                for session_id, label in zip(session_ids, ("first", "second"))
            )
        )
        assert "got:first" in received[0].content["output"]
        assert "got:second" in received[1].content["output"]

        timed_out = await _execute(
            manager,
            tmp_path,
            "write_stdin",
            {
                "session_id": session_ids[0],
                "wait_for": "never-produced",
                "wait_timeout_ms": 20,
            },
        )
        assert timed_out.content["running"] is True
        assert timed_out.content["wait_observed"] is False

        completed = await asyncio.gather(
            *(
                _execute(
                    manager,
                    tmp_path,
                    "write_stdin",
                    {
                        "session_id": session_id,
                        "close_stdin": True,
                        "wait_for": "eof",
                        "wait_timeout_ms": 1_000,
                    },
                )
                for session_id in session_ids
            )
        )
        assert all(result.content["done"] for result in completed)
        assert all(result.content["stdin_closed"] for result in completed)
        assert all("eof" in result.content["output"] for result in completed)
    finally:
        await manager.close()


@pytest.mark.asyncio
async def test_background_session_can_be_listed_and_polled_after_completion(tmp_path) -> None:
    manager = _manager(timeout=0)
    try:
        started = await _execute(
            manager,
            tmp_path,
            "exec",
            {"command": _delayed_command(), "yield_time_ms": 50},
        )
        session_id = started.content["session_id"]
        listed = await _execute(manager, tmp_path, "list_exec_sessions")

        assert started.content["running"] is True
        assert listed.content["sessions"][0]["session_id"] == session_id
        assert listed.content["sessions"][0]["remaining_seconds"] is None

        completed = await _execute(
            manager,
            tmp_path,
            "write_stdin",
            {"session_id": session_id, "yield_time_ms": 5_000},
        )
        assert completed.content["done"] is True
        assert "done" in completed.content["output"]
    finally:
        await manager.close()


@pytest.mark.asyncio
async def test_exec_sessions_are_isolated_by_manager_and_conversation(tmp_path) -> None:
    first = _manager(timeout=0)
    second = _manager(timeout=0)
    started = await _execute(
        first,
        tmp_path,
        "exec",
        {"command": _long_command(30), "yield_time_ms": 50},
        session_id="conversation-a",
    )
    session_id = started.content["session_id"]
    try:
        other_manager = await _execute(second, tmp_path, "list_exec_sessions", session_id="conversation-a")
        other_conversation = await _execute(first, tmp_path, "list_exec_sessions", session_id="conversation-b")
        wrong_terminate = await _execute(
            first,
            tmp_path,
            "write_stdin",
            {"session_id": session_id, "terminate": True},
            session_id="conversation-b",
        )
        owner = await _execute(first, tmp_path, "list_exec_sessions", session_id="conversation-a")

        assert other_manager.content == {"sessions": []}
        assert other_conversation.content == {"sessions": []}
        assert wrong_terminate.content == {"error": f"exec session not found: {session_id}"}
        assert owner.content["sessions"][0]["session_id"] == session_id
    finally:
        await _execute(
            first,
            tmp_path,
            "write_stdin",
            {"session_id": session_id, "terminate": True},
            session_id="conversation-a",
        )
        await first.close()
        await second.close()


@pytest.mark.asyncio
async def test_background_timeout_finishes_without_being_polled(tmp_path) -> None:
    manager = _manager(timeout=1)
    try:
        started = await _execute(
            manager,
            tmp_path,
            "exec",
            {"command": _long_command(30), "yield_time_ms": 50},
        )
        await asyncio.sleep(1.3)
        completed = await _execute(
            manager,
            tmp_path,
            "write_stdin",
            {"session_id": started.content["session_id"]},
        )

        assert completed.content["done"] is True
        assert completed.content["timed_out"] is True
    finally:
        await manager.close()


@pytest.mark.asyncio
async def test_manager_close_is_idempotent_and_terminates_background_processes(tmp_path) -> None:
    manager = _manager(timeout=0)
    started = await _execute(
        manager,
        tmp_path,
        "exec",
        {"command": _long_command(30), "yield_time_ms": 50},
    )
    session_id = started.content["session_id"]
    exec_manager = manager._builtin_state.exec_session_manager
    session = exec_manager._sessions[session_id]

    await manager.close()
    await manager.close()

    assert session.process.returncode is not None
    assert session._stdout_task.done() and session._stderr_task.done()
    assert exec_manager._sessions == {}


@pytest.mark.asyncio
async def test_cancelling_initial_yield_cleans_up_the_spawned_process(tmp_path) -> None:
    manager = _manager(timeout=0)
    task = asyncio.create_task(
        _execute(
            manager,
            tmp_path,
            "exec",
            {"command": _long_command(30), "yield_time_ms": 30_000},
        )
    )
    try:
        exec_manager = None
        for _ in range(100):
            exec_manager = manager._builtin_state.exec_session_manager
            if exec_manager is not None and exec_manager._sessions:
                break
            await asyncio.sleep(0.01)
        assert exec_manager is not None and exec_manager._sessions
        session = next(iter(exec_manager._sessions.values()))

        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

        assert session.process.returncode is not None
        assert exec_manager._sessions == {}
    finally:
        if not task.done():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        await manager.close()


@pytest.mark.asyncio
async def test_close_terminates_process_descendants(tmp_path) -> None:
    marker = tmp_path / "child-survived"
    if sys.platform == "win32":
        child_code = (
            "import pathlib, time; "
            "time.sleep(0.5); "
            "pathlib.Path('child-survived').write_text('survived', encoding='utf-8')"
        )
        parent = tmp_path / "spawn_child.py"
        parent.write_text(
            "import subprocess, sys, time\n"
            f"subprocess.Popen([sys.executable, '-c', {child_code!r}])\n"
            "print('ready', flush=True)\n"
            "time.sleep(30)\n",
            encoding="utf-8",
        )
        command = "python spawn_child.py"
    else:
        command = "(sleep 1; touch child-survived) & printf 'ready\\n'; sleep 30"

    manager = _manager(timeout=0)
    try:
        started = await _execute(
            manager,
            tmp_path,
            "exec",
            {
                "command": command,
                "yield_time_ms": 50,
            },
        )
        assert started.content.get("running") is True, started.content
        output = started.content["output"]
        if "ready" not in output:
            ready = await _execute(
                manager,
                tmp_path,
                "write_stdin",
                {
                    "session_id": started.content["session_id"],
                    "wait_for": "ready",
                    "wait_timeout_ms": 5_000,
                },
            )
            output += ready.content["output"]
        assert "ready" in output

        await manager.close()
        await asyncio.sleep(1.2)
        assert not marker.exists()
    finally:
        await manager.close()


def test_windows_shell_environment_is_prepared(monkeypatch) -> None:
    monkeypatch.setattr("bumblehive.tools.builtins.shell._IS_WINDOWS", True)
    monkeypatch.setattr(
        "bumblehive.tools.builtins.shell.sys.executable",
        r"C:\Python\python.exe",
    )
    monkeypatch.setenv("COMSPEC", "")
    monkeypatch.setenv("SYSTEMROOT", r"C:\Windows")
    monkeypatch.setenv("USERPROFILE", r"C:\Users\demo")
    monkeypatch.setenv("PATHEXT", "")
    monkeypatch.setenv("PATH", r"C:\Tools;relative;C:\TOOLS;D:\Node")

    env = _build_env()

    assert env["COMSPEC"] == r"C:\Windows\System32\cmd.exe"
    assert env["SYSTEMROOT"] == r"C:\Windows"
    assert env["USERPROFILE"] == r"C:\Users\demo"
    assert env["PYTHONIOENCODING"] == "utf-8"
    assert env["PATHEXT"] == ".COM;.EXE;.BAT;.CMD"
    assert env["PATH"].split(";") == [r"C:\Python", r"C:\Tools", r"D:\Node"]
    assert _resolve_shell(None, env) == (None, None)
    assert _resolve_shell("bash", env)[1] == "shell parameter is not supported on Windows"
