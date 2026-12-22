import asyncio
import json
import sys
from io import BytesIO
from pathlib import Path, PureWindowsPath
from types import SimpleNamespace
from unittest.mock import Mock
from zipfile import ZipFile

import pymupdf
import pytest
from fastapi.testclient import TestClient
from openpyxl import Workbook, load_workbook
from openpyxl.chart import BarChart, Reference

from bumblehive.tools.registry import ToolRegistry
from bumblehive.tools.scope import bind_tool_workspace, reset_tool_workspace
from bumblehive_server import previews
from bumblehive_server.agent_roles import role_config
from bumblehive_server.app import create_app
from bumblehive_server.deliveries import register_present_tool
from bumblehive_server.desktop import Credentials, desktop_app
from bumblehive_server.routes import deliveries as delivery_routes
from bumblehive_server.runtime_service import RuntimeService
from bumblehive_server.session_reader import SessionReader


@pytest.mark.asyncio
async def test_present_validates_the_entire_batch_and_normalizes_paths(tmp_path):
    tools = ToolRegistry()
    register_present_tool(SimpleNamespace(tools=tools))
    workspace = tmp_path / "work"
    workspace.mkdir()
    file = workspace / "报告.txt"
    file.write_bytes(b"ready")
    outside = tmp_path / "outside"
    outside.write_bytes(b"other")
    token = bind_tool_workspace(workspace)
    try:
        tool = tools.get_tool("present")
        good = {"path": str(file), "description": "report"}
        assert await tool.execute(files=[good]) == {
            "files": [{"path": file.name, "size": 5, "description": "report"}],
        }
        for invalid in ["missing", ".", "../outside", str(outside)]:
            result = await tool.execute(files=[good, {"path": invalid}])
            assert invalid in result["error"] and "files" not in result
        assert tools.prepare_call("present", {"files": []}).is_error
        assert tools.prepare_call("present", {"files": [{"path": "a", "size": 3}]}).is_error
    finally:
        reset_tool_workspace(token)


def test_present_respects_tool_settings_and_roles():
    agent = SimpleNamespace(instructions="Workspace rules.", tool_names=None)
    runtime = SimpleNamespace(config=SimpleNamespace(agent=agent), tools=SimpleNamespace(tool_names=["present"]))
    for role in ("single", "router", "scheduled"):
        enabled = role_config(runtime, None, role)["agent"]
        assert enabled["tool_names"] == ["present"]
        assert enabled["instructions"].count("Use `present`") == 1
        disabled = role_config(runtime, {"agent": {"tool_names": []}}, role)["agent"]
        assert "present" not in disabled.get("instructions", "")
    worker = role_config(runtime, None, "worker", delegated=True)["agent"]
    assert not worker["tool_names"]
    assert "exact workspace-relative path" in worker["instructions"]
    assert "hand back" not in role_config(runtime, None, "worker")["agent"]["instructions"]


@pytest.mark.asyncio
async def test_legacy_tool_selection_gets_present_until_user_disables_it(tmp_path):
    path = tmp_path / "config.json"
    path.write_text(json.dumps({"agent": {"tool_names": ["read_file"]}}))
    service = RuntimeService(path)
    await service.startup()
    try:
        assert list(service.public_config()["agent"]["tool_names"]) == ["read_file", "present"]
        await service.update_config({"agent": {"tool_names": ["read_file"]}})
    finally:
        await service.shutdown()
    assert service._load_config().agent.tool_names == ("read_file",)
    path.write_text(json.dumps({"agent": {"tool_names": []}}))
    assert service._load_config().agent.tool_names == ()


@pytest.fixture
def deliveries(tmp_path):
    workspace = tmp_path / "project"
    workspace.mkdir()
    reader = SessionReader(tmp_path / "sessions")
    session = asyncio.run(reader.create(workspace))
    files = ["日报.txt", "report.xlsx", "slides.pptx", "tool.sh", "source.pdf"]
    result = {"files": [{"path": f, "size": 1} for f in files]}
    messages = [{"role": "tool", "name": name, "tool_call_id": name,
                 "content": json.dumps(result)} for name in ("present", "exec")]
    reader._write_json(reader._path(session), {"session_id": session, "messages": messages})
    app = create_app(runtime_service=RuntimeService(tmp_path / "config.json", session_reader=reader),
                     session_reader=reader)
    return app, workspace, f"/api/v1/sessions/{session}/deliveries"


def test_session_preview_checks_record_and_current_path(deliveries):
    app, workspace, root = deliveries
    source = workspace / "日报.txt"
    source.write_text("日报", encoding="utf-8")
    with TestClient(app) as client:
        url = f"{root}/present/0/preview"
        assert client.get(url).text == "日报"
        for key in ("exec/0", "present/-1", "present/8", "unknown/0"):
            assert client.get(f"{root}/{key}/preview").status_code == 404
        assert client.post(f"{root}/present/0/open", json={"action": "open"}).status_code == 404
        source.unlink()
        assert client.get(url).status_code == 404
        if sys.platform != "win32":
            outside = workspace.parent / "private.txt"
            outside.write_bytes(b"private")
            source.symlink_to(outside)
            assert client.get(url).status_code == 404


def test_desktop_open_requires_auth_and_checks_type(deliveries, monkeypatch):
    app, workspace, root = deliveries
    credentials = Credentials(workspace.parent)
    desktop_app(app, credentials, ())
    (workspace / "日报.txt").touch()
    (workspace / "tool.sh").touch()
    run = Mock()
    monkeypatch.setattr("bumblehive_server.routes.deliveries.subprocess.run", run)
    monkeypatch.setattr("bumblehive_server.routes.deliveries.subprocess.Popen", run)
    if sys.platform == "win32":
        monkeypatch.setattr("os.startfile", run)
    with TestClient(app) as client:
        url = f"{root}/present/0/open"
        assert client.post(url, json={"action": "open"}).status_code == 401
        client.headers["Authorization"] = "Bearer " + credentials.tokens[0]
        assert client.post(f"{root}/present/3/open", json={"action": "open"}).status_code == 415
        for action in ("open", "reveal"):
            assert client.post(url, json={"action": action}).is_success
        assert run.call_count == 2


def test_preview_omits_chart_parts_without_modifying_the_workbook(tmp_path):
    path = tmp_path / "订单.xlsx"
    book = Workbook()
    sheet = book.active
    sheet.append([12, 20, "=A1*B1"])
    chart = BarChart()
    chart.add_data(Reference(sheet, min_col=1, max_col=2, min_row=1))
    sheet.add_chart(chart, "E1")
    book.save(path)
    original = path.read_bytes()
    data, _ = previews.preview(path)
    with ZipFile(BytesIO(data)) as cells:
        assert not any(name.startswith("xl/drawings/") for name in cells.namelist())
    assert load_workbook(BytesIO(data), read_only=True).active["C1"].value == "=A1*B1"
    assert path.read_bytes() == original


def test_preview_returns_workbook_pdf_and_office_fallback(deliveries, monkeypatch):
    app, workspace, root = deliveries
    book = Workbook()
    book.active.append(["地区", "合计"])
    book.active.append(["华东", "=1+2"])
    book.create_sheet("明细").append([0, False])
    book.save(workspace / "report.xlsx")
    pdf = workspace / "source.pdf"
    with pymupdf.open() as doc:
        doc.new_page()
        doc.new_page()
        doc.save(pdf)
    (workspace / "slides.pptx").touch()
    with TestClient(app) as client:
        workbook = client.get(f"{root}/present/1/preview")
        assert workbook.content == (workspace / "report.xlsx").read_bytes()
        assert workbook.headers["content-type"].endswith("spreadsheetml.sheet")
        document = client.get(f"{root}/present/4/preview")
        assert document.content == pdf.read_bytes()
        assert document.headers["content-type"] == "application/pdf"
        monkeypatch.setattr("bumblehive_server.previews.office_program", lambda: "soffice")
        convert = Mock(side_effect=FileNotFoundError())
        monkeypatch.setattr("bumblehive_server.previews.subprocess.run", convert)
        assert client.get(f"{root}/present/2/preview").status_code == 422
        cmd = convert.call_args.args[0]
        assert not Path(cmd[cmd.index("--outdir") + 1]).exists()


def test_windows_open_and_reveal_keep_the_full_file_path(monkeypatch):
    path = PureWindowsPath(r"C:\项目 资料\销售数据表.xlsx")
    startfile, launch = Mock(), Mock()
    monkeypatch.setattr(delivery_routes, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.setattr(delivery_routes, "os", SimpleNamespace(startfile=startfile))
    monkeypatch.setattr(delivery_routes.subprocess, "Popen", launch)
    delivery_routes.open_file(path, delivery_routes.FileAction(action="open"))
    delivery_routes.open_file(path, delivery_routes.FileAction(action="reveal"))
    startfile.assert_called_once_with(str(path))
    launch.assert_called_once_with(["explorer.exe", "/select,", str(path)])


@pytest.mark.parametrize("root", ["ProgramFiles", "ProgramFiles(x86)"])
def test_windows_office_discovery_outside_path(tmp_path, monkeypatch, root):
    program = tmp_path / "Program Files" / "LibreOffice" / "program" / "soffice.exe"
    program.parent.mkdir(parents=True)
    program.touch()
    monkeypatch.setattr(previews, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.setattr(previews.shutil, "which", lambda name: None)
    monkeypatch.setattr(previews, "os", SimpleNamespace(environ={root: str(tmp_path / "Program Files")}))
    assert previews.office_program() == str(program)
