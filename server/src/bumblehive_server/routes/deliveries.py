import os
import subprocess
import sys
from pathlib import Path
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel

from ..deliveries import delivered_path
from ..previews import MEDIA, OFFICE, PreviewError, preview
from ..schemas import SessionDetail
from .sessions import get_session

_PREFIX = "/api/v1/sessions/{session_id}/deliveries/{tool_call_id}/{index}"
router = APIRouter(prefix=_PREFIX, tags=["deliveries"])
desktop_router = APIRouter(prefix=_PREFIX, tags=["deliveries"])


def resolve_delivery(
    tool_call_id: str, index: int, session: Annotated[SessionDetail, Depends(get_session)],
) -> Path:
    try:
        return delivered_path(session, tool_call_id, index)
    except (OSError, ValueError, RuntimeError) as exc:
        raise HTTPException(404, "找不到原文件，可能已移动或删除") from exc


DeliveryPath = Annotated[Path, Depends(resolve_delivery)]


@router.get("/preview")
def preview_file(path: DeliveryPath) -> Response:
    try:
        data, media_type = preview(path)
    except PreviewError as exc:
        raise HTTPException(422, str(exc)) from exc
    except Exception as exc:
        raise HTTPException(422, "无法预览此文件，请打开原文件查看") from exc
    headers = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"}
    return Response(data, media_type=media_type, headers=headers)


class FileAction(BaseModel):
    action: Literal["open", "reveal"]


@desktop_router.post("/open")
def open_file(path: DeliveryPath, body: FileAction) -> dict:
    reveal = body.action == "reveal"
    if not reveal and path.suffix.lower() not in MEDIA.keys() | OFFICE:
        raise HTTPException(415, "请在文件夹中查看此文件")
    return open_local_file(path, reveal=reveal)


def open_local_file(path: Path, *, reveal: bool) -> dict:
    try:
        if sys.platform == "darwin":
            subprocess.run(["/usr/bin/open", *(["-R"] if reveal else []), str(path)], check=True)
        elif sys.platform == "win32":
            if reveal:
                subprocess.Popen(["explorer.exe", "/select,", str(path)])
            else:
                os.startfile(str(path))
        else:
            subprocess.Popen(["xdg-open", str(path.parent if reveal else path)])
    except (OSError, subprocess.SubprocessError) as exc:
        raise HTTPException(422, "无法打开，请检查系统默认应用") from exc
    return {"ok": True}
