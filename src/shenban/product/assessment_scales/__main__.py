import argparse
import json
import sqlite3
import sys
from pathlib import Path
from uuid import UUID

from pydantic import ValidationError

from shenban.product.assessment_scales.models import ScaleApproval, ScaleManifest, ScaleWithdrawal
from shenban.product.assessment_scales.publisher import LocalAssessmentScalePublisher
from shenban.product.database import ProductSettings
from shenban.product.errors import ProductError


def main() -> int:
    parser = argparse.ArgumentParser(description="从受信的本地独立审核文书导入量表。临床验证须另有目标人群的独立证据。")
    commands = parser.add_subparsers(dest="command", required=True)
    schema = commands.add_parser("schema", help="输出量表清单或审核文书的字段定义")
    schema.add_argument("kind", choices=("scale", "approval"))
    publish = commands.add_parser("publish", help="导入与独立审核文书一致的量表版本")
    publish.add_argument("scale", type=Path)
    publish.add_argument("approval", type=Path)
    withdraw = commands.add_parser("withdraw", help="按版本标识撤下量表")
    withdraw.add_argument("version", type=UUID)
    withdraw.add_argument("--by", type=UUID, required=True)
    withdraw.add_argument("--reason", required=True)
    evidence = commands.add_parser("evidence", help="读取保存的原审核文书")
    evidence.add_argument("version", type=UUID)
    args = parser.parse_args()

    if args.command == "schema":
        model = ScaleManifest if args.kind == "scale" else ScaleApproval
        print(json.dumps(model.model_json_schema(by_alias=True), ensure_ascii=False, indent=2))
        return 0

    try:
        publisher = LocalAssessmentScalePublisher(ProductSettings.from_environment())
        if args.command == "publish":
            snapshot = publisher.publish(args.scale, args.approval)
            print(snapshot.option().model_dump_json(by_alias=True))
        elif args.command == "withdraw":
            request = ScaleWithdrawal(scale_version_id=args.version, withdrawn_by=args.by, reason=args.reason)
            print(publisher.withdraw(request).model_dump_json(by_alias=True))
        else:
            sys.stdout.buffer.write(publisher.approval_document(args.version))
        return 0
    except ProductError as error:
        print(f"{error.code} {error.message}", file=sys.stderr)
    except ValidationError as error:
        first = error.errors(include_input=False, include_context=False, include_url=False)[0]
        print("资料字段不符合契约", ".".join(str(part) for part in first["loc"]), first["msg"], file=sys.stderr)
    except (OSError, sqlite3.Error):
        print("无法读取或持久保存量表资料，请核对文件与数据库", file=sys.stderr)
    except ValueError as error:
        print(str(error), file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
