import base64
import json
import logging
import os
import subprocess
import time

from pylon.core.tools import web

from ..utils.gates import check_memory_pressure, get_semaphore
from ..utils.metrics import (
    ACTIVE_EXECUTIONS, EXECUTE_DURATION, EXECUTE_REQUESTS, GATE_REJECTIONS,
)

log = logging.getLogger(__name__)


class Method:
    """Sandbox execution method. self is the Module instance."""

    @web.method()
    def execute_code(self, code: str, session_bytes: str | None = None,
                     session_metadata: dict | None = None,
                     timeout_seconds: int | None = None,
                     tenant_id: str = "unknown") -> dict:
        """Execute Python code in the Deno/Pyodide sandbox.

        Args:
            code: Python source code to execute.
            session_bytes: Base64-encoded dill session state.
            session_metadata: Session metadata dict (created, lastModified, packages).
            timeout_seconds: Override timeout (max: SANDBOX_TIMEOUT_SECONDS).
            tenant_id: Tenant identifier for metrics.

        Returns:
            dict with keys: success, stdout, stderr, result, session_bytes, session_metadata
        """
        max_timeout = int(os.environ.get("SANDBOX_TIMEOUT_SECONDS", "55"))
        timeout = min(timeout_seconds or max_timeout, max_timeout)

        if not check_memory_pressure():
            GATE_REJECTIONS.labels(gate="memory_pressure").inc()
            return {"success": False, "stderr": "Memory pressure too high, retry shortly"}

        semaphore = get_semaphore()
        if not semaphore.acquire(blocking=False):
            GATE_REJECTIONS.labels(gate="concurrency").inc()
            return {"success": False, "stderr": "Too many concurrent executions, retry shortly"}

        start = time.monotonic()
        ACTIVE_EXECUTIONS.inc()
        try:
            result = _execute_subprocess(code, session_bytes, session_metadata, timeout)
        finally:
            ACTIVE_EXECUTIONS.dec()
            semaphore.release()
            duration = time.monotonic() - start
            EXECUTE_DURATION.observe(duration)

        status = "success" if result.get("success") else "error"
        EXECUTE_REQUESTS.labels(tenant_id=tenant_id, status=status).inc()
        return result


def _execute_subprocess(code: str, session_bytes: str | None,
                        session_metadata: dict | None, timeout: int) -> dict:
    """Run Deno subprocess synchronously with proper cleanup on timeout."""
    cmd = _build_command(code, session_bytes, session_metadata)
    env = os.environ.copy()

    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            timeout=timeout,
            env=env,
            check=False,
            start_new_session=True,
        )
        return _parse_output(proc.stdout, proc.stderr, proc.returncode)
    except subprocess.TimeoutExpired:
        return {"success": False, "stderr": f"Execution timed out after {timeout}s"}


def _build_command(code: str, session_bytes: str | None,
                   session_metadata: dict | None) -> list[str]:
    sandbox_base = os.environ.get("SANDBOX_BASE", "/opt/sandbox")
    deno_bin = os.path.join(sandbox_base, "bin", "deno")
    deno_dir = os.environ.get("DENO_DIR", os.path.join(sandbox_base, ".cache", "deno"))
    tmpdir = os.environ.get("TMPDIR", "/tmp")
    main_js = os.environ.get("PYODIDE_SANDBOX_PKG",
                             os.path.join(sandbox_base, "sandbox", "main.js"))

    wasm_max_mem = int(os.environ.get("SANDBOX_WASM_MAX_MEM_MB", "512"))
    wasm_pages = wasm_max_mem * 16

    cmd = [
        deno_bin,
        "run",
        "--node-modules-dir=auto",
        "--allow-sys=cpus",
        f"--allow-env=SANDBOX_BASE",
        f"--allow-read={sandbox_base},{tmpdir},{deno_dir}",
        f"--allow-write={tmpdir},{deno_dir}",
        "--allow-net",
        f"--v8-flags=--wasm-max-mem-pages={wasm_pages}",
    ]

    root_ca = os.environ.get("PYODIDE_ROOT_CA_PATH", "")
    allowed_domains = os.environ.get("ALLOWED_PYODIDE_DOMAINS", "")
    if root_ca:
        cmd.append(f"--cert={root_ca}")
    elif allowed_domains:
        cmd.append(f"--unsafely-ignore-certificate-errors={allowed_domains}")

    cmd.append(main_js)
    cmd.extend(["-c", code])
    cmd.append("-s")  # stateful

    if session_bytes:
        raw = base64.b64decode(session_bytes)
        byte_array = json.dumps(list(raw))
        cmd.extend(["-b", byte_array])

    if session_metadata:
        cmd.extend(["-m", json.dumps(session_metadata)])

    return cmd


def _parse_output(stdout_bytes: bytes, stderr_bytes: bytes, returncode: int) -> dict:
    try:
        data = json.loads(stdout_bytes.decode("utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError):
        return {
            "success": False,
            "stdout": stdout_bytes.decode("utf-8", errors="replace") or None,
            "stderr": stderr_bytes.decode("utf-8", errors="replace") or None,
            "result": None,
            "session_bytes": None,
            "session_metadata": None,
        }

    session_bytes_out = None
    if data.get("sessionBytes"):
        raw_bytes = bytes(data["sessionBytes"])
        session_bytes_out = base64.b64encode(raw_bytes).decode("ascii")

    return {
        "success": data.get("success", False),
        "stdout": data.get("stdout"),
        "stderr": data.get("stderr"),
        "result": data.get("result"),
        "session_bytes": session_bytes_out,
        "session_metadata": data.get("sessionMetadata"),
    }
