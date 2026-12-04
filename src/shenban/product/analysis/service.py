import sqlite3
from datetime import date
from uuid import UUID
from zoneinfo import ZoneInfo

from shenban.product.access import ProductAccess
from shenban.product.analysis.examples import PracticeExamples
from shenban.product.analysis.models import ChildAnalysis
from shenban.product.analysis.scores import read_scores
from shenban.product.child_workspace.access import guardian_authority
from shenban.product.database import connect
from shenban.product.deletion_requests.whole_child import require_open
from shenban.product.errors import ProductError
from shenban.product.identity.models import ActiveSession
from shenban.product.overview.service import select_period


class AnalysisService:
    def __init__(self, access: ProductAccess) -> None:
        self.access = access
        self.examples = PracticeExamples(access)

    def read(
        self,
        session: ActiveSession,
        child_id: UUID,
        start: date | None,
        end: date | None,
        analysis_version: str | None,
    ) -> ChildAnalysis:
        try:
            with connect(self.access.settings) as conn:
                conn.row_factory = sqlite3.Row
                conn.execute("BEGIN")
                now = self.access.clock()
                identity = self.access.identities.current_identity(conn, session, now)
                authority = guardian_authority(
                    conn, self.access.settings, identity, str(child_id), identity.user_id, now
                )
                child = authority.activity
                require_open(conn, child.child_id)
                today = now.astimezone(ZoneInfo(child.timezone)).date()
                period = select_period(start, end, None, child.timezone, today)
                scores = read_scores(conn, self.examples.catalog, session, authority, period, now, analysis_version)
                examples = tuple(
                    example.model_copy(update={"status": "scored"})
                    if example.attempt_id in scores.scored_attempts
                    else example
                    for example in self.examples.read(conn, session, child, period, now)
                )
                selected = scores.selected
                return ChildAnalysis(
                    child_id=child_id,
                    today=today,
                    period=period,
                    updated_at=now,
                    examples=examples,
                    versions=scores.versions,
                    score=scores.overall,
                    phonemes=scores.phonemes,
                    errors=scores.error_statistics.metrics,
                    error_reason=scores.error_statistics.reason,
                    error_classification_version=scores.error_statistics.classification_version,
                    algorithm_version=selected.algorithm_version if selected else None,
                    analysis_version=selected.analysis_version if selected else None,
                    sample_count=selected.sample_count if selected else 0,
                    reason=scores.reason,
                )
        except (sqlite3.Error, OSError, ValueError, OverflowError):
            raise ProductError(503, "SERVICE_UNAVAILABLE", "发音分析暂时无法核对，请稍后重试", retryable=True) from None
