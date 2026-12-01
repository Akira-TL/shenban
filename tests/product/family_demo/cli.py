import argparse
import errno
import os
import sqlite3
import subprocess
import sys
from typing import Literal, NoReturn
from uuid import UUID

from shenban.product.errors import ProductError
from tests.product.family_demo.workspace import Instance, prepare


class Parser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        self.exit(2, "参数无效。请使用 --help 查看命令，凭证与证明均由私有文件交付。\n")


class Options(argparse.Namespace):
    command: str
    run: str
    port: int
    gateway_port: int
    role: Literal["owner", "recipient"]
    invitation_id: UUID
    user_id: UUID


def parse() -> Options:
    parser = Parser(description="06号本机合成家庭邀请演示", allow_abbrev=False)
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("prepare", "credential", "proof", "start", "stop"):
        command = commands.add_parser(name, allow_abbrev=False)
        command.add_argument("--run", default="local", help="outputs/family-demo 下的实例名")
        if name in ("prepare", "proof"):
            command.add_argument("--synthetic-only", required=True, action="store_true", help="确认仅处理合成资料")
        if name == "prepare":
            command.add_argument("--port", type=int, default=18765)
            command.add_argument("--gateway-port", type=int, default=18766)
        if name == "credential":
            command.add_argument("role", choices=("owner", "recipient"))
        if name == "proof":
            command.add_argument("--user-id", type=UUID, required=True, help="本实例收件账号标识")
            command.add_argument("--invitation-id", type=UUID, required=True, help="已实际创建的待接受邀请标识")
    return parser.parse_args(namespace=Options())


def main() -> int:
    os.umask(0o077)
    args = parse()
    try:
        if args.command == "prepare":
            instance = prepare(args.run, args.port, args.gateway_port)
            print(f"合成家庭及两个账号已就绪。账号标识和政策见 {instance.directory / 'manifest.json'}")
            return 0
        instance = Instance.load(args.run)
        if args.command == "credential":
            print(f"单次合成登录凭证已写入 {instance.credential(args.role)}")
        elif args.command == "proof":
            from tests.product.family_demo.authority import issue_proof

            print(f"本次合成接受证明已写入 {issue_proof(instance, args.invitation_id, args.user_id)}")
        elif args.command == "start":
            from tests.product.family_demo.server import start

            start(instance)
        else:
            from tests.product.family_demo.server import stop

            stop(instance)
    except FileExistsError:
        print("实例已存在。可启动已有实例，或指定新的实例名。", file=sys.stderr)
        return 2
    except BlockingIOError:
        print("同名实例已在运行。可从原页面继续，或用 stop.sh 停止该实例。", file=sys.stderr)
        return 2
    except ProductError as error:
        print(f"本次合成操作被拒绝（{error.status}）。请核对收件账号、邀请、政策及有效期。", file=sys.stderr)
        return 2
    except OSError as error:
        if error.errno == errno.EADDRINUSE:
            print("本实例端口已被占用。可另建实例并指定两个空闲端口。", file=sys.stderr)
        else:
            print(f"无法访问实例文件、依赖或本机套接字（{type(error).__name__}）。", file=sys.stderr)
        return 2
    except (ValueError, sqlite3.Error, subprocess.SubprocessError) as error:
        print(f"操作未完成（{type(error).__name__}）。请核对实例、端口、权限及本次合成邀请。", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
