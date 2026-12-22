"""Run commands and the rubric on a host over SSH."""

from __future__ import annotations

import shlex
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import NamedTuple, Protocol

from experiment_validator import (
    Check,
    Result,
    Rubric,
    build_probe_script,
    evaluate,
    parse_probe_output,
)
from experiment_validator.rubric import DEFAULT_KINDS

# ssh's exit code when it cannot connect or log in.
SSH_FAILED = 255

class Ran(NamedTuple):
    code: int
    stdout: str
    stderr: str


class Host(Protocol):
    def run(self, command: str, stdin: str = "", timeout_s: float = 60) -> Ran: ...

    def fetch(self, url: str, dest: str, timeout_s: float) -> Ran: ...


@dataclass(frozen=True)
class SshHost:
    # user@address
    target: str
    key: Path | None
    connect_timeout_s: int
    known_hosts: Path
    # user@address of the jump host to connect through.
    jump: str | None = None

    def run(self, command: str, stdin: str = "", timeout_s: float = 60) -> Ran:
        return _local(["ssh", *self._options(), "--", self.target, command], stdin, timeout_s)

    def fetch(self, url: str, dest: str, timeout_s: float) -> Ran:
        """Download url on this machine and copy it to dest on the host."""
        with tempfile.TemporaryDirectory() as tmp:
            local = str(Path(tmp) / "download")
            curl = ["curl", "-fsSL", "--retry", "3", "--retry-connrefused", "-o", local, url]
            got = _local(curl, "", timeout_s)
            if got.code != 0:
                return got
            scp = ["scp", "-q", *self._options(), local, f"{self.target}:{dest}.part"]
            got = _local(scp, "", timeout_s)
            if got.code != 0:
                return got
        return self.run(f"mv {shlex.quote(dest + '.part')} {shlex.quote(dest)}")

    def _options(self) -> list[str]:
        options = [
            "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=accept-new",
            "-o", f"ConnectTimeout={self.connect_timeout_s}",
            "-o", f"UserKnownHostsFile={self.known_hosts}",
        ]
        if self.key is not None:
            options += ["-i", str(self.key), "-o", "IdentitiesOnly=yes"]
        if self.jump is not None:
            proxy = shlex.join(["ssh", *options, "-W", "%h:%p", self.jump])
            options += ["-o", f"ProxyCommand={proxy}"]
        return options


def _local(args: list[str], stdin: str, timeout_s: float) -> Ran:
    try:
        done = subprocess.run(
            args, input=stdin, capture_output=True, text=True, errors="replace",
            timeout=timeout_s, start_new_session=True,
        )
    except subprocess.TimeoutExpired:
        return Ran(SSH_FAILED, "", f"no answer in {timeout_s:g} seconds")
    return Ran(done.returncode, done.stdout, done.stderr)


def phase(check: Check) -> int:
    """The benchmark phase a check belongs to: 1 hardware, 2 software env, 3 artifact build."""
    if check.stage == "hardware" or (check.id == check.kind and check.kind in DEFAULT_KINDS):
        return 1
    return 3 if check.stage == "artifact_build" else 2


def probe(host: Host, rubric: Rubric, timeout_s: float) -> list[Result]:
    """Run the rubric's checks in the shell a user gets when they log in."""
    shell = "HISTFILE=/dev/null bash -l -i -s"
    ran = host.run(shell, stdin=build_probe_script(rubric), timeout_s=timeout_s)
    reachable = ran.code != SSH_FAILED
    return evaluate(rubric, parse_probe_output(ran.stdout) if reachable else {}, reachable)
