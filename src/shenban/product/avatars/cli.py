import argparse
import sqlite3

from shenban.product.avatars.store import AvatarStore
from shenban.product.database import ProductSettings
from shenban.product.errors import ProductError


def main() -> int:
    parser = argparse.ArgumentParser(description="清理声伴过期、未使用及已不被儿童档案引用的头像派生资源")
    parser.parse_args()
    try:
        store = AvatarStore(ProductSettings.from_environment())
    except (OSError, sqlite3.Error, ProductError):
        parser.exit(1, "头像资源清理失败，请检查本机存储权限及数据库状态。\n")
    print(f"头像资源清理完成，共清理{store.cleaned_on_startup}项派生资源及关联记录。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
