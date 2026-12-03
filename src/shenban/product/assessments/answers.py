from uuid import UUID

from shenban.product.assessment_scales.models import ScaleQuestion, ScaleScoring, ScaleSnapshot
from shenban.product.assessments.models import AnswerInput, Assessment, AssessmentAnswer, invalid
from shenban.product.errors import ProductError


def require_revision(task: Assessment, revision: int) -> None:
    if task.revision != revision:
        raise ProductError(409, "REVISION_CONFLICT", "评估任务已改变，请核对当前进度", current_revision=task.revision)


def require_in_progress(task: Assessment, revision: int) -> None:
    require_revision(task, revision)
    if task.status != "in_progress":
        raise ProductError(
            409,
            "STATE_TRANSITION_INVALID",
            "只有进行中的评估可保存或完成作答",
            current_revision=task.revision,
        )


def question_index(scale: ScaleSnapshot, identifier: UUID) -> int:
    for index, question in enumerate(scale.questions):
        if question.question_id == identifier:
            return index
    raise ProductError(404, "RESOURCE_NOT_FOUND", "这个量表版本没有该题")


def has_evidence(answer: AssessmentAnswer | None) -> bool:
    return answer is not None and (
        bool(answer.observation) or answer.score is not None or answer.recording_id is not None
    )


def required_answer(question: ScaleQuestion, answer: AssessmentAnswer | None, professional: bool) -> bool:
    if not question.required:
        return True
    if professional:
        return answer is not None and answer.score is not None
    return has_evidence(answer)


def merge_answer(
    task: Assessment,
    question_id: UUID,
    previous: AssessmentAnswer | None,
    body: AnswerInput,
    scoring: ScaleScoring | None,
) -> AssessmentAnswer | None:
    present = body.model_fields_set
    edited = present & {"score", "observation", "recording_id"}
    if not edited and not body.advance:
        raise invalid("observation", "请填写本次需要保存的作答")
    if not edited:
        return previous
    score = body.score if "score" in present or previous is None else previous.score
    observation = body.observation if "observation" in present or previous is None else previous.observation
    audio = body.recording_id if "recording_id" in present or previous is None else previous.recording_id
    if score is not None and (scoring is None or not scoring.min_score <= score <= scoring.max_score):
        message = "当前量表没有可使用的评分规则" if scoring is None else "评分超出当前量表批准的范围"
        raise invalid("score", message)
    answer = AssessmentAnswer(
        assessment_id=task.assessment_id,
        question_id=question_id,
        observation=observation,
        score=score,
        recording_id=audio,
        revision=1 if previous is None else previous.revision + 1,
    )
    return answer if previous is not None or has_evidence(answer) else None


def next_cursor(
    task: Assessment, scale: ScaleSnapshot, index: int, body: AnswerInput, answer: AssessmentAnswer | None
) -> UUID | None:
    if not body.advance:
        return task.cursor
    question = scale.questions[index]
    if question.question_id != task.cursor:
        raise ProductError(409, "STATE_TRANSITION_INVALID", "请从任务当前题继续", current_revision=task.revision)
    if not required_answer(question, answer, scale.kind == "professional"):
        field = "score" if scale.kind == "professional" else "observation"
        raise invalid(field, "请先填写当前必答题所需的作答")
    return scale.questions[index + 1].question_id if index + 1 < len(scale.questions) else None
