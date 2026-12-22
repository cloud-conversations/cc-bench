"""What run needs from each system's adapter."""

from __future__ import annotations

from typing import Any, Protocol

from cc_bench.tasks import Task


class AdapterError(RuntimeError):
    """The system failed to finish a step."""


class Adapter(Protocol):
    def setup(self, prompt: str, tasks: list[Task], time_cap_s: int) -> None:
        """Have the system set up the tasks. handoff.json is in the workdir afterwards."""

    def recover(self) -> None:
        """Load what setup saved in the trial folder."""

    def teardown(self, prompt: str, time_cap_s: int) -> None: ...

    def status(self) -> str:
        """Return what the system is doing now, in one short line."""

    def details(self) -> dict[str, Any]:
        """Return the system's settings, versions and usage for trial.json."""
