import sqlite3
from base64 import b64decode, urlsafe_b64encode
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import date, datetime
from heapq import merge
from itertools import islice
from uuid import UUID

from pydantic import AwareDatetime, StrictBool

from shenban.product.errors import ApiModel
from shenban.product.reports.access import ReportScope
from shenban.product.reports.models import ReportFilters, ReportStatus, ReportVersion, invalid_field
from shenban.product.reports.repository import read_row
from shenban.product.reports.source import SOURCE, load


class ReportPageScope(ApiModel):
    actor_id: UUID
    child_id: UUID
    org_id: UUID | None
    start: date | None
    end: date | None
    status: ReportStatus | None
    include_working: StrictBool


class Cursor(ReportPageScope):
    as_of: AwareDatetime
    updated_at: AwareDatetime
    version_id: UUID


@dataclass(frozen=True)
class ListedReports:
    versions: tuple[ReportVersion, ...]
    next_cursor: str | None


def parse(cursor: str, scope: ReportPageScope, now: datetime) -> Cursor:
    try:
        value = Cursor.model_validate_json(b64decode(cursor, altchars=b"-_", validate=True))
        if (
            value.model_dump(include=set(ReportPageScope.model_fields)) != scope.model_dump()
            or not value.updated_at <= value.as_of <= now
        ):
            raise ValueError
    except ValueError:
        raise invalid_field("cursor", "报告分页条件已变化，请重新查询") from None
    return value


def before(value: ReportVersion) -> tuple[datetime, str]:
    return value.updated_at, str(value.report_version_id)


def rows(
    conn: sqlite3.Connection,
    scope: ReportPageScope,
    as_of: datetime,
    cursor: Cursor | None,
) -> Iterator[ReportVersion]:
    query = "SELECT * FROM product_report_versions WHERE child_id=? AND updated_at<=?"
    args: list[float | str] = [str(scope.child_id), as_of.timestamp()]
    if scope.org_id is not None:
        query += " AND org_id=?"
        args.append(str(scope.org_id))
    if not scope.include_working:
        query += " AND status='signed'"
    if scope.status is not None:
        query += " AND status=?"
        args.append(scope.status)
    if scope.start is not None:
        query += " AND period_end>=?"
        args.append(scope.start.isoformat())
    if scope.end is not None:
        query += " AND period_start<=?"
        args.append(scope.end.isoformat())
    if cursor is not None:
        query += " AND (updated_at,report_version_id)<(?,?)"
        args.extend((cursor.updated_at.timestamp(), str(cursor.version_id)))
    query += " ORDER BY updated_at DESC,report_version_id DESC"
    for row in conn.execute(query, args):
        yield read_row(row).view


def unedited(
    conn: sqlite3.Connection,
    scope: ReportPageScope,
    as_of: datetime,
    cursor: Cursor | None,
) -> Iterator[ReportVersion]:
    if not scope.include_working or scope.status not in (None, "draft"):
        return
    query = SOURCE + (
        " WHERE a.child_id=? AND a.org_id=? AND c.data_origin='real' AND d.created_at<=?"
        " AND NOT EXISTS(SELECT 1 FROM product_report_versions rv WHERE rv.report_id=d.report_draft_id)"
    )
    args: list[str | float] = [str(scope.child_id), str(scope.org_id), as_of.timestamp()]
    if cursor is not None:
        query += " AND (d.created_at,d.report_draft_id)<(?,?)"
        args.extend((cursor.updated_at.timestamp(), str(cursor.version_id)))
    query += " ORDER BY d.created_at DESC,d.report_draft_id DESC"
    for row in conn.execute(query, args):
        version = load(row).initial_version()
        if scope.start is not None and version.period.end < scope.start:
            continue
        if scope.end is not None and version.period.start > scope.end:
            continue
        yield version


def page(conn: sqlite3.Connection, scope: ReportScope, filters: ReportFilters, include_working: bool) -> ListedReports:
    selected = ReportPageScope(
        actor_id=UUID(scope.identity.user_id),
        child_id=scope.child_id,
        org_id=scope.org_id,
        start=filters.start,
        end=filters.end,
        status=filters.status,
        include_working=include_working,
    )
    cursor = parse(filters.cursor, selected, scope.now) if filters.cursor is not None else None
    as_of = cursor.as_of if cursor is not None else scope.now
    found = tuple(
        islice(
            merge(
                rows(conn, selected, as_of, cursor), unedited(conn, selected, as_of, cursor), key=before, reverse=True
            ),
            filters.limit + 1,
        )
    )
    if len(found) <= filters.limit:
        return ListedReports(found, None)
    last = found[filters.limit - 1]
    marker = Cursor(**selected.model_dump(), as_of=as_of, updated_at=last.updated_at, version_id=last.report_version_id)
    return ListedReports(found[: filters.limit], urlsafe_b64encode(marker.model_dump_json().encode()).decode())
