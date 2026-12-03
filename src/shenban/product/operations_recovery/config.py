import os
import stat
from datetime import datetime
from pathlib import Path
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StrictInt, StringConstraints, model_validator
from pydantic.alias_generators import to_camel

from shenban.product.database import ProductSettings, utc_now

Name = Annotated[str, StringConstraints(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9._-]{0,79}$")]
Reference = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
Fingerprint = Annotated[str, StringConstraints(pattern=r"^(?:[A-F0-9]{40}|[A-F0-9]{64})$")]
Positive = Annotated[StrictInt, Field(gt=0)]
Sequence = Annotated[StrictInt, Field(ge=0)]
PartsPerMillion = Annotated[StrictInt, Field(ge=0, le=1_000_000)]


class OperationsError(RuntimeError):
    pass


class OperationsModel(BaseModel):
    model_config = ConfigDict(extra="forbid", alias_generator=to_camel, validate_by_name=True, frozen=True)


class Approval(OperationsModel):
    reference: Reference
    approved_at: AwareDatetime
    valid_until: AwareDatetime

    def require_current(self, now: datetime) -> None:
        if not self.approved_at <= now < self.valid_until:
            raise OperationsError("操作需要在有效的批准期限内执行")


class Capacity(OperationsModel):
    approval: Approval
    target_users: Positive
    concurrent_users: Positive
    dataset_rows: Positive
    duration_seconds: Positive
    api_p95_ms: Positive
    api_p99_ms: Positive
    max_error_ppm: PartsPerMillion
    availability_ppm: PartsPerMillion
    recovery_point_seconds: Positive
    recovery_time_seconds: Positive
    budget_reference: Reference

    @model_validator(mode="after")
    def ordered(self) -> Self:
        if self.api_p95_ms > self.api_p99_ms or self.concurrent_users > self.target_users or self.availability_ppm == 0:
            raise ValueError("容量目标不一致")
        return self


class Service(OperationsModel):
    environment: Literal["synthetic_rehearsal"]
    platform: Literal["linux"]
    region: Reference
    instance: Name
    release: Reference
    dependency_lock_reference: Reference
    encrypted_storage_reference: Reference
    retention_policy_reference: Reference
    qualified_user_id: Positive
    port: Annotated[StrictInt, Field(ge=1024, le=65535)]
    connection_limit: Positive
    startup_timeout_seconds: Annotated[StrictInt, Field(ge=1, le=600)]
    graceful_shutdown_seconds: Annotated[StrictInt, Field(ge=1, le=300)]
    web_paths: tuple[str, ...]

    @model_validator(mode="after")
    def web_allowlist(self) -> Self:
        if len(set(self.web_paths)) != len(self.web_paths):
            raise ValueError("页面路径必须唯一")
        for route in self.web_paths:
            if (
                not route.startswith("/")
                or route.startswith(("//", "/demo", "/v1/"))
                or any(part in route for part in ("..", "?", "#", "\\", "%"))
            ):
                raise ValueError("页面开放范围必须为确切的本地产品路径")
        return self


class Locations(OperationsModel):
    project_root: Path
    database: Path
    erasure_ledger: Path
    frontend_dist: Path
    model_cache_directory: Path
    runtime_directory: Path
    logs_directory: Path
    scratch_directory: Path
    backup_directory: Path
    restore_directory: Path
    tls_certificate: Path
    tls_key: Path
    gnupg_executable: Path
    gnupg_home: Path

    @model_validator(mode="after")
    def independent_locations(self) -> Self:
        for name in type(self).model_fields:
            path = getattr(self, name)
            if not path.is_absolute() or ".." in path.parts or path == Path("/"):
                raise ValueError("运维路径必须是明确的绝对路径")
        roots = (
            self.database.parent,
            self.erasure_ledger.parent,
            self.scratch_directory,
            self.backup_directory,
            self.restore_directory,
            self.runtime_directory,
            self.logs_directory,
            self.gnupg_home,
        )
        for idx, root in enumerate(roots):
            if any(root.is_relative_to(other) or other.is_relative_to(root) for other in roots[idx + 1 :]):
                raise ValueError("资料、删除清单、密钥、日志、备份及恢复目录须使用独立位置")
        if "logs" not in self.logs_directory.parts:
            raise ValueError("服务日志目录须位于 logs 目录下")
        if not self.database.name.endswith(".sqlite3"):
            raise ValueError("资料库文件须使用 .sqlite3 扩展名")
        return self


class BackupPolicy(OperationsModel):
    approval: Approval
    recipient_fingerprint: Fingerprint
    signer_fingerprint: Fingerprint
    maximum_archive_bytes: Positive
    maximum_members: Positive
    retention_seconds: Positive
    crypto_timeout_seconds: Positive


class Configuration(OperationsModel):
    deployment_approval: Approval
    service: Service
    capacity: Capacity
    locations: Locations
    backup_policy: BackupPolicy
    erasure_lineage: UUID
    minimum_erasure_sequence: Sequence

    def require_approved(self) -> None:
        now = utc_now()
        self.deployment_approval.require_current(now)
        self.capacity.approval.require_current(now)
        if os.geteuid() == 0 or os.geteuid() != self.service.qualified_user_id:
            raise OperationsError("请使用已批准且不具备管理员权限的服务账号")

    def product(self, database: Path | None = None) -> ProductSettings:
        return ProductSettings(
            database_path=self.locations.database if database is None else database,
            erasure_ledger_path=self.locations.erasure_ledger,
            allow_synthetic_data=True,
            secure_cookie=True,
        )


def actual_path(path: Path) -> Path:
    if not path.is_absolute() or path.resolve(strict=True) != path:
        raise OperationsError("运维路径须实际存在并使用无符号链接的绝对路径")
    return path


def private_directory(path: Path) -> Path:
    info = actual_path(path).stat()
    if not stat.S_ISDIR(info.st_mode) or stat.S_IMODE(info.st_mode) != 0o700 or info.st_uid != os.geteuid():
        raise OperationsError("运维目录须由当前服务账号独占，权限为 0700")
    return path


def private_file(path: Path) -> Path:
    info = actual_path(path).stat()
    if (
        not stat.S_ISREG(info.st_mode)
        or stat.S_IMODE(info.st_mode) != 0o600
        or info.st_uid != os.geteuid()
        or info.st_nlink != 1
    ):
        raise OperationsError("运维私有文件须为当前账号拥有的单链接普通文件，权限为 0600")
    return path


def load_configuration(path: Path) -> Configuration:
    return Configuration.model_validate_json(private_file(path).read_bytes(), strict=True)
