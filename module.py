import os
import logging

from pylon.core.tools import module, web

log = logging.getLogger(__name__)


class Module(module.ModuleModel):

    def __init__(self, context, descriptor):
        self.context = context
        self.descriptor = descriptor
        self.sandbox_base = os.environ.get("SANDBOX_BASE", "/opt/sandbox")

    def init(self):
        log.info("Initializing sandbox_runner")

        env_vars = self.descriptor.config.get("env_vars", {})
        for key, value in env_vars.items():
            os.environ[key] = str(value)

        os.environ.setdefault("SANDBOX_BASE", self.sandbox_base)
        os.environ.setdefault("DENO_DIR", os.path.join(self.sandbox_base, ".cache", "deno"))

        deno_bin = os.path.join(self.sandbox_base, "bin")
        if deno_bin not in os.environ.get("PATH", ""):
            os.environ["PATH"] = f"{deno_bin}:{os.environ.get('PATH', '')}"

        os.environ["PYODIDE_SANDBOX_PKG"] = os.path.join(
            self.sandbox_base, "sandbox", "main.js"
        )

        self.descriptor.init_all()
        log.info("sandbox_runner initialized")

    def deinit(self):
        log.info("Deinitializing sandbox_runner")
