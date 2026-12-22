# cc-bench

Benchmark agents and services that set up research testbed environments for published artifacts.

## Requirements

- [uv](https://docs.astral.sh/uv/)
- [Docker](https://docs.docker.com/get-docker/), for the `claude-code` systems
- Access to `cloud-conversations/cc-bench-tasks`, for the test tasks. Ask the maintainers for it.

## Setup

```bash
uv sync
git clone git@github.com:cloud-conversations/cc-bench-tasks.git ../cc-bench-tasks
```

Without `cc-bench-tasks`, you can run only the dev task. If you clone it somewhere else, set `private_tasks` in `etc/config.toml`.

## Tasks

| Task | Set |
|---|---|
| marconi | dev (public) |
| rfuse, crossprefetch, metis, nest, flashinfer | test (rubrics in cc-bench-tasks) |

## Systems

| System | Runs |
|---|---|
| `claude-code` | Claude Code in a container |
| `claude-code-skills` | Claude Code in a container, with the [testbed-skills](https://github.com/cloud-conversations/testbed-skills) plugins |
| `cloud-conversations` | A Cloud Conversations chat, through its web API |

Systems are in `etc/config.toml`. To add another kind of system, see [docs/adapters.md](docs/adapters.md).

### Claude Code

Build the agent image:

```bash
docker build --build-arg UID=$(id -u) -t cc-bench-agent agent/
```

Set `ANTHROPIC_API_KEY` or `CLAUDE_CODE_OAUTH_TOKEN` for the agent.

The agent logs in to the testbed with `~/.config/openstack/clouds.yaml`. Put an application credential in it for each site. To mount other files, set `container.mounts` ([docs/configuration.md](docs/configuration.md)).

### Cloud Conversations

The `cloud-conversations` system is still in development.

## Run

Run every task on both Claude Code systems, `runs` times each:

```bash
uv run cc-bench run --system claude-code --system claude-code-skills
```

Pick systems and tasks with `--system` and `--task`. Repeat either for more:

```bash
uv run cc-bench run --system claude-code --task marconi
```

Add `--verbose` to list every check at the end of each trial, not just the failed ones. `run` exits 1 if any task fails a phase.

Press Ctrl-C once to let the running trials finish and start no more. Press it again to stop them now. If a run stops before its trials finish, tear down what they left running:

```bash
uv run cc-bench teardown
```

Each trial's transcripts and `trial.json` are in `results/<system>/<task>/<id>/`.

Summarize the trials:

```bash
uv run cc-bench report
```

After a run, check the testbed for leases and instances the systems left behind.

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
