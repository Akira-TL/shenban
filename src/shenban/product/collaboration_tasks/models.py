import re
import unicodedata
from datetime import date
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import AwareDatetime, BeforeValidator, Field, FiniteFloat, StrictInt, model_validator

from shenban.product.expression_sessions.models import FrozenModel

TaskStatus = Literal["open", "in_progress", "closed"]
StaffRole = Literal["collaborator", "teacher", "therapist"]
OwnerStatus = Literal["eligible", "unavailable", "unknown"]
CursorKind = Literal["tasks", "children", "assignees"]
Revision = Annotated[StrictInt, Field(ge=1)]


def multiline(value: object) -> str:
    if not isinstance(value, str):
        raise ValueError("请输入文本")
    text = unicodedata.normalize("NFC", value.replace("\r\n", "\n").replace("\r", "\n").strip())
    if any(unicodedata.category(char) == "Cc" and char not in "\n\t" for char in text):
        raise ValueError("文本含无效控制字符")
    return text


def line(value: object) -> str:
    text = multiline(value)
    if "\n" in text or "\t" in text:
        raise ValueError("请输入单行文本")
    return text


def calendar_date(value: object) -> date:
    if type(value) is date:
        return value
    if isinstance(value, str) and re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
        return date.fromisoformat(value)
    raise ValueError("日期格式须为 YYYY-MM-DD")


Title = Annotated[str, BeforeValidator(line), Field(min_length=1, max_length=80)]
Details = Annotated[str, BeforeValidator(multiline), Field(max_length=2000)]
Search = Annotated[str, BeforeValidator(line), Field(max_length=100)]
Deadline = Annotated[date, BeforeValidator(calendar_date)]


class CreateCollaboration(FrozenModel):
    child_id: UUID
    org_id: UUID
    title: Title
    owner_id: UUID
    deadline: Deadline
    note: Details | None = None


class UpdateCollaboration(FrozenModel):
    owner_id: UUID | None = None
    deadline: Deadline | None = None
    status: TaskStatus | None = None
    result: Details | None = None
    change_reason: Details | None = None
    expected_revision: Revision

    @model_validator(mode="after")
    def has_change(self) -> Self:
        mutable = {"owner_id", "deadline", "status", "result"}
        if not self.model_fields_set & mutable:
            raise ValueError("请填写至少一项事项变更")
        for field in ("owner_id", "deadline", "status"):
            if field in self.model_fields_set and getattr(self, field) is None:
                raise ValueError("负责人、截止日期和状态需要明确值")
        return self


class ChildChoice(FrozenModel):
    child_id: UUID
    nickname: str


class Assignee(FrozenModel):
    user_id: UUID
    display_name: str
    role: StaffRole


class CollaborationContext(FrozenModel):
    org_id: UUID
    name: str
    timezone: str
    today: date
    can_write: bool
    child: ChildChoice | None = None


class Collaboration(FrozenModel):
    collaboration_id: UUID
    org_id: UUID
    child_id: UUID
    child_name: str
    title: Title
    owner_id: UUID
    owner_name: str
    owner_status: OwnerStatus
    deadline: date
    note: Details | None
    result: Details | None
    status: TaskStatus
    overdue: bool
    revision: Revision
    created_at: AwareDatetime
    updated_at: AwareDatetime
    created_by: UUID


class HistoryState(FrozenModel):
    owner_id: UUID
    owner_name: str
    deadline: date
    status: TaskStatus
    result: Details | None


class Change(FrozenModel):
    revision: Revision
    actor_id: UUID
    actor_name: str
    occurred_at: AwareDatetime
    before: HistoryState | None
    after: HistoryState
    change_reason: Details | None


class CollaborationUpdate(FrozenModel):
    collaboration: Collaboration
    history: tuple[Change, ...]


class Listing(FrozenModel):
    child_id: UUID | None = None
    group_id: UUID | None = None
    status: TaskStatus | None = None
    query: Search = ""


class ListPosition(FrozenModel):
    actor_id: UUID
    org_id: UUID
    listing: Listing
    kind: CursorKind
    created_at: FiniteFloat
    identifier: UUID


class AssignedEvent(FrozenModel):
    collaboration_id: UUID
    org_id: UUID
    owner_id: UUID
    revision: Revision
