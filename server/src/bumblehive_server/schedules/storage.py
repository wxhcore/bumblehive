"""One process owns the schedule file. Publish plans and run receipts together."""

import os
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Literal

from pydantic import Field

from ..schemas import Plan, ScheduleModel, ScheduleRun


class Snapshot(ScheduleModel):
    schema_version: Literal[1]
    plans: list[Plan] = Field(default_factory=list)
    runs: list[ScheduleRun] = Field(default_factory=list)


class ScheduleStore:
    def __init__(self, path: Path):
        self.path = path
        self._lock_file = None

    def open(self) -> Snapshot:
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        handle = self.path.with_suffix(".lock").open("a+b")
        try:
            handle.seek(0)
            if os.name == "nt":
                import msvcrt

                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            handle.close()
            raise RuntimeError("定时任务已由其他进程管理") from exc
        self._lock_file = handle
        if not self.path.exists():
            return Snapshot(schema_version=1)
        return Snapshot.model_validate_json(self.path.read_bytes())

    def save(self, state: Snapshot) -> None:
        if self._lock_file is None:
            raise RuntimeError("未取得定时任务写入锁")
        temp = NamedTemporaryFile(dir=self.path.parent, delete=False)
        path = Path(temp.name)
        try:
            with temp:
                temp.write(state.model_dump_json().encode())
                temp.flush()
                os.fsync(temp.fileno())
            path.replace(self.path)
        finally:
            path.unlink(missing_ok=True)

    def close(self) -> None:
        if self._lock_file:
            self._lock_file.close()
            self._lock_file = None
