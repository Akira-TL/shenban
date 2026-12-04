import os
import sqlite3
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Self

Clock = Callable[[], datetime]


def utc_now() -> datetime:
    return datetime.now(UTC)


@dataclass(frozen=True)
class ProductSettings:
    database_path: Path = Path("outputs/product/state.sqlite3")
    secure_cookie: bool = True
    credential_ttl_seconds: int = 300
    session_ttl_seconds: int = 28800
    login_attempts_per_minute: int = 5
    allow_synthetic_data: bool = False
    guardian_gateway_url: str | None = None
    guardian_gateway_token: str | None = field(default=None, repr=False)
    member_gateway_url: str | None = None
    member_gateway_token: str | None = field(default=None, repr=False)
    invitation_signing_key: str | None = field(default=None, repr=False)
    erasure_ledger_path: Path | None = None
    report_approvals_path: Path | None = None
    report_export_policies_path: Path | None = None
    formal_preset_espeak_ng: Path | None = None
    organization_export_policies_path: Path | None = None

    @classmethod
    def from_environment(cls) -> Self:
        erasure_ledger = os.environ.get("SHENBAN_ERASURE_LEDGER")
        report_approvals = os.environ.get("SHENBAN_REPORT_APPROVALS_PATH")
        report_export_policies = os.environ.get("SHENBAN_REPORT_EXPORT_POLICIES_PATH")
        formal_preset_espeak_ng = os.environ.get("SHENBAN_FORMAL_PRESET_ESPEAK_NG")
        organization_export_policies = os.environ.get("SHENBAN_ORGANIZATION_EXPORT_POLICIES_PATH")
        return cls(
            database_path=Path(os.environ.get("SHENBAN_PRODUCT_DATABASE", "outputs/product/state.sqlite3")),
            secure_cookie=os.environ.get("SHENBAN_INSECURE_LOCAL_COOKIE") != "1",
            allow_synthetic_data=os.environ.get("SHENBAN_ALLOW_SYNTHETIC_DATA") == "1",
            guardian_gateway_url=os.environ.get("SHENBAN_GUARDIAN_GATEWAY_URL"),
            guardian_gateway_token=os.environ.get("SHENBAN_GUARDIAN_GATEWAY_TOKEN"),
            member_gateway_url=os.environ.get("SHENBAN_MEMBER_GATEWAY_URL"),
            member_gateway_token=os.environ.get("SHENBAN_MEMBER_GATEWAY_TOKEN"),
            invitation_signing_key=os.environ.get("SHENBAN_INVITATION_SIGNING_KEY"),
            erasure_ledger_path=Path(erasure_ledger) if erasure_ledger else None,
            report_approvals_path=Path(report_approvals) if report_approvals else None,
            report_export_policies_path=Path(report_export_policies) if report_export_policies else None,
            formal_preset_espeak_ng=Path(formal_preset_espeak_ng) if formal_preset_espeak_ng else None,
            organization_export_policies_path=(
                Path(organization_export_policies) if organization_export_policies else None
            ),
        )

    @property
    def cookie_name(self) -> str:
        return "__Host-shenban" if self.secure_cookie else "shenban_session"


@contextmanager
def connect(settings: ProductSettings) -> Iterator[sqlite3.Connection]:
    settings.database_path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(settings.database_path, timeout=10)
    settings.database_path.chmod(0o600)
    connection.execute("PRAGMA foreign_keys = ON")
    try:
        with connection:
            yield connection
    finally:
        connection.close()
