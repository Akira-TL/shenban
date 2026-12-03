import fcntl
import os
import select
import signal
import subprocess
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from tempfile import NamedTemporaryFile
from time import monotonic, sleep
from typing import Literal
from uuid import UUID, uuid4

from pydantic import AwareDatetime

from shenban.product.database import utc_now
from shenban.product.operations_recovery.archive import directory_sync
from shenban.product.operations_recovery.config import (
    Configuration,
    OperationsError,
    OperationsModel,
    Positive,
    actual_path,
    private_directory,
    private_file,
)

MODULE = "shenban.product.operations_recovery"


class ProcessIdentity(OperationsModel):
    pid: Positive
    start_ticks: Positive
    launch_id: UUID
    config_path: Path
    stopping: bool = False


class ReadyReceipt(OperationsModel):
    identity: ProcessIdentity
    listening_at: AwareDatetime


class ProcessView(OperationsModel):
    status: Literal["stopped", "starting", "listening", "stopping"]
    pid: int | None = None
    listening_at: AwareDatetime | None = None


def locked_files(config: Configuration) -> tuple[Path, Path]:
    directory = private_directory(config.locations.runtime_directory)
    return directory / f"{config.service.instance}.process.json", directory / f"{config.service.instance}.ready.json"


@contextmanager
def control_lock(config: Configuration) -> Iterator[None]:
    directory = private_directory(config.locations.runtime_directory)
    descriptor = os.open(directory, os.O_RDONLY | os.O_CLOEXEC | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise OperationsError("正在执行另一个服务启停操作") from None
        yield
    finally:
        os.close(descriptor)


def write_state(path: Path, model: OperationsModel) -> None:
    with NamedTemporaryFile(dir=private_directory(path.parent), prefix=".state-", delete=False) as output:
        temporary = Path(output.name)
        try:
            output.write(model.model_dump_json(by_alias=True).encode("utf-8"))
            output.flush()
            os.fsync(output.fileno())
            temporary.replace(path)
            directory_sync(path.parent)
        finally:
            temporary.unlink(missing_ok=True)


def read_state[Model: OperationsModel](path: Path, model: type[Model]) -> Model | None:
    try:
        data = private_file(path).read_bytes()
    except FileNotFoundError:
        return None
    if len(data) > 16 * 1024:
        raise OperationsError("服务进程记录超出可核对的大小")
    return model.model_validate_json(data, strict=True)


def process_ticks(pid: int) -> int | None:
    source = Path(f"/proc/{pid}/stat")
    try:
        fields = source.read_text(encoding="utf-8").rsplit(")", 1)[-1].split()
    except FileNotFoundError:
        return None
    if len(fields) <= 19 or fields[0] in ("Z", "X"):
        return None
    return int(fields[19])


@contextmanager
def process_descriptor(identity: ProcessIdentity) -> Iterator[int | None]:
    try:
        descriptor = os.pidfd_open(identity.pid)
    except ProcessLookupError:
        yield None
        return
    try:
        if process_ticks(identity.pid) != identity.start_ticks:
            yield None
            return
        root = Path(f"/proc/{identity.pid}")
        try:
            arguments = (root / "cmdline").read_bytes().rstrip(b"\x00").split(b"\x00")
            owner = root.stat().st_uid
        except FileNotFoundError:
            yield None
            return
        expected = [
            b"-m",
            MODULE.encode(),
            "_serve".encode(),
            os.fsencode(identity.config_path),
            str(identity.launch_id).encode(),
        ]
        if owner != os.geteuid() or arguments[1:6] != expected:
            raise OperationsError("运行记录不匹配实际子进程，拒绝向该进程发送信号")
        yield descriptor
    finally:
        os.close(descriptor)


def status(config: Configuration) -> ProcessView:
    process_file, ready_file = locked_files(config)
    identity = read_state(process_file, ProcessIdentity)
    if identity is None:
        return ProcessView(status="stopped")
    with process_descriptor(identity) as descriptor:
        if descriptor is None:
            return ProcessView(status="stopped")
        if identity.stopping:
            return ProcessView(status="stopping", pid=identity.pid)
        ready = read_state(ready_file, ReadyReceipt)
        if ready is None or ready.identity != identity:
            return ProcessView(status="starting", pid=identity.pid)
        return ProcessView(status="listening", pid=identity.pid, listening_at=ready.listening_at)


def start(config: Configuration, configuration_path: Path) -> ProcessView:
    config.require_approved()
    configuration_path = private_file(configuration_path)
    project = actual_path(config.locations.project_root)
    cache = actual_path(config.locations.model_cache_directory)
    scratch = private_directory(config.locations.scratch_directory)
    state, ready = locked_files(config)
    with control_lock(config):
        running = status(config)
        if running.status != "stopped":
            raise OperationsError("该部署实例已有活动进程")
        ready.unlink(missing_ok=True)
        directory = private_directory(config.locations.logs_directory)
        log_path = directory / f"{config.service.instance}.log"
        log_descriptor = os.open(log_path, os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
        launch = uuid4()
        with os.fdopen(log_descriptor, "ab") as log:
            private_file(log_path)
            receive, release = os.pipe2(os.O_CLOEXEC)
            process: subprocess.Popen[bytes] | None = None
            try:
                process = subprocess.Popen(
                    (sys.executable, "-m", MODULE, "_serve", str(configuration_path), str(launch), str(receive)),
                    cwd=project,
                    stdin=subprocess.DEVNULL,
                    stdout=log,
                    stderr=subprocess.STDOUT,
                    env={
                        "PATH": os.defpath,
                        "LANG": "C.UTF-8",
                        "PYTHONUNBUFFERED": "1",
                        "HF_HOME": str(cache),
                        "HF_HUB_OFFLINE": "1",
                        "TRANSFORMERS_OFFLINE": "1",
                        "TMPDIR": str(scratch),
                    },
                    pass_fds=(receive,),
                    start_new_session=True,
                )
                ticks = process_ticks(process.pid)
                if ticks is None or process.poll() is not None:
                    raise OperationsError("未取得实际服务子进程标识")
                saved = ProcessIdentity(
                    pid=process.pid, start_ticks=ticks, launch_id=launch, config_path=configuration_path
                )
                write_state(state, saved)
                os.write(release, b"1")
            except BaseException:
                if process is not None and process.poll() is None:
                    process.terminate()
                raise
            finally:
                os.close(receive)
                os.close(release)
    deadline = monotonic() + config.service.startup_timeout_seconds
    while monotonic() < deadline:
        current = status(config)
        if current.pid != saved.pid or current.status == "stopping":
            raise OperationsError("服务子进程在完成 HTTPS 监听前退出或已请求停止，请核对运行日志")
        if current.status == "listening":
            return current
        sleep(0.2)
    raise OperationsError("服务尚未确认 HTTPS 监听，请查看状态和运行日志")


def stop(config: Configuration) -> ProcessView:
    process_file, ready_file = locked_files(config)
    with control_lock(config):
        identity = read_state(process_file, ProcessIdentity)
        if identity is not None:
            with process_descriptor(identity) as descriptor:
                if descriptor is not None:
                    write_state(process_file, identity.model_copy(update={"stopping": True}))
                    try:
                        signal.pidfd_send_signal(descriptor, signal.SIGTERM)
                    except ProcessLookupError:
                        pass
                    waiter = select.poll()
                    waiter.register(descriptor, select.POLLIN)
                    if not waiter.poll(config.service.graceful_shutdown_seconds * 1000):
                        return ProcessView(status="stopping", pid=identity.pid)
        process_file.unlink(missing_ok=True)
        ready_file.unlink(missing_ok=True)
        directory_sync(process_file.parent)
    return ProcessView(status="stopped")


def child_start(config: Configuration, config_path: Path, launch: UUID, receive: int) -> None:
    from shenban.product.operations_recovery.runtime import serve

    with os.fdopen(receive, "rb") as gate:
        if gate.read(1) != b"1":
            raise OperationsError("服务启动记录尚未完成")
    process_file, ready_file = locked_files(config)
    identity = read_state(process_file, ProcessIdentity)
    pid = os.getpid()
    if (
        identity is None
        or identity.pid != pid
        or identity.start_ticks != process_ticks(pid)
        or identity.launch_id != launch
        or identity.config_path != config_path
    ):
        raise OperationsError("子进程启动凭据与部署记录不一致")

    def ready() -> None:
        write_state(ready_file, ReadyReceipt(identity=identity, listening_at=utc_now()))

    try:
        serve(config, ready)
    finally:
        current = read_state(ready_file, ReadyReceipt)
        if current is not None and current.identity == identity:
            ready_file.unlink(missing_ok=True)
