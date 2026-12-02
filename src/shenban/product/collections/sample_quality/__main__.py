import argparse
import json
import sqlite3
import sys
from pathlib import Path
from uuid import UUID

from pydantic import ValidationError

from shenban.product.collections.sample_quality.models import (
    QualityPolicy,
    QualityPolicyApproval,
    QualityPolicyWithdrawal,
)
from shenban.product.collections.sample_quality.policy import QualityPolicyStore
from shenban.product.database import ProductSettings
from shenban.product.errors import ProductError


def main() -> int:
    parser = argparse.ArgumentParser(description="受信本地录音质量政策登记、撤回及审核原件读取")
    commands = parser.add_subparsers(dest="command", required=True)
    schema = commands.add_parser("schema", help="输出质量政策或审核文书的字段定义")
    schema.add_argument("kind", choices=("policy", "approval"))
    publish = commands.add_parser("publish", help="登记受信操作者已核对审核人及审核原件的政策版本")
    publish.add_argument("policy", type=Path)
    publish.add_argument("approval", type=Path)
    withdraw = commands.add_parser("withdraw", help="撤回已登记的质量政策版本")
    withdraw.add_argument("policy_ref", type=UUID)
    withdraw.add_argument("version")
    withdraw.add_argument("--by", type=UUID, required=True)
    withdraw.add_argument("--reason", required=True)
    evidence = commands.add_parser("evidence", help="向标准输出写入已保存的原审核文书")
    evidence.add_argument("policy_ref", type=UUID)
    evidence.add_argument("version")
    args = parser.parse_args()
    if args.command == "schema":
        model = QualityPolicy if args.kind == "policy" else QualityPolicyApproval
        print(json.dumps(model.model_json_schema(by_alias=True), ensure_ascii=False, indent=2))
        return 0

    try:
        store = QualityPolicyStore(ProductSettings.from_environment())
        if args.command == "evidence":
            sys.stdout.buffer.write(store.approval_document(args.policy_ref, args.version))
            return 0
        if args.command == "publish":
            print(store.publish(args.policy, args.approval).model_dump_json(by_alias=True))
        else:
            request = QualityPolicyWithdrawal(
                policy_ref=args.policy_ref, version=args.version, withdrawn_by=args.by, reason=args.reason
            )
            print(store.withdraw(request).model_dump_json(by_alias=True))
        return 0
    except ProductError as error:
        print(f"{error.code} {error.message}", file=sys.stderr)
    except ValidationError as error:
        first = error.errors(include_input=False, include_context=False, include_url=False)[0]
        print("资料字段不符合契约", ".".join(str(part) for part in first["loc"]), first["msg"], file=sys.stderr)
    except (OSError, sqlite3.Error):
        print("无法读取或保存录音质量审核资料，请核对文件和数据库", file=sys.stderr)
    except ValueError as error:
        print(str(error), file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
