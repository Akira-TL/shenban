import argparse
import os
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID

from shenban.product.children.models import ConsentPurpose
from shenban.product.consents.issuance.service import issue_synthetic_consent_permission
from shenban.product.consents.issuance.synthetic import PURPOSE_NAMES
from shenban.product.database import Clock, ProductSettings, utc_now
from shenban.product.errors import ProductError


class ConsentArguments(argparse.Namespace):
    user_id: UUID
    child_id: UUID
    purpose: ConsentPurpose
    output: Path
    expires_at: datetime | None
    include_speaker_consent: bool
    synthetic_only: bool


def expiry(value: str) -> datetime:
    try:
        result = datetime.fromisoformat(value)
        if result.tzinfo is None or result.utcoffset() is None:
            raise ValueError
        return result.astimezone(UTC)
    except ValueError:
        raise argparse.ArgumentTypeError("请使用带时区的有效到期时刻") from None


def main(argv: list[str] | None = None, *, settings: ProductSettings | None = None, clock: Clock = utc_now) -> int:
    parser = argparse.ArgumentParser(description="为指定虚构档案签发一次性用途测试许可，不用于真实儿童资料")
    parser.add_argument("--synthetic-only", action="store_true", required=True)
    parser.add_argument("--user-id", type=UUID, required=True)
    parser.add_argument("--child-id", type=UUID, required=True)
    parser.add_argument("--purpose", choices=tuple(PURPOSE_NAMES), required=True)
    parser.add_argument("--expires-at", type=expiry)
    parser.add_argument("--include-speaker-consent", action="store_true")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv, namespace=ConsentArguments())
    configured = replace(settings or ProductSettings.from_environment(), allow_synthetic_data=True)
    try:
        output = args.output.resolve()
        output.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        descriptor = os.open(output, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        completed = False
        try:
            with os.fdopen(descriptor, "w", encoding="utf-8") as target:
                evidence = issue_synthetic_consent_permission(
                    configured,
                    str(args.user_id),
                    str(args.child_id),
                    args.purpose,
                    expires_at=args.expires_at,
                    include_speaker_consent=args.include_speaker_consent,
                    clock=clock,
                )
                target.write(evidence.model_dump_json(by_alias=True, indent=2) + "\n")
            completed = True
        finally:
            if not completed:
                output.unlink(missing_ok=True)
        print(f"虚构资料用途许可文件：{output}；核验有效期至{evidence.valid_until.isoformat()}")
        return 0
    except ProductError as error:
        print(f"签发未完成：{error.message}")
    except (OSError, ValueError):
        print("签发未完成：请检查账号、儿童、用途、时间及输出位置，已有文件不会覆盖。")
    return 2
