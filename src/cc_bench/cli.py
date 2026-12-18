"""The cc-bench command."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from cc_bench.config import ConfigError, load_config
from cc_bench.host import SshHost
from cc_bench.tasks import TaskError, load_task
from cc_bench.validate import validate


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="cc-bench")
    parser.add_argument(
        "--config", type=Path, default=Path("etc/config.toml"),
        help="config file (default: %(default)s)",
    )
    commands = parser.add_subparsers(dest="command", required=True)
    check = commands.add_parser(
        "validate", help="check that a rubric fails on a fresh node and passes after setup.sh",
    )
    check.add_argument("--task", required=True, help="folder name under tasks/")
    check.add_argument("--host", required=True, help="user@address of a node you leased")
    check.add_argument("--key", type=Path, help="private key to log in with")
    args = parser.parse_args(argv)

    try:
        config = load_config(args.config)
        task = load_task(args.task, config)
        problems = validate(
            task, SshHost(args.host, args.key, config.ssh_connect_timeout_s), config.validate,
        )
    except (ConfigError, TaskError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    for problem in problems:
        print(f"FAIL: {problem}")
    if not problems:
        print(f"{task.key} validates.")
    return 1 if problems else 0
