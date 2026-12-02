import logging
import sqlite3
from dataclasses import replace
from datetime import datetime
from threading import Event

from shenban.product.access import ProductAccess
from shenban.product.child_workspace.access import ActivityAuthority
from shenban.product.errors import ProductError
from shenban.product.expression_exports.authority import worker_scope
from shenban.product.expression_exports.models import ExportedRecord, ExportFile, FileScope
from shenban.product.expression_exports.policy import retention_deadline, synthetic_ttl_seconds
from shenban.product.expression_exports.repository import (
    ExportJob,
    expire,
    expire_due,
    includes_removed_record,
    lookup,
    next_job,
    shorten_synthetic_expiries,
    transition,
)
from shenban.product.expression_records.repository import decode_cursor, encode_cursor, page_records
from shenban.product.expression_sessions.repository import transaction

PAGE_SIZE = 100
LEASE_SECONDS = 60


def fetch_records(
    connection: sqlite3.Connection, job: ExportJob, scope: ActivityAuthority
) -> tuple[ExportedRecord, ...]:
    selected: list[ExportedRecord] = []
    after = None
    while batch := page_records(connection, scope, job.selection, after, PAGE_SIZE):
        selected.extend(
            ExportedRecord(
                record_id=record.record_id,
                child_id=record.child_id,
                occurred_at=record.occurred_at,
                raw_text=record.raw_text,
                confirmed_text=record.confirmed_text,
                category=record.category,
                duration_ms=record.duration_ms,
                revision=record.revision,
            )
            for record in batch
        )
        if len(batch) < PAGE_SIZE:
            break
        after = decode_cursor(encode_cursor(batch[-1], scope, job.selection), scope, job.selection)
    return tuple(selected)


def claim(access: ProductAccess) -> ExportJob | None:
    with transaction(access.settings, write=True) as connection:
        now = access.clock()
        job = next_job(connection, now)
        if job is None:
            return None
        try:
            deadline = retention_deadline(job.binding.data_origin, job.created_at)
        except ProductError as error:
            transition(connection, job, "failed", now, error_code=error.code)
            return None
        current = expire(connection, job, now, deadline)
        if current.status == "expired":
            return None
        job = replace(job, view=current)
        view = transition(connection, job, "running", now, lease_until=now.timestamp() + LEASE_SECONDS)
        return replace(job, view=view)


def running_job(connection: sqlite3.Connection, job: ExportJob) -> ExportJob | None:
    current = lookup(connection, job.view.export_id)
    if current is not None and current.view.status == "running" and current.view.revision == job.view.revision:
        return current
    return None


def generate(access: ProductAccess, job: ExportJob) -> bytes:
    with transaction(access.settings) as connection:
        started = access.clock()
        scope = worker_scope(connection, access, job, started)
        records = fetch_records(connection, job, scope)
    file = ExportFile(
        scope=FileScope(
            resource_type=job.view.resource_type,
            child_id=job.view.child_id,
            filter_snapshot=job.view.filter_snapshot,
            timezone=job.timezone,
        ),
        generated_at=access.clock(),
        records=records,
    )
    return file.model_dump_json(by_alias=True).encode()


def fail(connection: sqlite3.Connection, job: ExportJob, now: datetime, code: str) -> None:
    if now >= job.view.expires_at or code == "RESOURCE_EXPIRED":
        expire(connection, job, now, now)
    else:
        transition(connection, job, "failed", now, error_code=code)


def process(access: ProductAccess, job: ExportJob) -> None:
    try:
        payload = generate(access, job)
        with transaction(access.settings, write=True) as connection:
            current = running_job(connection, job)
            if current is None:
                return
            now = access.clock()
            worker_scope(connection, access, current, now)
            if includes_removed_record(connection, payload):
                transition(connection, current, "queued", now)
            else:
                transition(connection, current, "completed", now, payload=payload)
        return
    except ProductError as error:
        code = error.code
    except (OSError, ValueError):
        code = "EXPORT_GENERATION_FAILED"
    with transaction(access.settings, write=True) as connection:
        current = running_job(connection, job)
        if current is not None:
            fail(connection, current, access.clock(), code)


def maintain(access: ProductAccess, stop: Event, wake: Event) -> None:
    applied_ttl: int | None = None
    while not stop.is_set():
        wake.clear()
        try:
            try:
                ttl = synthetic_ttl_seconds()
            except ProductError:
                ttl = None
            with transaction(access.settings, write=True) as connection:
                if ttl is not None and ttl != applied_ttl:
                    shorten_synthetic_expiries(connection, ttl)
                expire_due(connection, access.clock())
            applied_ttl = ttl
            while not stop.is_set() and (job := claim(access)) is not None:
                process(access, job)
        except (OSError, ProductError, ValueError):
            logging.getLogger(__name__).warning("表达记录导出队列暂不可用，将重试。")
        wake.wait(1)
