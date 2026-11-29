"""Non-blocking sandbox control for the server.

Starting the sandbox can take minutes (image pulls), so the API starts it in a background
thread and clients poll the status. The sandbox is machine-wide (see
:mod:`platybus.sandbox.runner`), hence one manager per process.
"""

from __future__ import annotations

import threading
from collections.abc import Sequence
from dataclasses import replace

from platybus.errors import InvalidRequestError, PlatybusError
from platybus.log import get_logger
from platybus.sandbox.runner import SandboxRunner, SandboxStatus, require_docker

log = get_logger(__name__)


class SandboxManager:
    """Wraps a :class:`SandboxRunner` with a background start and its outcome."""

    def __init__(self, runner: SandboxRunner | None = None) -> None:
        self.runner = runner or SandboxRunner()
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        #: Services of the start in progress.
        self._starting: list[str] = []
        #: Why the last start failed (cleared by the next start or stop).
        self._error: str | None = None

    @property
    def starting(self) -> bool:
        thread = self._thread
        return thread is not None and thread.is_alive()

    def status(self) -> SandboxStatus:
        """Docker's view overlaid with the background start: ``starting`` while it runs,
        ``error`` with the message after it failed."""
        status = self.runner.status()
        if not status.available:
            return status
        with self._lock:
            starting, error = self.starting, self._error
        if starting:
            return replace(status, state="starting", error=None)
        if error is not None:
            return replace(status, state="error", error=error)
        return status

    def start(self, services: Sequence[str] | None = None) -> SandboxStatus:
        """Begin starting the services (and their dependencies) and return at once.

        Unknown services and a missing Docker are reported here; later failures show up
        in :meth:`status`. A start that is already running is left alone.
        """
        names = self.runner.select(services or None)  # NotFoundError for unknown names
        require_docker()
        with self._lock:
            if not self.starting:
                self._error = None
                self._starting = names
                self._thread = threading.Thread(
                    target=self._run, args=(names,), name="platybus-sandbox-start", daemon=True
                )
                self._thread.start()
        status = self.runner.status()
        if not status.available:
            return status
        return replace(status, state="starting", error=None)

    def _run(self, names: list[str]) -> None:
        try:
            self.runner.start(names)
        except PlatybusError as exc:
            log.warning("sandbox start failed", error=exc.message)
            self._error = exc.message
        except Exception as exc:  # a crashed thread must still surface in the status
            log.exception("sandbox start crashed")
            self._error = f"{type(exc).__name__}: {exc}"

    def stop(
        self, services: Sequence[str] | None = None, *, volumes: bool = False
    ) -> SandboxStatus:
        """Stop every service, or only ``services`` (see :meth:`SandboxRunner.stop`)."""
        if self.starting:
            raise InvalidRequestError("the sandbox is starting; wait until it is up, then stop it")
        status = self.runner.stop(services or None, volumes=volumes)
        with self._lock:
            self._error = None
        return status

    def logs(self, service: str, tail: int = 100) -> list[str]:
        return self.runner.logs(service, tail)

    def join(self, timeout: float | None = None) -> None:
        """Wait for the background start (tests)."""
        thread = self._thread
        if thread is not None:
            thread.join(timeout)


_manager: SandboxManager | None = None
_manager_lock = threading.Lock()


def get_manager() -> SandboxManager:
    """The process-wide manager of the machine's sandbox."""
    global _manager
    with _manager_lock:
        if _manager is None:
            _manager = SandboxManager()
        return _manager
