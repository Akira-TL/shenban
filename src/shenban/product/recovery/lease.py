import fcntl
import os
import stat
from collections.abc import Iterator
from contextlib import contextmanager

from shenban.product.database import ProductSettings
from shenban.product.recovery.ledger import RecoveryError


@contextmanager
def store_lease(settings: ProductSettings, *, offline: bool = False) -> Iterator[None]:
    database = settings.database_path
    descriptor = os.open(database.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        if offline:
            directory = os.fstat(descriptor)
            source = database.lstat()
            if (
                directory.st_uid != os.geteuid()
                or stat.S_IMODE(directory.st_mode) != 0o700
                or not stat.S_ISREG(source.st_mode)
                or source.st_uid != os.geteuid()
                or stat.S_IMODE(source.st_mode) != 0o600
                or source.st_nlink != 1
            ):
                raise RecoveryError("请将待恢复的资料库放在运行账号独占的私有目录")
        try:
            lock = fcntl.LOCK_EX if offline else fcntl.LOCK_SH
            fcntl.flock(descriptor, lock | fcntl.LOCK_NB)
        except BlockingIOError:
            raise RecoveryError("资料目录正在运行服务或恢复作业") from None
        yield
    finally:
        os.close(descriptor)
