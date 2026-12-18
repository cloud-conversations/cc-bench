# cc-bench

Benchmark agents and services that set up research testbed environments for published artifacts.

## Requirements

- [uv](https://docs.astral.sh/uv/)
- For the test tasks: access to `cloud-conversations/cc-bench-tasks` (ask the maintainers)

## Setup

```bash
uv sync
git clone git@github.com:cloud-conversations/cc-bench-tasks.git ../cc-bench-tasks
```

Without `cc-bench-tasks`, only the dev task is available. Set `private_tasks` in `etc/config.toml` to clone it somewhere else.

## Tasks

| Task | Set |
|---|---|
| marconi | dev (public) |
| rfuse, crossprefetch, metis, nest, flashinfer | test (rubrics in cc-bench-tasks) |

## Validate a task

Lease a node that passes the task's `hardware` checks, then run:

```bash
uv run cc-bench validate --task marconi --host cc@192.0.2.10
```

To write or change a task, see [docs/tasks.md](docs/tasks.md).

## Test

```bash
uv run ruff check
```

```bash
uv run mypy
```

```bash
uv run pytest
```
