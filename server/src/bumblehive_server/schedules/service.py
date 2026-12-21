"""Single-writer, local scheduler. The timer only claims work, never waits for a model."""

from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Callable

from ..schemas import (
    ChatRequest,
    Once,
    Plan,
    ScheduleChange,
    ScheduleInput,
    ScheduleRun,
)
from ..session_reader import SessionReader
from .storage import ScheduleStore, Snapshot
from .timing import following, latest, local_time

if TYPE_CHECKING:
    from ..runtime_service import RuntimeService

logger = logging.getLogger("uvicorn.error.bumblehive")
RUN_TIMEOUT = 30 * 60


class ScheduleConflict(ValueError):
    pass


class ScheduleService:
    def __init__(
        self,
        runtime: RuntimeService,
        reader: SessionReader,
        *,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        timeout: float = RUN_TIMEOUT,
    ):
        self.runtime = runtime
        self.reader = reader
        self.store = ScheduleStore(runtime.config_path.parent / "schedules.json")
        self.now = clock
        self.timeout = timeout
        self.lock = asyncio.Lock()
        self.wake = asyncio.Event()
        self.work: set[asyncio.Task] = set()
        self.active_sessions: set[str] = set()
        self.session_changes: set[asyncio.Event] = set()
        self.ticker: asyncio.Task | None = None
        self.state = Snapshot(schema_version=1)
        self.error: str | None = None
        self.stopping = False

    async def start(self):
        try:
            self.state = await asyncio.to_thread(self.store.open)
            changed = False
            for run in self.state.runs:
                if run.status == "running":
                    run.status = "interrupted"
                    run.finished_at = self.now()
                    run.error_summary = "上次运行中断，请核对会话后决定是否重跑"
                    changed = True
            if changed:
                await self._commit(self.state)
        except (OSError, RuntimeError, ValueError) as exc:
            self.store.close()
            self.error = (
                str(exc)
                if isinstance(exc, RuntimeError)
                else "无法读取定时任务文件，原数据已保留"
            )
            logger.error("scheduler startup failed: %s", type(exc).__name__)
            return
        self.ticker = asyncio.create_task(self._loop())

    async def close(self):
        self.stopping = True
        self.wake.set()
        if self.ticker:
            await self.ticker
        # Wait for any inflight disk commit before cancelling the agent tasks.
        async with self.lock:
            for task in self.work:
                task.cancel()
        await asyncio.gather(*self.work, return_exceptions=True)
        self.store.close()

    def _ready(self):
        if self.error or self.stopping:
            raise ScheduleConflict(self.error or "应用正在退出")

    async def _commit(self, state: Snapshot):
        try:
            writer = asyncio.create_task(asyncio.to_thread(self.store.save, state))
            try:
                await asyncio.shield(writer)
            except asyncio.CancelledError:
                # Never release the writer lock while os.replace is still in flight.
                await writer
                self.state = state
                self.wake.set()
                raise
        except OSError as exc:
            self.error = "无法写入定时任务，请检查磁盘和文件权限后重启服务"
            raise ScheduleConflict(self.error) from exc
        self.state = state
        self.wake.set()

    def get(self, key: str) -> Plan:
        for plan in self.state.plans:
            if plan.id == key:
                return plan
        raise KeyError(key)

    def history(self, key: str) -> list[ScheduleRun]:
        self.get(key)
        return [r for r in self.state.runs if r.schedule_id == key]

    def view(self, plan: Plan) -> dict:
        runs = self.history(plan.id)
        return {
            **plan.model_dump(mode="json"),
            "next_run_at_local": local_time(plan.schedule, plan.next_run_at_utc),
            "last_run": runs[0].model_dump(mode="json") if runs else None,
            "running": any(r.status == "running" for r in runs),
        }

    @staticmethod
    def _workspace(value: str) -> str:
        path = Path(value).expanduser()
        if not path.is_absolute() or not path.is_dir():
            raise ValueError("请选择已存在的工作目录")
        return str(path.resolve())

    async def create(self, data: ScheduleInput) -> dict:
        async with self.lock:
            self._ready()
            now = self.now()
            due = following(data.schedule, now)
            plan = Plan(
                **data.model_dump(),
                status="active",
                next_run_at_utc=due,
                created_at=now,
                updated_at=now,
            )
            plan.workspace = self._workspace(data.workspace)
            state = self.state.model_copy(deep=True)
            state.plans.append(plan)
            await self._commit(state)
            return self.view(plan)

    async def update(
        self, key: str, patch: ScheduleChange, *, agent: bool = False
    ) -> dict:
        async with self.lock:
            self._ready()
            old = self.get(key)
            edits = patch.model_dump(exclude_none=True, exclude={"active"})
            if agent and (
                old.approval_mode == "full_access" or "approval_mode" in edits
            ):
                raise ValueError("完全访问任务只能在任务页修改")
            plan = old.model_copy()
            for name in edits:
                setattr(plan, name, getattr(patch, name))
            if patch.workspace is not None:
                plan.workspace = self._workspace(plan.workspace)
            if (
                old.approval_mode == plan.approval_mode == "full_access"
                and (old.prompt != plan.prompt or old.workspace != plan.workspace)
                and patch.approval_mode is None
            ):
                raise ValueError("修改后请重新确认执行权限")
            now = self.now()
            changed = plan.schedule != old.schedule
            if changed and patch.active is False:
                following(plan.schedule, now)
            if patch.active is False:
                plan.status, plan.next_run_at_utc = "paused", None
            elif changed or (patch.active and old.status != "active"):
                due = following(plan.schedule, now)
                if patch.active or old.status != "paused":
                    plan.status, plan.next_run_at_utc = "active", due
                else:
                    plan.status, plan.next_run_at_utc = "paused", None
            plan.updated_at = now
            state = self.state.model_copy(deep=True)
            state.plans[state.plans.index(old)] = plan
            await self._commit(state)
            return self.view(plan)

    async def delete(self, key: str, *, agent: bool = False):
        async with self.lock:
            self._ready()
            old = self.get(key)
            if agent and old.approval_mode == "full_access":
                raise ValueError("请在任务页删除完全访问任务")
            state = self.state.model_copy(deep=True)
            state.plans.remove(old)
            state.runs = [r for r in state.runs if r.schedule_id != key]
            await self._commit(state)

    async def _loop(self):
        while not self.stopping and not self.error:
            try:
                self.wake.clear()
                await self.tick_once()
                delay = min(
                    [30.0]
                    + [
                        (p.next_run_at_utc - self.now()).total_seconds()
                        for p in self.state.plans
                        if p.next_run_at_utc and p.status == "active"
                    ]
                )
                await asyncio.wait_for(self.wake.wait(), max(0.05, delay))
            except TimeoutError:
                pass
            except Exception:
                if not self.stopping:
                    logger.exception("schedule scan failed")
                    await asyncio.sleep(1)

    async def tick_once(self):
        async with self.lock:
            if self.stopping or self.error:
                return
            now = self.now()
            for plan in self.state.plans:
                if (
                    plan.status == "active"
                    and plan.next_run_at_utc
                    and plan.next_run_at_utc <= now
                ):
                    await self._claim(plan, now, manual=False)

    async def manual(self, key: str) -> ScheduleRun:
        async with self.lock:
            self._ready()
            return await self._claim(self.get(key), self.now(), manual=True)

    async def _claim(self, plan: Plan, now: datetime, *, manual: bool) -> ScheduleRun:
        state = self.state.model_copy(deep=True)
        owned = next(p for p in state.plans if p.id == plan.id)
        busy = any(r.status == "running" for r in self.history(plan.id))
        if manual and busy:
            raise ScheduleConflict("任务正在运行")
        slot = now
        if not manual:
            assert plan.next_run_at_utc
            slot = latest(plan.schedule, plan.next_run_at_utc, now)
            if isinstance(plan.schedule, Once):
                owned.status, owned.next_run_at_utc = "completed", None
            else:
                owned.next_run_at_utc = following(plan.schedule, slot)
            for prev in self.history(plan.id):
                if prev.trigger == "scheduled" and prev.scheduled_for_utc == slot:
                    await self._commit(state)
                    return prev
        run = ScheduleRun(
            schedule_id=plan.id,
            approval_mode=plan.approval_mode,
            scheduled_for_utc=slot,
            started_at=now,
            trigger="manual" if manual else "scheduled",
        )
        if busy or now - slot > timedelta(hours=24):
            run.status = "skipped_busy" if busy else "missed"
            run.finished_at = now
        state.runs.insert(0, run)
        keep = {
            r.run_id for r in [r for r in state.runs if r.schedule_id == plan.id][:100]
        }
        state.runs = [
            r
            for r in state.runs
            if r.schedule_id != plan.id or r.run_id in keep or r.status == "running"
        ]
        await self._commit(state)
        if run.status == "running":
            task = asyncio.create_task(self._execute(plan, run.run_id))
            self.work.add(task)
            task.add_done_callback(self.work.discard)
        return run

    async def _record(self, run_id: str, **fields):
        async with self.lock:
            state = self.state.model_copy(deep=True)
            for r in state.runs:
                if r.run_id == run_id:
                    for k, v in fields.items():
                        setattr(r, k, v)
                    await self._commit(state)
                    return

    def _session_running(self, session_id: str, running: bool):
        if running:
            self.active_sessions.add(session_id)
        else:
            self.active_sessions.discard(session_id)
        for changed in self.session_changes:
            changed.set()

    async def _execute(self, plan: Plan, run_id: str):
        status, error, summary = "failed", None, ""
        controller = None
        sid = None
        try:
            path = Path(plan.workspace)
            if not path.is_dir() or path.resolve() != path:
                error = "工作目录不可用，请检查路径"
                return
            sid = await self.reader.create_scheduled(path, plan.name)
            await self._record(run_id, session_id=sid)
            controller = self.runtime.get_session_controller(sid)
            config = {"workspace": str(path)}
            if hasattr(plan.schedule, "timezone"):
                config["timezone"] = plan.schedule.timezone
            request = ChatRequest(
                message_id=run_id,
                content=plan.prompt,
                approval_mode=plan.approval_mode,
                config={"runtime": config},
            )
            async with asyncio.timeout(self.timeout):
                task = await controller.submit_scheduled(request)
                self._session_running(sid, True)
                result = await asyncio.shield(task)
            if result is None or result.error:
                error = "执行失败，请查看会话中的错误信息"
            else:
                summary = (result.final_content or "").strip()[:240]
                if summary.startswith("[NEEDS_ATTENTION]"):
                    status = "needs_attention"
                    error = (
                        summary.removeprefix("[NEEDS_ATTENTION]").strip()
                        or "需要用户处理"
                    )
                else:
                    status = "succeeded"
        except TimeoutError:
            status, error = "timed_out", "运行超时，已停止"
        except asyncio.CancelledError:
            status = "interrupted" if self.stopping else "cancelled"
        except Exception as exc:
            error = "无法执行任务，请检查模型配置和工作目录"
            logger.warning("scheduled run %s failed: %s", run_id, type(exc).__name__)
        finally:
            if controller:
                if status in {"timed_out", "cancelled", "interrupted"}:
                    await controller.cancel(message_id=run_id)
                self.runtime.release_controller(controller)
            try:
                await self._record(
                    run_id,
                    status=status,
                    error_summary=error,
                    summary=summary,
                    finished_at=self.now(),
                )
            except ScheduleConflict:
                logger.exception("could not save schedule result")
            finally:
                if sid:
                    self._session_running(sid, False)
