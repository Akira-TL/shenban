import argparse
import json
import sys
from pathlib import Path

from pydantic import ValidationError

from shenban.product.database import ProductSettings
from shenban.product.report_authority.models import ReportApprovals
from shenban.product.report_authority.policy import load_approvals


def main() -> int:
    parser = argparse.ArgumentParser(description="检查报告复核与签发的外部审批材料")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("schema", help="输出审批材料字段定义")
    validate = commands.add_parser("validate", help="检查审批材料结构及文件权限")
    validate.add_argument("file", type=Path, nargs="?", help="默认使用 SHENBAN_REPORT_APPROVALS_PATH")
    args = parser.parse_args()
    if args.command == "schema":
        print(json.dumps(ReportApprovals.model_json_schema(), ensure_ascii=False, indent=2))
        return 0

    path = args.file or ProductSettings.from_environment().report_approvals_path
    try:
        load_approvals(path)
    except ValidationError as error:
        first = error.errors(include_input=False, include_context=False, include_url=False)[0]
        print("审批材料字段不符合契约", ".".join(map(str, first["loc"])), first["msg"], file=sys.stderr)
    except OSError:
        print("无法读取审批材料，请检查所选路径及文件权限", file=sys.stderr)
    except ValueError as error:
        print(str(error), file=sys.stderr)
    else:
        print("审批材料结构及文件权限校验通过")
        return 0
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
