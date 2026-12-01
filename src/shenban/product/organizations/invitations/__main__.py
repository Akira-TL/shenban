import argparse
import os
import sys
from pathlib import Path
from typing import NoReturn
from uuid import UUID

from shenban.product.database import ProductSettings
from shenban.product.errors import ProductError
from shenban.product.organizations.invitations.models import IssuedInvitationEvidence


class InvitationParser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        self.print_usage(sys.stderr)
        self.exit(2, "参数无效，请使用 --help 查看必填参数；账号和邀请标识须为 UUID。\n")


class Arguments(argparse.Namespace):
    synthetic_only: bool
    user_id: UUID
    invitation_id: UUID
    output: Path


def discard_reserved_output(target: Path, reserved: os.stat_result) -> None:
    try:
        current = target.lstat()
        if (current.st_dev, current.st_ino) != (reserved.st_dev, reserved.st_ino):
            print("输出路径已变化，未删除现有文件，请核对受控目录中的本次残留文件。", file=sys.stderr)
            return
        target.unlink()
    except FileNotFoundError:
        pass
    except OSError:
        print("本次私有输出文件未能清理，请在受控目录中核对并清理本次残留文件。", file=sys.stderr)


def write_evidence(
    settings: ProductSettings, args: Arguments, target: Path, descriptor: int
) -> IssuedInvitationEvidence:
    reserved: os.stat_result | None = None
    try:
        reserved = os.fstat(descriptor)
        with os.fdopen(descriptor, "w", encoding="utf-8", closefd=False) as stream:
            os.fchmod(descriptor, 0o600)
            from shenban.product.organizations.invitations.evidence import issue_synthetic_invitation_evidence

            issued = issue_synthetic_invitation_evidence(settings, str(args.user_id), str(args.invitation_id))
            stream.write(issued.model_dump_json(by_alias=True) + "\n")
            stream.flush()
            os.fsync(descriptor)
        return issued
    except BaseException:
        if reserved is not None:
            discard_reserved_output(target, reserved)
        raise
    finally:
        os.close(descriptor)


def main(argv: list[str] | None = None) -> int:
    parser = InvitationParser(description="仅为本机虚构收件人签发机构邀请核验证据", allow_abbrev=False)
    parser.add_argument("--synthetic-only", action="store_true", required=True, help="明确仅处理虚构资料")
    parser.add_argument("--user-id", type=UUID, required=True, help="已有本机测试收件账号标识")
    parser.add_argument("--invitation-id", type=UUID, required=True, help="已有待接受机构邀请标识")
    parser.add_argument("--output", type=Path, required=True, help="已有受控目录内尚不存在的私有输出文件")
    args = parser.parse_args(argv, namespace=Arguments())
    try:
        settings = ProductSettings.from_environment()
    except Exception:
        print("邀请证据签发未执行，请检查本机环境配置。", file=sys.stderr)
        return 2
    if not settings.allow_synthetic_data:
        print("邀请证据签发未执行：须已设置 SHENBAN_ALLOW_SYNTHETIC_DATA=1，仅允许虚构资料测试。", file=sys.stderr)
        return 2
    try:
        target = args.output.absolute()
        descriptor = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    except FileExistsError:
        print("输出文件已存在，不会覆盖；请使用新的私有输出路径。", file=sys.stderr)
        return 2
    except (OSError, ValueError):
        print("输出文件无法预留，请使用已有且可写的受控目录；邀请证据尚未签发。", file=sys.stderr)
        return 2
    try:
        issued = write_evidence(settings, args, target, descriptor)
        print(
            f"账号：{issued.user_id}；邀请：{issued.invitation_id}；"
            f"私有证据文件：{target}；到期：{issued.valid_until.isoformat()}"
        )
    except ProductError:
        print("邀请证据签发被拒绝，请检查本机账号、收件人及邀请有效状态。", file=sys.stderr)
    except KeyboardInterrupt:
        print("邀请证据签发已中断，结果未确认；请沿原邀请核对状态及本次输出文件。", file=sys.stderr)
        return 130
    except Exception:
        print("未能确认邀请证据签发结果，请检查本机运行环境，并沿原邀请核对状态及本次输出文件。", file=sys.stderr)
    else:
        return 0
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
