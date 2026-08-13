# ADR-001: sandbox-runner — Pylon-based Isolated Code Execution Service

**Status:** Proposed  
**Date:** 2026-08-12  
**Issue:** EliteaAI/elitea_issues#6223

## Context

The indexer_worker plugin currently embeds a Deno/Pyodide sandbox for executing
user-submitted Python code. This tight coupling means:

1. Scaling sandbox execution requires scaling the entire indexer_worker.
2. A runaway sandbox can destabilize the host plugin process.
3. Other services (agents, tools) that need code execution must duplicate the
   subprocess management logic.

We need a dedicated service that accepts Python code execution requests and runs
them inside Deno→Pyodide subprocesses with strict resource limits, while staying
consistent with the existing Pylon deployment model.

## Decision

Create **pylon_sandbox**, a new Pylon-based service in the centry stack with a
**sandbox_runner** plugin that:

- Exposes `POST /execute` behind bearer-token auth (`X-Sandbox-Token` header).
- Exposes `execute_code` as a Pylon RPC method for internal plugin-to-plugin calls.
- Delegates execution to ephemeral Deno subprocesses running Pyodide (same
  `main.js` entrypoint as today's indexer_worker sandbox).
- Enforces in-process admission gates before spawning:
  - `asyncio.Semaphore(max_concurrent)` caps parallel Deno processes.
  - cgroup v2 memory pressure check rejects when container memory exceeds
    threshold (fails open if cgroup files are absent).
- Implements a timeout hierarchy:
  - **Client timeout:** 75 s (set by callers)
  - **Pylon server timeout:** 70 s (waitress)
  - **Deno subprocess wall-clock kill:** 55 s (configurable via env)
- On timeout, performs cancel-reap: SIGTERM → 2 s grace → SIGKILL.
- Runs in a custom container image extending `ghcr.io/eliteaai/pylon:1.2.25` with
  Deno 2.5.6 and Pyodide 0.29.3 assets baked in (no runtime downloads).
- Inherits Pylon's `/healthz`, `/livez`, `/readyz` probes.
- Provides `/metrics` (Prometheus) via the plugin's HTTP route.
- Rejects request bodies > 32 MiB with HTTP 413.

### API Contract

**HTTP (external callers):**

```
POST /execute
X-Sandbox-Token: <token>
X-Tenant-ID: <tenant>
Content-Type: application/json

{
  "code": "print('hello')",
  "session_bytes": "<base64>",
  "session_metadata": {"created": "...", "packages": []},
  "timeout_seconds": 30
}
```

Response:
```json
{
  "success": true,
  "stdout": "hello\n",
  "stderr": null,
  "result": null,
  "session_bytes": "<base64>",
  "session_metadata": {"created": "...", "lastModified": "...", "packages": []}
}
```

**RPC (internal Pylon plugins):**
```python
result = self.context.rpc_manager.call.sandbox_runner_execute_code(
    code="print(1)",
    session_bytes=None,
    session_metadata=None,
    timeout_seconds=30,
)
```

### Container Image

Extends the standard Pylon image:
```
FROM ghcr.io/eliteaai/pylon:1.2.25
+ Deno 2.5.6 binary
+ Pyodide 0.29.3 tarball
+ dill/chardet wheels (offline)
+ sandbox/main.js entrypoint
```

### Deployment Model

- Deployed as a separate container in the centry compose stack.
- Uses the same env files, networking, and service discovery as other pylon_* services.
- Callers within the stack use Pylon RPC or HTTP at `http://pylon_sandbox:8080`.
- External callers (e.g., Go platform services) use the HTTP API with bearer auth.
- Scales independently from indexer_worker.

## Alternatives Considered

| Alternative | Why rejected |
|-------------|--------------|
| Standalone FastAPI service | Loses Pylon's built-in health probes, plugin lifecycle, config management, and RPC bus. Extra operational burden for ops team used to Pylon services. |
| Embed in indexer_worker | Current state; can't scale sandbox independently, risk of destabilizing indexing. |
| gVisor/Firecracker micro-VM | Heavier ops burden; Deno's permission model + WASM isolation is sufficient for our threat model. |
| Serverless (Lambda/Cloud Run) | Cold-start latency with 200 MB Pyodide assets is unacceptable for interactive use. |

## Consequences

- **Positive:** Sandbox scales independently; single responsibility; clear boundary.
- **Positive:** Consistent with existing Pylon deployment model — same image base, same compose patterns, same monitoring.
- **Positive:** Both HTTP and RPC access — external services (Go) use HTTP, internal plugins use RPC.
- **Positive:** Existing `main.js` reused verbatim — zero behavioral delta.
- **Negative:** Custom container image to maintain (Deno + Pyodide layer).
- **Negative:** One additional service in the compose stack.

## Security Considerations

- Bearer token prevents unauthorized execution from outside the cluster.
- Deno subprocess runs with minimal `--allow-*` flags.
- WASM memory cap prevents Pyodide from exhausting container memory.
- Request body size limit prevents memory exhaustion via large payloads.
- cgroup pressure gate provides backpressure before OOM-kill.
- Session bytes are opaque — never deserialized in the Pylon process.
