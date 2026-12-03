import logging
import subprocess
from pathlib import Path
from threading import Event
from time import monotonic
from uuid import UUID, uuid4

from shenban.asr.personal.contracts import PersonalResult
from shenban.product.adaptation import process, repository
from shenban.product.adaptation.events import stage_ready_event
from shenban.product.adaptation.models import Candidate, Phase
from shenban.product.adaptation.repository import StoredJob
from shenban.product.adaptation.service import Adaptation
from shenban.product.errors import ProductError
from shenban.product.expression_sessions.repository import transaction

LOG = logging.getLogger(__name__)
PHASE_ORDER = {"preparing": 0, "modeling": 1, "training": 2, "validating": 3}


def preserve_failure(error: ProductError) -> str:
    return "ADAPTATION_AUTHORIZATION_LOST" if error.status in (401, 403, 404) else error.code


def remove_run(target: Path) -> None:
    try:
        if not process.purge_run(target):
            LOG.warning("个人识别适配过程目录仍在使用。")
    except (OSError, ProductError):
        LOG.warning("无法完全清除一个个人识别适配过程目录。")


def recover(service: Adaptation, root: Path) -> bool:
    access = service.access
    waiting = False
    with transaction(access.settings, write=True) as connection:
        rows = connection.execute(
            "SELECT job_id FROM product_adaptation_jobs WHERE status IN ('running','cancelling')"
        ).fetchall()
        for row in rows:
            old = repository.lookup(connection, UUID(row[0]))
            if old is None or old.claim is None:
                continue
            target = process.run_directory(root, old.view.job_id, old.claim)
            try:
                if not process.purge_run(target):
                    waiting = True
                    continue
            except (OSError, ProductError):
                waiting = True
                continue
            cancelled = old.view.status == "cancelling"
            repository.transition(
                connection,
                old,
                "cancelled" if cancelled else "failed",
                access.clock(),
                phase=old.view.phase,
                error=None if cancelled else "ADAPTATION_WORKER_INTERRUPTED",
            )
    return not waiting


def claim(service: Adaptation) -> StoredJob | None:
    access = service.access
    with transaction(access.settings) as connection:
        row = connection.execute(
            "SELECT job_id FROM product_adaptation_jobs WHERE status='queued' ORDER BY sequence LIMIT 1"
        ).fetchone()
    if row is None:
        return None
    with transaction(access.settings, write=True) as connection:
        current = repository.lookup(connection, UUID(row[0]))
        if current is None or current.view.status != "queued":
            return None
        return repository.transition(
            connection, current, "running", access.clock(), phase="preparing", claim=str(uuid4())
        )


def current_state(service: Adaptation, work: StoredJob, phase: Phase | None = None) -> bool:
    access = service.access
    with transaction(access.settings, write=phase is not None) as connection:
        current = repository.lookup(connection, work.view.job_id)
        if current is None or current.claim != work.claim:
            raise ProductError(409, "ADAPTATION_WORKER_INTERRUPTED", "该适配任务已不再由当前执行进程持有。")
        if current.view.status == "cancelling":
            return False
        now = access.clock()
        service.verify(connection, current, now)
        if phase is not None and phase != current.view.phase:
            if current.view.phase is None or PHASE_ORDER[phase] < PHASE_ORDER[current.view.phase]:
                raise ValueError("实际执行阶段倒退")
            repository.transition(connection, current, "running", now, phase=phase, claim=current.claim)
        return True


def await_process(
    service: Adaptation, work: StoredJob, child: subprocess.Popen[bytes], target: Path, stop: Event
) -> str | None:
    deadline = monotonic() + work.frozen.policy.maximum_runtime_seconds
    previous: Phase = "preparing"
    while not stop.is_set():
        if not current_state(service, work):
            return "ADAPTATION_STOP_REQUESTED"
        observed = process.observed_phase(target)
        if observed is not None and observed.phase != previous:
            if not current_state(service, work, observed.phase):
                return "ADAPTATION_STOP_REQUESTED"
            previous = observed.phase
        finished = child.poll()
        if finished is not None:
            return None if finished == 0 else "ADAPTATION_EXECUTION_FAILED"
        if monotonic() >= deadline:
            return "ADAPTATION_TIMEOUT"
        stop.wait(0.4)
    return "ADAPTATION_WORKER_INTERRUPTED"


def execute(
    service: Adaptation, work: StoredJob, target: Path, stop: Event
) -> tuple[PersonalResult | None, str | None]:
    access = service.access
    child: subprocess.Popen[bytes] | None = None
    evaluation = None
    try:
        with transaction(access.settings) as connection:
            service.verify(connection, work, access.clock())
            process.prepare(connection, access.settings, target, work.frozen)
        with transaction(access.settings, write=True) as connection:
            current = repository.lookup(connection, work.view.job_id)
            if current is None or current.claim != work.claim or stop.is_set():
                return None, "ADAPTATION_WORKER_INTERRUPTED"
            if current.view.status == "cancelling":
                return None, "ADAPTATION_STOP_REQUESTED"
            service.verify(connection, current, access.clock())
            child = process.launch(target, work.view.job_id)
        failure = await_process(service, work, child, target, stop)
        if failure is not None:
            return None, failure
        evaluation = process.result(target, work.frozen)
        process.erase_input(target)
        policy = work.frozen.policy
        if (
            evaluation.validation.after.cer - evaluation.validation.before.cer > policy.max_validation_cer_delta
            or evaluation.test.after.cer - evaluation.test.before.cer > policy.max_test_cer_delta
        ):
            return evaluation, "ADAPTATION_QUALITY_REJECTED"
        return evaluation, None
    except ProductError as error:
        return evaluation, preserve_failure(error)
    except (OSError, ValueError, subprocess.SubprocessError):
        return evaluation, "ADAPTATION_EXECUTION_FAILED"
    finally:
        if child is not None and not process.confirm_stop(child, target, stop):
            raise InterruptedError("执行器结束等待，原适配任务仍需核对停止状态。")


def finish(
    service: Adaptation,
    work: StoredJob,
    target: Path,
    evaluation: PersonalResult | None,
    error: str | None,
) -> bool:
    access = service.access
    with transaction(access.settings, write=True) as connection:
        stored = repository.lookup(connection, work.view.job_id)
        if stored is None or stored.claim != work.claim:
            return False
        now = access.clock()
        if stored.view.status == "cancelling":
            repository.transition(connection, stored, "cancelled", now, phase=stored.view.phase)
            return False
        if error is None and evaluation is not None:
            try:
                service.verify(connection, stored, now)
            except ProductError as failure:
                if failure.code == "SERVICE_UNAVAILABLE":
                    raise
                error = preserve_failure(failure)
            else:
                profile = uuid4()
                repository.publish(
                    connection,
                    Candidate(
                        profile_id=profile,
                        job_id=stored.view.job_id,
                        child_id=stored.view.child_id,
                        consent_id=stored.view.consent_id,
                        artifact=f"{target.name}/adapter",
                        evaluation=evaluation,
                    ),
                    now,
                )
                completed = repository.transition(
                    connection, stored, "succeeded", now, phase="validating", result=profile, evaluation=evaluation
                )
                stage_ready_event(connection, completed.view)
                return True
        repository.transition(
            connection,
            stored,
            "failed",
            now,
            phase=stored.view.phase,
            error=error or "ADAPTATION_RESULT_UNAVAILABLE",
            evaluation=evaluation,
        )
        return False


def settle(
    service: Adaptation,
    work: StoredJob,
    target: Path,
    evaluation: PersonalResult | None,
    error: str | None,
    stop: Event,
) -> None:
    while True:
        try:
            published = finish(service, work, target, evaluation, error)
        except ProductError as failure:
            if failure.code != "SERVICE_UNAVAILABLE":
                raise
            LOG.warning("暂时无法保存个人识别适配结果，将重试保存。")
            if stop.wait(1):
                return
        else:
            if not published:
                remove_run(target)
            return


def schedule(service: Adaptation, root: Path, stop: Event, wake: Event) -> None:
    while not stop.is_set() and not recover(service, root):
        stop.wait(0.25)
    while not stop.is_set():
        wake.clear()
        try:
            work = claim(service)
            if work is None:
                wake.wait(0.5)
                continue
            assert work.claim is not None
            target = process.run_directory(root, work.view.job_id, work.claim)
            try:
                evaluation, error = execute(service, work, target, stop)
            except InterruptedError:
                return
            settle(service, work, target, evaluation, error, stop)
        except ProductError:
            LOG.warning("个人识别适配任务暂时无法核对。")
            wake.wait(1)


def maintain(service: Adaptation, stop: Event, wake: Event) -> None:
    try:
        with process.worker_lock(service.access.settings, stop) as root:
            if root is not None:
                schedule(service, root, stop, wake)
    except (OSError, ProductError):
        LOG.warning("个人识别适配执行环境无法启动。")
