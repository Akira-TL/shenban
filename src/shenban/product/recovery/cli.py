import sqlite3
import sys
from pathlib import Path

from shenban.product.database import ProductSettings
from shenban.product.errors import ProductError
from shenban.product.recovery.ledger import RecoveryError
from shenban.product.recovery.replay import replay
from shenban.product.recovery.snapshot import snapshot


def main() -> int:
    args = sys.argv[1:]
    if args != ["--staged"] and not (len(args) == 2 and args[0] == "--snapshot"):
        print("使用 --snapshot 目录创建隔离备份，或使用 --staged 在副本中重放删除。", file=sys.stderr)
        return 2
    settings = ProductSettings.from_environment()
    try:
        if args[0] == "--snapshot":
            snapshot(settings, Path(args[1]))
            print("已创建待重放的隔离备份。")
        else:
            count = replay(settings)
            print(f"已应用 {count} 项删除或授权变更清单记录。")
    except RecoveryError as error:
        print(f"操作尚未完成。{error}", file=sys.stderr)
        return 1
    except (OSError, ProductError, sqlite3.Error, ValueError):
        print("无法核对资料库、媒体文件或删除清单。", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
