import argparse
import os
from pathlib import Path

from shenban.product.database import ProductSettings
from shenban.product.identity import issue_credential, provision_identity
from shenban.product.identity.models import Role


class Arguments(argparse.Namespace):
    name: str | None
    role: list[str]
    user_id: str | None
    credential_output: Path


def main() -> None:
    parser = argparse.ArgumentParser(description="在受控本机入口签发一次性身份凭证，不验证监护关系")
    parser.add_argument("--name")
    parser.add_argument("--user-id")
    parser.add_argument("--role", action="append", choices=tuple(role.value for role in Role), default=[])
    parser.add_argument("--credential-output", type=Path, required=True)
    args = parser.parse_args(namespace=Arguments())
    if args.user_id and (args.name or args.role):
        parser.error("重新签发仅接受用户标识，不改变原账号姓名或角色")
    if not args.user_id and (not args.name or not args.role):
        parser.error("创建账号需要显示名称和角色；已有账号请使用 --user-id")
    target = args.credential_output.resolve()
    target.parent.mkdir(parents=True, exist_ok=True)
    descriptor = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(descriptor, "w") as stream:
            settings = ProductSettings.from_environment()
            if args.user_id:
                issued = issue_credential(settings, args.user_id)
            elif args.name:
                issued = provision_identity(settings, args.name, tuple(Role(role) for role in args.role))
            else:
                raise ValueError("缺少账号显示名称")
            stream.write(issued.credential + "\n")
    except BaseException:
        target.unlink(missing_ok=True)
        raise
    print(f"账号：{issued.user_id}；一次性凭证文件：{target}；到期：{issued.expires_at.isoformat()}")


if __name__ == "__main__":
    main()
