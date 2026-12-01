import re
from dataclasses import dataclass

from shenban.product.errors import ProductError


@dataclass(frozen=True)
class ByteRange:
    start: int
    end: int
    partial: bool

    @property
    def length(self) -> int:
        return self.end - self.start + 1


class InvalidRange(ProductError):
    def __init__(self, size: int) -> None:
        super().__init__(416, "RANGE_NOT_SATISFIABLE", "仅支持文件内的单个bytes范围")
        self.size = size


def byte_range(value: str | None, size: int) -> ByteRange:
    if value is None:
        return ByteRange(0, size - 1, False)
    match = re.fullmatch(r"bytes=([0-9]{0,20})-([0-9]{0,20})", value)
    if match is None or (not match[1] and not match[2]):
        raise InvalidRange(size)
    if match[1]:
        start = int(match[1])
        end = min(int(match[2]), size - 1) if match[2] else size - 1
    else:
        suffix = int(match[2])
        if suffix == 0:
            raise InvalidRange(size)
        start, end = max(0, size - suffix), size - 1
    if start >= size or start > end:
        raise InvalidRange(size)
    return ByteRange(start, end, True)
