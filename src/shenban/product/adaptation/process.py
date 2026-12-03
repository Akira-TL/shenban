import fcntl
import os
import shutil
import signal
import sqlite3
import stat
import subprocess
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from threading import Event
from uuid import UUID

from pydantic import BaseModel

from shenban.asr.metrics import normalize_text
from shenban.asr.personal.contracts import PersonalPhase, PersonalResult
from shenban.product.adaptation.models import FrozenJobInput
from shenban.product.adaptation.policy import PERSONAL_RUNNER, REPOSITORY
from shenban.product.database import ProductSettings
from shenban.product.errors import ProductError
from shenban.product.recordings.files import open_recording, private_directory
from shenban.product.recordings.repository import load_recording


class AdapterConfig(BaseModel):
    base_model_name_or_path: str
    revision: str
    peft_type: str
    r: int


def storage_root(settings: ProductSettings) -> Path:
    database = settings.database_path.absolute()
    return database.with_name(database.name + ".adaptations")


@contextmanager
def run_lock(target: Path, *, shared: bool = False) -> Iterator[int | None]:
    descriptor = private_directory(target)
    try:
        try:
            fcntl.flock(descriptor, (fcntl.LOCK_SH if shared else fcntl.LOCK_EX) | fcntl.LOCK_NB)
        except BlockingIOError:
            yield None
        else:
            yield descriptor
    finally:
        os.close(descriptor)


def purge_run(target: Path) -> bool:
    try:
        with run_lock(target) as descriptor:
            if descriptor is None:
                return False
            parent = private_directory(target.parent)
            try:
                opened = os.fstat(descriptor)
                current = os.stat(target.name, dir_fd=parent, follow_symlinks=False)
                if (opened.st_dev, opened.st_ino) != (current.st_dev, current.st_ino):
                    raise OSError("适配目录身份已变化")
                shutil.rmtree(target.name, dir_fd=parent)
                os.fsync(parent)
            finally:
                os.close(parent)
    except FileNotFoundError:
        if os.path.lexists(target):
            raise
    return True


@contextmanager
def worker_lock(settings: ProductSettings, stop: Event) -> Iterator[Path | None]:
    root = storage_root(settings)
    directory = private_directory(root, create=True)
    try:
        lock = os.open("worker.lock", os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600, dir_fd=directory)
        try:
            info = os.fstat(lock)
            if not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) != 0o600:
                raise OSError("适配工作锁无法核对")
            while not stop.is_set():
                try:
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    stop.wait(0.5)
                else:
                    yield root
                    return
            yield None
        finally:
            os.close(lock)
    finally:
        os.close(directory)


def run_directory(root: Path, job: UUID, claim: str) -> Path:
    return root / f"run-{job}-{UUID(claim)}"


def private_write(path: Path, payload: bytes) -> None:
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
    with os.fdopen(fd, "wb") as file:
        file.write(payload)


def prepare(connection: sqlite3.Connection, settings: ProductSettings, target: Path, frozen: FrozenJobInput) -> None:
    target.mkdir(mode=0o700)
    audio = target / "audio"
    audio.mkdir(mode=0o700)
    for sample in frozen.samples:
        record = load_recording(connection, str(sample.audio.recording_id))
        if (record.view.revision, record.view.sha256) != (sample.recording_revision, sample.recording_digest):
            raise OSError("录音登记与冻结输入不一致")
        source = open_recording(settings, record)
        try:
            payload = os.pread(source.descriptor, record.view.byte_size, 0)
            source.validate(record)
        finally:
            source.close()
        if len(payload) != record.view.byte_size:
            raise OSError("无法完整读取录音")
        private_write(audio / f"{sample.audio.recording_id}.wav", payload)
    private_write(target / "request.json", frozen.run().model_dump_json().encode())


def launch(target: Path, job: UUID) -> subprocess.Popen[bytes]:
    logs = REPOSITORY / "logs"
    logs.mkdir(exist_ok=True)
    logfile = logs / f"personal-adaptation-{job}.log"
    fd = os.open(logfile, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
    with os.fdopen(fd, "wb") as output:
        return subprocess.Popen(
            ("bash", str(PERSONAL_RUNNER), str(target), "--guard-parent"),
            cwd=REPOSITORY,
            stdin=subprocess.PIPE,
            stdout=output,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )


def terminate(process: subprocess.Popen[bytes]) -> None:
    if process.stdin is not None:
        process.stdin.close()
    if process.poll() is not None:
        return
    for interrupt in (signal.SIGTERM, signal.SIGKILL):
        try:
            os.killpg(process.pid, interrupt)
        except ProcessLookupError:
            pass
        try:
            process.wait(timeout=3)
            return
        except subprocess.TimeoutExpired:
            continue
    raise OSError("无法取得适配进程的停止回执")


def confirm_stop(child: subprocess.Popen[bytes], target: Path, stop: Event) -> bool:
    terminated = False
    while True:
        try:
            if not terminated:
                terminate(child)
                terminated = True
            with run_lock(target) as descriptor:
                if descriptor is not None:
                    return True
        except FileNotFoundError:
            if terminated and not os.path.lexists(target):
                return True
        except (OSError, ProductError):
            pass
        if stop.wait(0.5):
            return False


def read_output(path: Path, *, limit: int = 128 * 1024) -> bytes:
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as file:
        info = os.fstat(file.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid():
            raise OSError("适配输出无法核对")
        payload = file.read(limit + 1)
        if not payload or len(payload) > limit:
            raise OSError("适配输出为空或超出上限")
        return payload


def observed_phase(target: Path) -> PersonalPhase | None:
    try:
        return PersonalPhase.model_validate_json(read_output(target / "phase.json"))
    except FileNotFoundError:
        return None


def result(target: Path, frozen: FrozenJobInput) -> PersonalResult:
    output = PersonalResult.model_validate_json(read_output(target / "result.json"))
    expected = frozen.run()
    if output.optimizer_steps != expected.steps:
        raise ValueError("实际优化器步数与冻结任务不一致")
    for split, paired in (("validation", output.validation), ("test", output.test)):
        samples = tuple(sample for sample in expected.samples if sample.split == split)
        if paired.sample_ids != tuple(sample.sample_id for sample in samples):
            raise ValueError("适配前后未使用同一复测录音")
        reference_characters = sum(len(normalize_text(sample.reference)) for sample in samples)
        for score in (paired.before, paired.after):
            if (
                score.reference_characters != reference_characters
                or abs(score.cer - score.errors / score.reference_characters) > 1e-9
            ):
                raise ValueError("适配评估计数不一致")
    adapter = target / "adapter"
    directory = adapter.stat(follow_symlinks=False)
    if not stat.S_ISDIR(directory.st_mode) or directory.st_uid != os.geteuid():
        raise OSError("适配权重目录无法核对")
    metadata = AdapterConfig.model_validate_json(read_output(adapter / "adapter_config.json"))
    if (metadata.base_model_name_or_path, metadata.revision, metadata.peft_type, metadata.r) != (
        expected.model.repo_id,
        expected.model.revision,
        "LORA",
        expected.rank,
    ):
        raise ValueError("适配权重与冻结的基座模型或训练条件不一致")
    weight = adapter / "adapter_model.safetensors"
    info = weight.stat(follow_symlinks=False)
    if not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid() or info.st_size < 16:
        raise OSError("未取得实际适配权重")
    return output


def erase_input(target: Path) -> None:
    shutil.rmtree(target / "audio")
    (target / "request.json").unlink()
