"""Load and validate etc/config.toml."""

from __future__ import annotations

import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Any


class ConfigError(ValueError):
    """An invalid config file."""


@dataclass(frozen=True)
class ValidateSettings:
    # Time limit for one run of the rubric on a host, in seconds.
    probe_timeout_s: int
    # Time limit for setup.sh, reboots included, in seconds.
    setup_timeout_s: int
    # Seconds between checks on a running setup.sh.
    poll_s: int
    # Times setup.sh may start, first run and reruns after reboots included.
    setup_starts: int
    # Time limit for each step of copying a file setup.sh could not download, in seconds.
    fetch_timeout_s: int


@dataclass(frozen=True)
class Config:
    # The repo holding tasks/ and etc/.
    root: Path
    # The checkout of cc-bench-tasks.
    private_tasks: Path
    ssh_connect_timeout_s: int
    validate: ValidateSettings


def load_config(path: Path) -> Config:
    """Raises ConfigError with the setting to fix."""
    try:
        data = tomllib.loads(path.read_text())
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise ConfigError(f"{path}: {exc}") from exc
    _known(data, {"private_tasks", "ssh_connect_timeout_s", "validate"}, "")
    private = data.get("private_tasks")
    if not isinstance(private, str) or not private.strip():
        raise ConfigError("set private_tasks to the folder of your cc-bench-tasks checkout")
    validate = data.get("validate")
    if not isinstance(validate, dict):
        raise ConfigError("add a [validate] table")
    fields = {"probe_timeout_s", "setup_timeout_s", "poll_s", "setup_starts", "fetch_timeout_s"}
    _known(validate, fields, "validate.")
    root = path.resolve().parent.parent
    return Config(
        root=root,
        private_tasks=(root / private).resolve(),
        ssh_connect_timeout_s=_positive(data, "ssh_connect_timeout_s", ""),
        validate=ValidateSettings(**{f: _positive(validate, f, "validate.") for f in fields}),
    )


def _known(data: dict[str, Any], allowed: set[str], prefix: str) -> None:
    unknown = sorted(set(data) - allowed)
    if unknown:
        names = ", ".join(prefix + name for name in sorted(allowed))
        raise ConfigError(f"unknown setting {prefix}{unknown[0]}. Use one of {names}.")


def _positive(data: dict[str, Any], name: str, prefix: str) -> int:
    value = data.get(name)
    if not isinstance(value, int) or isinstance(value, bool) or value < 1:
        raise ConfigError(f"set {prefix}{name} to a whole number, 1 or more")
    return value
