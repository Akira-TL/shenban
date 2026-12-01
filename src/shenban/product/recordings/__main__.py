import argparse
import sys
from datetime import datetime
from pathlib import Path
from uuid import UUID

from pydantic import ValidationError

from shenban.product.children.models import ConsentPurpose
from shenban.product.database import ProductSettings
from shenban.product.errors import ApiModel, ProductError
from shenban.product.recordings.models import SyntheticRecordingInput
from shenban.product.recordings.stage import stage_synthetic_recording


class Arguments(argparse.Namespace):
    database: Path
    allow_synthetic_data: bool
    input_path: Path
    child_id: UUID
    actor_id: UUID
    purpose: ConsentPurpose
    retention_until: datetime
    operation_id: UUID


class CliFailure(ApiModel):
    code: str
    message: str


def main() -> int:
    parser = argparse.ArgumentParser(description="登记私有的明确合成测试WAV，不接收真人录音")
    parser.add_argument("--database", type=Path, required=True)
    parser.add_argument("--allow-synthetic-data", action="store_true", required=True)
    parser.add_argument("--input-path", type=Path, required=True)
    parser.add_argument("--child-id", type=UUID, required=True)
    parser.add_argument("--actor-id", type=UUID, required=True)
    parser.add_argument("--operation-id", type=UUID, required=True)
    parser.add_argument("--retention-until", type=datetime.fromisoformat, required=True)
    parser.add_argument(
        "--purpose",
        required=True,
        choices=("service", "recognition_adaptation", "voice_synthesis", "model_improvement"),
    )
    arguments = parser.parse_args(namespace=Arguments())
    try:
        settings = ProductSettings(
            database_path=arguments.database, allow_synthetic_data=arguments.allow_synthetic_data
        )
        request = SyntheticRecordingInput(
            input_path=arguments.input_path,
            child_id=arguments.child_id,
            actor_id=arguments.actor_id,
            purpose=arguments.purpose,
            retention_until=arguments.retention_until,
            operation_id=arguments.operation_id,
        )
        recording = stage_synthetic_recording(settings, request)
        print(recording.model_dump_json(by_alias=True))
        return 0
    except ProductError as error:
        failure = CliFailure(code=error.code, message=error.message)
    except (ValueError, ValidationError, OSError):
        failure = CliFailure(code="VALIDATION_FAILED", message="请核对合成测试录音参数及私有存储条件")
    print(failure.model_dump_json(by_alias=True), file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
