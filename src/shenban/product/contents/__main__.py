import argparse
import json
import sqlite3
import sys
from pathlib import Path
from uuid import UUID, uuid4

from pydantic import ValidationError

from shenban.product.contents.importer import LocalContentImport
from shenban.product.contents.package import ContentPackage, PublishApproval, Withdrawal
from shenban.product.database import ProductSettings
from shenban.product.errors import ProductError


def main() -> int:
    parser = argparse.ArgumentParser(description="受信本地内容目录导入与上下架")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("new-id", help="为一项新内容、版本、题页或资产生成标识")
    schema = commands.add_parser("schema", help="输出供内容方使用的字段定义")
    schema.add_argument("kind", choices=("package", "approval"))
    for name in ("import", "publish"):
        commands.add_parser(name).add_argument("file", type=Path)
    withdraw = commands.add_parser("withdraw")
    withdraw.add_argument("version", type=UUID)
    withdraw.add_argument("--by", type=UUID, required=True)
    withdraw.add_argument("--reason", required=True)
    args = parser.parse_args()
    if args.command == "new-id":
        print(uuid4())
        return 0
    if args.command == "schema":
        model = ContentPackage if args.kind == "package" else PublishApproval
        print(json.dumps(model.model_json_schema(by_alias=True), ensure_ascii=False, indent=2))
        return 0
    try:
        importer = LocalContentImport(ProductSettings.from_environment())
        if args.command == "import":
            result = importer.stage(args.file)
        elif args.command == "publish":
            result = importer.publish(args.file)
        else:
            result = importer.withdraw(Withdrawal(version_id=args.version, withdrawn_by=args.by, reason=args.reason))
        print(result.model_dump_json(by_alias=True))
        return 0
    except ProductError as error:
        print(f"{error.code} {error.message}", file=sys.stderr)
    except ValidationError as error:
        first = error.errors(include_input=False, include_context=False, include_url=False)[0]
        print("资料字段不符合契约", ".".join(str(part) for part in first["loc"]), first["msg"], file=sys.stderr)
    except (OSError, sqlite3.Error):
        print("无法读取或持久保存本次资料，请核对文件与数据库", file=sys.stderr)
    except ValueError as error:
        print(str(error), file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
