import argparse
import sqlite3
import sys
from datetime import UTC, datetime
from typing import NoReturn
from uuid import UUID

from shenban.product.database import ProductSettings
from shenban.product.errors import ProductError


class OrganizationParser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        self.print_usage(sys.stderr)
        self.exit(2, "参数无效，请使用 --help 查看必填参数；标识须为 UUID，到期时间须带时区。\n")


class Arguments(argparse.Namespace):
    synthetic_only: bool
    administrator_id: UUID
    name: str
    expires_at: datetime
    operation_id: UUID


def expiry(value: str) -> datetime:
    try:
        result = datetime.fromisoformat(value)
        if result.tzinfo is None or result.utcoffset() is None:
            raise ValueError
        return result.astimezone(UTC)
    except (ValueError, OverflowError):
        raise argparse.ArgumentTypeError("请使用带时区的有效到期时间") from None


def main(argv: list[str] | None = None) -> int:
    parser = OrganizationParser(
        description="在可信本机入口创建虚构机构及初始管理员，仅用于虚构资料测试", allow_abbrev=False
    )
    parser.add_argument("--synthetic-only", action="store_true", required=True, help="明确仅处理虚构资料")
    parser.add_argument("--administrator-id", type=UUID, required=True, help="已有且有效的本机研究管理员账号标识")
    parser.add_argument("--name", required=True, help="虚构机构名称")
    parser.add_argument("--expires-at", type=expiry, required=True, help="带时区的 ISO 8601 到期时间")
    parser.add_argument("--operation-id", type=UUID, required=True, help="本次操作的稳定标识，重试须使用同一值")
    args = parser.parse_args(argv, namespace=Arguments())
    try:
        settings = ProductSettings.from_environment()
        if not settings.allow_synthetic_data:
            print("机构初始化未执行：须已设置 SHENBAN_ALLOW_SYNTHETIC_DATA=1，仅允许虚构资料测试。", file=sys.stderr)
            return 2
        from shenban.product.organizations.bootstrap import bootstrap_synthetic_organization

        result = bootstrap_synthetic_organization(
            settings,
            args.name,
            str(args.administrator_id),
            args.expires_at,
            args.operation_id,
        )
        print(result.model_dump_json(by_alias=True))
    except ProductError:
        print("机构初始化被拒绝，请检查管理员账号权限、有效期及原操作标识。", file=sys.stderr)
    except ValueError:
        print("机构初始化未完成，请检查机构名称、到期时间及操作标识；重试须沿用原操作标识。", file=sys.stderr)
    except (OSError, sqlite3.Error):
        print("未能确认机构初始化结果，请检查本机数据库配置；重试须沿用原操作标识。", file=sys.stderr)
    except Exception:
        print("未能确认机构初始化结果，请检查本机运行环境；重试须沿用原操作标识。", file=sys.stderr)
    else:
        return 0
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
