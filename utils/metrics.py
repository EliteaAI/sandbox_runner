from prometheus_client import CollectorRegistry, Counter, Histogram, Gauge

registry = CollectorRegistry()

EXECUTE_REQUESTS = Counter(
    "sandbox_execute_requests_total",
    "Total execution requests",
    ["tenant_id", "status"],
    registry=registry,
)

EXECUTE_DURATION = Histogram(
    "sandbox_execute_duration_seconds",
    "Execution duration in seconds",
    buckets=(0.5, 1, 2, 5, 10, 20, 30, 55, 60),
    registry=registry,
)

ACTIVE_EXECUTIONS = Gauge(
    "sandbox_active_executions",
    "Currently running sandbox executions",
    registry=registry,
)

GATE_REJECTIONS = Counter(
    "sandbox_gate_rejections_total",
    "Requests rejected by admission gates",
    ["gate"],
    registry=registry,
)
