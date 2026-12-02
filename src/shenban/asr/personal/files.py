import os
import stat
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from fcntl import LOCK_EX, LOCK_NB, flock
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Literal

from shenban.asr.personal.contracts import PersonalAudio, PersonalRun
from shenban.records import Record


@dataclass(frozen=True)
class RunAudio:
    sample: PersonalAudio
    path: Path


@contextmanager
def open_run(path: Path) -> Iterator[Path]:
    directory = path.absolute()
    if directory.resolve(strict=True) != directory:
        raise ValueError("运行目录必须使用实际路径")
    descriptor = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        info = os.fstat(descriptor)
        if stat.S_IMODE(info.st_mode) != 0o700 or info.st_uid != os.geteuid():
            raise ValueError("运行目录必须为当前用户独占")
        flock(descriptor, LOCK_EX | LOCK_NB)
        if any(os.path.lexists(directory / name) for name in ("phase.json", "result.json", "adapter")):
            raise ValueError("运行目录已有执行产物")
        yield directory
    finally:
        os.close(descriptor)


def private_file(path: Path) -> Path:
    info = path.lstat()
    if (
        not stat.S_ISREG(info.st_mode)
        or stat.S_IMODE(info.st_mode) != 0o600
        or info.st_uid != os.geteuid()
        or info.st_nlink != 1
    ):
        raise ValueError("输入必须是当前用户独占的普通文件")
    return path


def read_request(directory: Path) -> tuple[PersonalRun, tuple[RunAudio, ...]]:
    request = PersonalRun.model_validate_json(private_file(directory / "request.json").read_bytes())
    if ".." in request.model.local_directory.parts or not request.model.local_directory.is_dir():
        raise ValueError("需要有效的本地模型目录")
    audio = directory / "audio"
    if not stat.S_ISDIR(audio.lstat().st_mode):
        raise ValueError("录音目录必须使用实际路径")
    return request, tuple(
        RunAudio(sample, private_file(audio / f"{sample.recording_id}.wav")) for sample in request.samples
    )


def publish(directory: Path, name: Literal["phase.json", "result.json"], record: Record) -> None:
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=directory, prefix=f".{name}-", delete=False) as stream:
        temporary = Path(stream.name)
        try:
            stream.write(record.model_dump_json() + "\n")
            stream.close()
            temporary.replace(directory / name)
        finally:
            temporary.unlink(missing_ok=True)
