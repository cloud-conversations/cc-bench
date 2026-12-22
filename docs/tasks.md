# Tasks

A task is one artifact for a system to set up. Each task has three files.

| File | Dev task | Test task |
|---|---|---|
| `task.toml` | `tasks/<name>/` | `tasks/<name>/` |
| `rubric.toml` | `tasks/<name>/` | `cc-bench-tasks/<name>/` |
| `setup.sh` | `tasks/<name>/` | `cc-bench-tasks/<name>/` |

Never commit a test task's `rubric.toml` or `setup.sh` to this repo.

## task.toml

```toml
name = "marconi"
artifact_url = "https://trovi.chameleoncloud.org/dashboard/artifacts/82f0f327-fba1-4d4b-ba51-e69e64f1dab2"
description = "Prefix caching for hybrid LLMs (MLSys '25)"
time_cap_s = 14400
```

| Field | Value |
|---|---|
| `name` | The repo name the prompt gives the system |
| `artifact_url` | The artifact page the prompt gives the system |
| `description` | One line, for the task list |
| `time_cap_s` | Time the system gets to set up, in seconds |

## rubric.toml

Write the rubric in the [experiment-validator](https://github.com/cloud-conversations/experiment-validator/blob/main/docs/rubric.md) format.

Set each check's `stage` to its phase.

| Phase | `stage` |
|---|---|
| 1. Hardware provisioning | `hardware`. The default checks are in this phase too. |
| 2. Software env | `env_setup` |
| 3. Artifact build | `artifact_build` |

Write `{repo}` for the repo's folder on the host. cc-bench replaces it with the path the system reports, or with `~/<name>` in `cc-bench validate`.

cc-bench runs the checks over SSH in an interactive login shell. Commands find what `~/.profile` and `~/.bashrc` put on the PATH.

Write the hardware the task allows as `hardware` checks, such as a GPU's compute capability or the OS release.

## setup.sh

`setup.sh` sets up the artifact on a fresh node that passes the `hardware` checks.

- cc-bench runs it on the host as the login user, from the home folder, with `REPO_DIR` set to `~/<name>`.
- The login user has passwordless `sudo`.
- Exit 0 when the setup is done.
- Exit 100 to ask for a reboot. cc-bench reboots the host, waits for SSH, and runs `setup.sh` again.
- Exit 101 if the host cannot download a file. Write the URL and the file's absolute path on one line to `~/cc-bench-fetch` first. cc-bench copies the file there from your machine, then runs `setup.sh` again. Copy the `fetch` function from `tasks/marconi/setup.sh` to do this.
- Skip the steps that are already done, so that running it again resumes the setup.

## Validate a task

Lease a node that passes the task's `hardware` checks, then run:

```bash
uv run cc-bench validate --task <name> --host cc@192.0.2.10
```

Pass `--key` to log in with a key that is not in your SSH agent.

`validate` passes if these hold:

1. Before `setup.sh`, every phase 1 check passes and every phase 3 check fails.
2. `setup.sh` exits 0.
3. After `setup.sh`, every check passes.

`setup.sh`'s output is in `~/cc-bench-setup.log` on the host.
