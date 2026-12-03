from shenban.product.errors import ProductError
from shenban.product.ops_models.access import Principal, gateway, unavailable
from shenban.product.ops_monitoring.contracts import (
    AlertObservation,
    AlertQuery,
    AlertReceipt,
    LogsQuery,
    LogsReceipt,
    MetricsQuery,
    MetricsReceipt,
    MetricsReply,
)


def metrics(principal: Principal, query: MetricsQuery) -> MetricsReply:
    transport = None if principal.research_session else gateway()
    if transport is None:
        return MetricsReply(status="unavailable")
    try:
        receipt = transport.post("telemetry/metrics", query, MetricsReceipt, verify=True)
        filters = query.filters
        ordered = sorted(receipt.metrics, key=lambda point: point.start)
        if (
            receipt.query != query
            or any(not filters.start <= item.start < item.end <= filters.end for item in ordered)
            or any(left.end > right.start for left, right in zip(ordered, ordered[1:]))
            or any(not filters.start <= item.measured_at < filters.end for item in receipt.resource_usage)
            or any(
                filters.model_version_id is not None
                and item.quality is not None
                and filters.model_version_id != item.quality.model_version_id
                for item in ordered
            )
        ):
            raise unavailable()
        return MetricsReply(
            status="available",
            metrics=tuple(ordered),
            resource_usage=receipt.resource_usage,
            overview=receipt.overview,
        )
    except ProductError as error:
        if error.status != 503:
            raise
        return MetricsReply(status="unavailable")


def logs(principal: Principal, query: LogsQuery) -> LogsReceipt:
    transport = None if principal.research_session else gateway()
    if transport is None:
        raise unavailable()
    receipt = transport.post("telemetry/logs", query, LogsReceipt, verify=True)
    scope = query.filters
    if (
        receipt.query != query
        or len(receipt.logs) > query.limit
        or len({item.request_id for item in receipt.logs}) != len(receipt.logs)
        or receipt.next_cursor == query.cursor
        and receipt.next_cursor is not None
        or any(
            item.environment != scope.environment
            or not scope.start <= item.started_at < scope.end
            or (scope.request_id is not None and scope.request_id != item.request_id)
            or (scope.service is not None and scope.service != item.service)
            or (scope.status is not None and scope.status != item.status)
            for item in receipt.logs
        )
    ):
        raise unavailable()
    return receipt


def alerts(principal: Principal, query: AlertQuery) -> tuple[AlertObservation, ...] | None:
    transport = None if principal.research_session else gateway()
    if transport is None:
        return None
    try:
        receipt = transport.post("telemetry/alerts", query, AlertReceipt, verify=True)
        if (
            receipt.query != query
            or len({item.alert_id for item in receipt.alerts}) != len(receipt.alerts)
            or any(item.environment != query.environment for item in receipt.alerts)
        ):
            raise unavailable()
        return receipt.alerts
    except ProductError as error:
        if error.status != 503:
            raise
        return None
