import os
import stat
from dataclasses import dataclass
from pathlib import Path
from uuid import UUID

from shenban.product.database import ProductSettings
from shenban.product.errors import ProductError
from shenban.product.recordings.models import RecordingRecord


def inaccessible() -> ProductError:
    return ProductError(404, "RESOURCE_NOT_FOUND", "录音文件不存在或当前不可读取")


def private_directory(path: Path, *, create: bool = False) -> int:
    path = path.absolute()
    if ".." in path.parts:
        raise inaccessible()
    descriptor = os.open("/", os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
    try:
        for index, part in enumerate(path.parts[1:], 1):
            if create and index == len(path.parts) - 1:
                try:
                    os.mkdir(part, 0o700, dir_fd=descriptor)
                except FileExistsError:
                    pass
            following = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=descriptor)
            os.close(descriptor)
            descriptor = following
        info = os.fstat(descriptor)
        if stat.S_IMODE(info.st_mode) != 0o700 or info.st_uid != os.geteuid():
            raise inaccessible()
        return descriptor
    except BaseException:
        os.close(descriptor)
        raise


def storage_root(settings: ProductSettings) -> Path:
    return settings.database_path.absolute().parent / "recording-media"


@dataclass
class PrivateAudio:
    directory: int
    descriptor: int
    name: str

    def validate(self, record: RecordingRecord | None = None) -> os.stat_result:
        info, directory = os.fstat(self.descriptor), os.fstat(self.directory)
        entry = os.stat(self.name, dir_fd=self.directory, follow_symlinks=False)
        if (
            not stat.S_ISREG(info.st_mode)
            or stat.S_IMODE(info.st_mode) != 0o600
            or info.st_uid != os.geteuid()
            or info.st_nlink != 1
            or stat.S_IMODE(directory.st_mode) != 0o700
            or not stat.S_ISREG(entry.st_mode)
            or (entry.st_dev, entry.st_ino) != (info.st_dev, info.st_ino)
        ):
            raise inaccessible()
        if record is not None and (
            (info.st_dev, info.st_ino, info.st_mtime_ns) != (record.device, record.inode, record.modified_ns)
            or info.st_size != record.view.byte_size
        ):
            raise inaccessible()
        return info

    def discard(self) -> None:
        try:
            entry, owned = os.stat(self.name, dir_fd=self.directory, follow_symlinks=False), os.fstat(self.descriptor)
            if (entry.st_dev, entry.st_ino) == (owned.st_dev, owned.st_ino):
                os.unlink(self.name, dir_fd=self.directory)
        except FileNotFoundError:
            pass

    def close(self) -> None:
        descriptor, self.descriptor = self.descriptor, -1
        directory, self.directory = self.directory, -1
        if descriptor >= 0:
            os.close(descriptor)
        if directory >= 0:
            os.close(directory)


def open_audio(path: Path, *, create: bool = False, create_directory: bool = False) -> PrivateAudio:
    directory = private_directory(path.parent, create=create_directory)
    try:
        flags = os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK
        flags |= (os.O_RDWR | os.O_CREAT | os.O_EXCL) if create else os.O_RDONLY
        descriptor = os.open(path.name, flags, 0o600, dir_fd=directory)
    except BaseException:
        os.close(directory)
        raise
    audio = PrivateAudio(directory, descriptor, path.name)
    try:
        audio.validate()
        return audio
    except BaseException:
        try:
            if create:
                audio.discard()
        finally:
            audio.close()
        raise


def open_recording(settings: ProductSettings, record: RecordingRecord) -> PrivateAudio:
    try:
        name = str(UUID(record.view.recording_id)) + ".wav"
        audio = open_audio(storage_root(settings) / name)
        try:
            audio.validate(record)
            return audio
        except BaseException:
            audio.close()
            raise
    except (OSError, ValueError):
        raise inaccessible() from None
