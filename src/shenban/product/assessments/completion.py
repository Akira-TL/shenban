import sqlite3
from typing import Literal
from uuid import UUID, uuid4

from pydantic import AwareDatetime, Field, StrictInt

from shenban.product.assessment_scales.models import CapabilityMetric, ScaleApproval, ScaleScoring
from shenban.product.assessments import repository
from shenban.product.assessments.answers import require_in_progress, required_answer
from shenban.product.assessments.models import Assessment, AssessmentAnswer, Revision
from shenban.product.assessments.service import Assessments
from shenban.product.errors import ApiModel, FieldError, ProductError
from shenban.product.identity.models import ActiveSession
from shenban.product.identity.store import secret_digest

COMPLETION_SCHEMA = """
CREATE TABLE IF NOT EXISTS product_assessment_completions (
    assessment_id TEXT PRIMARY KEY REFERENCES product_assessments(assessment_id) ON DELETE CASCADE,
    completed_by TEXT NOT NULL REFERENCES identity_users(user_id),
    completed_at REAL NOT NULL,
    evidence_json TEXT NOT NULL
);
CREATE TRIGGER IF NOT EXISTS product_assessment_completion_immutable
BEFORE UPDATE ON product_assessment_completions
BEGIN SELECT RAISE(ABORT, 'assessment completion is immutable'); END;
CREATE TABLE IF NOT EXISTS product_assessment_report_drafts (
    report_draft_id TEXT PRIMARY KEY,
    assessment_id TEXT NOT NULL UNIQUE REFERENCES product_assessment_completions(assessment_id) ON DELETE CASCADE,
    status TEXT NOT NULL CHECK(status='draft'),
    created_at REAL NOT NULL
);
"""


class CompleteAssessment(ApiModel):
    expected_revision: Revision


class AssessmentCompletionReceipt(ApiModel):
    assessment_status: Literal["completed"] = "completed"
    report_draft_id: UUID | None
    assessment_revision: Revision


class ScoreSummary(ApiModel):
    method: Literal["sum", "mean"]
    numerator: StrictInt
    denominator: Revision
    sample_count: Revision


class CapabilityScore(ScoreSummary):
    metric: CapabilityMetric


class CompletionEvidence(ApiModel):
    assessment_id: UUID
    child_id: UUID
    org_id: UUID
    scale_version_id: UUID
    review_ref: UUID
    completed_by: UUID
    completed_at: AwareDatetime
    answers: tuple[AssessmentAnswer, ...]
    scores: ScoreSummary | None
    capability_scores: tuple[CapabilityScore, ...] = Field(default=(), exclude_if=lambda scores: not scores)


def summarize(scores: list[int], method: Literal["sum", "mean"]) -> ScoreSummary:
    return ScoreSummary(
        method=method,
        numerator=sum(scores),
        denominator=len(scores) if method == "mean" else 1,
        sample_count=len(scores),
    )


def capability_scores(answers: tuple[AssessmentAnswer, ...], approval: ScaleApproval) -> tuple[CapabilityScore, ...]:
    scoring = approval.scale.scoring
    if scoring is None or not scoring.capabilities:
        return ()
    values = {answer.question_id: answer.score for answer in answers if answer.score is not None}
    results: list[CapabilityScore] = []
    for rule in scoring.capabilities:
        scores = [values[question_id] for question_id in rule.question_ids if question_id in values]
        if len(scores) < rule.minimum_sample_count or (
            rule.aggregation.missing_optional == "reject" and len(scores) != len(rule.question_ids)
        ):
            continue
        result = summarize(scores, rule.aggregation.method)
        results.append(
            CapabilityScore(
                metric=rule.metric,
                method=result.method,
                numerator=result.numerator,
                denominator=result.denominator,
                sample_count=result.sample_count,
            )
        )
    return tuple(results)


def aggregate(answers: tuple[AssessmentAnswer, ...], approval: ScaleApproval) -> ScoreSummary | None:
    manifest = approval.scale
    if manifest.snapshot.kind == "demonstration":
        return None
    scoring = manifest.scoring
    if scoring is None:
        raise ProductError(409, "ASSESSMENT_RULE_UNAVAILABLE", "量表未批准可执行的汇总规则，无法生成正式报告草稿")
    return calculate(answers, len(manifest.snapshot.questions), scoring)


def calculate(answers: tuple[AssessmentAnswer, ...], question_count: int, rule: ScaleScoring) -> ScoreSummary:
    aggregation = rule.aggregation
    if aggregation is None:
        raise ProductError(409, "ASSESSMENT_RULE_UNAVAILABLE", "量表未批准可执行的汇总规则")
    scores = [answer.score for answer in answers if answer.score is not None]
    if (
        not scores
        or len(scores) < rule.minimum_sample_count
        or (aggregation.missing_optional == "reject" and len(scores) < question_count)
    ):
        raise ProductError(422, "ASSESSMENT_INCOMPLETE", "有效评分尚未达到该量表批准的汇总条件")
    if any(not rule.min_score <= score <= rule.max_score for score in scores):
        raise ProductError(422, "ASSESSMENT_INCOMPLETE", "现有作答的评分超出当前量表批准的范围")
    return summarize(scores, aggregation.method)


def check_complete(task: Assessment, approval: ScaleApproval, answers: tuple[AssessmentAnswer, ...]) -> None:
    snapshot = approval.scale.snapshot
    items = {answer.question_id: answer for answer in answers}
    if not items.keys() <= {question.question_id for question in snapshot.questions}:
        raise sqlite3.IntegrityError("作答与固定量表的题目不一致")
    professional = snapshot.kind == "professional"
    missing = tuple(
        FieldError(field=f"answers.{question.question_id}", code="REQUIRED", message=f"第 {position} 题仍需作答")
        for position, question in enumerate(snapshot.questions, start=1)
        if not required_answer(question, items.get(question.question_id), professional)
    )
    if missing:
        raise ProductError(422, "ASSESSMENT_INCOMPLETE", "仍有必答题未完成", missing)
    if task.cursor is not None:
        raise ProductError(409, "STATE_TRANSITION_INVALID", "请先确认剩余题目，选答题可以跳过")


def available_evidence(
    conn: sqlite3.Connection,
    service: Assessments,
    session: ActiveSession,
    task: Assessment,
) -> tuple[AssessmentAnswer, ...]:
    recorded = repository.answers(conn, task.assessment_id)
    verified: list[AssessmentAnswer] = []
    for answer in recorded:
        if answer.recording_id is not None:
            from shenban.product.recording_uploads.assessment import require_assessment_recording

            try:
                require_assessment_recording(
                    conn,
                    service.access,
                    session,
                    child_id=task.child_id,
                    org_id=task.org_id,
                    assessment_id=task.assessment_id,
                    question_id=answer.question_id,
                    recording_id=answer.recording_id,
                    require_uploader=False,
                )
            except ProductError as error:
                if error.status not in (403, 404, 410):
                    raise
                answer = answer.model_copy(update={"recording_id": None})
        verified.append(answer)
    return tuple(verified)


def complete_assessment(
    service: Assessments,
    session: ActiveSession,
    org_id: UUID,
    assessment_id: UUID,
    body: CompleteAssessment,
    operation: UUID,
    request_id: str,
) -> AssessmentCompletionReceipt:
    digest = secret_digest(f"complete:{assessment_id}:{body.model_dump_json(by_alias=True)}")
    with service.transaction(True) as conn:
        context = service.context(conn, session, org_id, assessment_id)
        task, therapist = context.stored.assessment, context.therapist
        prior = repository.task_receipt(conn, therapist, task, operation, digest, AssessmentCompletionReceipt)
        if prior is not None:
            return prior
        require_in_progress(task, body.expected_revision)
        approval = service.require_current_scale(conn, context)
        assessed = available_evidence(conn, service, session, task)
        check_complete(task, approval, assessed)
        summary = aggregate(assessed, approval)
        report = uuid4() if summary is not None else None
        evidence = CompletionEvidence(
            assessment_id=assessment_id,
            child_id=task.child_id,
            org_id=org_id,
            scale_version_id=task.scale_version_id,
            review_ref=approval.review_ref,
            completed_by=UUID(therapist.identity.user_id),
            completed_at=therapist.now,
            answers=assessed,
            scores=summary,
            capability_scores=capability_scores(assessed, approval),
        )
        conn.execute(
            "INSERT INTO product_assessment_completions (assessment_id,completed_by,completed_at,evidence_json) "
            "VALUES (?,?,?,?)",
            (
                str(assessment_id),
                str(evidence.completed_by),
                therapist.now.timestamp(),
                evidence.model_dump_json(by_alias=True),
            ),
        )
        if report is not None:
            conn.execute(
                "INSERT INTO product_assessment_report_drafts (report_draft_id,assessment_id,status,created_at) "
                "VALUES (?,?,'draft',?)",
                (str(report), str(assessment_id), therapist.now.timestamp()),
            )
        finished = task.model_copy(
            update={
                "status": "completed",
                "revision": task.revision + 1,
                "updated_at": therapist.now,
                "report_id": report,
            }
        )
        repository.update_task(conn, finished, body.expected_revision)
        result = AssessmentCompletionReceipt(report_draft_id=report, assessment_revision=finished.revision)
        repository.write_outcome(
            conn, therapist, finished, operation, digest, "completed", request_id, result, ("status", "reportId")
        )
        return result
