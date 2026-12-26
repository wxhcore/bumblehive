import asyncio
from unittest.mock import patch

import pytest

from bumblehive.protocols import ToolApprovalRequest, ToolCall
from bumblehive.tools import ToolManager
from bumblehive_server.chat.approval import ToolApprovals
from bumblehive_server.chat.exec_policy import requires_exec_approval


@pytest.fixture
def workspace(tmp_path):
    root = tmp_path / "project"
    (root / "src").mkdir(parents=True)
    return root.resolve()


@pytest.mark.parametrize("command", [
    "pwd", "ls -la", "cat ../notes.txt", "git status && git diff --stat",
    "git log --oneline | head -n 3", "rg 'hello' src || echo 'no matches'",
    "rg --pretty hello", "touch -- report.txt", "touch -- -draft", "cp -- ../a local",
    "pytest -k test_basic", "python -m pytest -q -k 'basic and not slow' src",
    "touch a b", "mkdir -p a/b", "rm old.txt", "chmod +x script.sh",
    "find . -name '*.py' | sort | uniq", "git diff | head -n 10",
    "cp ../notes.txt ./", "mv a b", "sed -i 's/foo/bar/g' a",
    "cat < ../input > result", 'echo "a > b"', "echo hi >> 'file with spaces'",
    "echo hi > 中文.txt 2>&1", "cat a | tee -a b", "echo hello 2> /dev/null",
    "cd src && echo ok > ../result", "cd src && cat ../a | grep foo > ../b",
    "cd src && touch ../ok && cd ..", "cd src || echo failed > local",
    "echo hello; pwd\nls", "python main.py", "python -m pytest -q",
    "node src/test.js", "pytest", "npm run build", "pnpm test",
])
def test_automatic(command, workspace):
    assert not requires_exec_approval(command, workspace, workspace)


@pytest.mark.parametrize("command", [
    "touch ../outside", "touch inside ../outside", "cp a ../", "mv ../in .",
    "touch -- ../outside", "cp -- a ../out", "rg --pretty --pre=program hello",
    "pytest -k", "pytest -k test_basic ../tests", "pytest -k test_basic --junitxml=../report.xml",
    "mkdir -p ../outside/../project/new",
    "sed -i 's/x/y/g' ../a", "rm ../old.txt", "echo hi > '../a b'",
    "echo hi >> ../a", "echo hi 2> ../err", "echo hi > local > ../outside",
    "cat a | tee ../out", "pwd && echo hi | cat > ../x", "pwd || touch ../x",
    "pwd; touch ../x", "pwd\ntouch ../x", "cd .. && pwd",
    "cd src && echo ok > ../../out", "cd src || echo failed > ../out",
    "cd src; touch ../out", "cd src | cat && touch ../out", "cd -",
    "echo hi > $OUT", 'echo hi > "$HOME/a"', "touch $(pwd)/a",
    "pwd &&", "sudo ls", "rm -rf files", "git reset --hard", "git diff --output=../a",
    "find . -delete", "env touch ../a", "rg --pre program hello", "uniq a ../b",
    "python ../tool.py", "python main.py --output=../out",
    "python -c 'print(1)'", "node -e 'code'", "npm install",
    "bash -c 'touch ../a'", "unknown_command", "pwd & touch ../a",
])
def test_requires_approval(command, workspace):
    assert requires_exec_approval(command, workspace, workspace)


def test_paths_relative_to_cwd(workspace, monkeypatch):
    outside = workspace.parent / "project-other"
    outside.mkdir()
    monkeypatch.setenv("HOME", str(outside))
    monkeypatch.setenv("USERPROFILE", str(outside))
    assert not requires_exec_approval("touch ../file", workspace, workspace / "src")
    for command in ("echo hi > ~/a", f'touch "{outside}/new"'):
        assert requires_exec_approval(command, workspace, workspace)


def test_paths_through_symlinks(workspace, make_symlink):
    outside = workspace.parent / "project-other"
    outside.mkdir()
    make_symlink(workspace / "out", outside, target_is_directory=True)
    make_symlink(workspace / "src" / "link", outside / "new.txt")
    assert not requires_exec_approval("cat out/info", workspace, workspace)
    for command in ("touch out/new.txt", "cd out && pwd", "cp link src/", "echo hi > src/link"):
        assert requires_exec_approval(command, workspace, workspace)
    assert requires_exec_approval("pwd", workspace, workspace / "out")


def test_cd_keeps_logical_directory_but_writes_follow_symlinks(workspace, make_symlink):
    nested = workspace / "src" / "nested"
    nested.mkdir()
    make_symlink(workspace / "alias", nested, target_is_directory=True)
    assert not requires_exec_approval("cd alias && touch ../ok", workspace, workspace)
    assert requires_exec_approval("cd alias && cd .. && touch ../out", workspace, workspace)
    make_symlink(nested.parent / "target", workspace.parent / "outside")
    assert requires_exec_approval("cd alias && touch ../target", workspace, workspace)
    assert requires_exec_approval("cd alias && echo ok > ../target", workspace, workspace)


@pytest.mark.asyncio
async def test_reconnect_reuses_first_approval_evaluation(workspace):
    frames = asyncio.Queue()
    approvals = ToolApprovals("session", frames.put)
    command = "touch ../outside"
    request = ToolApprovalRequest("call", "exec", {"command": command}, workspace)
    with patch(
        "bumblehive_server.chat.approval.requires_exec_approval", wraps=requires_exec_approval
    ) as check:
        task = asyncio.create_task(approvals(request))
        frame = await asyncio.wait_for(frames.get(), 2)
        assert approvals.snapshot() == [frame]
        await approvals.decide(frame["approval_id"], False)
        assert not (await task).approved
        assert approvals.snapshot() == []
        check.assert_called_once_with(command, workspace, workspace)


@pytest.mark.asyncio
@pytest.mark.parametrize("mode,decision,allowed", [
    ("request", True, True), ("request", False, False),
    ("never", None, False), ("full_access", None, True),
])
async def test_exec_modes_control_actual_writes(workspace, mode, decision, allowed):
    frames = asyncio.Queue()
    approvals = ToolApprovals("session", frames.put, mode)
    outside = workspace.parent / "outside.txt"
    marker = workspace / "before.txt"

    async with ToolManager() as tools:
        tools.register_builtin_tools()

        async def run(command):
            return await tools.execute_call(
                ToolCall("call", "exec", {"command": command}),
                workspace=workspace, approval_handler=approvals,
            )

        result = await asyncio.wait_for(run("echo ok > local.txt"), 5)
        assert result.content["exit_code"] == 0
        assert (workspace / "local.txt").read_text().strip() == "ok"
        assert frames.empty()
        command = "echo first > before.txt && echo second > ../outside.txt"
        task = asyncio.create_task(run(command))
        if decision is not None:
            frame = await asyncio.wait_for(frames.get(), 2)
            assert frame["type"] == "approval_request" and frame["command"] == command
            assert approvals.snapshot() == [frame]
            assert not marker.exists() and not outside.exists()
            await approvals.decide(frame["approval_id"], decision)
            assert (await frames.get())["type"] == "approval_resolved"
        result = await asyncio.wait_for(task, 5)
        assert frames.empty() and not approvals.pending
        assert marker.exists() is allowed and outside.exists() is allowed
        if allowed:
            assert result.content["exit_code"] == 0
            assert outside.read_text().strip() == "second"
        else:
            assert result.error.code == "tool_approval_denied"
