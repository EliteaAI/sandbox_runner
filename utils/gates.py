import logging
import os
import threading
from pathlib import Path

log = logging.getLogger(__name__)

_semaphore: threading.Semaphore | None = None


def get_semaphore() -> threading.Semaphore:
    global _semaphore
    if _semaphore is None:
        max_concurrent = int(os.environ.get("SANDBOX_MAX_CONCURRENT", "16"))
        _semaphore = threading.Semaphore(max_concurrent)
    return _semaphore


def check_memory_pressure() -> bool:
    """Return True if memory pressure is within acceptable limits. Fails open."""
    threshold = int(os.environ.get("SANDBOX_MEMORY_PRESSURE_PCT", "85"))
    if threshold <= 0:
        return True

    try:
        current = int(Path("/sys/fs/cgroup/memory.current").read_text().strip())
        max_mem = Path("/sys/fs/cgroup/memory.max").read_text().strip()
        if max_mem == "max":
            return True
        max_bytes = int(max_mem)

        reclaimable = 0
        stat_path = Path("/sys/fs/cgroup/memory.stat")
        if stat_path.exists():
            for line in stat_path.read_text().splitlines():
                parts = line.split()
                if len(parts) == 2 and parts[0] in ("inactive_file", "slab_reclaimable"):
                    reclaimable += int(parts[1])

        net_usage = current - reclaimable
        pct = (net_usage / max_bytes) * 100
        if pct >= threshold:
            log.warning("Memory pressure at %.1f%% (threshold %d%%)", pct, threshold)
            return False
        return True
    except Exception:
        log.debug("cgroup memory check failed, failing open", exc_info=True)
        return True
