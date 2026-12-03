import argparse
import sqlite3
import subprocess
import sys
import wave
from pathlib import Path

from pydantic import TypeAdapter, ValidationError

from shenban.product.contents.package import ImportReceipt
from shenban.product.demo_content.assembly import assemble_demo
from shenban.product.demo_content.publish import publish_demo
from shenban.product.errors import ProductError
from shenban.product.recovery.ledger import RecoveryError


class Arguments(argparse.Namespace):
    command: str
    output: Path
    version: int
    days: int
    bundle: Path
    database: Path


def main() -> int:
    parser = argparse.ArgumentParser(description="装配原创演示内容与合成媒体，或发布到显式选择的演示资料库")
    commands = parser.add_subparsers(dest="command", required=True)
    build = commands.add_parser("build")
    build.add_argument("--output", type=Path, required=True)
    build.add_argument("--version", type=int, default=1)
    build.add_argument("--days", type=int, default=7)
    release = commands.add_parser("publish")
    release.add_argument("--bundle", type=Path, required=True)
    release.add_argument("--database", type=Path, required=True)
    args = parser.parse_args(namespace=Arguments())
    try:
        project = Path.cwd()
        if args.command == "build":
            index = assemble_demo(project, args.output, args.version, args.days)
            print(index.model_dump_json(by_alias=True, indent=2))
        else:
            published = publish_demo(project, args.bundle, args.database)
            print(TypeAdapter(tuple[ImportReceipt, ...]).dump_json(published, by_alias=True, indent=2).decode())
        return 0
    except ProductError as error:
        print(f"{error.code} {error.message}", file=sys.stderr)
    except ValidationError as error:
        field = error.errors(include_input=False, include_context=False, include_url=False)[0]
        print("目录字段无法核对", ".".join(map(str, field["loc"])), field["msg"], file=sys.stderr)
    except (ValueError, RecoveryError, FileNotFoundError, wave.Error) as error:
        print(str(error), file=sys.stderr)
    except (OSError, sqlite3.Error, subprocess.SubprocessError):
        print("演示操作未完成，请核对本机语音工具、素材目录和目标资料库。", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
