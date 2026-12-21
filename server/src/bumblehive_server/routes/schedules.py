from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request

from ..schemas import Once, ScheduleChange, ScheduleInput, ScheduleRule
from ..schedules.service import ScheduleConflict, ScheduleService
from ..schedules.timing import following


async def scheduler(request: Request):
    origin = request.headers.get("origin")
    if origin and origin not in request.app.state.allowed_origins:
        raise HTTPException(403)
    service = request.app.state.schedules
    if service is None:
        raise HTTPException(503, "请打开 BumbleHive 桌面应用使用定时任务")
    try:
        yield service
    except KeyError as exc:
        raise HTTPException(404, "找不到该计划") from exc
    except ScheduleConflict as exc:
        raise HTTPException(409, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


Service = Annotated[ScheduleService, Depends(scheduler)]
router = APIRouter(prefix="/api/v1/schedules", tags=["schedules"])


@router.get("")
async def plans(service: Service, status: str | None = None):
    return {
        "error": service.error,
        "workspace": str(service.runtime.workspace),
        "plans": [
            service.view(p)
            for p in service.state.plans
            if not status or p.status == status
        ],
    }


@router.post("/preview")
async def preview(rule: ScheduleRule, service: Service):
    cursor = service.now()
    times = []
    for _ in range(1 if isinstance(rule, Once) else 3):
        cursor = following(rule, cursor)
        times.append(cursor)
    return {"times": times}


@router.post("", status_code=201)
async def create(data: ScheduleInput, service: Service):
    return await service.create(data)


@router.get("/{key}")
async def view(key: str, service: Service):
    return service.view(service.get(key))


@router.put("/{key}")
async def update(key: str, data: ScheduleChange, service: Service):
    return await service.update(key, data)


@router.delete("/{key}")
async def delete(key: str, service: Service):
    await service.delete(key)
    return {"deleted": True}


@router.post("/{key}/run", status_code=202)
async def run(key: str, service: Service):
    return await service.manual(key)


@router.get("/{key}/runs")
async def history(key: str, service: Service):
    return {"runs": service.history(key)}
