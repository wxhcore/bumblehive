"""Agent façade over the same plan service used by the desktop."""

from bumblehive.tools.scope import current_tool_workspace
from ..schemas import ScheduleChange, ScheduleInput

TEXT = {"type": "string"}
FIELDS = {
    "name": TEXT,
    "prompt": TEXT,
    "workspace": TEXT,
    "schedule": {
        "type": "object",
        "description": "once: at ISO datetime with offset. interval: minutes. daily: time HH:MM, timezone IANA. weekly: also weekdays (Monday=1 to Sunday=7).",
        "properties": {
            "type": {"enum": ["once", "interval", "daily", "weekly"], "type": "string"},
            "at": TEXT,
            "minutes": {"type": "integer"},
            "time": TEXT,
            "timezone": TEXT,
            "weekdays": {"type": "array", "items": {"type": "integer"}},
        },
        "required": ["type"],
        "additionalProperties": False,
    },
}


def register_schedule_tools(runtime, service):
    def tool(name, description, fields, required=()):
        return runtime.tools.tool(
            name=name,
            description=description,
            parameters={
                "type": "object",
                "properties": fields,
                "required": list(required),
                "additionalProperties": False,
            },
        )

    @tool(
        "schedule_create",
        "Schedule an independent new chat. Confirm timing, workspace and output. Expand context into a standalone prompt. Approval-required tools will be denied. The schedule takes effect immediately and stays active while the application is running, even when its window is hidden.",
        FIELDS,
        ("name", "prompt", "schedule"),
    )
    async def create(
        name: str, prompt: str, schedule: dict, workspace: str | None = None
    ):
        data = ScheduleInput(
            name=name,
            prompt=prompt,
            schedule=schedule,
            workspace=workspace
            or str(current_tool_workspace() or service.runtime.workspace),
        )
        return await service.create(data)

    @tool(
        "schedule_list",
        "List scheduled tasks, optionally by status.",
        {"status": {"type": "string", "enum": ["paused", "active", "completed"]}},
    )
    async def plans(status: str | None = None):
        return {
            "plans": [
                service.view(p)
                for p in service.state.plans
                if not status or status == p.status
            ],
            "error": service.error,
        }

    @tool("schedule_view", "Show a plan and last run.", {"id": TEXT}, ("id",))
    async def view(id: str):
        return service.view(service.get(id))

    @tool(
        "schedule_edit",
        "Change a scheduled task. Set active false to pause, true to resume. Delete only on explicit request.",
        {
            **FIELDS,
            "id": TEXT,
            "action": {"type": "string", "enum": ["update", "delete"]},
            "active": {"type": "boolean"},
        },
        ("id",),
    )
    async def edit(id: str, action: str = "update", **changes):
        if action == "delete":
            await service.delete(id, agent=True)
            return {"deleted": True}
        return await service.update(id, ScheduleChange(**changes), agent=True)
