import argparse
import os
import sqlite3
import sys
import tarfile
from pathlib import Path
from uuid import UUID

from shenban.product.errors import ProductError
from shenban.product.operations_recovery.backup import backup, restore
from shenban.product.operations_recovery.config import (
    Capacity,
    OperationsError,
    OperationsModel,
    load_configuration,
    private_file,
)
from shenban.product.operations_recovery.ledger import RestoreCheckpoint
from shenban.product.operations_recovery.supervisor import child_start, start, status, stop
from shenban.product.recovery.ledger import RecoveryError


class Arguments(argparse.Namespace):
    command: str
    action: str
    config: Path
    checkpoint: Path
    backup_id: UUID
    target: str
    launch_id: UUID
    gate_fd: int


class ApprovedProfile(OperationsModel):
    deployment_approval: str
    environment: str
    release: str
    platform: str
    region: str
    targets: Capacity


def arguments() -> Arguments:
    parser = argparse.ArgumentParser(description="声伴部署、加密备份与隔离恢复")
    commands = parser.add_subparsers(dest="command", required=True)
    service = commands.add_parser("service")
    service.add_argument("action", choices=("profile", "start", "status", "stop"))
    service.add_argument("--config", required=True, type=Path)
    snapshot = commands.add_parser("backup")
    snapshot.add_argument("--config", required=True, type=Path)
    recovery = commands.add_parser("restore")
    recovery.add_argument("--config", required=True, type=Path)
    recovery.add_argument("--checkpoint", required=True, type=Path)
    recovery.add_argument("--backup-id", required=True, type=UUID)
    recovery.add_argument("--target", required=True)
    child = commands.add_parser("_serve", help=argparse.SUPPRESS)
    child.add_argument("config", type=Path)
    child.add_argument("launch_id", type=UUID)
    child.add_argument("gate_fd", type=int)
    return parser.parse_args(namespace=Arguments())


def main() -> int:
    options = arguments()
    os.umask(0o077)
    try:
        config = load_configuration(options.config)
        match options.command:
            case "_serve":
                child_start(config, options.config, options.launch_id, options.gate_fd)
                return 0
            case "backup":
                result: OperationsModel = backup(config)
            case "restore":
                checkpoint = RestoreCheckpoint.model_validate_json(
                    private_file(options.checkpoint).read_bytes(), strict=True
                )
                result = restore(config, options.backup_id, options.target, checkpoint)
            case "service":
                match options.action:
                    case "start":
                        result = start(config, options.config)
                    case "status":
                        result = status(config)
                    case "stop":
                        stopped = stop(config)
                        print(stopped.model_dump_json(by_alias=True))
                        return 0 if stopped.status == "stopped" else 1
                    case "profile":
                        config.require_approved()
                        result = ApprovedProfile(
                            deployment_approval=config.deployment_approval.reference,
                            environment=config.service.environment,
                            release=config.service.release,
                            platform=config.service.platform,
                            region=config.service.region,
                            targets=config.capacity,
                        )
                    case _:
                        return 2
            case _:
                return 2
        print(result.model_dump_json(by_alias=True))
        return 0
    except (OperationsError, RecoveryError) as error:
        print(f"运维操作未完成。{error}", file=sys.stderr)
        return 1
    except (OSError, ProductError, sqlite3.Error, tarfile.TarError, ValueError):
        print("运维操作未完成。请核对批准配置、进程、私有路径及资源状态。", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
