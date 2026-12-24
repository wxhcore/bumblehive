import asyncio
import json
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from bumblehive.protocols.tool_approval import ToolApprovalRequest
from bumblehive_server.agent_roles import role_config
from bumblehive_server.app import create_app
from bumblehive_server.chat.approval import ToolApprovals
from bumblehive_server.desktop import Credentials, desktop_app
from bumblehive_server.runtime_service import RuntimeService
from bumblehive_server.schemas import (
    Daily,
    Interval,
    Once,
    ScheduleChange,
    ScheduleInput,
    Weekly,
)
from bumblehive_server.schedules.service import ScheduleConflict, ScheduleService
from bumblehive_server.schedules.timing import following
from bumblehive_server.session_reader import SessionReader

BASE = "/api/v1/schedules"
START = datetime(2026, 1, 1, 8, tzinfo=UTC)


def test_scheduled_turn_is_one_occurrence_and_preserves_tool_settings():
    agent = SimpleNamespace(instructions="Project rules", tool_names=None)
    runtime = SimpleNamespace(
        config=SimpleNamespace(agent=agent),
        tools=SimpleNamespace(tool_names=[
            "read_file", "schedule_create", "schedule_edit", "schedule_list", "schedule_view",
            "ask_user", "sub_agent", "send_message",
        ]),
    )
    scheduled = role_config(runtime, None, "scheduled")["agent"]
    assert scheduled["tool_names"] == ["read_file"]
    assert scheduled["instructions"].startswith("Project rules")
    assert "this occurrence once now" in scheduled["instructions"]
    assert "schedule_create" in role_config(runtime, None, "single")["agent"]["tool_names"]
    agent.tool_names = ["read_file"]
    assert role_config(runtime, None, "single")["agent"]["tool_names"] == ["read_file"]


def sample(tmp_path, **kwargs):
    return ScheduleInput(
        name="晨报",
        prompt="写日报",
        workspace=str(tmp_path.resolve()),
        schedule=kwargs.pop("schedule", Interval(type="interval", minutes=5)),
        **kwargs,
    )


def scheduler(tmp_path, **kwargs):
    reader = SessionReader(tmp_path / "sessions")
    runtime = RuntimeService(tmp_path / "config.json", session_reader=reader)
    return ScheduleService(
        runtime,
        reader,
        clock=lambda: START,
        **kwargs,
    )


async def success(*args, **kwargs):
    return SimpleNamespace(error=None, final_content="已完成")


def test_time_rules():
    spring = Daily(type="daily", time="02:30", timezone="America/New_York")
    fall = Daily(type="daily", time="01:30", timezone="America/New_York")
    assert following(spring, datetime(2026, 3, 8, tzinfo=UTC)) == datetime(
        2026, 3, 9, 6, 30, tzinfo=UTC
    )
    first = following(fall, datetime(2026, 11, 1, tzinfo=UTC))
    assert first == datetime(2026, 11, 1, 5, 30, tzinfo=UTC)
    assert following(fall, first).day == 2
    rule = Weekly(
        type="weekly", weekdays=[5, 1, 1], time="16:00", timezone="Asia/Shanghai"
    )
    assert following(rule, START) == START + timedelta(days=1)
    with pytest.raises(ValueError):
        Once(type="once", at="2026-12-21T12:00")


@pytest.mark.asyncio
async def test_manual_does_not_consume_once_and_new_sessions(tmp_path, monkeypatch):
    turns = []

    async def run(send, lease, sid, request, *args, **kwargs):
        turns.append((sid, request))
        return await success()

    monkeypatch.setattr("bumblehive_server.chat.session.stream_turn", run)
    service = scheduler(tmp_path)
    await service.start()
    due = START + timedelta(hours=1)
    key = (await service.create(sample(tmp_path, schedule=Once(type="once", at=due))))[
        "id"
    ]
    manual = await service.manual(key)
    await asyncio.gather(*service.work)
    assert service.get(key).next_run_at_utc == due
    service.now = lambda: due
    await asyncio.gather(service.tick_once(), service.tick_once())
    await asyncio.gather(*service.work)
    assert service.get(key).status == "completed"
    assert [r.trigger for r in service.history(key)] == ["scheduled", "manual"]
    assert turns[0][1].message_id == manual.run_id
    assert turns[0][0] != turns[1][0]
    assert all(
        r._scheduled
        and r.approval_mode == "never"
        and r.config["runtime"]["workspace"] == str(tmp_path.resolve())
        for _, r in turns
    )
    assert not service.runtime._session_controllers
    await service.delete(key)
    assert len(await service.reader.list()) == 2
    await service.close()


@pytest.mark.asyncio
async def test_missed_coalesced_paused_and_rollback(tmp_path, monkeypatch):
    monkeypatch.setattr("bumblehive_server.chat.session.stream_turn", success)
    s = scheduler(tmp_path)
    await s.start()
    key = (await s.create(sample(tmp_path)))["id"]
    once = (
        await s.create(
            sample(
                tmp_path, schedule=Once(type="once", at=START + timedelta(minutes=1))
            )
        )
    )["id"]
    s.now = lambda: START + timedelta(days=3, minutes=13)
    await s.tick_once()
    await asyncio.gather(*s.work)
    assert s.history(once)[0].status == "missed"
    assert s.history(key)[0].scheduled_for_utc == s.now() - timedelta(minutes=3)
    assert s.get(key).next_run_at_utc == s.now() + timedelta(minutes=2)
    s.now = lambda: START
    await s.tick_once()
    assert len(s.history(key)) == 1
    await s.update(key, ScheduleChange(active=False))
    s.now = lambda: START + timedelta(days=8)
    await s.update(key, ScheduleChange(active=True))
    assert s.get(key).next_run_at_utc == s.now() + timedelta(minutes=5)
    await s.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("cancel", [True, False])
async def test_overlap_timeout_and_cancellation(tmp_path, monkeypatch, cancel):
    started, ended = asyncio.Event(), asyncio.Event()

    async def run(*args, **kwargs):
        started.set()
        try:
            await asyncio.Future()
        finally:
            ended.set()

    monkeypatch.setattr("bumblehive_server.chat.session.stream_turn", run)
    s = scheduler(tmp_path, timeout=3 if cancel else 0.18)
    await s.start()
    key = (await s.create(sample(tmp_path)))["id"]
    await s.manual(key)
    await asyncio.wait_for(started.wait(), 1)
    with pytest.raises(ScheduleConflict):
        await s.manual(key)
    s.now = lambda: START + timedelta(minutes=5)
    await s.tick_once()
    skipped, active = s.history(key)
    assert skipped.status == "skipped_busy"
    if cancel:
        await s.runtime.get_session_controller(active.session_id).cancel()
    await asyncio.gather(*s.work)
    assert ended.is_set()
    assert s.history(key)[1].status == ("cancelled" if cancel else "timed_out")
    await s.close()


@pytest.mark.asyncio
async def test_never_approval_and_attention(tmp_path, monkeypatch):
    async def reject_send(frame):
        pytest.fail("unexpected approval card")

    cmd = ToolApprovalRequest("1", "exec", {"command": "echo hello"}, tmp_path)
    approver = ToolApprovals("a", reject_send, "never")
    assert (await approver(cmd)).approved
    for command in ("echo hello > ../outside.txt", "npm install"):
        restricted = ToolApprovalRequest("3", "exec", {"command": command}, tmp_path)
        assert not (await approver(restricted)).approved
        assert (await ToolApprovals("b", reject_send, "full_access")(restricted)).approved
    assert not approver.pending
    assert (
        await approver(
            ToolApprovalRequest("2", "write_file", {"path": "report.txt"}, tmp_path)
        )
    ).approved
    assert (await ToolApprovals("b", reject_send, "full_access")(cmd)).approved

    async def attention(send, lease, sid, request, approvals, **kwargs):
        assert approvals.mode == "never"
        assert (await approvals(cmd)).approved
        outside = ToolApprovalRequest("4", "exec", {"command": "touch ../outside"}, tmp_path)
        assert not (await approvals(outside)).approved
        return SimpleNamespace(
            error=None, final_content="[NEEDS_ATTENTION] 需要执行命令"
        )

    monkeypatch.setattr("bumblehive_server.chat.session.stream_turn", attention)
    s = scheduler(tmp_path)
    await s.start()
    plan = await s.create(sample(tmp_path))
    assert plan["status"] == "active" and plan["next_run_at_utc"]
    await s.manual(plan["id"])
    await asyncio.gather(*s.work)
    assert s.history(plan["id"])[0].status == "needs_attention"
    await s.close()


@pytest.mark.asyncio
async def test_storage_lock_recovery_and_failed_write(tmp_path, monkeypatch):
    s = scheduler(tmp_path)
    await s.start()
    other = scheduler(tmp_path)
    await other.start()
    assert other.error and other.ticker is None
    await other.close()
    key = (await s.create(sample(tmp_path)))["id"]
    await s.manual(key)
    receipt = s.store.path.read_bytes()
    await s.close()
    s.store.path.write_bytes(receipt)
    s = scheduler(tmp_path)
    await s.start()
    assert s.history(key)[0].status == "interrupted"

    def fail(state):
        raise OSError("full")

    monkeypatch.setattr(s.store, "save", fail)
    with pytest.raises(ScheduleConflict):
        await s.manual(key)
    assert not s.work
    await s.close()
    s.store.path.write_text("broken")
    s = scheduler(tmp_path)
    await s.start()
    assert s.error and s.ticker is None and s.store.path.read_text() == "broken"
    await s.close()


@pytest.mark.asyncio
async def test_full_access_and_manual_pause(tmp_path):
    s = scheduler(tmp_path)
    await s.start()
    key = (await s.create(sample(tmp_path, approval_mode="full_access")))["id"]
    with pytest.raises(ValueError):
        await s.update(key, ScheduleChange(prompt="change"))
    with pytest.raises(ValueError):
        await s.update(key, ScheduleChange(approval_mode="full_access"), agent=True)
    await s.update(key, ScheduleChange(active=False))
    assert s.get(key).status == "paused"
    await s.close()


def test_desktop_schedule_activity_tracks_sessions_and_reconnects(tmp_path, monkeypatch):
    release = asyncio.Event()

    async def run(*args, **kwargs):
        await asyncio.wait_for(release.wait(), timeout=5)
        return await success()

    monkeypatch.setattr("bumblehive_server.chat.session.stream_turn", run)
    reader = SessionReader(tmp_path / "sessions")
    runtime = RuntimeService(tmp_path / "config.json", session_reader=reader)
    app = create_app(runtime_service=runtime, session_reader=reader, scheduling=True)
    credentials = Credentials(tmp_path)
    desktop_app(app, credentials, ["tauri://localhost"])
    with TestClient(app) as client:
        url = BASE + "/activity"
        with pytest.raises(WebSocketDisconnect), client.websocket_connect(url):
            pass
        protocols = ["bumblehive", credentials.tokens[0]]
        client.headers["Authorization"] = "Bearer " + credentials.tokens[0]
        with client.websocket_connect(url, subprotocols=protocols) as socket:
            assert socket.receive_json() == {"type": "ready", "running": []}
            plan = client.post(BASE, json=sample(tmp_path).model_dump(mode="json")).json()
            path = BASE + "/" + plan["id"]
            assert client.post(path + "/run").status_code == 202
            snapshot = socket.receive_json()
            sid, = snapshot["running"]
            sessions = client.get("/api/v1/sessions").json()["sessions"]
            assert sessions[0]["session_id"] == sid
            assert sessions[0]["title"] == plan["name"]
            assert sessions[0]["super_mode"] is False
        with client.websocket_connect(url, subprotocols=protocols) as socket:
            assert socket.receive_json() == snapshot
            client.portal.call(release.set)
            assert socket.receive_json()["running"] == []
            assert client.get(path).json()["last_run"]["status"] == "succeeded"
        assert not app.state.schedules.session_changes


def test_desktop_auth_and_schedule_api(tmp_path):
    reader = SessionReader(tmp_path / "sessions")
    config = tmp_path / "config.json"
    config.write_text(json.dumps({"runtime": {"workspace": str(tmp_path)}}))
    runtime = RuntimeService(config, session_reader=reader)
    app = create_app(runtime_service=runtime, session_reader=reader, scheduling=True)
    credentials = Credentials(tmp_path)
    desktop_app(app, credentials, ["tauri://localhost"])
    with TestClient(app) as client:
        assert client.get(BASE).status_code == 401
        assert "token" not in client.get("/desktop/identity").json()
        with (
            pytest.raises(WebSocketDisconnect),
            client.websocket_connect("/ws/v1/chat/test"),
        ):
            pass
        with client.websocket_connect(
            "/ws/v1/chat/test", subprotocols=["bumblehive", credentials.tokens[0]]
        ) as socket:
            assert socket.receive_json()["type"] == "ready"
        client.headers["Authorization"] = "Bearer " + credentials.tokens[0]
        assert (
            client.get(BASE, headers={"Origin": "https://example.org"}).status_code
            == 401
        )
        payload = sample(tmp_path).model_dump(mode="json")
        assert (
            client.post(BASE + "/preview", json=payload["schedule"]).status_code == 200
        )
        assert (
            client.post(BASE, json={**payload, "approval_mode": "request"}).status_code
            == 422
        )
        assert client.get(BASE + "/not-found").status_code == 404
        plan = client.post(BASE, json=payload).json()
        assert plan["status"] == "active" and plan["next_run_at_utc"]
        path = BASE + "/" + plan["id"]
        updated = client.put(path, json={"name": "new"}).json()
        assert plan["next_run_at_utc"] == updated["next_run_at_utc"]
        assert client.get(BASE).json()["plans"][0]["name"] == "new"
        assert client.delete(path).json()["deleted"]
        assert client.get(BASE).json()["plans"] == []


@pytest.mark.asyncio
async def test_agent_tools_share_plan_and_cannot_elevate(tmp_path):
    from bumblehive.protocols.tool_calls import ToolCall
    from bumblehive.tools.manager import ToolManager
    from bumblehive_server.schedules.tools import register_schedule_tools

    s = scheduler(tmp_path)
    await s.start()
    async with ToolManager() as tools:
        register_schedule_tools(SimpleNamespace(tools=tools), s)

        async def call(operation, **args):
            return await tools.execute_call(
                ToolCall("call", "schedule_" + operation, args), workspace=tmp_path
            )

        data = dict(
            name="test",
            prompt="read report",
            schedule={"type": "interval", "minutes": 15},
        )
        assert (await call("create", **data, approval_mode="full_access")).is_error
        result = await call("create", **data)
        assert not result.is_error
        assert result.content["status"] == "active"
        key = result.content["id"]
        assert s.get(key).workspace == str(tmp_path.resolve())
        assert (await call("edit", id=key, approval_mode="full_access")).is_error
        assert (await call("edit", id=key, name="new")).content["name"] == "new"
        await s.update(key, ScheduleChange(name="page"))
        assert (await call("view", id=key)).content["name"] == "page"
        assert len((await call("list", status="active")).content["plans"]) == 1
        assert (await call("edit", id=key, action="delete")).content["deleted"]
        assert not s.state.plans
    await s.close()


@pytest.mark.asyncio
async def test_invalid_workspace_and_model_error(tmp_path, monkeypatch):
    s = scheduler(tmp_path)
    await s.start()
    folder = tmp_path / "missing"
    folder.mkdir()
    key = (await s.create(sample(folder)))["id"]
    folder.rmdir()
    await s.manual(key)
    await asyncio.gather(*s.work)
    record = s.history(key)[0]
    assert record.status == "failed" and not record.session_id
    folder.mkdir()

    async def fail(*args, **kwargs):
        raise RuntimeError("secret should not appear in schedule storage")

    monkeypatch.setattr("bumblehive_server.chat.session.stream_turn", fail)
    await s.manual(key)
    await asyncio.gather(*s.work)
    record = s.history(key)[0]
    assert record.status == "failed" and record.session_id
    assert "secret" not in s.store.path.read_text(encoding="utf-8")
    await s.close()


@pytest.mark.asyncio
async def test_exit_stops_dispatch_and_reopen_preserves_pause(tmp_path, monkeypatch):
    monkeypatch.setattr("bumblehive_server.chat.session.stream_turn", success)
    s = scheduler(tmp_path)
    await s.start()
    active = (await s.create(sample(tmp_path)))["id"]
    paused = (await s.create(sample(tmp_path)))["id"]
    await s.update(paused, ScheduleChange(active=False))
    await s.close()
    assert s.ticker.done()
    s.now = lambda: START + timedelta(minutes=13)
    await s.tick_once()
    assert not s.work and not s.history(active)

    reopened = scheduler(tmp_path)
    reopened.now = s.now
    await reopened.start()
    await reopened.tick_once()
    await asyncio.gather(*reopened.work)
    assert len(reopened.history(active)) == 1
    assert reopened.history(active)[0].scheduled_for_utc == START + timedelta(
        minutes=10
    )
    assert reopened.get(paused).status == "paused"
    assert not reopened.history(paused)
    await reopened.close()
