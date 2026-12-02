import argparse
import json
import sqlite3
import sys
from pathlib import Path
from uuid import UUID

from pydantic import ValidationError

from shenban.product.collections.plans.models import CollectionPlanApproval, CollectionPlanManifest, PlanWithdrawal
from shenban.product.collections.plans.publisher import LocalCollectionPlanPublisher
from shenban.product.database import ProductSettings
from shenban.product.errors import ProductError


def main() -> int:
    parser = argparse.ArgumentParser(description="受信本地采集计划发布、下架和审核文书读取")
    commands = parser.add_subparsers(dest="command", required=True)
    schema = commands.add_parser("schema", help="输出计划清单或审核文书的字段定义")
    schema.add_argument("kind", choices=("plan", "approval"))
    publish = commands.add_parser("publish", help="发布与独立审核文书一致的计划版本")
    publish.add_argument("plan", type=Path)
    publish.add_argument("approval", type=Path)
    withdraw = commands.add_parser("withdraw", help="按计划版本标识下架")
    withdraw.add_argument("version", type=UUID)
    withdraw.add_argument("--by", type=UUID, required=True)
    withdraw.add_argument("--reason", required=True)
    evidence = commands.add_parser("evidence", help="向标准输出写入已保存的独立审核文书")
    evidence.add_argument("version", type=UUID)
    args = parser.parse_args()
    if args.command == "schema":
        model = CollectionPlanManifest if args.kind == "plan" else CollectionPlanApproval
        print(json.dumps(model.model_json_schema(by_alias=True), ensure_ascii=False, indent=2))
        return 0

    try:
        publisher = LocalCollectionPlanPublisher(ProductSettings.from_environment())
        if args.command == "evidence":
            sys.stdout.buffer.write(publisher.approval_document(args.version))
            return 0
        if args.command == "publish":
            print(publisher.publish(args.plan, args.approval).model_dump_json(by_alias=True))
        else:
            receipt = publisher.withdraw(
                PlanWithdrawal(collection_plan_version_id=args.version, withdrawn_by=args.by, reason=args.reason)
            )
            print(receipt.model_dump_json(by_alias=True))
        return 0
    except ProductError as error:
        print(f"{error.code} {error.message}", file=sys.stderr)
    except ValidationError as error:
        first = error.errors(include_input=False, include_context=False, include_url=False)[0]
        print("资料字段不符合契约", ".".join(str(part) for part in first["loc"]), first["msg"], file=sys.stderr)
    except (OSError, sqlite3.Error):
        print("无法读取或持久保存资料，请核对文件与数据库", file=sys.stderr)
    except ValueError as error:
        print(str(error), file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
