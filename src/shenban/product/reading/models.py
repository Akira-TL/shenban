from typing import Annotated, Literal
from uuid import UUID

from pydantic import AwareDatetime, BeforeValidator, Field, StrictInt

from shenban.product.contents.models import normalized
from shenban.product.errors import ApiModel

Index = Annotated[StrictInt, Field(ge=0, le=2**53 - 1)]
Tool = Literal["readAlong", "question", "expression", "creation"]
DraftText = Annotated[str, Field(max_length=2000), BeforeValidator(normalized)]


class DraftEdit(ApiModel):
    page_id: UUID
    tool: Tool
    text: DraftText


class SavedDraft(DraftEdit):
    page_index: Index


class ToolDrafts(ApiModel):
    entries: tuple[SavedDraft, ...]


class ProgressWrite(ApiModel):
    page_index: Index
    expected_revision: Index
    tool_draft: DraftEdit | None = None


class ReadingProgress(ApiModel):
    child_id: UUID
    actor_id: UUID
    book_version_id: UUID
    page_index: Index
    page_count: int
    tool_draft: ToolDrafts | None
    revision: Index
    created_at: AwareDatetime | None
    updated_at: AwareDatetime | None
    created_by: UUID | None


class ShelfBook(ApiModel):
    child_id: UUID
    actor_id: UUID
    book_version_id: UUID
    page_index: Index
    page_count: int
    revision: int
    updated_at: AwareDatetime
    title: str | None = None
    cover_asset_id: UUID | None = None
    status: Literal["available", "unavailable"]
    reason: str | None = None
