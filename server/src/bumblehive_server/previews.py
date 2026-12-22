"""On-demand, read-only previews. No rendered data is stored in chat history."""

import os
import shutil
import subprocess
import sys
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

MAX_BYTES = 32 * 1024 * 1024
OFFICE = {".docx", ".pptx"}
MEDIA = {
    ".pdf": "application/pdf",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp",
    ".txt": "text/plain", ".md": "text/plain", ".csv": "text/plain",
}


class PreviewError(Exception):
    pass


def check_size(size: int) -> None:
    if size > MAX_BYTES:
        raise PreviewError("文件过大，请打开原文件查看")


def office_program() -> str:
    program = shutil.which("soffice")
    if program:
        return program
    if sys.platform == "darwin":
        candidates = [Path("/Applications/LibreOffice.app/Contents/MacOS/soffice")]
    elif sys.platform == "win32":
        candidates = [
            Path(os.environ[key]) / "LibreOffice/program/soffice.exe"
            for key in ("ProgramFiles", "ProgramFiles(x86)") if key in os.environ
        ]
    else:
        candidates = []
    for path in candidates:
        if path.is_file():
            return str(path)
    raise PreviewError("未找到 LibreOffice，无法预览此文件。请使用系统应用打开原件。")


def convert_office(path: Path, directory: Path) -> Path:
    # A separate profile prevents handing the request to a user's running Office window.
    try:
        subprocess.run(
            [
                office_program(), f"-env:UserInstallation={(directory / 'profile').as_uri()}",
                "--headless", "--convert-to", "pdf", "--outdir", str(directory), str(path),
            ],
            timeout=60, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise PreviewError("文档转换失败，请打开原文件查看") from exc
    pdf = directory / path.with_suffix(".pdf").name
    if not pdf.is_file():
        raise PreviewError("无法转换此文档，请打开原文件查看")
    check_size(pdf.stat().st_size)
    return pdf


def preview(path: Path) -> tuple[bytes, str]:
    check_size(path.stat().st_size)
    suffix = path.suffix.lower()
    if suffix in OFFICE:
        with TemporaryDirectory(prefix="bumblehive-preview-") as temp:
            pdf = convert_office(path, Path(temp))
            return pdf.read_bytes(), MEDIA[".pdf"]
    if suffix not in MEDIA:
        raise PreviewError("此格式暂不支持预览")
    if suffix == ".xlsx":
        # Bound the expanded workbook before passing it to the browser.
        with ZipFile(path) as archive:
            check_size(sum(entry.file_size for entry in archive.infolist()))
            # ExcelJS tries to reconcile unsupported chart anchors even when the
            # worksheet drawing node is ignored. Omit these parts in memory only.
            if any(name.startswith("xl/drawings/") for name in archive.namelist()):
                data = BytesIO()
                with ZipFile(data, "w") as cells:
                    for entry in archive.infolist():
                        if not entry.filename.startswith(("xl/drawings/", "xl/media/")):
                            cells.writestr(entry, archive.read(entry))
                return data.getvalue(), MEDIA[suffix]
    return path.read_bytes(), MEDIA[suffix]
