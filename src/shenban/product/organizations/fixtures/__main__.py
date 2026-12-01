import argparse
import sys
from pathlib import Path
from uuid import UUID

from pydantic import ValidationError

from shenban.product.database import ProductSettings
from shenban.product.errors import ApiModel, ProductError
from shenban.product.organizations.fixtures.models import DataAction, ReadAction, SyntheticMemberPolicyRequest
from shenban.product.organizations.fixtures.service import install_synthetic_member_policy


class Arguments(argparse.Namespace):
    database: Path
    allow_synthetic_data: bool
    actor_id: UUID
    org_id: UUID
    operation_id: UUID
    expected_revision: int
    therapist_action: list[DataAction]
    teacher_action: list[ReadAction]
    collaborator_action: list[ReadAction]


class CliFailure(ApiModel):
    code: str
    message: str


def main() -> int:
    parser = argparse.ArgumentParser(description="仅为指定合成机构显式安装临时角色分配政策")
    parser.add_argument("--database", type=Path, required=True)
    parser.add_argument("--allow-synthetic-data", action="store_true", required=True)
    parser.add_argument("--actor-id", type=UUID, required=True)
    parser.add_argument("--org-id", type=UUID, required=True)
    parser.add_argument("--operation-id", type=UUID, required=True)
    parser.add_argument("--expected-revision", type=int, required=True)
    parser.add_argument(
        "--therapist-action",
        action="append",
        default=[],
        choices=("report.read", "plan.read", "plan.write", "progress.read", "audio.read"),
    )
    for role in ("teacher", "collaborator"):
        parser.add_argument(
            f"--{role}-action",
            action="append",
            default=[],
            choices=("report.read", "plan.read", "progress.read"),
        )
    arguments = parser.parse_args(namespace=Arguments())
    try:
        request = SyntheticMemberPolicyRequest(
            actor_id=arguments.actor_id,
            org_id=arguments.org_id,
            operation_id=arguments.operation_id,
            expected_revision=arguments.expected_revision,
            enabled=arguments.allow_synthetic_data,
            therapist_actions=tuple(arguments.therapist_action),
            teacher_actions=tuple(arguments.teacher_action),
            collaborator_actions=tuple(arguments.collaborator_action),
        )
        settings = ProductSettings(
            database_path=arguments.database,
            allow_synthetic_data=arguments.allow_synthetic_data,
        )
        result = install_synthetic_member_policy(settings, request)
        print(result.installation.model_dump_json(by_alias=True))
        return 0
    except ProductError as error:
        failure = CliFailure(code=error.code, message=error.message)
    except (ValidationError, ValueError, OSError):
        failure = CliFailure(code="VALIDATION_FAILED", message="请核对本机合成机构政策参数及存储位置")
    print(failure.model_dump_json(by_alias=True), file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
