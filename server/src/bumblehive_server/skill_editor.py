"""Read and update only the editable parts of managed SKILL.md files."""

import hashlib
import json
import os
import re
from collections.abc import Callable
from pathlib import Path
from tempfile import NamedTemporaryFile

import yaml
from pydantic import BaseModel, ConfigDict, field_validator

from bumblehive.skills import SkillsManager


class SkillConflict(ValueError):
    """The file on disk is no longer the one the editor opened."""


class SkillDraft(BaseModel):
    model_config = ConfigDict(extra="forbid")
    description: str
    instructions: str
    enabled: bool

    @field_validator("description")
    @classmethod
    def check_description(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("请填写技能描述")
        return value.strip()


class NewSkill(SkillDraft):
    name: str


class EditedSkill(SkillDraft):
    revision: str


def skill_path(manager: SkillsManager, name: str, *, create: bool = False) -> Path:
    if not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", name):
        raise ValueError("请使用小写字母或数字，单词之间可用连字符连接")
    directory = manager.skills_dir / name
    path = directory / "SKILL.md"
    if create:
        if directory.exists() or directory.is_symlink():
            raise SkillConflict("该技能已存在，请换一个名称")
    else:
        if directory.is_symlink() or path.is_symlink() or path.resolve() != path:
            raise ValueError("无法编辑链接到其他位置的技能")
        if not path.is_file():
            raise FileNotFoundError("技能不存在，请刷新列表")
    return path


def _read(path: Path) -> tuple[str, str, str, str]:
    data = path.read_bytes()
    revision = hashlib.sha256(data).hexdigest()
    lines = data.decode("utf-8").splitlines(keepends=True)
    if lines and lines[0].strip() == "---":
        for i, line in enumerate(lines[1:], 1):
            if line.strip() == "---":
                header = "".join(lines[1:i])
                meta = yaml.safe_load(header)
                if isinstance(meta, dict) and meta.get("name") == path.parent.name:
                    description = meta.get("description")
                    if isinstance(description, str) and description.strip():
                        return (
                            header,
                            description.strip(),
                            "".join(lines[i + 1 :]),
                            revision,
                        )
                break
    raise ValueError("SKILL.md 的名称、描述或格式无效")


def read_skill(manager: SkillsManager, name: str) -> dict[str, str]:
    _, description, body, revision = _read(skill_path(manager, name))
    return dict(
        name=name,
        description=description,
        instructions=body.replace("\r\n", "\n"),
        revision=revision,
    )


def _change_description(header: str, value: str) -> str:
    # Only splice the description scalar. Keep comments, ordering and unknown fields.
    root = yaml.compose(header, Loader=yaml.SafeLoader)
    nodes = [v for k, v in root.value if k.value == "description"]
    if len(nodes) != 1 or not isinstance(nodes[0], yaml.ScalarNode):
        raise ValueError("请在文件中检查 description 字段")
    node = nodes[0]
    start, end = node.start_mark.index, node.end_mark.index
    suffix = header[end:]
    if header[start:end].endswith("\n"):
        suffix = ("\r\n" if header[:end].endswith("\r\n") else "\n") + suffix
    changed = header[:start] + json.dumps(value, ensure_ascii=False) + suffix
    if yaml.safe_load(changed) != {**yaml.safe_load(header), "description": value}:
        raise ValueError("无法保留原有元数据，请直接编辑 SKILL.md")
    return changed


def write_skill(
    manager: SkillsManager,
    name: str,
    draft: NewSkill | EditedSkill,
    before_commit: Callable[[], None],
) -> None:
    creating = isinstance(draft, NewSkill)
    path = skill_path(manager, name, create=creating)
    if creating:
        # Quote both fields: a name like "on" is otherwise a YAML boolean.
        header = (
            f"name: {json.dumps(name)}\n"
            f"description: {json.dumps(draft.description, ensure_ascii=False)}\n"
        )
    else:
        header, description, _, revision = _read(path)
        if revision != draft.revision:
            raise SkillConflict("文件已在其他地方修改，请重新打开技能后再编辑")
        if description != draft.description:
            header = _change_description(header, draft.description)

    newline = "\r\n" if "\r\n" in header else "\n"
    body = draft.instructions.replace("\r\n", "\n").replace("\n", newline)
    content = f"---{newline}{header}---{newline}{body}"
    if creating:
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=False)
    try:
        tmp = NamedTemporaryFile(dir=path.parent, delete=False)
        temporary = Path(tmp.name)
        try:
            with tmp:
                tmp.write(content.encode("utf-8"))
            if not creating:
                temporary.chmod(path.stat().st_mode & 0o777)
            before_commit()
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)
    except Exception:
        if creating:
            path.parent.rmdir()
        raise
    manager.reload()
