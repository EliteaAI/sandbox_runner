import logging

from flask import request, jsonify
from pylon.core.tools import web

log = logging.getLogger(__name__)

MAX_BODY_BYTES = 32 * 1024 * 1024  # 32 MiB


class Method:
    """HTTP API endpoints for the sandbox service. self is the Module instance."""

    @web.route("/execute", methods=["POST"])
    def http_execute(self):
        """POST /execute — Execute Python code in sandbox.

        Headers:
            X-Sandbox-Token: Bearer auth token
            X-Tenant-ID: Tenant identifier (optional, for metrics)

        Body (JSON):
            code: str
            session_bytes: str | null (base64)
            session_metadata: dict | null
            timeout_seconds: int | null
        """
        auth_token = self.descriptor.config.get("auth_token", "")
        provided_token = request.headers.get("X-Sandbox-Token", "")

        if not auth_token:
            return jsonify({"detail": "Server misconfigured: no auth token set"}), 500
        if provided_token != auth_token:
            return jsonify({"detail": "Invalid token"}), 401

        content_length = request.content_length
        if content_length is not None and content_length > MAX_BODY_BYTES:
            return jsonify({"detail": "Request body too large"}), 413

        raw_data = request.get_data(cache=True)
        if len(raw_data) > MAX_BODY_BYTES:
            return jsonify({"detail": "Request body too large"}), 413

        body = request.get_json(silent=True)
        if not body or "code" not in body:
            return jsonify({"detail": "Missing 'code' in request body"}), 422

        tenant_id = request.headers.get("X-Tenant-ID", "unknown")

        result = self.execute_code(
            code=body["code"],
            session_bytes=body.get("session_bytes"),
            session_metadata=body.get("session_metadata"),
            timeout_seconds=body.get("timeout_seconds"),
            tenant_id=tenant_id,
        )

        status_code = 200
        if result.get("stderr") in (
            "Memory pressure too high, retry shortly",
            "Too many concurrent executions, retry shortly",
        ):
            status_code = 503

        return jsonify(result), status_code

    @web.route("/metrics", methods=["GET"])
    def http_metrics(self):
        """GET /metrics — Prometheus metrics."""
        try:
            from prometheus_client import generate_latest, CONTENT_TYPE_LATEST
            from ..utils.metrics import registry
            return generate_latest(registry).decode(), 200, {"Content-Type": CONTENT_TYPE_LATEST}
        except ImportError:
            return "prometheus_client not installed", 503
