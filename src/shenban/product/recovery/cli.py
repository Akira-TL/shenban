import sqlite3
import sys

from shenban.product.database import ProductSettings
from shenban.product.errors import ProductError
from shenban.product.recovery.ledger import RecoveryError
from shenban.product.recovery.replay import replay


def main() -> int:
    if sys.argv[1:] != ["--staged"]:
        print("在隔离目录内准备私有恢复副本后，使用 --staged 执行删除重放。", file=sys.stderr)
        return 2
    try:
        count = replay(ProductSettings.from_environment())
    except RecoveryError as error:
        print(f"删除重放尚未完成。{error}", file=sys.stderr)
        return 1
    except (OSError, ProductError, sqlite3.Error, ValueError):
        print("无法核对恢复资料或清单，副本保持隔离。", file=sys.stderr)
        return 1
    print(f"已核对并完成 {count} 项删除重放。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
