"""Load and validate etc/config.toml."""

from __future__ import annotations

import re
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

_NAME = re.compile(r"[a-z0-9][a-z0-9-]*")


class ConfigError(ValueError):
    """An invalid config file."""


@dataclass(frozen=True)
class ValidateSettings:
    # Time limit for setup.sh, reboots included, in seconds.
    setup_timeout_s: int
    # Times setup.sh may start, first run and reruns after reboots included.
    setup_starts: int
    # Time limit for each step of copying a file setup.sh could not download, in seconds.
    fetch_timeout_s: int


@dataclass(frozen=True)
class RunSettings:
    # Trials of each task on each system.
    runs: int
    # Trials running at once.
    parallel: int
    # Time the system gets to tear down, in seconds.
    teardown_cap_s: int
    # Time after teardown for the hosts to stop answering SSH, in seconds.
    teardown_wait_s: int
    # Time between progress lines, in seconds.
    progress_s: int


@dataclass(frozen=True)
class Mount:
    src: Path
    dst: str


@dataclass(frozen=True)
class ContainerSettings:
    image: str
    # Environment variables passed into the container, by name.
    env: tuple[str, ...]
    # Files mounted read-only into the container.
    mounts: tuple[Mount, ...]


@dataclass(frozen=True)
class ContainerSystem:
    name: str
    # The Claude config folder in the image: plain or testbed-skills.
    claude_config: str
    model: str


@dataclass(frozen=True)
class CloudConversationsSystem:
    name: str
    url: str
    # Replies the adapter sends before giving up on getting a description.
    max_exchanges: int


System = ContainerSystem | CloudConversationsSystem


@dataclass(frozen=True)
class Config:
    # The repo holding tasks/ and etc/.
    root: Path
    # The checkout of cc-bench-tasks.
    private_tasks: Path
    results_dir: Path
    # The testbed the prompts name.
    testbed: str
    ssh_connect_timeout_s: int
    # Time limit for one run of the rubric on a host, in seconds.
    probe_timeout_s: int
    # Seconds between checks on something running.
    poll_s: int
    validate: ValidateSettings
    run: RunSettings
    container: ContainerSettings
    systems: dict[str, System]


def load_config(path: Path) -> Config:
    """Raises ConfigError with the setting to fix."""
    try:
        data = tomllib.loads(path.read_text())
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise ConfigError(f"{path}: {exc}") from exc
    _known(data, {
        "private_tasks", "results_dir", "testbed", "ssh_connect_timeout_s", "probe_timeout_s",
        "poll_s", "validate", "run", "container", "systems",
    }, "")
    root = path.resolve().parent.parent
    validate = _table(data, "validate")
    run = _table(data, "run")
    systems = _table(data, "systems")
    if not systems:
        raise ConfigError("add a [systems.<name>] table")
    return Config(
        root=root,
        private_tasks=(root / _string(data, "private_tasks", "")).resolve(),
        results_dir=(root / _string(data, "results_dir", "")).resolve(),
        testbed=_string(data, "testbed", ""),
        ssh_connect_timeout_s=_positive(data, "ssh_connect_timeout_s", ""),
        probe_timeout_s=_positive(data, "probe_timeout_s", ""),
        poll_s=_positive(data, "poll_s", ""),
        validate=ValidateSettings(**_positives(
            validate, {"setup_timeout_s", "setup_starts", "fetch_timeout_s"}, "validate.",
        )),
        run=RunSettings(**_positives(
            run, {"runs", "parallel", "teardown_cap_s", "teardown_wait_s", "progress_s"}, "run.",
        )),
        container=_container(_table(data, "container")),
        systems={name: _system(name, systems[name]) for name in systems},
    )


def _container(data: dict[str, Any]) -> ContainerSettings:
    _known(data, {"image", "env", "mounts"}, "container.")
    env = data.get("env")
    if not isinstance(env, list) or not all(isinstance(e, str) and e for e in env):
        raise ConfigError("set container.env to a list of environment variable names")
    mounts = data.get("mounts")
    if not isinstance(mounts, list):
        raise ConfigError("set container.mounts to a list of { src, dst } tables")
    parsed = []
    for mount in mounts:
        if not isinstance(mount, dict):
            raise ConfigError("set container.mounts to a list of { src, dst } tables")
        _known(mount, {"src", "dst"}, "container.mounts.")
        dst = _string(mount, "dst", "container.mounts.")
        if not dst.startswith("/"):
            raise ConfigError(f"set container.mounts.dst {dst!r} to an absolute path")
        parsed.append(Mount(Path(_string(mount, "src", "container.mounts.")).expanduser(), dst))
    dsts = [m.dst for m in parsed]
    for dst in dsts:
        if dsts.count(dst) > 1:
            raise ConfigError(f"container.mounts has two mounts at {dst}. Delete one.")
    return ContainerSettings(_string(data, "image", "container."), tuple(env), tuple(parsed))


def _system(name: str, data: Any) -> System:
    prefix = f"systems.{name}."
    if not _NAME.fullmatch(name):
        raise ConfigError(f"rename systems.{name}: use lowercase letters, digits and dashes")
    if not isinstance(data, dict):
        raise ConfigError(f"make systems.{name} a table")
    adapter = data.get("adapter")
    if adapter == "container":
        _known(data, {"adapter", "claude_config", "model"}, prefix)
        claude_config = _string(data, "claude_config", prefix)
        if claude_config not in ("plain", "testbed-skills"):
            raise ConfigError(f"set {prefix}claude_config to plain or testbed-skills")
        return ContainerSystem(name, claude_config, _string(data, "model", prefix))
    if adapter == "cloud-conversations":
        _known(data, {"adapter", "url", "max_exchanges"}, prefix)
        url = _string(data, "url", prefix).rstrip("/")
        if not url.startswith(("https://", "http://")):
            raise ConfigError(f"set {prefix}url to a web address")
        return CloudConversationsSystem(name, url, _positive(data, "max_exchanges", prefix))
    raise ConfigError(f"set {prefix}adapter to container or cloud-conversations")


def _table(data: dict[str, Any], name: str) -> dict[str, Any]:
    table = data.get(name)
    if not isinstance(table, dict):
        raise ConfigError(f"add a [{name}] table")
    return table


def _known(data: dict[str, Any], allowed: set[str], prefix: str) -> None:
    unknown = sorted(set(data) - allowed)
    if unknown:
        names = ", ".join(prefix + name for name in sorted(allowed))
        raise ConfigError(f"unknown setting {prefix}{unknown[0]}. Use one of {names}.")


def _string(data: dict[str, Any], name: str, prefix: str) -> str:
    value = data.get(name)
    if not isinstance(value, str) or not value.strip():
        raise ConfigError(f"set {prefix}{name} to a non-empty string")
    return value


def _positives(data: dict[str, Any], fields: set[str], prefix: str) -> dict[str, int]:
    _known(data, fields, prefix)
    return {f: _positive(data, f, prefix) for f in fields}


def _positive(data: dict[str, Any], name: str, prefix: str) -> int:
    value = data.get(name)
    if not isinstance(value, int) or isinstance(value, bool) or value < 1:
        raise ConfigError(f"set {prefix}{name} to a whole number, 1 or more")
    return value
