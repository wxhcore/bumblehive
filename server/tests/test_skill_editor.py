import json
from io import BytesIO
from zipfile import ZipFile

import pytest
from fastapi.testclient import TestClient

from bumblehive_server.app import create_app
from bumblehive_server.desktop import Credentials, desktop_app
from bumblehive_server.runtime_service import RuntimeService
from bumblehive_server.session_reader import SessionReader


URL = "/api/v1/skills"
NEW = dict(
    name="weekly-report",
    description="整理本周进展",
    instructions="# 周报\n",
    enabled=False,
)


def build_app(root):
    reader = SessionReader(root / "sessions")
    config = root / "config.json"
    if not config.exists():
        config.write_text(
            json.dumps(
                {
                    "runtime": {"workspace": str(root)},
                    "skills_dir": str(root / "skills"),
                    "agent": {"instructions": "Keep this"},
                }
            ),
            encoding="utf-8",
        )
    runtime = RuntimeService(config, session_reader=reader)
    return create_app(runtime_service=runtime, session_reader=reader)


def test_create_enable_restart_and_delete(tmp_path):
    with TestClient(build_app(tmp_path)) as client:
        created = client.post(URL, json=NEW)
        assert created.status_code == 200
        assert created.json()["skill_names"] == []
        assert created.json()["skills"] == [
            {"name": NEW["name"], "description": NEW["description"]}
        ]
        assert client.post(URL, json={**NEW, "enabled": True}).status_code == 409
        assert (
            client.get(URL + "/weekly-report").json()["instructions"]
            == NEW["instructions"]
        )
        assert client.post(URL + "/weekly-report/reveal").status_code == 404

    with TestClient(build_app(tmp_path)) as client:
        agent = client.get("/api/v1/settings").json()["agent"]
        assert agent["instructions"] == "Keep this"
        assert agent["skill_names"] == []
        assert (
            client.put(URL + "/weekly-report/enabled", json={"enabled": True}).json()[
                "skill_names"
            ]
            is None
        )
        assert client.delete(URL + "/weekly-report").json()["skills"] == []
        assert not (tmp_path / "skills/weekly-report").exists()


def test_edit_retains_metadata_and_resources_and_rejects_stale_writes(tmp_path):
    root = tmp_path / "skills/review"
    (root / "scripts").mkdir(parents=True)
    script = root / "scripts/check.py"
    script.write_text("# unchanged", encoding="utf-8")
    path = root / "SKILL.md"
    path.write_bytes(
        b"---\r\nname: review\r\ndescription: >-\r\n  Old\r\n  text\r\n"
        b"# keep this\r\nmetadata: {version: 3}\r\n---\r\n# Old\r\n"
    )
    with TestClient(build_app(tmp_path)) as client:
        url = URL + "/review"
        data = client.get(url).json()
        assert data["description"] == "Old text" and data["instructions"] == "# Old\n"
        change = dict(
            revision=data["revision"],
            description="新描述: #1\n第二行",
            instructions="## 步骤\n\n---\n",
            enabled=True,
        )
        assert client.put(url, json=change).status_code == 200
        updated = client.get(url).json()
        assert updated["description"] == change["description"]
        assert updated["instructions"] == change["instructions"]
        assert b"# keep this\r\nmetadata: {version: 3}\r\n" in path.read_bytes()
        assert script.read_text(encoding="utf-8") == "# unchanged"
        assert client.put(url, json={**change, "enabled": False}).status_code == 409
        assert client.get(url).json() == updated
        assert client.get("/api/v1/settings/options").json()["skill_names"] is None
        assert client.put(url, json={**change, "name": "another"}).status_code == 422


def test_skill_paths_and_input_validation(tmp_path):
    with TestClient(build_app(tmp_path)) as client:
        for name in ("../outside", "bad--name", "UPPER", "/tmp/file", "a_b"):
            assert client.post(URL, json={**NEW, "name": name}).status_code == 422
        assert client.post(URL, json={**NEW, "description": "  "}).status_code == 422
        assert client.get(URL + "/missing").status_code == 404
        target = tmp_path / "outside"
        target.mkdir()
        (target / "SKILL.md").write_text(
            "---\nname: linked\ndescription: Test\n---", encoding="utf-8"
        )
        link = tmp_path / "skills/linked"
        link.parent.mkdir(exist_ok=True)
        try:
            link.symlink_to(target, target_is_directory=True)
        except OSError:
            pytest.skip("symlinks unavailable")
        assert client.get(URL + "/linked").status_code == 422
        assert client.delete(URL + "/linked").status_code == 422
        assert (target / "SKILL.md").is_file()


def test_import_only_auto_enables_new_skills(tmp_path):
    archive = BytesIO()
    with ZipFile(archive, "w") as output:
        for name in ("review", "weekly-report"):
            output.writestr(
                f"{name}/SKILL.md", f"---\nname: {name}\ndescription: Imported\n---\n"
            )
    with TestClient(build_app(tmp_path)) as client:
        client.post(URL, json=NEW)
        files = {"files": ("skills.zip", archive.getvalue(), "application/zip")}
        assert client.post(URL + "/import", files=files).status_code == 409
        updated = client.post(URL + "/import?replace=true", files=files).json()
        assert updated["skill_names"] == ["review"]
        assert len(updated["skills"]) == 2


def test_reveal_requires_desktop_and_resolves_managed_file(tmp_path, monkeypatch):
    app = build_app(tmp_path)
    credentials = Credentials(tmp_path)
    desktop_app(app, credentials, ["tauri://localhost"])
    calls = []
    monkeypatch.setattr(
        "bumblehive_server.routes.settings.open_local_file",
        lambda path, reveal: calls.append((path, reveal)) or {"ok": True},
    )
    with TestClient(app) as client:
        assert client.post(URL + "/weekly-report/reveal").status_code == 401
        client.headers["Authorization"] = "Bearer " + credentials.tokens[0]
        client.post(URL, json=NEW)
        assert client.post(URL + "/weekly-report/reveal").status_code == 200
    assert calls == [((tmp_path / "skills/weekly-report/SKILL.md").resolve(), True)]


def test_bulk_toggle_and_multiline_descriptions(tmp_path):
    with TestClient(build_app(tmp_path)) as client:
        for name in ["on", "off"]:
            draft = {
                **NEW,
                "name": name,
                "description": "第一段\n---\n第二段",
                "enabled": True,
            }
            assert client.post(URL, json=draft).status_code == 200
            assert (
                client.get(f"{URL}/{name}").json()["description"]
                == draft["description"]
            )
        assert client.put(URL, json={"enabled": False}).json()["skill_names"] == []
        assert client.put(URL, json={"enabled": True}).json()["skill_names"] is None
        assert (
            client.put(URL + "/missing/enabled", json={"enabled": True}).status_code
            == 404
        )


def test_failed_commit_rolls_back_skill_selection(tmp_path, monkeypatch):
    import os

    replace = os.replace

    def fail_skill_write(source, dest):
        if dest.name == "SKILL.md":
            raise PermissionError("test read-only folder")
        return replace(source, dest)

    with TestClient(build_app(tmp_path)) as client:
        monkeypatch.setattr(os, "replace", fail_skill_write)
        assert client.post(URL, json=NEW).status_code == 422
        assert not (tmp_path / "skills/weekly-report").exists()
        assert client.get("/api/v1/settings/options").json()["skill_names"] is None
        config = json.loads((tmp_path / "config.json").read_text(encoding="utf-8"))
        assert config["agent"]["skill_names"] is None
