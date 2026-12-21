from datetime import datetime
from typing import Annotated, Any, Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
from uuid import uuid4

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, PrivateAttr, field_validator


class ChatRequest(BaseModel):
    type: Literal["message"] = "message"
    message_id: str = Field(default_factory=lambda: uuid4().hex, min_length=1)
    content: str = Field(min_length=1)
    approval_mode: Literal["request", "never", "full_access"] = "request"
    _scheduled: bool = PrivateAttr(default=False)
    config: dict[str, Any] | None = None

    @field_validator("content")
    @classmethod
    def content_must_not_be_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("content must not be blank")
        return value


class CancelRequest(BaseModel):
    type: Literal["cancel"]


class QuestionAnswerRequest(BaseModel):
    type: Literal["question_answer"]
    task_id: str = Field(min_length=1)
    answer: str = Field(min_length=1)

    @field_validator("answer")
    @classmethod
    def answer_must_not_be_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("answer must not be blank")
        return value


class QuestionSkipRequest(BaseModel):
    type: Literal["question_skip"]
    task_id: str = Field(min_length=1)


class SteerRequest(BaseModel):
    type: Literal["steer"]
    message_id: str = Field(min_length=1)


class RemovePendingRequest(BaseModel):
    type: Literal["remove_pending"]
    message_id: str = Field(min_length=1)


class ApprovalDecisionRequest(BaseModel):
    type: Literal["approval_decision"]
    approval_id: str = Field(min_length=1)
    approved: bool = Field(strict=True)


class CreateSessionRequest(BaseModel):
    workspace: str | None = None

    @field_validator("workspace")
    @classmethod
    def workspace_must_not_be_blank(cls, value: str | None) -> str | None:
        if value is None:
            return None
        workspace = value.strip()
        if not workspace:
            raise ValueError("workspace must not be blank")
        return workspace


class ModelListRequest(BaseModel):
    base_url: str
    api_key: str | None = None


class McpServerInput(BaseModel):
    name: str
    url: str
    headers: dict[str, str] = Field(default_factory=dict)


class McpServerTestRequest(BaseModel):
    server: McpServerInput
    original_name: str | None = None


class SuperModeRequest(BaseModel):
    enabled: bool


class SessionSummary(BaseModel):
    super_mode: bool = False
    session_id: str
    parent_session_id: str | None = None
    workspace: str
    message_count: int
    title: str
    last_message: str
    created_at: float
    updated_at: float


class SessionDetail(BaseModel):
    session_id: str
    workspace: str
    messages: list[dict[str, Any]]
    created_at: float
    updated_at: float


class ScheduleModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class Once(ScheduleModel):
    type: Literal["once"]
    at: AwareDatetime

    @field_validator("at", mode="before")
    @classmethod
    def explicit_date(cls, value):
        if not isinstance(value, (str, datetime)):
            raise ValueError("请指定带时区的日期和时间")
        return value


class Interval(ScheduleModel):
    type: Literal["interval"]
    minutes: int = Field(strict=True, ge=1, le=525600)


class CalendarTime(ScheduleModel):
    time: str = Field(pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    timezone: str

    @field_validator("timezone")
    @classmethod
    def valid_zone(cls, zone: str) -> str:
        try:
            ZoneInfo(zone)
        except (ZoneInfoNotFoundError, ValueError) as exc:
            raise ValueError("未知时区") from exc
        return zone


class Daily(CalendarTime):
    type: Literal["daily"]


class Weekly(CalendarTime):
    type: Literal["weekly"]
    weekdays: list[Annotated[int, Field(strict=True, ge=1, le=7)]] = Field(min_length=1, max_length=7)

    @field_validator("weekdays")
    @classmethod
    def unique_days(cls, days: list[int]) -> list[int]:
        return sorted(set(days))


ScheduleRule = Annotated[Once | Interval | Daily | Weekly, Field(discriminator="type")]
ScheduleMode = Literal["never", "full_access"]


class ScheduleInput(ScheduleModel):
    name: str = Field(min_length=1, max_length=120)
    prompt: str = Field(min_length=1, max_length=32000)
    workspace: str = Field(min_length=1)
    schedule: ScheduleRule
    approval_mode: ScheduleMode = "never"


class ScheduleChange(ScheduleModel):
    name: str | None = Field(None, min_length=1, max_length=120)
    prompt: str | None = Field(None, min_length=1, max_length=32000)
    workspace: str | None = Field(None, min_length=1)
    schedule: ScheduleRule | None = None
    approval_mode: ScheduleMode | None = None
    active: bool | None = None


class Plan(ScheduleInput):
    id: str = Field(default_factory=lambda: uuid4().hex)
    status: Literal["paused", "active", "completed"]
    next_run_at_utc: AwareDatetime | None
    created_at: AwareDatetime
    updated_at: AwareDatetime


class ScheduleRun(ScheduleModel):
    run_id: str = Field(default_factory=lambda: uuid4().hex)
    schedule_id: str
    trigger: Literal["scheduled", "manual"]
    approval_mode: ScheduleMode
    scheduled_for_utc: AwareDatetime
    started_at: AwareDatetime
    finished_at: AwareDatetime | None = None
    session_id: str | None = None
    status: Literal["running", "succeeded", "failed", "cancelled", "timed_out",
                    "needs_attention", "interrupted", "skipped_busy", "missed"] = "running"
    error_summary: str | None = None
    summary: str = ""
