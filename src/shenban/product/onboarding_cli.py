import argparse
import os
import sqlite3
from pathlib import Path
from uuid import UUID

from pydantic import ValidationError

from shenban.product.children.models import ChildProfile
from shenban.product.children.onboarding.fixtures import issue_synthetic_permission
from shenban.product.database import ProductSettings
from shenban.product.errors import ProductError


class Arguments(argparse.Namespace):
    user_id: UUID
    profile_json: Path
    permission_output: Path


def main() -> None:
    parser = argparse.ArgumentParser(description="为已有本机测试账号和准确虚构资料签发合成建档许可，不验证真实监护关系")
    parser.add_argument("--user-id", type=UUID, required=True)
    parser.add_argument("--profile-json", type=Path, required=True)
    parser.add_argument("--permission-output", type=Path, required=True)
    args = parser.parse_args(namespace=Arguments())
    settings = ProductSettings.from_environment()
    if not settings.allow_synthetic_data:
        parser.error("必须显式设置 SHENBAN_ALLOW_SYNTHETIC_DATA=1，仅允许虚构资料测试")
    try:
        profile = ChildProfile.model_validate_json(args.profile_json.read_bytes(), strict=True)
    except ValidationError:
        parser.error("虚构资料文件格式或字段无效，请按 ChildProfile 填写，不接收额外字段")
    except OSError:
        parser.error("无法读取虚构资料文件")
    target = args.permission_output.absolute()
    try:
        descriptor = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        try:
            with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
                os.fchmod(stream.fileno(), 0o600)
                issued = issue_synthetic_permission(settings, str(args.user_id), profile)
                stream.write(issued.verification_ref + "\n")
                stream.flush()
                os.fsync(stream.fileno())
        except BaseException:
            target.unlink(missing_ok=True)
            raise
    except FileExistsError:
        parser.error("许可文件已存在，不会覆盖；请使用新的输出路径")
    except OSError:
        parser.error("许可文件无法写入，请使用已有且可写的受控目录")
    except sqlite3.Error:
        parser.error("本机许可存储不可用，请检查数据库配置")
    except (ProductError, ValueError):
        parser.error("签发被拒绝，请检查已有账号权限和虚构资料规则")
    print(f"合成资料测试许可已签发；账号：{args.user_id}；许可文件：{target}；到期：{issued.expires_at.isoformat()}")


if __name__ == "__main__":
    main()
