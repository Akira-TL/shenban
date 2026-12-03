import sqlite3
from datetime import date
from uuid import UUID
from zoneinfo import ZoneInfo

from shenban.product.access import ProductAccess
from shenban.product.analysis.examples import PracticeExamples
from shenban.product.analysis.models import ChildAnalysis
from shenban.product.child_workspace.access import guardian_authority
from shenban.product.database import connect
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
                child = guardian_authority(
                    conn, self.access.settings, identity, str(child_id), identity.user_id, now
                ).activity
                today = now.astimezone(ZoneInfo(child.timezone)).date()
                period = select_period(start, end, None, child.timezone, today)
                if analysis_version is not None:
                    raise ProductError(404, "RESOURCE_NOT_FOUND", "没有可读取的发音分析版本")
                examples = self.examples.read(conn, session, child, period, now)
                return ChildAnalysis(child_id=child_id, today=today, period=period, updated_at=now, examples=examples)
        except (sqlite3.Error, OSError, ValueError, OverflowError):
            raise ProductError(503, "SERVICE_UNAVAILABLE", "发音分析暂时无法核对，请稍后重试", retryable=True) from None
